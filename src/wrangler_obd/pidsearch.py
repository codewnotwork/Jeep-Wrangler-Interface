"""Ask the car for every published PID, a few per pass, during its normal drives.

Published lists name far more PIDs than a given car answers. ``PidSearch`` asks for each entry of the
car's list (``pidlist_trax.py``; the Jeep has none, its survey did this job) right after a pass of the
standard readings, so the drive's own log keeps going.

* Every answer goes to ``pid-answers.csv`` in the drive's folder, refusals and silence included.
* What has been asked is remembered across drives in ``<data_dir>/pidsearch/state.json``, so the next
  drive carries on where this one stopped.
* ``pid-search.md`` (what the car answers) and ``pid-search.csv`` (every entry and where it stands),
  covering all drives so far, are written into each drive's folder and reach the PC with it.

Each entry is asked up to ``TRIES`` times, at least ``APART_S`` apart, so that one bad moment does not
decide; ``TRIES_REFUSED`` when the computer says it has no such item. Entries with a name go first. When
nothing is left to ask, the ones that answered are read in turn, to show how they move with the drive.

While the car moves, only the engine and transmission computers are asked, which the logger reads all
the time anyway. Other computers (brakes, body, shifter, and hybrid ones the car probably lacks) wait
until it has stood still for ``STILL_S``. A computer that stays silent is left alone for a while, and for
good after ``MODULE_ROUNDS`` rounds.

Read-only: every request passes ``live.check``, the gate that lets only reading services through.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from . import durable, itemwatch, live, vehicles
from .elm327 import Elm327, ElmError
from .transport import TransportError

SCHEMA = "wrangler-pidsearch/1"
FOLDER = "pidsearch"
ANSWERS, RESULTS, TABLE = "pid-answers.csv", "pid-search.md", "pid-search.csv"

TRIES = 3              #: times each entry is asked
TRIES_REFUSED = 2      #: the same, when the computer says it does not have it
MAX_ERRORS = 2         #: an entry that costs the adapter's answer this often is not asked again
APART_S = 60.0         #: at least this long between two tries of an entry
BUDGET_S = 0.06        #: no new request in a pass after this long ...
BUDGET_STILL_S = 0.12  #: ... and with the car standing still
STILL_S = 10.0         #: speed 0 this long counts as standing still
WHILE_MOVING = {"7E0", "7E2"}  #: the computers asked while the car moves
SILENT_IN_A_ROW = 5    #: this many silent requests from a computer that never answered: a round is over
MODULE_REST_S = 120.0  #: time until its next round
MODULE_ROUNDS = 3      #: rounds before it counts as not there
SAVE_EVERY_S = 60.0
LOOK_AGAIN_S = 20.0    #: while re-reading what answered: how often to look for entries that can be asked by now
NO_NAME = "(no name published)"
UNNAMED = 9            #: order of the entries that have no name, after all others

#: Refusals that say the item does not exist: service or item not supported, out of range.
NOT_THERE = {0x11, 0x12, 0x31}
REFUSALS = {0x11: "service not supported", 0x12: "not supported", 0x21: "busy", 0x22: "not under these conditions",
            0x31: "no such item", 0x33: "locked", 0x78: "busy, answer coming"}
MODULES = {"7E0": "engine", "7E2": "transmission", "7E1": "other GM transmission address", "7E3": "shifter or fuel pump",
           "7E4": "hybrid or battery", "7E6": "brake booster", "7E7": "hybrid battery", "241": "body and tires",
           "243": "brakes (ABS)", "760": "other GM brakes address", "257": "hybrid motor A", "258": "hybrid motor B"}


@dataclass(frozen=True)
class Entry:
    order: int
    module: str
    request: str
    name: str = ""
    formula: str = ""
    source: str = ""

    @property
    def key(self) -> str:
        return f"{self.module} {self.request}"

    @property
    def reply(self) -> int:
        """The address the computer answers from: request + 8, or on GM's body network + 0x400."""
        address = int(self.module, 16)
        return address + (8 if address >= 0x700 else 0x400)


def trax_entries() -> list[Entry]:
    from . import pidlist_trax as lists

    out = []
    for line in lists.NAMED.split("\n"):
        if line:
            order, *rest = line.split("|")
            out.append(Entry(int(order), *rest))
    for modules, idents in ((("7E0", "7E2"), lists.UNNAMED), (("7E0",), lists.UNNAMED_ENGINE),
                            (("7E2",), lists.UNNAMED_TRANSMISSION)):
        out += [Entry(UNNAMED, m, "22" + i, "", "", "obd-discover Silverado HD") for m in modules for i in idents.split()]
    return out


