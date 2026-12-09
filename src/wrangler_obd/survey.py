"""Full survey: find every module on the OBD port and every data item it will give.

Runs over several drives in place of the normal log, and remembers where it
got to in ``<data_dir>/survey/state.json``. Stages:

1. ``obd``: every standard OBD reading and vehicle-information item the truck
   lists as supported.
2. ``listen``: listen to the bus without sending anything, to see what the
   modules broadcast to each other (and which ids carry that traffic).
3. ``map``: find modules by asking every diagnostic address (0x700-0x7F7)
   who is there, then ask each module that answers for every item it has:
   identification, stored codes, service 0x21 (00-FF) and service 0x22
   (0000-FFFF). Saved in 256-item chunks, so it carries on next drive.
4. ``watch``: one drive that re-reads every item found, cold to warm, so
   the items that move with temperature, speed and load stand out.

Read-only throughout: services 0x01, 0x09, 0x1A, 0x18, 0x19, 0x21, 0x22 and
tester present (0x3E). Nothing that changes a module, no security access, no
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

from .elm327 import BROADCAST, Elm327, ElmError

SCHEMA = "wrangler-survey/1"
SWEEP_FIRST, SWEEP_LAST = 0x700, 0x7F7
SWEEP_PROBES = ("3E00", "1A87", "22F190")
LAST_21, LAST_22 = 0xFF, 0xFFFF
CHUNK = 256
#: Negative answers that only mean "no such item"; anything else is worth noting.
DULL_NRC = {0x10, 0x11, 0x12, 0x31}
CONTEXT = ["rpm", "speed", "coolant_temp", "intake_temp", "engine_load", "ambient_temp"]


def _write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def new_state() -> dict:
    return {"schema": SCHEMA, "stage": "obd", "drives": 0, "obd": {}, "bus": {},
            "sweep_next": SWEEP_FIRST, "sweep_mode": None, "modules": {}, "watch_passes": 0}


def load_state(path: Path) -> dict:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if state.get("schema") == SCHEMA:
            return state
    except (OSError, ValueError):
        pass
    return new_state()


def _module(state: dict, req: int, resp: int) -> dict:
    return state["modules"].setdefault(f"{req:03X}", {
        "resp": f"{resp:03X}", "found_by": [], "ident": {}, "dtcs": {}, "items": {}, "refused": {},
        "next": {"21": 0, "22": 0}, "done": {"ident": False, "21": False, "22": False}, "notes": [],
    })


def progress_text(state: dict) -> str:
    """One line on how far the survey has got, for the Pi's check-ins."""
    stage = state["stage"]
    if stage in ("obd", "listen"):
        return f"stage 1-2 of 4 ({stage})"
    if stage in ("watch", "done"):
        return "mapping finished; " + (f"watch passes {state['watch_passes']}" if stage == "watch" else "survey done")
    total_ids = SWEEP_LAST - SWEEP_FIRST + 1
    swept = min(state["sweep_next"], SWEEP_LAST + 1) - SWEEP_FIRST
    asked = total = 0
    for m in state["modules"].values():
        for service, last in (("21", LAST_21), ("22", LAST_22)):
            size = last + 1
            total += size
            asked += size if m["done"][service] else min(m["next"][service], size)
    found = sum(len(m["items"]) for m in state["modules"].values())
    pct = f" ({100 * asked / total:.0f}%)" if total else ""
    return (f"mapping: addresses {swept}/{total_ids} checked, {len(state['modules'])} modules, "
            f"items asked {asked:,}/{total:,}{pct}, {found:,} answered")


def work_left(state: dict) -> bool:
    if state["stage"] in ("obd", "listen", "watch"):
        return True
    if state["stage"] == "done":
        return False
    return state["sweep_next"] <= SWEEP_LAST or any(not all(m["done"].values()) for m in state["modules"].values())


# -- talking to one module ----------------------------------------------------


def classify(messages: list[list[int]], request: str) -> tuple[str, object]:
    """("ok", data bytes) / ("neg", nrc) / ("none", None) for one request."""
    sid = int(request[:2], 16)
    echo = list(bytes.fromhex(request[2:]))
    for m in messages:
        if m and m[0] == sid + 0x40 and m[1:1 + len(echo)] == echo:
            return "ok", m[1 + len(echo):]
    for m in messages:
        if len(m) >= 3 and m[0] == 0x7F and m[1] == sid:
            return "neg", m[2]
    return "none", None


