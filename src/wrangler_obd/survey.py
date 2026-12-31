"""Full survey: find every module on the OBD port and every data item it will give.

Runs over several drives in place of the normal log, and remembers where it
got to in ``<data_dir>/survey/state.json``. Stages:

1. ``obd``: every standard OBD reading and vehicle-information item the truck
   lists as supported.
2. ``listen``: listen to the bus without sending anything, to see what the
   modules broadcast to each other (and which ids carry that traffic).
3. ``map``: find modules by asking every 11-bit address (0x000-0x7FF) who
   is there, and ask the addresses a scan tool lists for a 2010 JK again,
   slower (``RECHECK``), then ask each module that answers for every item it has:
   identification, stored codes, service 0x21 (00-FF) and service 0x22.
   For 0x22 it first finds which blocks of 256 (hh00-hhFF) answer, by asking
   a few items in each, and reads those in full. The blocks that looked empty
   come after every module's likely data (``map_order``), because an item can
   sit alone in one. Saved in 256-item chunks, so it carries on next drive. It also looks in the places a car
   seldom uses (``OTHER_PLACES``): standard readings the truck does not list,
   29-bit addresses, and the port's second pair of network pins.
4. ``watch``: one drive that re-reads every item found, cold to warm, so
   the items that move with temperature, speed and load stand out.

``coverage`` counts, for every range, what has been asked and what never was.
It goes in the report, so a range that was skipped can be seen.

Read-only throughout: services 0x01, 0x09, 0x1A, 0x18, 0x19, 0x21, 0x22 and
tester present (0x3E). Chrysler modules of this era only answer some requests
after a tester present that asks for a reply (3E 01; they refuse 3E 00), so
every conversation with a module starts with one and repeats it every two
seconds. Multi-frame replies need the adapter's flow control aimed at the
module (ATFCSH), which the 2010 ABS module (784) showed. Nothing that changes a module, no security access, no
session changes. The address sweep only sends while the truck is stopped,
and never on an id the listen stage saw carrying the modules' own traffic.
"""

from __future__ import annotations

import csv
import json
import os
import time
from pathlib import Path
from typing import Callable

from . import extras, vehicles
from .elm327 import BROADCAST, ENGINE, Elm327, ElmError
from .transport import TransportError

SCHEMA = "wrangler-survey/3"
SWEEP_FIRST, SWEEP_LAST = 0x000, 0x7FF
SWEEP_PROBES = ("3E01", "1A87", "22F190")
WAKE = "3E01"         #: tester present, reply wanted
WAKE_EVERY_S = extras.WAKE_EVERY_S
#: Items asked in each 22 block (hh00..hhFF) to see whether the block exists.
#: The first four are enough for the Jeep. On the Trax's 241 they missed four blocks with 101 of its 615
#: answers (40, 81, 82 and 84, 12/30); the other four find them. The session tests ask the first four only.
BLOCK_PROBES = (0x00, 0x01, 0x02, 0x80, 0x05, 0x08, 0x20, 0x38)
SESSION_PROBES = BLOCK_PROBES[:4]
#: How long the adapter waits in silence before it gives up; every frame that arrives starts it again, so
#: a long answer is never cut by it. The Jeep's slowest whole answer on the 12/28 and 12/29 drives took
#: 143 ms, so about 200 ms; about a second once a module has said "busy, answer coming".
OVERFLOW = ("BUFFERFULL", "DATAERROR", "<DATAERROR", "<RXERROR")   #: an answer that came in damaged
#: Stored codes, the ways services 18 and 19 give them without naming one. All only read.
CODE_REQUESTS = ("1800FF00", "1801FF00", "1802FF00", "1803FF00", "1900", "1901FF", "1902FF", "1903", "190A", "190B",
                 "190C", "190D", "190E", "1914", "1915")
#: Extended diagnostic session: (open, close). The first for older modules (KWP2000), the second for newer
#: ones (UDS). Never 02 or 85, which are for programming.
SESSIONS = (("1092", "1081"), ("1003", "1001"))
SESSION_S = 10.0          #: a session is closed after this long, to look whether the truck still stands
#: Memory (service 23): 4 bytes at the start of each 64 KB of the first 16 MB, in the older and newer form.
MEMORY_REQUESTS = tuple(f"{form}{hh:02X}0000{size}" for form, size in (("23", "04"), ("231400", "04"))
                        for hh in range(256))
LATE = ("session", "memory")  #: the steps after a module's own items are read
QUIET, BUSY, BUSY_TRIES = "ATST32", "ATSTFF", 3
LAST_21, LAST_22 = 0xFF, 0xFFFF
CHUNK = 256
#: Negative answers that only mean "no such item"; anything else is worth noting.
DULL_NRC = {0x10, 0x11, 0x12, 0x31}
CONTEXT = ["rpm", "speed", "coolant_temp", "intake_temp", "engine_load", "ambient_temp"]
#: Where the Autel MD808 Pro's module list for a 2010 JK asks each module (Reverse Engineer bench,
#: 12/21). The sweep's first version covered 0x700-0x7F7 with one quick try each, so 7B9, 7F0 and 7F8
#: may never have been heard. Each is asked again the way the Autel does: identify (1A 87), up to
#: three tries about half a second apart, listening for a reply on any id. Read-only.
#: The list is the Jeep's; each car has its own (``RECHECK_BY_VEHICLE``), and a car with none
#: (the Trax, until a scan tool's list for it is known) skips this step.
RECHECK = {0x7E0: "PCM", 0x7E1: "TCM", 0x784: "ABS", 0x6E0: "ORC", 0x6A0: "MIC/CCN", 0x620: "CGW",
           0x622: "SAS", 0x6B0: "RADIO", 0x670: "ITM", 0x7F0: "AMP", 0x7F8: "HFM", 0x600: "WCM/TPMS",
           0x7B9: "ASBS"}
#: What each is asked, beyond ``RECHECK_PROBE``. 600: a 2008 Liberty of the same family gives its tire
#: pressures there, one per sensor, as service 21 items 20-24 (Lost Jeeps forum); not tried on this Jeep.
RECHECK_ITEMS = {0x600: ("2120", "2121", "2122", "2123", "2124")}
RECHECK_BY_VEHICLE: dict[str, dict[int, str]] = {"jeep": RECHECK}


#: Airbag computers. The Jeep's stopped answering for 5.4 s each time it was asked 1A 00 (12/30), as if it
#: had restarted. They are asked their readings and the usual identification codes (1A 80-9F), nothing else.
AIRBAG = {"jeep": (0x6E0,)}
QUIET_AFTER = 2   #: this many items without a reply from a module that had been answering: is it still there?
QUIET_WAIT_S = 15.0  #: how long a module that went quiet gets to come back before anything else is asked


def careful_with(key: str) -> bool:
    """Whether this module gets no sessions, memory reads or unusual codes. On a car whose airbag
    computer isn't known (the Trax), that is every module except the engine and transmission."""
    car = vehicles.current()
    if car.key in AIRBAG:
        return request_id(key) in AIRBAG[car.key]
    return request_id(key) not in (ENGINE, car.transmission)


def recheck_list() -> dict[int, str]:
    """The scan-tool addresses to ask again on the active car (vehicles.py); {} if it has none."""
    return RECHECK_BY_VEHICLE.get(vehicles.current().key, {})
#: Places outside the usual addresses, each looked at once (``Survey.other_place``).
OTHER_PLACES = {"standard": "Standard readings and vehicle information, listed by the truck or not",
                "together": "Several engine items in one request",
                "long": "29-bit addresses",
                "second": "Second network (port pins 3 and 11), listening only"}
TOO_FEW = "fewer than three two-byte items are known yet"
LONG_PROBES = ("1A87", "22F190")
SECOND_SPEEDS, SECOND_LISTEN_S = (125_000, 83_333, 500_000), 4.0
FLOOD = 1000          #: this many bytes and still no end of an answer: other modules' traffic
SILENT_ROW = 64       #: this many items without any reply: is the module still there?
CONTEXT_FILE = "survey-context.csv"  #: speed, rpm and temperatures during a survey drive
RECHECK_PROBE, RECHECK_TRIES, RECHECK_GAP_S = "1A87", 3, 0.5