#: The lists' metric units in US ones: unit, factor, offset.
_US = {"celsius": ("°F", 1.8, 32), "kilopascal": ("psi", 0.1450377, 0), "kPa": ("psi", 0.1450377, 0),
       "kilometersPerHour": ("mph", 0.6213712, 0), "kilometers": ("mi", 0.6213712, 0), "liters": ("gal", 0.2641721, 0),
       "newtonMeters": ("lb-ft", 0.7375621, 0), "millimeters": ("in", 0.03937008, 0), "L/h": ("gal/h", 0.2641721, 0)}
_FORMULA = re.compile(r"(\d+):(\d+)(s?)\*([-+.\de]+)\+([-+.\de]+) ?(.*)")


def by_formula(entry: Entry, raw: bytes) -> str:
    """The answer worked out with the list's formula, in US units. Empty when it can't be."""
    names, out = entry.name.split("; "), []
    bits = int.from_bytes(raw, "big")
    for i, part in enumerate(entry.formula.split("; ")):
        m = _FORMULA.fullmatch(part)
        if not m:
            continue
        first, n = int(m[1]), int(m[2])
        if first + n > 8 * len(raw):
            continue  # the car's answer is shorter than the list says
        value = bits >> (8 * len(raw) - first - n) & ((1 << n) - 1)
        if m[3] and value >> (n - 1):
            value -= 1 << n
        if m[6] == "hex":
            text, unit = f"{value:X}", ""
        else:
            number, unit = value * float(m[4]) + float(m[5]), "" if m[6] == "scalar" else m[6]
            if unit in _US:
                unit, factor, plus = _US[unit]
                number = number * factor + plus
            text = f"{number:.6g}"
        out.append(f"{names[i] if len(names) > 1 and i < len(names) else ''} {text} {unit}".strip())
    return "; ".join(out)


def _new() -> dict:
    # n: asked; ok / neg / none / err: how it went; raw: last answer; c: times the answer changed; nrc: last refusal
    return {"n": 0, "ok": 0, "neg": 0, "none": 0, "err": 0, "raw": None, "c": 0, "nrc": None}


