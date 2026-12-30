"""Read the truck's hidden data items a few at a time during normal drives.

The survey found about 1,800 service-22 items and about 100 service-21 items in
the 2010 engine computer, plus the ABS module's service-21 items, but it cannot
say what most of them are. ``ItemWatch`` reads a few of them on every pass of a
normal drive, right after the standard readings, and writes each answer to
``items.csv`` in the drive's folder with the same elapsed time as that pass's
row in ``log.csv``. On the PC, ``decoder.py`` lines the two files up and
matches each item against the known readings.

Which items it reads, and how often, is remembered across drives in
``<data_dir>/itemwatch/state.json``. Each item is:

* ``new``: not read yet. A couple are read every pass until all have been.
* ``unsure``: read, but not often enough to say whether it changes.
* ``moving``: its value has changed at least once. These are read over and
  over, so the PC gets them at many speeds, loads and temperatures.
* ``still``: read at least 3 times, on at least 2 drives, and never changed.
  One is re-read now and then, since a learned value or a counter can move slowly.
* ``dropped``: no answer 3 times running while the same module answered other
  items, or so slow to answer ("busy, answer coming") that it would hold up the
  log. Not asked again (delete the state file to start the watch over).

The item list comes from the survey (``<data_dir>/survey/state.json``); with no
survey there is nothing to read and the drive is logged as before. Read-only:
the same service 21 and 22 requests, with the same tester present (3E 01), that
the survey and the transmission temperature reading already send. Nothing is
asked while the logger watches the battery voltage during cranking.
"""

from __future__ import annotations

import csv
import heapq
import json
import os
import time
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator

from . import survey
from .elm327 import BROADCAST, Elm327, ElmError

SCHEMA = "wrangler-itemwatch/1"
FOLDER = "itemwatch"
FILE = "items.csv"
STILL_READS = 3       #: read this many times without a change ...
STILL_DRIVES = 2      #: ... on this many drives: the item is "still"
MAX_FAILS = 3         #: this many failed reads in a row: dropped
STILL_EVERY = 20      #: one still item is re-read every this many passes
SAVE_EVERY_S = 60.0   #: the state is saved this often during a drive (and at the end)
SCREENED_PER_PASS = 3  #: once every item has been looked at, this many per pass: the drive's own log goes faster
WAKE_EVERY_S = survey.WAKE_EVERY_S
BUDGET_S = 0.25       #: no new item in a pass after this long: long answers take 60 to 90 ms each
SLOW_NRC = 0x78       #: "busy, answer coming"


def new_state() -> dict:
    return {"schema": SCHEMA, "drives": 0, "tick": 0, "items": {}}


def load_state(path: Path) -> dict:
    try:
        state = json.loads(Path(path).read_text(encoding="utf-8"))
        if state.get("schema") == SCHEMA and isinstance(state.get("items"), dict):
            return state
    except (OSError, ValueError):
        pass
    return new_state()


def survey_items(survey_state: dict, modules: set[str] | None = None) -> list[tuple[str, str, str]]:
    """(module, reply address, item) for every item the survey saw answer, in a fixed order.

    ``modules`` limits it to some request addresses, e.g. ``{"7E0"}``.
    """
    out = []
    for key in sorted(survey_state.get("modules", {})):
        if modules and key.upper() not in modules:
            continue
        mod = survey_state["modules"][key]
        if survey.request_id(key) > 0x7FF:
            continue  # 29-bit: reading it means changing the adapter's network in the middle of a drive
        resp = mod.get("resp") or f"{survey.request_id(key) + 8:03X}"
        for item in sorted(mod.get("items", {})):
            if item[:2] in ("21", "22"):
                out.append((key.upper(), resp.upper(), item.upper()))
    # Standard readings the engine computer gives without listing them.
    unlisted = ((survey_state.get("places") or {}).get("standard") or {}).get("unlisted", {})
    if not modules or "7E0" in modules:
        out += [("7E0", "7E8", item) for item in sorted(unlisted) if item.startswith("01:")]
    return out


def _entry() -> dict:
    # s: status; n: answers; c: changes seen; last: last answer (hex); d: drives it was read on;
    # ld: number of the last drive it was read on; lt: the pass ("tick") it was last asked;
    # f: failed reads in a row; why: why it was dropped.
    return {"s": "new", "n": 0, "c": 0, "last": None, "d": 0, "ld": 0, "lt": -1, "f": 0}