def _write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def new_state() -> dict:
    return {"schema": SCHEMA, "stage": "obd", "drives": 0, "obd": {}, "bus": {},
            "sweep_next": SWEEP_FIRST, "sweep_skip": [], "sweep_mode": None, "modules": {}, "watch_passes": 0,
            "recheck": {}, "places": {}}


NO_22 = "service 22 not supported"


def _new_b22() -> dict:
    # live: the blocks to read, those that answered the probes first; found: how many those are, once
    # the others have been added; silent: blocks in which nothing got any reply
    return {"probe": 0, "live": [], "found": None, "answers": False, "silent": []}


def migrate_v1(state: dict) -> dict:
    """A first-version survey: keep what it found, add what it could not see.

    Version 1 swept only 0x700-0x7F7, and its service 0x22 pass never woke
    the modules, so every 22 item was refused. Sweep the other addresses,
    redo 0x22 by blocks, and watch again afterwards.
    """
    state["sweep_skip"] = [[0x700, 0x7F7]]
    state["sweep_next"] = SWEEP_FIRST
    for mod in state["modules"].values():
        mod["b22"] = _new_b22()
        mod["next"]["22"] = 0
        mod["done"]["22"] = False
        mod["refused"] = {k: v for k, v in mod["refused"].items() if not k.startswith("22:")}
        mod["notes"].append("survey v2: service 22 asked again, with a wake-up first")
    if state["stage"] in ("map", "watch", "done"):
        state["stage"] = "map"
    state["watch_passes"] = 0
    return state


def migrate_v2(state: dict) -> dict:
    """A second-version survey: keep what it found, and ask what it passed over.

    Version 2 read a block of service 22 only when one of four items in it answered, asked 32 of the
    256 identification codes, and looked only at 11-bit addresses. It also kept only the first frame of
    a longer answer, so everything is asked again; what it found stays until the new answer is there.
    """
    state["schema"] = SCHEMA
    state["places"], state["recheck"] = {}, {}
    # The sweep gave each address one try and 100 ms, and took down one reply address only. Those that
    # answered are asked again first, and all the others last.
    state["again"] = {"first": [request_id(k) for k in state["modules"] if k != f"{ENGINE:03X}"],
                      "next": SWEEP_FIRST, "to": state["sweep_next"]}
    for mod in state["modules"].values():
        mod["done"].update({"ident": False, "21": False, "1A": False, "again": False})
        mod["next"].update({"21": 0, "22": 0})
        mod["tries"] = {}
        b = mod.setdefault("b22", _new_b22())
        if b["live"]:
            mod["done"]["22"] = False
        elif mod["done"]["22"] and NO_22 not in mod["notes"]:
            mod["b22"], mod["next"]["22"], mod["done"]["22"] = _new_b22(), 0, False
    if state["stage"] in ("watch", "done"):
        state["stage"] = "map"
    state["watch_passes"] = 0
    return state


def _listen_again(state: dict) -> dict:
    """Until 12/30 a busy bus was taken for a quiet one (the adapter stopped listening within a second,
    and its count was spread over 30 s), and the sweep then drowned. Do both again on such a car."""
    bus = state["bus"]
    if bus.get("frames") and "heard_s" not in bus and state["stage"] == "map" and state["sweep_mode"] == "all":
        state.update(stage="listen", sweep_next=SWEEP_FIRST)
    # Until 12/30 "together" ran before any engine item was known, so it couldn't be tried.
    if TOO_FEW in ((state.get("places") or {}).get("together") or {}).get("result", ""):
        del state["places"]["together"]
    return state


def load_state(path: Path) -> dict:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if state.get("schema") == SCHEMA:
            return _listen_again(state)
        if state.get("schema") == "wrangler-survey/2":
            return migrate_v2(state)
        if state.get("schema") == "wrangler-survey/1":
            return migrate_v2(migrate_v1(state))
    except (OSError, ValueError):
        pass
    return new_state()


def _skipped(state: dict, ident: int) -> bool:
    return any(a <= ident <= b for a, b in state.get("sweep_skip", []))


def _module(state: dict, req: int, resp: int) -> dict:
    """The module asked at ``req`` that answers from ``resp``. When two answer at one address (01C on the
    2010 Jeep: 504 and 514), the second is kept as "01C/514", or its items would never be asked for."""
    key = f"{req:03X}"
    if state["modules"].get(key, {}).get("resp", f"{resp:03X}") != f"{resp:03X}":
        key += f"/{resp:03X}"
    return state["modules"].setdefault(key, {
        "resp": f"{resp:03X}", "found_by": [], "ident": {}, "dtcs": {}, "items": {}, "refused": {},
        "next": {"21": 0, "22": 0}, "done": {"ident": False, "21": False, "22": False, "1A": False, "again": False},
        "notes": [],
        "b22": _new_b22(),
    })


def request_id(key: str) -> int:
    """The address a module is asked at, from its key: "7E0", or "01C/514"."""
    return int(key.split("/")[0], 16)


def again_left(state: dict) -> int:
    """Addresses still to be asked a second time, more slowly (``migrate_v2``)."""
    a = state.get("again") or {}
    return max(0, a.get("to", 0) - a.get("next", 0))


def late_left(state: dict) -> list[tuple[str, str]]:
    """(module, step) for the sessions and memory tests not finished yet."""
    late = state.get("late") or {}
    return [(key, step) for key, mod in sorted(state["modules"].items()) for step in LATE
            if not careful_with(key) and not mod.get("quiet") and not late.get(key, {}).get(step, {}).get("done")]


def progress_text(state: dict) -> str:
    """One line on how far the survey has got, for the Pi's check-ins."""
    stage = state["stage"]
    if stage in ("obd", "listen"):
        return f"stage 1-2 of 4 ({stage})"
    if stage in ("watch", "done"):
        return "mapping finished; " + (f"watch passes {state['watch_passes']}" if stage == "watch" else "survey done")
    swept, total_ids = sweep_counts(state)
    asked = total = 0
    for m in state["modules"].values():
        a, t = items_progress(m)
        asked, total = asked + a, total + t
    found = sum(len(m["items"]) for m in state["modules"].values())
    pct = f" ({100 * asked / total:.0f}%)" if total else ""
    ready = sum(not likely_left(m) for m in state["modules"].values())
    likely = f", likely data read from {ready} of {len(state['modules'])}" if state["modules"] else ""
    return (f"mapping: addresses {swept}/{total_ids} checked, {len(state['modules'])} modules, "
            f"items asked {asked:,}/{total:,}{pct}, {found:,} answered{likely}")


def sweep_counts(state: dict) -> tuple[int, int]:
    """(addresses checked, addresses in all), counting skipped ones as checked."""
    total = SWEEP_LAST - SWEEP_FIRST + 1
    done = sum(1 for i in range(SWEEP_FIRST, SWEEP_LAST + 1) if i < state["sweep_next"] or _skipped(state, i))
    return done, total


def items_progress(m: dict) -> tuple[int, int]:
    """(items asked, items to ask) for one module, as far as is known yet."""
    size21 = LAST_21 + 1
    asked = size21 if m["done"]["21"] else min(m["next"]["21"], size21)
    total = size21
    b = m.get("b22") or _new_b22()
    probes = 256 * len(BLOCK_PROBES)
    if m["done"]["22"] and b["probe"] < 256:  # the module does not take service 22 at all
        return asked + probes, total + probes
    blocks = len(b["live"])
    if _takes_22(b) and b.get("found") is None:
        blocks = LAST_22 // 256 + 1  # every block is read in the end
    total += probes + 256 * blocks
    asked += b["probe"] * len(BLOCK_PROBES) + (256 * len(b["live"]) if m["done"]["22"] else m["next"]["22"])
    return asked, total


def _takes_22(b: dict) -> bool:
    """The module said something to service 22: an item, or that it has no such item."""
    return bool(b["live"] or b.get("answers"))


def likely_left(mod: dict) -> bool:
    """Whether a module still has its likely data to give: its codes, service 21, and the blocks of
    service 22 in which a test item answered. The blocks that looked empty come after everyone's."""
    if not all(mod["done"].get(step, False) for step in ("ident", "1A", "21")):
        return True
    b = mod.get("b22") or _new_b22()
    likely = len(b["live"]) if b.get("found") is None else b["found"]
    return not mod["done"]["22"] and (b["probe"] < 256 or mod["next"]["22"] < 256 * likely)