class PidSearch:
    """One per drive: ``start``, ``read_some`` after each pass, ``finish``."""

    def __init__(self, data_dir: Path, entries: Iterable[Entry], clock: Callable[[], float] = time.monotonic) -> None:
        self.path = Path(data_dir) / FOLDER / "state.json"
        self.entries = sorted(entries, key=lambda e: e.order)  # keeps the list's own order inside each
        self.clock = clock
        self.state = self._load()
        self.asked_at: dict[str, float] = {}
        self.rest_until: dict[str, float] = {}
        self.woke: dict[str, float] = {}
        self.requests = self.answers = self.errors = 0
        self.still_since: float | None = None
        #: Silence counts only once the car is seen to answer the next pass: at key off everything is silent.
        self.unsure: list[Entry] = []
        self._queue: list[Entry] = []
        self._reading_again = False  #: the queue holds only entries that answered: one per pass is enough
        self._queued_at = 0.0
        self._file = self._csv = None
        self.last_save = 0.0

    @classmethod
    def for_logger(cls, cfg: dict) -> "PidSearch | None":
        """The search the in-car logger runs, or None: switched off, or a car without a list."""
        if not cfg.get("pid_search") or vehicles.current().key != "trax":
            return None
        return cls(Path(cfg["data_dir"]), trax_entries())

    def _load(self) -> dict:
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
            if state.get("schema") == SCHEMA and isinstance(state["items"], dict) and isinstance(state["modules"], dict):
                return state
        except (OSError, ValueError, KeyError, AttributeError):
            pass
        return {"schema": SCHEMA, "drives": 0, "items": {}, "modules": {}}

    # -- one drive ----------------------------------------------------------------

    def start(self, folder: Path) -> None:
        self.folder = Path(folder)
        self.state["drives"] += 1
        self._file = open(self.folder / ANSWERS, "w", newline="", encoding="utf-8")
        self._csv = csv.writer(self._file)
        self._csv.writerow(["elapsed_s", "module", "request", "result", "raw"])
        self.last_save = self.clock()

    def read_some(self, elm: Elm327, t: float, speed: float | None = None) -> None:
        """Ask for as many entries as fit in this pass. ``t``: the pass's elapsed_s in log.csv; ``speed``: its
        speed (None: not read, taken as moving)."""
        if self._csv is None:
            return
        self._settle_silence()
        now = self.clock()
        if speed is None or speed > 0:
            self.still_since = None
        elif self.still_since is None:
            self.still_since = now
        still = self.still_since is not None and now - self.still_since >= STILL_S
        if self._reading_again and now - self._queued_at >= LOOK_AGAIN_S:
            self._queue = []  # the car may have stopped since, or a silent computer's rest be over
        first = self._next(still)
        if first is not None:
            budget = 0.0 if self._reading_again else BUDGET_STILL_S if still else BUDGET_S
            self._ask_module(elm, first, t, still, now + budget)
        if self.clock() - self.last_save >= SAVE_EVERY_S:
            self.save()

    def _ask_module(self, elm: Elm327, entry: Entry, t: float, still: bool, until: float) -> None:
        module = entry.module
        try:
            with itemwatch.talk(elm, int(module, 16), entry.reply):
                now = self.clock()
                if now - self.woke.get(module, float("-inf")) > itemwatch.WAKE_EVERY_S:
                    self.woke[module] = now
                    try:
                        elm.command(live.check(itemwatch.survey.WAKE + ("1" if elm.fast else "")))
                    except ElmError:
                        pass
                self._ask(elm, entry, t)
                while self.clock() < until and (more := self._next(still, module)) is not None:
                    self._ask(elm, more, t)
        except ElmError:
            self.errors += 1

    def flush(self, to_disk: bool = False) -> None:
        if self._file is not None:
            self._file.flush()
            if to_disk:
                os.fsync(self._file.fileno())

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        durable.write_text(self.path, json.dumps(self.state, separators=(",", ":")))
        self.last_save = self.clock()

    def finish(self) -> dict:
        self.unsure.clear()  # the last pass's silence may be the key going off
        if self._file is not None:
            self.flush(to_disk=True)
            self._file.close()
            self._file = self._csv = None
            durable.write_text(self.folder / RESULTS, self.results())
            durable.write_text(self.folder / TABLE, self.table())
        self.save()
        return self.summary()

    # -- choosing -------------------------------------------------------------------

    def _item(self, e: Entry) -> dict:
        return self.state["items"].setdefault(e.key, _new())

    def _module(self, module: str) -> dict:
        return self.state["modules"].setdefault(module, {"answered": 0, "silent": 0, "rounds": 0})

    def _gone(self, module: str) -> bool:
        m = self.state["modules"].get(module)
        return bool(m) and not m["answered"] and m["rounds"] >= MODULE_ROUNDS

    def _done(self, e: Entry) -> bool:
        i = self.state["items"].get(e.key)
        if i is None:
            return self._gone(e.module)
        return (i["n"] >= TRIES or i["err"] >= MAX_ERRORS or self._gone(e.module)
                or (i["neg"] >= TRIES_REFUSED and not i["ok"] and i["nrc"] in NOT_THERE))

    def _next(self, still: bool, module: str | None = None) -> Entry | None:
        """The next entry to ask now, or None. ``module``: only of this computer."""
        now = self.clock()

        def may(e: Entry) -> bool:
            return ((module is None or e.module == module) and (still or e.module in WHILE_MOVING)
                    and now >= self.rest_until.get(e.module, 0.0)
                    and now - self.asked_at.get(e.key, float("-inf")) >= APART_S)

        # The queue is one walk through what is left, in order. Walking all of it before starting over
        # spreads the tries of an entry out, and keeps this cheap on the Pi.
        for start_over in (False, True):
            if start_over:
                if module is not None:
                    return None
                self._queue = self._left(may)
            for i, e in enumerate(self._queue):
                if may(e) and (self._answers(e) or not self._done(e)):
                    del self._queue[i]
                    return e
        return None

    def _left(self, may: Callable[[Entry], bool]) -> list[Entry]:
        """What the next walk goes through: the named entries, then all, then the ones that answered, over and over."""
        left = [e for e in self.entries if not self._done(e)]
        named = [e for e in left if e.order < UNNAMED]
        self._reading_again, self._queued_at = False, self.clock()
        if any(map(may, named)):
            return named
        if any(map(may, left)):
            return left
        self._reading_again = True
        return sorted((e for e in self.entries if self._answers(e)), key=lambda e: self.asked_at.get(e.key, 0.0))

    def _answers(self, e: Entry) -> bool:
        i = self.state["items"].get(e.key)
        return bool(i and i["ok"]) and i["err"] < MAX_ERRORS

    # -- asking ---------------------------------------------------------------------

    def _ask(self, elm: Elm327, e: Entry, t: float) -> None:
        item, module = self._item(e), self._module(e.module)
        self.asked_at[e.key] = self.clock()
        self.requests += 1
        try:
            kind, value, _slow = itemwatch.ask(elm, live.check(e.request), e.module)
        except (ElmError, TransportError):
            item["n"] += 1
            item["err"] += 1
            self._write(t, e, "error", "")
            raise
        if kind == "none":
            self._write(t, e, "silent", "")
            self.unsure.append(e)
            return
        item["n"] += 1
        module["answered"] += 1
        if kind == "neg":
            item["neg"] += 1
            item["nrc"] = value
            self._write(t, e, "refused", f"7F{e.request[:2]}{value:02X}")
            return
        raw = bytes(value).hex().upper()
        self.answers += 1
        item["ok"] += 1
        item["c"] += item["raw"] is not None and raw != item["raw"]
        item["raw"] = raw
        self._write(t, e, "answer", raw)

    def _write(self, t: float, e: Entry, result: str, raw: str) -> None:
        self._csv.writerow([f"{t:.3f}", e.module, e.request, result, raw])

    def _settle_silence(self) -> None:
        for e in self.unsure:
            item, module = self._item(e), self._module(e.module)
            item["n"] += 1
            item["none"] += 1
            if module["answered"]:
                continue
            module["silent"] += 1
            if module["silent"] >= SILENT_IN_A_ROW:
                module["silent"] = 0
                module["rounds"] += 1
                self.rest_until[e.module] = self.clock() + MODULE_REST_S
        self.unsure.clear()

    # -- what came of it --------------------------------------------------------------

    def status(self, e: Entry) -> str:
        i = self.state["items"].get(e.key)
        if i and i["ok"]:
            return "answers"
        if self._gone(e.module):
            return "computer silent"
        if not i or not i["n"]:
            return "not asked yet"
        if not self._done(e):
            return "asked, not finished"
        if i["neg"]:
            return "refused"
        return "upset the adapter" if i["err"] >= MAX_ERRORS else "no answer"

    def summary(self) -> dict:
        n = Counter(self.status(e) for e in self.entries)
        return {"file": ANSWERS, "requests": self.requests, "answers": self.answers, "errors": self.errors,
                "entries": len(self.entries), "answering": n["answers"], "refused": n["refused"],
                "no_answer": n["no answer"] + n["upset the adapter"], "computer_silent": n["computer silent"],
                "left": n["not asked yet"] + n["asked, not finished"],
                "finished": all(self._done(e) for e in self.entries)}

    def table(self) -> str:
        out = io.StringIO()
        w = csv.writer(out, lineterminator="\n")
        w.writerow(["module", "computer", "request", "status", "asked", "answered", "changed", "last_raw", "refusal",
                    "name_unproven", "value_by_listed_formula_unproven", "formula", "source"])
        for e in self.entries:
            i = self.state["items"].get(e.key) or _new()
            raw = i["raw"]
            w.writerow([e.module, MODULES.get(e.module, ""), e.request, self.status(e), i["n"], i["ok"], i["c"], raw or "",
                        "" if i["nrc"] is None else f"{i['nrc']:02X} {REFUSALS.get(i['nrc'], '')}".strip(),
                        e.name, by_formula(e, bytes.fromhex(raw)) if raw else "", e.formula, e.source])
        return out.getvalue()

    def results(self) -> str:
        s = self.summary()
        out = ["# PID search: what the car answers", "",
               f"Every drive so far ({self.state['drives']}). Asked for: {s['entries']} published PIDs the logger does not "
               "read yet (one PID asked of two computers counts twice).", "",
               f"- Answer: {s['answering']}", f"- Refused: {s['refused']}", f"- No answer: {s['no_answer']}",
               f"- Computer not there or silent: {s['computer_silent']}", f"- Still to ask: {s['left']}", "",
               "Names and formulas come from published lists, most of them for other GM cars. **None is proven on this "
               f"car.** Every entry is in `{TABLE}`, every single answer with its time in each drive's `{ANSWERS}`.", ""]
        cell = lambda text: str(text).replace("|", "/")  # noqa: E731
        for named, title in ((True, "Answering, with a published name"), (False, "Answering, without a name")):
            rows = [e for e in self.entries if self._answers(e) and (e.name not in ("", NO_NAME)) == named]
            if not rows:
                continue
            out += [f"## {title} ({len(rows)})", "", "| Computer | Request | Name | Last answer (hex) | By the listed formula "
                    "| Changed | Listed in |", "|---|---|---|---|---|---|---|"]
            for e in rows:
                i = self.state["items"][e.key]
                value = by_formula(e, bytes.fromhex(i["raw"])) or e.formula
                out.append(f"| {e.module} {MODULES.get(e.module, '')} | {e.request} | {cell(e.name)} | {i['raw']} | "
                           f"{cell(value)} | {i['c']} of {i['ok']} | {cell(e.source)} |")
            out.append("")
        return "\n".join(out) + "\n"