def ask(elm: Elm327, request: str, module: str = "") -> tuple[str, object, bool]:
    """Ask the selected module for one item: (kind, value, slow) as in ``survey.classify``.

    ``slow`` is True when the module said "busy, answer coming" (7F xx 78). Its answer is
    then waited for, so it cannot turn up later as the answer to the next request.
    """
    msgs = elm.query_one(module, request) if elm.fast else elm.query(request)
    kind, value = survey.classify(msgs, request)
    if kind == "neg" and value == SLOW_NRC:
        kind, value = survey.classify(elm.query(request, timeout=3.0), request)
        return kind, value, True
    if kind == "none" and msgs:
        # Something else answered first (a late reply to an earlier request). Ask again and let
        # the adapter wait for the line to go quiet, so the replies are back in step.
        kind, value = survey.classify(elm.query(request, timeout=3.0), request)
    return kind, value, False


@contextmanager
def talk(elm: Elm327, req: int, resp: int) -> Iterator[None]:
    """Point the adapter at one module, and back at the usual broadcast address afterwards.

    The engine computer (7E0, replies on 7E8) needs only the address. Other modules, such as
    the ABS (784, replies on 785), also need the adapter to listen on their reply address and
    to aim its flow control at them, or their longer answers do not arrive.
    """
    if 0x7E0 <= req <= 0x7E7 and resp == req + 8:
        with elm.ecu(req):
            yield
        return
    try:
        for cmd in (f"ATSH{req:03X}", f"ATCRA{resp:03X}", f"ATFCSH{req:03X}", "ATFCSD300000", "ATFCSM1"):
            elm.command(cmd)
        yield
    finally:
        for cmd in ("ATFCSM0", "ATCRA", f"ATSH{BROADCAST:03X}"):
            try:
                elm.command(cmd)
            except Exception:  # noqa: BLE001 - restoring is best effort; the next request shows any problem
                pass