def map_order(state: dict) -> list[str]:
    """The modules with something left, in the order to ask them: likely data first, and the engine and
    transmission before the others."""
    first = (ENGINE, vehicles.current().transmission)
    left = [k for k, m in state["modules"].items() if not all(m["done"].values())]
    return sorted(left, key=lambda k: (not likely_left(state["modules"][k]), request_id(k) not in first, k))


def places_left(state: dict) -> list[str]:
    """The other places not looked at yet. "together" needs some engine items, so it waits for them."""
    done = state.get("places") or {}
    engine = state["modules"].get(f"{ENGINE:03X}")
    waits = engine is not None and likely_left(engine)
    return [p for p in OTHER_PLACES if p not in done and not (p == "together" and waits)]


def recheck_left(state: dict) -> list[int]:
    """The scan-tool addresses not asked again yet (``RECHECK``)."""
    done = state.get("recheck") or {}
    return [a for a in sorted(recheck_list()) if f"{a:03X}" not in done]


def work_left(state: dict) -> bool:
    if state["stage"] in ("obd", "listen", "watch"):
        return True
    if state["stage"] == "done":
        return False
    return (state["sweep_next"] <= SWEEP_LAST or bool(recheck_left(state)) or bool(places_left(state)) or again_left(state) > 0
            or bool(late_left(state))
            or any(not all(m["done"].values()) for m in state["modules"].values()))


# -- talking to one module ----------------------------------------------------


def classify(messages: list[list[int]], request: str) -> tuple[str, object]:
    """("ok", data bytes) / ("neg", nrc) / ("none", None) for one request."""
    sid = int(request[:2], 16)
    # Services 18 (codes) and 23 (memory) answer without repeating the question, 19 repeats one byte of it.
    # Most of the Jeep's modules answer a wake-up (3E 01) with a bare 7E.
    echo = list(bytes.fromhex(request[2:]))[:{0x18: 0, 0x23: 0, 0x3E: 0, 0x19: 1}.get(sid)]
    for m in messages:
        if m and m[0] == sid + 0x40 and m[1:1 + len(echo)] == echo:
            return "ok", m[1 + len(echo):]
    for m in messages:
        if len(m) >= 3 and m[0] == 0x7F and m[1] == sid:
            return "neg", m[2]
    return "none", None


class WentQuiet(Exception):
    """A module that had been answering stopped, or never got further than "busy": leave this step."""


class Talker:
    """Point the adapter at one module (request id ``req``, replies on ``resp``), 11-bit or 29-bit."""

    def __init__(self, elm: Elm327, req: int, resp: int):
        self.elm, self.req, self.resp = elm, req, resp
        self.woke = 0.0
        self.hears = False  #: it has answered a wake-up

    def __enter__(self):
        e = self.elm
        if self.req > 0x7FF:
            for cmd in ("ATSP7", f"ATCP{self.req >> 24:02X}"):
                e.command(cmd)
        e.command(f"ATSH{self.req & 0xFFFFFF:03X}")
        e.command(f"ATCRA{self.resp:03X}")
        e.command(f"ATFCSH{self.req:03X}")
        e.command("ATFCSD300000")
        e.command("ATFCSM1")
        e.command(QUIET)
        self.wake()
        return self

    def wake(self) -> None:
        """Tester present, reply wanted. Some modules answer nothing much without it."""
        self.woke = time.monotonic()
        self.hears |= self.awake()

    def awake(self) -> bool:
        """Whether it answers a wake-up."""
        try:
            return classify(self.elm.query(WAKE), WAKE)[0] != "none"
        except ElmError:
            return False

    def __exit__(self, *exc):
        e = self.elm
        if self.req > 0x7FF:
            try:
                e.reinit()  # back to the truck's own network
            except Exception:  # noqa: BLE001 - as below
                pass
            return
        for cmd in ("ATFCSM0", "ATCRA", QUIET, f"ATSH{BROADCAST:03X}"):
            try:
                e.command(cmd)
            except Exception:  # noqa: BLE001 - restoring is best effort; the caller handles the error
                pass

    def ask(self, request: str) -> tuple[str, object]:
        if time.monotonic() - self.woke > WAKE_EVERY_S:
            self.wake()
        try:
            kind, value = classify(self.elm.query_one(f"{self.req:03X}/{self.resp:03X}", request), request)
            cut = self.elm.was_cut
        except ElmError as exc:
            if not str(exc).startswith(OVERFLOW):
                raise
            kind, value, cut = "none", None, True  # longer than the adapter could hold on to
        except TransportError as exc:
            if f"7F{request[:2]}78" not in str(exc):
                raise
            for _ in range(3):  # the first command only stops what is still coming in
                if "STOPPED" not in self.elm.command(QUIET):
                    break
            raise WentQuiet(f"it only said \"busy\" to {request}") from exc
        if cut and kind != "ok":
            return self._slowly(request)
        if kind == "neg" and value == 0x78:  # "busy, answer coming": wait for it
            self.elm.command(BUSY)
            try:
                for _ in range(BUSY_TRIES):
                    kind, value = classify(self.elm.query(request), request)
                    if kind == "ok" or value != 0x78:
                        break
            finally:
                self.elm.command(QUIET)
        return kind, value


    def _slowly(self, request: str) -> tuple[str, object]:
        """An answer that keeps arriving with parts missing: have the module pause between its frames."""
        self.elm.command("ATFCSD30000A")  # 10 ms
        try:
            kind, value = classify(self.elm.query(request), request)
        except ElmError as exc:
            if not str(exc).startswith(OVERFLOW):
                raise
            kind, value = "none", None
        finally:
            self.elm.command("ATFCSD300000")
        return (kind, value) if kind != "none" else ("cut", None)


# -- the survey of one drive ---------------------------------------------------