class Talker:
    """Point the adapter at one module (request id ``req``, replies on ``resp``)."""

    def __init__(self, elm: Elm327, req: int, resp: int):
        self.elm, self.req, self.resp = elm, req, resp

    def __enter__(self):
        e = self.elm
        e.command(f"ATSH{self.req:03X}")
        e.command(f"ATCRA{self.resp:03X}")
        e.command(f"ATFCSH{self.req:03X}")
        e.command("ATFCSD300000")
        e.command("ATFCSM1")
        e.command("ATST19")  # wait at most about 100 ms for an answer
        return self

    def __exit__(self, *exc):
        e = self.elm
        for cmd in ("ATFCSM0", "ATCRA", "ATST32", f"ATSH{BROADCAST:03X}"):
            try:
                e.command(cmd)
            except Exception:  # noqa: BLE001 - restoring is best effort; the caller handles the error
                pass

    def ask(self, request: str) -> tuple[str, object]:
        kind, value = classify(self.elm.query(request + "1"), request)
        if kind == "neg" and value == 0x78:  # "busy, answer coming": wait for it
            kind, value = classify(self.elm.query(request, timeout=3.0), request)
        return kind, value


# -- the survey of one drive ---------------------------------------------------


class Survey:
    """Carry the survey forward for one drive. ``keep_going()`` turns False when the drive ends."""

    def __init__(self, elm: Elm327, state_path: Path, folder: Path, keep_going: Callable[[], bool],
                 listen_s: float = 30.0, log: Callable[[str], None] = lambda s: None):
        self.elm, self.state_path, self.folder = elm, state_path, folder
        self.keep_going, self.listen_s, self.log = keep_going, listen_s, log
        self.state = load_state(state_path)
        self.state["drives"] += 1
        self.t0 = time.monotonic()
        self.this_drive = {"drive": self.state["drives"], "started_stage": self.state["stage"], "did": [],
                           "errors": []}
        self.context_file = open(folder / "survey-context.csv", "w", newline="", encoding="utf-8")
        self.context_csv = csv.writer(self.context_file)
        self.context_csv.writerow(["elapsed_s", "stage", *CONTEXT])
        self.ctx: dict[str, float] = {}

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

    def run(self, engine_running: Callable[[dict], bool]) -> str:
        """Work until the drive ends. Returns why it ended."""
        reason = "engine off"
        started_in_watch = self.state["stage"] == "watch"
        try:
            while self.keep_going():
                if not engine_running(self.context()):
                    break
                stage = self.state["stage"]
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
            reason = f"lost contact with the truck: {exc}"
            self.this_drive["errors"].append(reason)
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
        bus["frames_per_s"] = round(bus["frames"] / self.listen_s, 1)
        self.state["bus"] = bus
        # A quiet bus at the port: listen to every reply during the sweep. A busy one:
        # only to the usual reply address (request + 8), or the traffic would drown it.
        self.state["sweep_mode"] = "all" if bus["frames_per_s"] < 20 else "plus8"
        self.state["stage"] = "map"
        self.note(f"listened {self.listen_s:.0f}s: {bus['frames']} frames on {len(bus['ids'])} ids")

    # stage 3: map

    def map_step(self) -> bool:
        """Do one small piece of mapping. False when there is nothing left."""
        if self.state["sweep_next"] <= SWEEP_LAST and self.stopped():
            self.sweep(8)
            return True
        for key in sorted(self.state["modules"]):
            mod = self.state["modules"][key]
            if not all(mod["done"].values()):
                self.map_module(int(key, 16), mod)
                return True
        if self.state["sweep_next"] <= SWEEP_LAST:
            time.sleep(2)  # the sweep waits for the truck to stop
            return True
        return False

    def sweep(self, count: int) -> None:
        busy = {int(i, 16) for i in self.state["bus"].get("ids", {})}
        start = self.state["sweep_next"]
        ids = [r for r in range(start, min(start + count, SWEEP_LAST + 1))]
        self.state["sweep_next"] = start + len(ids)
        self.save()  # move on first, so an id that upsets the adapter is not retried forever
        e = self.elm
        e.command("ATH1")
        e.command("ATST19")
        try:
            for req in ids:
                if req == BROADCAST or req in busy or 0x7E8 <= req <= 0x7EF:
                    continue
                e.command(f"ATSH{req:03X}")
                if self.state["sweep_mode"] == "all":
                    e.command("ATCF000")
                    e.command("ATCM000")
                else:
                    e.command(f"ATCRA{req + 8:03X}")
                for probe in SWEEP_PROBES:
                    try:
                        raw = e.command(probe)
                    except ElmError as exc:
                        self.this_drive["errors"].append(f"sweep {req:03X} {probe}: {exc}")
                        continue
                    for resp, kind, value in headed_replies(raw, probe):
                        if resp in busy or resp == req:
                            continue
                        mod = _module(self.state, req, resp)
                        mod["found_by"].append(f"{probe}:{kind}:{value}")
                        self.note(f"module answers at {req:03X} (replies on {resp:03X}) to {probe}")
        finally:
            for cmd in ("ATCRA", "ATH0", "ATST32", f"ATSH{BROADCAST:03X}"):
                e.command(cmd)

    def map_module(self, req: int, mod: dict) -> None:
        resp = int(mod["resp"], 16)
        with Talker(self.elm, req, resp) as t:
            if not mod["done"]["ident"]:
                for i in range(0x80, 0xA0):
                    self._record(t, mod, "ident", f"1A{i:02X}")
                for i in range(0xF180, 0xF1A0):
                    self._record(t, mod, "ident", f"22{i:04X}")
                for req_text in ("1802FF00", "1902FF", "1900"):
                    kind, value = t.ask(req_text)
                    if kind != "none":
                        mod["dtcs"][req_text] = bytes(value).hex().upper() if kind == "ok" else f"7F {value:02X}"
                mod["done"]["ident"] = True
                self.note(f"{req:03X}: identification and codes read")
                return
            for service, width, last in (("21", 2, LAST_21), ("22", 4, LAST_22)):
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
                    if ident - start == 63 and answered == 0 and start == 0:
                        mod["notes"].append(f"service {service}: no answer to the first 64 items, skipped")
                        kind = "unsupported"
                        break
                if kind == "unsupported":
                    mod["done"][service] = True
                else:
                    mod["next"][service] = end + 1
                    mod["done"][service] = end >= last
                self.note(f"{req:03X} service {service} {start:0{width}X}-{end:0{width}X}: "
                          f"{answered} answered, {len(mod['items'])} items so far")
                return

    def _record(self, t: Talker, mod: dict, where: str, request: str) -> str:
        if not self.keep_going():
            raise _DriveOver()
        kind, value = t.ask(request)
        key = f"{request[:2]}:{request[2:]}"
        if kind == "ok":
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
            with Talker(self.elm, int(key, 16), int(mod["resp"], 16)) as t:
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
        lines.append(f"- Bus listen: {bus.get('frames', 0)} frames in {bus.get('listened_s', 0):.0f} s "
                     f"on {len(bus.get('ids', {}))} ids.")
    swept = min(state["sweep_next"], SWEEP_LAST + 1) - SWEEP_FIRST
    lines.append(f"- Address sweep: {swept} of {SWEEP_LAST - SWEEP_FIRST + 1} addresses checked "
                 "(only while stopped).")
    lines += ["", "## Modules found", "", "| Asks on | Replies on | Items | Refused | 21 | 22 | Notes |",
              "|---|---|---|---|---|---|---|"]
    for key in sorted(state["modules"]):
        m = state["modules"][key]
        def prog(s):
            return "done" if m["done"][s] else f"{m['next'][s]:X}"
        lines.append(f"| {key} | {m['resp']} | {len(m['items'])} | {len(m['refused'])} | {prog('21')} | "
                     f"{prog('22')} | {'; '.join(m['notes'])} |")
    if not state["modules"]:
        lines.append("| | none yet | | | | | |")
    lines += ["", "## This drive", ""] + [f"- {d}" for d in drive["did"]]
    if drive["errors"]:
        lines += ["", "## Errors", ""] + [f"- {x}" for x in drive["errors"][:30]]
    return "\n".join(lines) + "\n"