class ItemWatch:
    """Reads ``per_pass`` hidden items on each pass of a drive. One per drive: ``start``, ``read_some``, ``finish``."""

    def __init__(self, data_dir: Path, per_pass: int = 10, modules: list[str] | None = None,
                 still_every: int = STILL_EVERY, clock: Callable[[], float] = time.monotonic) -> None:
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / FOLDER / "state.json"
        self.per_pass = max(1, int(per_pass))
        self.still_every = max(1, int(still_every))
        self.clock = clock
        self.state = load_state(self.path)
        wanted = {m.strip().upper() for m in modules} if modules else None
        found = survey_items(survey.load_state(self.data_dir / "survey" / "state.json"), wanted)
        #: Reply address of each module that has items.
        self.resp: dict[str, str] = {}
        items = self.state["items"]
        if not self.state.get("long"):
            # Until 12/29 only the first frame of an answer was fetched, so items with longer answers
            # were dropped as not answering. Every dropped one gets another chance, once.
            self.state["long"] = True
            for key, entry in items.items():
                if entry["s"] == "dropped":
                    items[key] = _entry()
        for module, resp, item in found:
            self.resp[module] = resp
            items.setdefault(f"{module} {item}", _entry())
        #: The items read on this truck, in a fixed order (items of modules left out are kept, not read).
        self.keys = [k for k in items if k.split(" ", 1)[0] in self.resp]
        self.drive = 0
        self.passes = self.reads = self.errors = 0
        self.read_this_drive: set[str] = set()
        #: Modules that answered at least one item this drive. An item is only dropped for not
        #: answering when its module does answer others: when nothing answers, the fault is
        #: not the item's (key off, a module asleep), and dropping would empty the list.
        self.answered: set[str] = set()
        self.woke: dict[str, float] = {}
        self.last_save = 0.0
        self._file = None
        self._csv = None

    @classmethod
    def for_logger(cls, cfg: dict) -> "ItemWatch | None":
        """The watch the in-Jeep logger uses for a drive, or None when it is off or has nothing to read."""
        if not cfg.get("item_watch"):
            return None
        watch = cls(Path(cfg["data_dir"]), per_pass=int(cfg.get("item_watch_per_pass") or 10),
                    modules=cfg.get("item_watch_modules") or None)
        return watch if watch.keys else None

    # -- one drive ----------------------------------------------------------------

    def start(self, folder: Path) -> None:
        """Begin a drive: ``items.csv`` goes in ``folder``."""
        self.state["drives"] += 1
        self.drive = self.state["drives"]
        self._file = open(Path(folder) / FILE, "w", newline="", encoding="utf-8")
        self._csv = csv.writer(self._file)
        self._csv.writerow(["elapsed_s", "module", "item", "raw"])
        self.last_save = self.clock()

    def read_some(self, elm: Elm327, t: float) -> None:
        """Read this pass's items. ``t`` is the pass's elapsed time, as written in log.csv.

        A failed read never ends the drive: an item that keeps failing is dropped, and if the
        truck itself has gone quiet (key off), the next standard reading says so.
        """
        if self._csv is None:
            return
        self.passes += 1
        self.state["tick"] += 1
        by_module: dict[str, list[str]] = {}
        began = self.clock()
        for key in self.pick():
            by_module.setdefault(key.split(" ", 1)[0], []).append(key)
        try:
            for module, keys in by_module.items():
                with talk(elm, survey.request_id(module), int(self.resp[module], 16)):
                    self._wake(elm, module)
                    for key in keys:
                        if self.clock() - began >= BUDGET_S:
                            break  # it was asked longest ago, so it comes first next time
                        self._read_one(elm, key, t)
        except ElmError:
            self.errors += 1  # leave the rest of this pass's items for later
        if self.clock() - self.last_save >= SAVE_EVERY_S:
            self.save()

    def flush(self, to_disk: bool = False) -> None:
        if self._file is not None:
            self._file.flush()
            if to_disk:
                os.fsync(self._file.fileno())

    def finish(self) -> dict:
        """End the drive: close items.csv, save what was learned, and say what was done."""
        if self._file is not None:
            self.flush(to_disk=True)
            self._file.close()
            self._file = self._csv = None
        self.save()
        return self.summary()

    def summary(self) -> dict:
        counts = Counter(self.state["items"][k]["s"] for k in self.keys)
        return {
            "file": FILE, "reads": self.reads, "items_read": len(self.read_this_drive), "errors": self.errors,
            "items": len(self.keys), **{s: counts.get(s, 0) for s in ("new", "unsure", "moving", "still", "dropped")},
        }

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        survey._write(self.path, json.dumps(self.state, separators=(",", ":")))
        self.last_save = self.clock()

    # -- choosing and reading -------------------------------------------------------

    def pick(self) -> list[str]:
        """The items to read this pass.

        Half the places go to items still being screened (never read first, then the ones read
        least, not yet this drive), half to items that have been seen to change (the one read
        longest ago first). With none left to screen only ``SCREENED_PER_PASS`` are read. Every ``still_every`` passes one place goes to a still item.
        """
        items = self.state["items"]
        screen, moving, still = [], [], []
        for k in self.keys:
            s = items[k]["s"]
            if s in ("new", "unsure"):
                screen.append(k)
            elif s == "moving":
                moving.append(k)
            elif s == "still":
                still.append(k)
        n = self.per_pass if screen else min(self.per_pass, SCREENED_PER_PASS)
        want_still = 1 if still and n > 1 and self.passes % self.still_every == 0 else 0
        share = n - want_still
        n_screen = (share + 1) // 2 if screen and moving else (share if screen else 0)
        # A kind with too few items leaves its places to the others.
        n_screen = min(n_screen, len(screen))
        n_moving = min(share - n_screen, len(moving))
        n_screen = min(share - n_moving, len(screen))
        n_still = min(n - n_screen - n_moving, len(still))
        drive = self.drive

        def screen_order(k: str) -> tuple:
            e = items[k]
            return (e["ld"] == drive, e["n"], e["lt"])

        last_asked = lambda k: items[k]["lt"]  # noqa: E731
        return (heapq.nsmallest(n_screen, screen, key=screen_order) + heapq.nsmallest(n_moving, moving, key=last_asked)
                + heapq.nsmallest(n_still, still, key=last_asked))

    def _wake(self, elm: Elm327, module: str) -> None:
        now = self.clock()
        if now - self.woke.get(module, float("-inf")) <= WAKE_EVERY_S:
            return
        try:
            elm.command(survey.WAKE + ("1" if elm.fast else ""))
        except ElmError:
            pass
        self.woke[module] = now

    def _read_one(self, elm: Elm327, key: str, t: float) -> None:
        module, item = key.split(" ", 1)
        service, ident = item.split(":")
        e = self.state["items"][key]
        e["lt"] = self.state["tick"]
        try:
            kind, value, slow = ask(elm, service + ident, module)
        except ElmError:
            self._failed(e, module, "error")
            raise
        if kind != "ok":
            self._failed(e, module, "no answer" if kind == "none" else f"refused ({value:02X})")
            return
        raw = bytes(value).hex().upper()
        self._csv.writerow([f"{t:.3f}", module, item, raw])
        self.reads += 1
        self.read_this_drive.add(key)
        self.answered.add(module)
        e["f"] = 0
        if e["last"] is not None and raw != e["last"]:
            e["c"] += 1
        e["last"] = raw
        e["n"] += 1
        if e["ld"] != self.drive:
            e["ld"] = self.drive
            e["d"] += 1
        if slow:
            e["s"], e["why"] = "dropped", "slow to answer"
        elif e["c"]:
            e["s"] = "moving"
        elif e["n"] >= STILL_READS and e["d"] >= STILL_DRIVES:
            e["s"] = "still"
        else:
            e["s"] = "unsure"

    def _failed(self, e: dict, module: str, why: str) -> None:
        e["f"] += 1
        if e["f"] >= MAX_FAILS and module in self.answered:
            e["s"], e["why"] = "dropped", why