class Survey:
    """Carry the survey forward for one drive. ``keep_going()`` turns False when the drive ends."""

    def __init__(self, elm: Elm327, state_path: Path, folder: Path, keep_going: Callable[[], bool],
                 listen_s: float = 30.0, log: Callable[[str], None] = lambda s: None,
                 end_reason: Callable[[BaseException, dict], str] | None = None):
        self.elm, self.state_path, self.folder = elm, state_path, folder
        #: Words for a drive that ended with the truck not answering, given the error and
        #: the last readings. The logger tells a key off apart from a real loss of contact.
        self.end_reason = end_reason or (lambda exc, ctx: f"lost contact with the truck: {exc}")
        self.keep_going, self.listen_s, self.log = keep_going, listen_s, log
        self.state = load_state(state_path)
        self.state["drives"] += 1
        self.t0 = time.monotonic()
        self.this_drive = {"drive": self.state["drives"], "started_stage": self.state["stage"], "did": [],
                           "errors": []}
        self.context_file = open(folder / CONTEXT_FILE, "w", newline="", encoding="utf-8")
        self.context_csv = csv.writer(self.context_file)
        self.context_csv.writerow(["elapsed_s", "stage", *CONTEXT])
        self.ctx: dict[str, float] = {}
        self._silent = 0  #: items in a row without any reply

    # bookkeeping

    def save(self) -> None:
        _write(self.state_path, json.dumps(self.state, indent=1))

    def note(self, text: str) -> None:
        self.this_drive["did"].append(f"{time.monotonic() - self.t0:.0f}s {text}")
        self.log(f"{progress_text(self.state)} | last: {text}")

    def context(self) -> dict[str, float]:
        """Read the basics (also how the survey notices the engine stopping)."""
        readings = self.elm.read_pids(CONTEXT)
        self.ctx = {k: round(r.value, 1) for k, r in readings.items()}
        self.context_csv.writerow([round(time.monotonic() - self.t0, 1), self.state["stage"],
                                   *[self.ctx.get(k, "") for k in CONTEXT]])
        self.context_file.flush()
        return self.ctx

    def stopped(self) -> bool:
        return self.ctx.get("speed", 1) == 0

    # main loop

    def run(self, engine_running: Callable[[dict], bool], session: bool = False) -> str:
        """Work until the drive ends. Returns why it ended.

        ``session``: a one-time parked session. It ends as soon as the truck moves or the
        mapping is finished, so the normal log can take over.
        """
        reason = "engine off"
        started_in_watch = self.state["stage"] == "watch" and not session
        try:
            while self.keep_going():
                if not engine_running(self.context()):
                    break
                if session and self.ctx.get("speed", 0) > 0:
                    reason = "the truck moved: session over, normal logging takes over"
                    break
                stage = self.state["stage"]
                if session and stage not in ("obd", "listen", "map"):
                    reason = "mapping finished"
                    break
                if stage == "obd":
                    self.stage_obd()
                elif stage == "listen":
                    self.stage_listen()
                elif stage == "map":
                    if not self.map_step():
                        self.state["stage"] = "watch"
                        self.note("mapping finished; the next drive re-reads everything cold to warm")
                elif stage == "watch" and started_in_watch:
                    self.watch_pass()
                else:
                    time.sleep(5)  # nothing left this drive: just keep the context log going
                self.save()
            else:
                reason = "stopped"
        except _DriveOver:
            reason = "stopped mid-step (key off or engine off)"
        except (ElmError, OSError) as exc:
            self.this_drive["errors"].append(f"lost contact with the truck: {exc}")
            reason = self.end_reason(exc, dict(self.ctx))
        finally:
            if started_in_watch and self.state["watch_passes"] >= 3:
                self.state["stage"] = "done"
            self.save()
            self.context_file.close()
            self.this_drive["ended"] = reason
            self.this_drive["stage_now"] = self.state["stage"]
            _write(self.folder / "survey-drive.json", json.dumps(self.this_drive, indent=1))
            _write(self.folder / "survey-catalog.json", json.dumps(self.state, indent=1))
            _write(self.folder / "report.md", report_markdown(self.state, self.this_drive))
        return reason

    def set_ended(self, reason: str) -> None:
        """Change why the drive ended after ``run`` (the power went a moment later)."""
        self.this_drive["ended"] = reason
        _write(self.folder / "survey-drive.json", json.dumps(self.this_drive, indent=1))
        _write(self.folder / "report.md", report_markdown(self.state, self.this_drive))

    # stage 1: standard OBD

    def stage_obd(self) -> None:
        e, out = self.elm, {"mode01": {}, "mode09": {}}
        for pid in sorted(e.supported_pids()):
            if pid % 0x20 == 0:
                continue
            for m in e.query(f"01{pid:02X}"):
                if len(m) >= 2 and m[0] == 0x41 and m[1] == pid:
                    out["mode01"][f"{pid:02X}"] = bytes(m[2:]).hex().upper()
        for info in sorted(e._supported_ids("09", "", skip=2) | {0x02, 0x04, 0x06, 0x0A}):
            if info % 0x20 == 0:
                continue
            for m in e.query(f"09{info:02X}", timeout=3.0):
                if len(m) >= 2 and m[0] == 0x49 and m[1] == info:
                    out["mode09"][f"{info:02X}"] = bytes(m[2:]).hex().upper()
        self.state["obd"] = out
        self.state["stage"] = "listen"
        self.note(f"standard OBD: {len(out['mode01'])} readings, {len(out['mode09'])} vehicle info items")

    # stage 2: listen

    def stage_listen(self) -> None:
        lines = self.elm.monitor(self.listen_s)
        bus = {"listened_s": self.listen_s, "frames": 0, "ids": {}, "available": lines is not None}
        if lines:
            with open(self.folder / "bus-listen.txt", "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
            for line in lines:
                ident, data = line[:3], line[3:]
                entry = bus["ids"].setdefault(ident, {"count": 0, "samples": []})
                entry["count"] += 1
                if data not in entry["samples"] and len(entry["samples"]) < 16:
                    entry["samples"].append(data)
            bus["frames"] = len(lines)
        bus["heard_s"], bus["overflows"] = round(self.elm.heard_s, 2), self.elm.overflows
        bus["frames_per_s"] = round(bus["frames"] / max(self.elm.heard_s, 0.01), 1)
        self.state["bus"] = bus
        # A quiet bus at the port: listen to every reply during the sweep. A busy one:
        # only to the usual reply addresses (``_reply_filters``), or the traffic would drown it.
        quiet = bus["frames_per_s"] < 20 and not bus["overflows"]
        self.state["sweep_mode"] = "all" if quiet else "plus8"
        self.state["stage"] = "map"
        self.note(f"listened {self.listen_s:.0f}s: {bus['frames']} frames on {len(bus['ids'])} ids")

    # stage 3: map

    def map_step(self) -> bool:
        """Do one small piece of mapping. False when there is nothing left."""
        if self.state["sweep_next"] <= SWEEP_LAST and self.stopped():
            start = self.state["sweep_next"]
            self.state["sweep_next"] = min(start + 8, SWEEP_LAST + 1)
            self.sweep([i for i in range(start, self.state["sweep_next"]) if not _skipped(self.state, i)])
            return True
        again = self.state.get("again") or {}
        if again.get("first") and self.stopped():
            self.sweep([again["first"].pop(0)])
            return True
        left = recheck_left(self.state)
        if left and self.stopped():
            self.recheck(left[0])
            return True
        places = places_left(self.state)
        if places and self.stopped():
            self.other_place(places[0])
            return True
        for key in map_order(self.state)[:1]:
            mod = self.state["modules"][key]
            try:
                self.map_module(request_id(key), mod)
            except WentQuiet as exc:
                self._leave_step(key, mod, str(exc))
            return True
        late = late_left(self.state)
        if late and self.stopped():
            try:
                self.late_step(*late[0])
            except WentQuiet as exc:
                self._leave_step(late[0][0], self.state["modules"][late[0][0]], str(exc))
            return True
        if again_left(self.state) and self.stopped():
            start = again["next"]
            again["next"] = min(start + 8, again["to"])
            self.sweep([i for i in range(start, again["next"]) if i != ENGINE])
            return True
        if self.state["sweep_next"] <= SWEEP_LAST or recheck_left(self.state) or places or late or again_left(self.state):
            time.sleep(2)  # the sweep and the recheck wait for the truck to stop
            return True
        return False

    def sweep(self, ids: list[int]) -> None:
        busy = {int(i, 16) for i in self.state["bus"].get("ids", {})}
        self.save()  # move on first, so an id that upsets the adapter is not retried forever
        e, flooded = self.elm, False
        e.command("ATH1")
        e.command(QUIET)
        try:
            for req in ids:
                if req == BROADCAST or req in busy or 0x7E8 <= req <= 0x7EF:
                    continue
                e.command(f"ATSH{req:03X}")
                asks = [(f, probe) for f in self._reply_filters(req, busy) for probe in SWEEP_PROBES]
                chosen = None
                for only, probe in asks:
                    if only != chosen:
                        for cmd in only:
                            e.command(cmd)
                        chosen = only
                    try:
                        raw = e.command(probe)
                    except ElmError as exc:
                        self.this_drive["errors"].append(f"sweep {req:03X} {probe}: {exc}")
                        continue
                    except TransportError as exc:
                        if exc.got < FLOOD:
                            raise
                        self.this_drive["errors"].append(f"sweep {req:03X} {probe}: {exc}")
                        flooded = True
                        break
                    for resp, kind, value in headed_replies(raw, probe):
                        if resp in busy or resp == req:
                            continue
                        mod = _module(self.state, req, resp)
                        mod["found_by"].append(f"{probe}:{kind}:{value}")
                        self.note(f"module answers at {req:03X} (replies on {resp:03X}) to {probe}")
                if flooded:
                    break
        finally:
            self._hear_normally()
        if flooded:
            left = ids[ids.index(req):]
            if self.state["sweep_mode"] == "all":
                self.state["sweep_mode"] = "plus8"
                self.note("the bus is busier than it seemed: from here on only the usual reply addresses are heard")
            else:
                left = left[1:]  # its reply address carries traffic the listening had not heard
            self.sweep(left)

    def _reply_filters(self, req: int, busy: set[int]) -> list[tuple[str, ...]]:
        """What to let through while ``req`` is asked. On a busy bus: request + 8, and for 200-2FF also
        request + 400 (GM's body computers, 241 answers on 641). Never an id that carries traffic."""
        if self.state["sweep_mode"] == "all":
            return [("ATCF000", "ATCM000")]
        replies = [req + 8] + ([req + 0x400] if 0x200 <= req <= 0x2FF else [])
        return [(f"ATCRA{r:03X}",) for r in replies if r <= 0x7FF and r not in busy]

    def _hear_normally(self) -> None:
        """Back to the usual settings. A command sent while traffic still pours in only stops it
        ("STOPPED") and is not carried out, so each is repeated until the adapter takes it."""
        for cmd in ("ATCRA", "ATH0", QUIET, f"ATSH{BROADCAST:03X}"):
            for _ in range(3):
                if "STOPPED" not in self.elm.command(cmd):
                    break

    def recheck(self, req: int) -> None:
        """Ask one scan-tool address again: identify, up to three tries, a reply on any id."""
        name = recheck_list().get(req, f"{req:03X}")
        results = self.state.setdefault("recheck", {})
        busy = {int(i, 16) for i in self.state["bus"].get("ids", {})}
        known = f"{req:03X}" in self.state["modules"]
        if known and req not in RECHECK_ITEMS:
            results[f"{req:03X}"] = f"{name}: already found by the sweep"
            self.save()
            return
        if req in busy:
            results[f"{req:03X}"] = f"{name}: not asked (that id carries the modules' own traffic)"
            self.save()
            return
        results[f"{req:03X}"] = f"{name}: asking"
        self.save()  # move on first, so an id that upsets the adapter is not retried forever
        e = self.elm
        answer, items = None, {}
        try:
            e.command("ATH1")
            e.command(QUIET)
            e.command(f"ATSH{req:03X}")
            e.command("ATCF000")
            e.command("ATCM000")
            for attempt in range(1, RECHECK_TRIES + 1):
                started = time.monotonic()
                try:
                    raw = e.command(RECHECK_PROBE)
                except ElmError as exc:
                    self.this_drive["errors"].append(f"recheck {req:03X} try {attempt}: {exc}")
                    raw = ""
                got = [(resp, kind, value) for resp, kind, value in headed_replies(raw, RECHECK_PROBE)
                       if resp not in busy and resp != req]
                if got:
                    answer = (attempt, got)
                    break
                if attempt < RECHECK_TRIES:
                    time.sleep(max(0.0, RECHECK_GAP_S - (time.monotonic() - started)))
            for ask in RECHECK_ITEMS.get(req, ()):
                try:
                    raw = e.command(WAKE) and e.command(ask)
                except ElmError as exc:
                    self.this_drive["errors"].append(f"recheck {req:03X} {ask}: {exc}")
                    continue
                got = [x for x in headed_replies(raw, ask) if x[0] not in busy and x[0] != req]
                if got:
                    items[ask] = got
                    answer = answer or (1, got)
        finally:
            self._hear_normally()
        if answer is None:
            results[f"{req:03X}"] = f"{name}: no answer to {RECHECK_PROBE} in {RECHECK_TRIES} tries"
            self.note(f"recheck {req:03X} ({name}): no answer")
        else:
            attempt, got = answer
            for resp, kind, value in got:
                mod = _module(self.state, req, resp)
                mod["found_by"].append(f"recheck {RECHECK_PROBE} try {attempt}:{kind}:{value}")
            replies = ", ".join(f"{resp:03X}" for resp, _, _ in got)
            results[f"{req:03X}"] = f"{name}: answered on {replies} (try {attempt})"
            self.note(f"module answers at {req:03X} ({name}, replies on {replies}) on recheck try {attempt}")
        if items:
            said = "; ".join(f"{ask} {'refused ' + value if kind == 'neg' else value[2:]}"
                             for ask, got in items.items() for _, kind, value in got)
            results[f"{req:03X}"] += f"; {said}"
        self.save()

    # places outside the usual addresses

    def other_place(self, place: str) -> None:
        places = self.state.setdefault("places", {})
        places[place] = {"result": "started, not finished"}
        self.save()  # move on first, so one that upsets the adapter is not retried forever
        try:
            places[place] = getattr(self, f"_place_{place}")()
        except _DriveOver:
            del places[place]  # the key was turned off: ask next time
            raise
        except ElmError as exc:
            places[place] = {"result": f"stopped: {exc}"}
            self.this_drive["errors"].append(f"{OTHER_PLACES[place]}: {exc}")
        self.note(f"{OTHER_PLACES[place]}: {places[place]['result']}")
        self.save()

    def _going(self) -> None:
        if not self.keep_going():
            raise _DriveOver()

    def _place_standard(self) -> dict:
        """Services 01 and 09 in full. A computer can answer a number it does not list."""
        listed = self.state.get("obd") or {}
        out: dict = {"asked": 0, "unlisted": {}}
        with Talker(self.elm, ENGINE, ENGINE + 8) as t:
            for service in ("01", "09"):
                for ident in range(256):
                    self._going()
                    kind, value = t.ask(f"{service}{ident:02X}")
                    out["asked"] += 1
                    if kind == "ok" and ident % 0x20 and f"{ident:02X}" not in listed.get(f"mode{service}", {}):
                        out["unlisted"][f"{service}:{ident:02X}"] = bytes(value).hex().upper()
        out["result"] = f"{out['asked']} asked, {len(out['unlisted'])} answered that the truck does not list"
        return out

    def _place_together(self) -> dict:
        """Does the engine computer give two or three service 22 items in one answer? (For faster logging.)"""
        mod = self.state["modules"].get(f"{ENGINE:03X}") or {}
        known = [k[3:] for k, v in mod.get("items", {}).items() if k.startswith("22:") and len(v) == 4]
        if len(known) < 3:
            raise ElmError(TOO_FEW)
        out: dict = {"tried": {}}
        best = 1
        with Talker(self.elm, ENGINE, ENGINE + 8) as t:
            began = time.monotonic()
            for ident in known[:3]:
                t.ask("22" + ident)
            out["one_by_one_ms"] = round((time.monotonic() - began) * 1000)
            for n in (2, 3):
                self._going()
                began = time.monotonic()
                messages = self.elm.query("22" + "".join(known[:n]))
                ms = round((time.monotonic() - began) * 1000)
                whole = any(_holds(m, known[:n]) for m in messages)
                out["tried"][str(n)] = {"ms": ms, "whole": whole, "answer": [bytes(m).hex().upper() for m in messages]}
                best = n if whole else best
        out["items_per_request"] = best
        out["result"] = f"{best} per request" if best > 1 else "only one item per request"
        return out

    def _place_long(self) -> dict:
        """The 256 usual 29-bit addresses, on the same pins. Who answers is mapped like any other module."""
        e, found = self.elm, {}
        try:
            if "OK" not in e.command("ATSP7"):
                return {"result": "the adapter does not take 29-bit addresses"}
            for cmd in ("ATH1", QUIET, "ATCP18", "ATSHDB33F1"):
                e.command(cmd)
            for ident, data in _long_replies(e.command("0100")):
                found[ident] = [f"0100 {data}"]
            for target in range(256):
                self._going()
                e.command(f"ATSHDA{target:02X}F1")
                for probe in LONG_PROBES:
                    for ident, data in _long_replies(e.command(probe)):
                        found.setdefault(ident, []).append(f"{target:02X} {probe} {data}")
        finally:
            e.reinit()
        for ident in found:
            if ident.startswith("18DAF1"):
                _module(self.state, int(f"18DA{ident[6:]}F1", 16), int(ident, 16))["found_by"] += found[ident]
        odd = [i for i in sorted(found) if not i.startswith("18DAF1")]
        return {"asked": 256, "found": found, "result": f"256 asked, {len(found)} answered"
                + (f"; no known way to ask {', '.join(odd)} for items" if odd else "")}

    def _place_second(self) -> dict:
        """Listen on pins 3 and 11 without sending anything (or acknowledging what is heard)."""
        e, heard = self.elm, {}
        try:
            if "OK" not in e.command("STP53"):
                return {"result": "the adapter has no second network"}
            for speed in SECOND_SPEEDS:
                self._going()
                if "OK" in e.command(f"STPBR{speed}"):
                    lines = e.monitor(SECOND_LISTEN_S) or []
                    heard[str(speed)] = {"frames": len(lines), "samples": sorted(set(lines))[:200]}
        finally:
            e.reinit()
        n = sum(h["frames"] for h in heard.values())
        return {"heard": heard, "result": f"{n} frames heard at {len(heard)} speeds"}

    def late_step(self, key: str, step: str) -> None:
        """Part of one module's session or memory test: a few seconds, then the truck is looked at again."""
        mod = self.state["modules"][key]
        one = self.state.setdefault("late", {}).setdefault(key, {}).setdefault(step, {"next": 0, "answered": {}, "refused": {}})
        one["tries"] = one.get("tries", 0) + 1
        self.save()
        if one["tries"] > 3:  # errors three times in a row
            one.update(done=True, result=f"given up after 3 failed tries, at request {one['next'] + 1}")
            self.note(f"{key} {step}: {one['result']}")
            return
        began = one["next"]
        self._silent = 0
        with Talker(self.elm, request_id(key), int(mod["resp"], 16)) as t:
            t.hears = mod["hears"] = t.hears or mod.get("hears", False)
            if step == "memory":
                self._ask_list(t, one, MEMORY_REQUESTS)
            else:
                self._session(t, mod, one)
            self._still_there(t)
        one["tries"] = 0
        if one.get("done"):
            self.note(f"{key} {step}: {one['result']}")
        elif one["next"] == began:
            one["tries"] = 1
        self.save()

    def _session(self, t: Talker, mod: dict, one: dict) -> None:
        """Open the extended session, ask for what the normal one did not give, and close it again."""
        for enter, leave in [tuple(one["open"])] if one.get("open") else SESSIONS:
            kind, value = t.ask(enter)
            if kind == "ok":
                break
            one["refused"][enter] = f"{value:02X}" if kind == "neg" else "no answer"
        else:
            one.update(done=True, result="the module does not open one" if not one.get("open") else
                       f"it no longer opened after request {one['next']}")
            return
        one["open"] = [enter, leave]
        try:
            asks = [f"21{i:02X}" for i in range(LAST_21 + 1)] + [f"1A{i:02X}" for i in range(256)]
            asks += [r for k in mod["refused"] if (r := k.replace(":", "")) not in asks]
            asks += [f"22{hh:02X}{lo:02X}" for hh in range(LAST_22 // 256 + 1) for lo in SESSION_PROBES]
            asks += [*CODE_REQUESTS, *MEMORY_REQUESTS]
            if one.get("all_22"):
                asks += [f"22{i:04X}" for i in range(LAST_22 + 1)]
            known = {k.replace(":", "") for part in ("items", "ident") for k in mod[part]}
            self._ask_list(t, one, asks, known)
            if one.get("done") and not one.get("all_22") and any(k.startswith("22") for k in one["answered"]):
                one.update(done=False, all_22=True)  # the session opens more of service 22: read all of it
        finally:
            for _ in range(3):  # left open, it would end by itself after about 5 s
                try:
                    if t.ask(leave)[0] == "ok":
                        break
                except ElmError:
                    break

    def _ask_list(self, t: Talker, one: dict, asks, known=()) -> None:
        """Go on through ``asks`` for up to ``SESSION_S``. Keeps the answers that are not in ``known``."""
        until = time.monotonic() + SESSION_S
        no_service = one.setdefault("no_service", [])
        while one["next"] < len(asks):
            if time.monotonic() > until:
                return
            if not self.keep_going():
                raise _DriveOver()
            request = asks[one["next"]]
            if request not in known and request[:2] not in no_service:
                kind, value = t.ask(request)
                if kind == "none" and self._silent < 4:
                    kind, value = t.ask(request)
                self._silent = self._silent + 1 if kind == "none" else 0
                if self._silent:
                    self._gone_quiet(t, request)
                if kind == "ok":
                    one["answered"][request] = bytes(value).hex().upper()
                elif kind == "cut":
                    one["refused"][request] = "never whole"
                elif kind == "neg" and value == 0x11:
                    no_service.append(request[:2])
                elif kind == "neg" and value not in DULL_NRC:
                    one["refused"][request] = f"{value:02X}"
            one["next"] += 1
        one.update(done=True, result=f"{len(asks):,} requests gone through, {len(one['answered'])} new answers"
                   + (f", service {', '.join(no_service)} not supported" if no_service else ""))

    def map_module(self, req: int, mod: dict) -> None:
        resp = int(mod["resp"], 16)
        self._silent = 0
        with Talker(self.elm, req, resp) as t:
            t.hears = mod["hears"] = t.hears or mod.get("hears", False)
            if not mod["done"]["ident"]:
                if not self._another_try(mod, "ident"):
                    mod["done"]["ident"] = True
                    return
                for i in range(0x80, 0xA0):
                    self._record(t, mod, "ident", f"1A{i:02X}")
                for i in range(0xF180, 0xF1A0):
                    self._record(t, mod, "ident", f"22{i:04X}")
                for req_text in CODE_REQUESTS:
                    kind, value = t.ask(req_text)
                    if kind in ("ok", "neg"):
                        mod["dtcs"][req_text] = bytes(value).hex().upper() if kind == "ok" else f"7F {value:02X}"
                self._still_there(t)
                mod["done"]["ident"] = True
                self.note(f"{req:03X}: identification and codes read")
                return
            if not mod["done"].get("1A", False):
                self._map_1a(t, req, mod)
                return
            if mod["done"]["21"] and not mod["done"]["22"]:
                self._map_22(t, req, mod)
                return
            if mod["done"]["21"]:
                self._ask_refused_again(t, req, mod)
                return
            for service, width, last in (("21", 2, LAST_21),):
                if mod["done"][service]:
                    continue
                start = mod["next"][service]
                end = min(start + CHUNK - 1, last)
                tries = mod.setdefault("tries", {})
                tag = f"{service}:{start:X}"
                tries[tag] = tries.get(tag, 0) + 1
                self.save()
                if tries[tag] > 3:  # this chunk keeps ending in an error: skip it
                    mod["notes"].append(f"service {service} {start:X}-{end:X} skipped after 3 failed tries")
                    mod["next"][service] = end + 1
                    mod["done"][service] = end >= last
                    return
                answered = 0
                for ident in range(start, end + 1):
                    kind = self._record(t, mod, "items", f"{service}{ident:0{width}X}")
                    if kind != "none":
                        answered += 1
                    if kind == "unsupported":
                        break
                self._still_there(t)
                if kind == "unsupported":
                    mod["done"][service] = True
                else:
                    mod["next"][service] = end + 1
                    mod["done"][service] = end >= last
                self.note(f"{req:03X} service {service} {start:0{width}X}-{end:0{width}X}: "
                          f"{answered} answered, {len(mod['items'])} items so far")
                return

    def _another_try(self, mod: dict, what: str) -> bool:
        """False when this step has ended in an error three times: it is given up, and the report says so."""
        tries = mod.setdefault("tries", {})
        tries[what] = tries.get(what, 0) + 1
        if tries[what] > 3:
            mod["notes"].append(f"{what} given up after 3 failed tries")
        self.save()
        return tries[what] <= 3

    def _gone_quiet(self, t: Talker, request: str) -> None:
        """Called after an item without a reply: stop asking a module that no longer answers at all."""
        if self._silent == 1:
            self._first_silent = request
        if self._silent != QUIET_AFTER or not t.hears or t.awake():
            return
        self._silent = 16
        self._still_there(t)  # ends the survey if the engine is silent too: the key was turned off
        began = time.monotonic()
        while time.monotonic() - began < QUIET_WAIT_S and self.keep_going():
            if t.awake():
                raise WentQuiet(f"it stopped answering at {self._first_silent}, for about "
                                f"{time.monotonic() - began + 1:.0f} s")
        raise WentQuiet(f"it stopped answering at {self._first_silent}")

    def _leave_step(self, key: str, mod: dict, why: str) -> None:
        """A module went quiet: no more of this step, no sessions or memory, and after a second time nothing."""
        mod.setdefault("quiet", []).append(why)
        step = next((s for s in ("ident", "1A", "21", "22", "again") if not mod["done"].get(s)), None)
        if len(mod["quiet"]) > 1:
            mod["done"] = dict.fromkeys(mod["done"], True)
        elif step == "22":  # only this block; a block being looked for has been passed already
            if mod["b22"]["probe"] >= 256 and mod["next"]["22"] < 256 * len(mod["b22"]["live"]):
                mod["next"]["22"] += 256
        elif step:
            mod["done"][step] = True
        mod["notes"].append(f"{step or 'last step'} left: {why}")
        self.note(f"{key}: {why}; the rest of this step is left out")
        self.save()

    def _still_there(self, t: Talker) -> None:
        """Silence at the end of a step can be a module without the items, or one that has gone (the key
        turned off). Only the first may count as asked: the engine speed tells them apart."""
        if self._silent < 16 or t.awake():
            return
        t.__exit__()
        gone = not self.elm.query("010C")
        t.__enter__()
        if gone:
            raise ElmError(f"module {t.req:03X} stopped answering, and so did the engine")

    def _map_1a(self, t: Talker, req: int, mod: dict) -> None:
        """The identification codes outside 80-9F, which come first."""
        if careful_with(f"{req:03X}") and vehicles.current().key in AIRBAG:
            mod["notes"].append("only the usual identification codes (1A 80-9F): an airbag computer")
            mod["done"]["1A"] = True
            return
        if self._another_try(mod, "1A"):
            for i in [*range(0x80), *range(0xA0, 0x100)]:
                if self._record(t, mod, "ident", f"1A{i:02X}") == "unsupported":
                    break
            self._still_there(t)
        mod["done"]["1A"] = True
        self.note(f"{req:03X}: all identification codes asked, {len(mod['ident'])} answered")

    def _ask_refused_again(self, t: Talker, req: int, mod: dict) -> None:
        """Items refused for another reason than "no such item" (busy, conditions): once more."""
        refused = list(mod["refused"])
        for key in refused:
            where = "ident" if key.startswith(("1A", "22:F1")) else "items"
            if self._record(t, mod, where, key.replace(":", "")) == "ok":
                del mod["refused"][key]
        mod["done"]["again"] = True
        self.note(f"{req:03X}: {len(refused)} refused items asked again, {len(refused) - len(mod['refused'])} answered")

    def _read_block(self, t: Talker, mod: dict, hh: int) -> tuple[int, bool]:
        """Every item of one block: (how many answered, whether anything got a reply)."""
        answered, replied = 0, False
        for lo in range(256):
            request = f"22{hh:02X}{lo:02X}"
            kind = self._record(t, mod, "items", request)
            answered += kind == "ok"
            replied |= kind != "none"
            if lo and self._silent and self._silent % SILENT_ROW == 0:
                self._still_there(t)
                if not replied:
                    return 0, False
        return answered, replied

    def _map_22(self, t: Talker, req: int, mod: dict) -> None:
        """One chunk of service 22: first find the blocks that exist, then read them in full."""
        b = mod.setdefault("b22", _new_b22())
        if b["probe"] < 256:
            first = b["probe"]
            last = min(first + 63, 255)
            b["probe"] = last + 1
            self.save()  # move on first, so a block that upsets the adapter is not retried forever
            for hh in range(first, last + 1):
                hits = 0
                for lo in BLOCK_PROBES:
                    kind = self._record(t, mod, "items", f"22{hh:02X}{lo:02X}")
                    if kind == "unsupported":
                        mod["done"]["22"] = True
                        mod["notes"].append(NO_22)
                        self.note(f"{req:03X}: no service 22")
                        return
                    hits += kind == "ok"
                    b["answers"] = b.get("answers", False) or kind != "none"
                if hits and hh not in b["live"]:
                    b["live"].append(hh)
            self.note(f"{req:03X} service 22 blocks {first:02X}-{last:02X} checked: "
                      f"{len(b['live'])} blocks with data so far")
            if b["probe"] >= 256 and not _takes_22(b):
                mod["done"]["22"] = True
            return
        i = mod["next"]["22"]
        if i >= 256 * len(b["live"]) and b.get("found") is None:
            b["found"] = len(b["live"])
            b["live"] += [hh for hh in range(LAST_22 // 256 + 1) if hh not in b["live"]]
        if i >= 256 * len(b["live"]):
            mod["done"]["22"] = True
            return
        hh = b["live"][i // 256]
        tries = mod.setdefault("tries", {})
        tag = f"22:{hh:02X}"
        tries[tag] = tries.get(tag, 0) + 1
        mod["next"]["22"] = i + 256 if tries[tag] > 3 else i
        self.save()
        if tries[tag] > 3:
            mod["notes"].append(f"service 22 block {hh:02X} skipped after 3 failed tries")
        else:
            answered, replied = self._read_block(t, mod, hh)
            if not replied:
                b.setdefault("silent", []).append(hh)
            mod["next"]["22"] = i + 256
            self.note(f"{req:03X} service 22 block {hh:02X}: {answered} answered, {len(mod['items'])} items so far")
        mod["done"]["22"] = b.get("found") is not None and mod["next"]["22"] >= 256 * len(b["live"])

    def _record(self, t: Talker, mod: dict, where: str, request: str) -> str:
        if not self.keep_going():
            raise _DriveOver()
        kind, value = t.ask(request)
        if kind == "none" and self._silent < 4:
            kind, value = t.ask(request)  # one lost reply must not hide an item
        self._silent = self._silent + 1 if kind == "none" else 0
        if self._silent:
            self._gone_quiet(t, request)
        key = f"{request[:2]}:{request[2:]}"
        mod.setdefault("cut", {}).pop(key, None)
        if kind == "cut":
            mod["cut"][key] = "an answer came, but never whole"
        elif kind == "ok":
            mod[where][key] = bytes(value).hex().upper()
        elif kind == "neg":
            if value == 0x11:
                return "unsupported"
            if value not in DULL_NRC:
                mod["refused"][key] = f"{value:02X}"
        return kind

    # stage 4: watch

    def watch_pass(self) -> None:
        n = self.state["watch_passes"] + 1
        one = {"pass": n, "started_s": round(time.monotonic() - self.t0, 1), "scans": {}}
        for key in sorted(self.state["modules"]):
            mod = self.state["modules"][key]
            if not mod["items"]:
                continue
            items = {}
            with Talker(self.elm, request_id(key), int(mod["resp"], 16)) as t:
                for item in mod["items"]:
                    if not self.keep_going():
                        raise _DriveOver()
                    service, ident = item.split(":")
                    kind, value = t.ask(service + ident)
                    if kind == "ok":
                        items[item] = bytes(value).hex().upper()
            one["scans"][f"{key}-items"] = {"engine_readings_at_start": dict(self.ctx), "items": items}
        lines = self.elm.monitor(5.0) or []
        one["bus"] = lines
        one["ended_s"] = round(time.monotonic() - self.t0, 1)
        _write(self.folder / f"watch-pass-{n:02d}.json", json.dumps(one))
        self.state["watch_passes"] = n
        self.note(f"watch pass {n}")


class _DriveOver(ElmError):
    """The drive ended in the middle of a step."""


def headed_replies(raw: str, request: str) -> list[tuple[int, str, object]]:
    """Replies to ``request`` in adapter output with headers on: [(reply id, kind, value)]."""
    sid = int(request[:2], 16)
    out = []
    for line in raw.replace("\r", "\n").split("\n"):
        line = line.replace(" ", "").strip().upper()
        if len(line) < 7 or not all(c in "0123456789ABCDEF" for c in line) or len(line) % 2 == 0:
            continue
        ident, data = int(line[:3], 16), bytes.fromhex(line[3:])
        pci = data[0] >> 4
        payload = data[1:1 + (data[0] & 0x0F)] if pci == 0 else data[2:] if pci == 1 else b""
        if payload[:1] == bytes([sid + 0x40]):
            out.append((ident, "ok", payload[1:].hex().upper()))
        elif len(payload) >= 3 and payload[0] == 0x7F and payload[1] == sid:
            out.append((ident, "neg", f"{payload[2]:02X}"))
    return out


def _holds(message: list[int], idents: list[str]) -> bool:
    """One answer to several two-byte items: each item's number followed by its two bytes."""
    want = [bytes.fromhex(i) for i in idents]
    body = bytes(message[1:])
    return (message[:1] == [0x62] and len(body) == 4 * len(want)
            and all(body[4 * n:4 * n + 2] == w for n, w in enumerate(want)))


def _long_replies(raw: str) -> list[tuple[str, str]]:
    """Replies with 29-bit ids in adapter output with headers on: [(id, data)]."""
    lines = (x.replace(" ", "").strip().upper() for x in raw.replace("\r", "\n").split("\n"))
    return [(x[:8], x[8:]) for x in lines if len(x) > 10 and x.startswith("18DAF1")
            and all(c in "0123456789ABCDEF" for c in x)]


# -- how much has been asked ----------------------------------------------------


def coverage(state: dict) -> list[dict]:
    """Every range there is to ask: how much of it was asked and answered, and what was not."""
    swept, total_ids = sweep_counts(state)
    rows = [{"where": "Module addresses (11-bit)", "of": total_ids, "asked": swept,
             "answered": len(state["modules"]), "note": "the usual reply addresses and busy ones are passed over"}]
    again = state.get("again")
    if again:
        rows.append({"where": "The same addresses a second time, slower", "of": again["to"], "asked": again["next"],
                     "answered": None, "note": "those that answered the first time are asked first"})
    done = state.get("recheck") or {}
    if recheck_list():
        rows.append({"where": "Scan-tool addresses, slower", "of": len(recheck_list()), "asked": len(done),
                     "answered": sum(": answered" in v or "already found" in v for v in done.values()), "note": ""})
    places = state.get("places") or {}
    for place, of, got in (("standard", 512, "unlisted"), ("long", 256, "found")):
        p = places.get(place) or {}
        rows.append({"where": OTHER_PLACES[place], "of": of, "asked": p.get("asked", 0),
                     "answered": len(p.get(got, {})), "note": p.get("result", "not asked yet")})
    rows.append({"where": OTHER_PLACES["second"], "of": 1, "asked": int("second" in places), "answered": None,
                 "note": (places.get("second") or {}).get("result", "not listened to yet")})
    for key in sorted(state["modules"]):
        m = state["modules"][key]
        b = m.get("b22") or _new_b22()
        ident = sum(k.startswith("1A") for k in m["ident"])
        rows.append({"where": f"{key} service 1A", "of": 256, "asked": 256 if m["done"].get("1A") else
                     32 if m["done"]["ident"] else 0, "answered": ident, "note": ""})
        rows.append({"where": f"{key} service 21", "of": 256, "asked": 256 if m["done"]["21"] else m["next"]["21"],
                     "answered": sum(k.startswith("21") for k in m["items"]), "note": ""})
        read = min(m["next"]["22"] // 256, len(b["live"]))
        probed = max(0, min(b["probe"], LAST_22 // 256 + 1) - read) * len(BLOCK_PROBES)
        note = []
        if NO_22 in m["notes"]:
            note.append("the module does not take this service")
        elif m["done"]["22"] and not _takes_22(b):
            note.append("no reply to any test item")
        elif not m["done"]["22"]:
            note.append(f"{read} of {LAST_22 // 256 + 1} blocks read in full")
        if b.get("silent"):
            note.append(f"{len(b['silent'])} blocks gave no reply to the first {SILENT_ROW} items, rest not asked")
        rows.append({"where": f"{key} service 22", "of": LAST_22 + 1,
                     "asked": 256 * read + probed - (256 - SILENT_ROW) * len(b.get("silent") or []),
                     "answered": sum(k.startswith("22") for k in m["items"]), "note": "; ".join(note)})
        if m.get("cut"):
            rows.append({"where": f"{key}: answers that never came whole", "of": None, "asked": None,
                         "answered": len(m["cut"]), "note": ", ".join(sorted(m["cut"])[:20])})
        for step, what in (("session", "extended session"), ("memory", "memory, 4 bytes in each 64 KB")):
            one = (state.get("late") or {}).get(key, {}).get(step, {})
            rows.append({"where": f"{key} {what}", "of": None, "asked": one.get("next", 0),
                         "answered": len(one.get("answered", {})), "note": one.get("result", "not finished yet")})
        for n in m["notes"]:
            if "failed tries" in n and "service 22 asked" not in n:
                rows.append({"where": f"{key}", "of": None, "asked": None, "answered": None, "note": n})
    return rows


#: Left out on purpose, so that the report says so.
NOT_ASKED = ("Data behind a security code (service 27): wrong codes can lock a module.",
             "Programming sessions (service 10, 02 and 85), and anything that writes, resets or operates a part.",
             "The rest of a memory that can be read: only a sample of each 64 KB is taken.",
             "Sessions, memory and unusual codes of an airbag computer, or of one that went quiet.",
             "Traffic between the modules: it does not reach the port on this car unless the listening above heard some.")


def coverage_markdown(state: dict) -> list[str]:
    def n(v):
        return "" if v is None else f"{v:,}"

    lines = ["", "## What has been asked", "", "| Where | In all | Asked | Never asked | Answered | Notes |",
             "|---|---|---|---|---|---|"]
    for r in coverage(state):
        left = None if r["of"] is None else r["of"] - r["asked"]
        lines.append(f"| {r['where']} | {n(r['of'])} | {n(r['asked'])} | {n(left)} | {n(r['answered'])} | {r['note']} |")
    return lines + ["", "Not asked, on purpose:", ""] + [f"- {x}" for x in NOT_ASKED]


# -- what the survey found, in words --------------------------------------------


def report_markdown(state: dict, drive: dict) -> str:
    stage_words = {"obd": "standard OBD", "listen": "listening to the bus", "map": "mapping modules",
                   "watch": "watch drive (re-reads everything cold to warm)", "done": "finished"}
    lines = ["# Full data survey", "",
             f"Survey drive {drive['drive']}. No normal log for this drive. Started at: "
             f"{stage_words.get(drive['started_stage'], drive['started_stage'])}. "
             f"Now at: {stage_words.get(state['stage'], state['stage'])}. Ended: {drive.get('ended')}.", ""]
    obd = state.get("obd") or {}
    if obd:
        lines.append(f"- Standard OBD: {len(obd.get('mode01', {}))} readings, "
                     f"{len(obd.get('mode09', {}))} vehicle information items.")
    bus = state.get("bus") or {}
    if bus:
        lines.append(f"- Bus listen: {bus.get('frames', 0)} frames in {bus.get('heard_s', bus.get('listened_s', 0)):.0f} s "
                     f"on {len(bus.get('ids', {}))} ids.")
    swept, total_ids = sweep_counts(state)
    lines.append(f"- Address sweep: {swept} of {total_ids} addresses checked "
                 "(only while stopped).")
    rechecked = state.get("recheck") or {}
    if rechecked:
        lines.append(f"- Scan-tool addresses asked again: {len(rechecked)} of {len(recheck_list())}.")
        lines += [f"  - {k}: {v}" for k, v in sorted(rechecked.items())]
    lines += ["", "## Modules found", "", "| Asks on | Replies on | Items | Refused | 21 | 22 | Notes |",
              "|---|---|---|---|---|---|---|"]
    for key in sorted(state["modules"]):
        m = state["modules"][key]
        def prog(s):
            if s == "22" and not m["done"]["22"]:
                b = m.get("b22") or _new_b22()
                blocks = len(b["live"]) if b.get("found") is not None else LAST_22 // 256 + 1
                return (f"finding blocks {b['probe']}/256" if b["probe"] < 256
                        else f"{m['next']['22'] // 256}/{blocks} blocks")
            return "done" if m["done"][s] else f"{m['next'][s]:X}"
        lines.append(f"| {key} | {m['resp']} | {len(m['items'])} | {len(m['refused'])} | {prog('21')} | "
                     f"{prog('22')} | {'; '.join(m['notes'])} |")
    if not state["modules"]:
        lines.append("| | none yet | | | | | |")
    lines += coverage_markdown(state)
    lines += ["", "## This drive", ""] + [f"- {d}" for d in drive["did"]]
    if drive["errors"]:
        lines += ["", "## Errors", ""] + [f"- {x}" for x in drive["errors"][:30]]
    return "\n".join(lines) + "\n"
