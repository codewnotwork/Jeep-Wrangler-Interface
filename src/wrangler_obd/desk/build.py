"""A drive's files from its journal: journal in, ``log.csv`` and the report out.

``build`` takes the lines of one journal and works out what the logger in the car works out
while it drives: the rows, the voltage trace, the look at the codes every so often, the crank,
and the report made from them. It can be run again on every saved journal when a formula or
a rule changes. Nothing here talks to an adapter or a car.

The report is put together by the same functions the logger uses (``report``, ``economy``,
``drives``, ``checks``, ``battery``), so a number means the same in both. The parts the logger
keeps count of while it drives, and that are not worked out from the journal yet, are named in
``NOT_YET``.
"""

from __future__ import annotations

import bisect
import json
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from .. import battery, cars, checks, drives, economy, extras, journal, report, vehicles
from ..elm327 import ElmError
from ..monitor import CODE_CHECK_S, SELF_TEST_S, VOLTAGE_FILE, _filled_in
from ..pids import PIDS

_BY_NUMBER = {p.pid: p for p in PIDS.values()}
from ..transport import TransportError
from . import decode, replay, rows as rows_mod

#: Report parts the logger makes while it drives that ``build`` does not make yet.
ITEMS_FILE = "items.csv"  #: what ``decoder.py`` reads
NOT_YET = ("item_watch", "pid_search")
#: No engine speed for less than this is one request that failed, not a gap in contact
#: (the logger waits this long after a miss before it asks again).
GAP_MIN_S = 0.2
#: Requests of one Mode 06 read are no further apart than this.
SELF_TEST_GAP_S = 5.0

#: The end-of-drive read counts as one when the car's last word on its codes is this fresh.
END_READ_S = 60.0


@dataclass
class Drive:
    header: dict
    car: cars.Car
    rows: rows_mod.Rows
    report: dict
    #: The text of each file, by name.
    files: dict[str, str] = field(default_factory=dict)


def _iso(wall: float | None) -> str | None:
    return None if wall is None else datetime.fromtimestamp(wall, tz=timezone.utc).isoformat(timespec="seconds")


def _vehicle_info(elm, manufacturer=None) -> dict | None:
    try:
        return report.read_vehicle(elm, manufacturer)
    except (ElmError, TransportError):
        return None


def _not_reported(elm, manufacturer: list[dict], data: list) -> list[dict]:
    """What the car said it has at the start that no row holds a value of."""
    try:
        supported = elm.supported_pids()
    except (ElmError, TransportError):
        supported = set()
    answered = {x["key"] for x in manufacturer}
    catalog = [(k, p.name) for k, p in PIDS.items() if p.pid in supported]
    catalog += [(f"x_{e.key}", f"{e.name} (unconfirmed)") for e in extras.active() if e.key in answered]
    seen = {k for _, values in data for k in values}
    return [{"key": k, "name": name} for k, name in catalog if k not in seen]


def _sampling(facts: list[dict], data: list) -> dict:
    """How the standard readings were asked for, and how often there is a row."""
    together = [f.get("asked_together", 1) for f in facts if f["kind"] == "reading" and "rpm" in f["values"]]
    steps = [b - a for (a, v), (b, _) in zip(data, data[1:]) if v.get("rpm", 0) >= battery.RUNNING_RPM and b > a]
    length = data[-1][0] - data[0][0] if data else 0.0
    return {"readings_per_request": statistics.mode(together) if together else 1,
            "group_failures": sum(f["kind"] in ("cut", "error") and len(_asked(f)) > 1 for f in facts),
            "rows_per_s": round(len(data) / length, 2) if length > 0 else None,
            "median_row_s_running": round(statistics.median(steps), 3) if steps else None}


def _code_checks(facts: list[dict], recorded: replay.Recorded, zero: float) -> tuple[dict, list[list]]:
    """Each look at the check engine light, the code count and the pending codes, and each change.

    The first look is what later ones are compared with. A list of pending codes that could not be
    read is not "none": the last list that was read stands."""
    looks: list[dict] = []
    for f in facts:
        if f["kind"] == "status":
            looks.append({"t": f["t"], "mil_on": f["mil_on"], "dtc_count": f["dtc_count"], "pending": None})
        elif f["kind"] == "codes" and f["list"] == "pending" and looks and looks[-1]["pending"] is None:
            looks[-1]["pending"] = list(f["codes"])
    changes, table, before = [], [], None
    for look in looks:
        known = before[2] if look["pending"] is None and before is not None else look["pending"]
        state = (look["mil_on"], look["dtc_count"], None if known is None else tuple(known))
        changed = before is not None and (state[:2] != before[:2] or (before[2] is not None and state[2] != before[2]))
        t = look["t"] - zero
        if before is not None:
            table.append([f"{t:.3f}", int(bool(state[0])), state[1],
                          "not read" if look["pending"] is None else " ".join(look["pending"]), int(changed)])
        if changed:
            elm = recorded.adapter(look["t"])
            event = {"t": round(t, 1), "before": {"mil_on": before[0], "dtc_count": before[1],
                                                  "pending": None if before[2] is None else list(before[2])},
                     "mil_on": state[0], "dtc_count": state[1], "codes": {}}
            for name, read in (("stored", elm.stored_dtcs), ("pending", elm.pending_dtcs), ("permanent", elm.permanent_dtcs)):
                try:
                    event["codes"][name] = read()
                except (ElmError, TransportError):
                    event["codes"][name] = None
            try:
                event["freeze_frame"] = report.frame_dict(elm.freeze_frame())
            except (ElmError, TransportError) as exc:
                event["read_error"] = str(exc)
            changes.append(event)
        before = state
    return {"every_s": CODE_CHECK_S, "checks": max(0, len(looks) - 1), "changes": changes}, table


def _asked(fact: dict) -> list[str]:
    """The standard readings a request asked for ([] when it is another kind of request)."""
    tx = fact.get("tx", "")
    if not tx.startswith("01"):
        return []
    body = tx[2:-1] if len(tx) % 2 else tx[2:]
    return [_BY_NUMBER[n].key for n in bytes.fromhex(body) if n in _BY_NUMBER]


def _contact(facts: list[dict], zero: float, key_on: bool) -> dict:
    """Where the car or the adapter stopped answering, and which requests failed on their own.

    A stretch begins at a request that got an error, no reply from the adapter, or a damaged or
    missing answer to the engine speed. It ends at the next engine speed reading. Shorter than
    ``GAP_MIN_S`` it is requests that failed while the car answered others (``failed``); longer,
    it is a gap in contact: during the first start at key on (``crank_gaps``) or later
    (``gaps``). One that never ends is ``lost_at`` (a key off looks like this too)."""
    out: dict = {"gaps": [], "crank_gaps": [], "lost_at": None, "failed": {}, "spans": []}
    stretch: list[dict] = []
    ran = False

    def close(until: float | None) -> None:
        began = stretch[0]["t"]
        if until is not None and until - began < GAP_MIN_S:
            for f in stretch:
                asked = _asked(f)
                if f["kind"] == "silent" or len(asked) > 1:
                    continue  # a group that failed is read one by one, and counted with the sampling
                key = asked[0] if asked else f["tx"]
                seen = out["failed"].setdefault(key, {"key": key, "failures": 0, "first_s": round(f["t"] - zero, 1)})
                seen["failures"] += 1
                seen["last_s"], seen["error"] = round(f["t"] - zero, 1), f.get("why") or f["kind"]
            return
        first_start = key_on and not ran
        if until is None and not first_start:
            out["lost_at"] = round(began - zero, 1)
            return
        gap = {"from_s": round(began - zero, 1), "to_s": None if until is None else round(until - zero, 1)}
        out["crank_gaps" if first_start else "gaps"].append(gap)
        if first_start and until is not None:
            out["spans"].append((began - zero, until - zero))

    for f in facts:
        kind = f["kind"]
        if kind == "reading" and f["values"].get("rpm") is not None:
            if stretch:
                close(f["t"])
                stretch = []
            ran = ran or f["values"]["rpm"] > battery.RUNNING_RPM
        elif kind in ("error", "silent") and not f.get("tx", "").startswith(("AT", "ST")):
            stretch.append(f)
        elif kind in ("cut", "no_data") and "rpm" in _asked(f):
            stretch.append(f)
        elif stretch and kind == "cut":
            stretch.append(f)
    if stretch:
        close(None)
    return out


def _crank(trace: list, spans: list[tuple[float, float]]) -> dict | None:
    """``battery.crank_from_trace``, told of the gaps in contact during the crank as the logger's watch is."""
    watch, asked, spans = battery.CrankWatch(), False, sorted(spans)
    for t, rpm, volts in trace:
        while spans and spans[0][1] <= t:
            began, until = spans.pop(0)
            watch.lost(began, until - began)
        asked = asked or rpm is not None  # until then the codes were being read
        if watch.done and rpm is not None and rpm <= battery.STOPPED_RPM:
            watch.again(t)
        watch.feed(t, rpm, volts, asked)
    if trace and not watch.done:
        watch.finish(trace[-1][0])
    return watch.result


def _self_tests(facts: list[dict], recorded: replay.Recorded, rows: rows_mod.Rows, after: float, before: float) -> list[dict]:
    """Each read of the car's own test results (Mode 06) and readiness between two times."""
    reads: list[list[float]] = []   # [the look at the light just before, last request, how many looks so far]
    looked, looks = None, 0
    for f in facts:
        if f.get("tx") == "0101":
            looked, looks = f["t"], looks + 1  # each read begins with a look at the light and the readiness
        elif f.get("tx", "").startswith("06") and after < f["t"] < before:
            done = f["t"] + f.get("ms", 0) / 1000
            if reads and f["t"] - reads[-1][1] <= SELF_TEST_GAP_S and reads[-1][2] == looks:
                reads[-1][1] = done
            else:
                at = looked if looked is not None and f["t"] - looked <= SELF_TEST_GAP_S else f["t"]
                reads.append([at, done, looks])
    out, starts = [], [t for t, _ in rows.samples]
    for at, last, _ in reads:
        # Stamped as the logger stamps it: with the time of the row it was read in, and the clock when it was done.
        i = bisect.bisect_right(starts, at) - 1
        row_t = starts[i] if i >= 0 and at - starts[i] <= SELF_TEST_GAP_S else at
        try:
            reading = report.self_test_reading(recorded.adapter(at), row_t - rows.zero)
        except (ElmError, TransportError):
            continue
        if reading is not None:
            out.append({**reading, "read_at": _iso(rows.wall(last)), "took_s": round(last - at, 1)})
    return out


def _csv(head: list[str], table: list[list]) -> str:
    return "".join(",".join(str(c) for c in row) + "\r\n" for row in [head] + table)


def build(lines: Iterable[dict], markers: list[dict] | None = None) -> Drive:
    lines = list(lines)
    header = next((ln for ln in lines if "journal" in ln), {})
    car = cars.load(header.get("vehicle") or vehicles.current().key)
    before = vehicles.current().key
    vehicles.use(car.key)  # the report functions ask which car is in use
    try:
        return _build(lines, header, car, list(markers or []))
    finally:
        vehicles.use(before)


def _build(lines: list[dict], header: dict, car: cars.Car, markers: list[dict]) -> Drive:
    recorded = replay.Recorded(lines, car)
    began = next((e for e in recorded.events if e.get("ev") == "logger" and e.get("what") == "recording"), None)
    start = began["t"] if began else header.get("t", recorded.first_t or 0.0)
    # The logger counts its seconds from where its own clock began, and so does log.csv.
    zero = start - (began or {}).get("elapsed", 0.0)
    facts = [f for f in decode.Decoder(car).facts(lines) if f["t"] >= start or f["kind"] == "event"]
    rows = rows_mod.build(facts, zero=zero)
    if "wall" in header:
        rows.clock.insert(0, (header["t"], float(header["wall"])))
    data = rows.elapsed()
    speed_factor = float(header.get("speed_factor") or 1.0)
    by_recorder = any(e.get("ev") == "recorder" for e in recorded.events)
    if "started_at_key_on" in header:
        key_on = bool(header["started_at_key_on"])
    else:  # the recorder doesn't say: the first engine speed it read does
        first_rpm = next((v["rpm"] for _, v in data if "rpm" in v), None)
        key_on = first_rpm is not None and first_rpm < float(header.get("engine_on_rpm") or battery.RUNNING_RPM)
    end = recorded.last_t or start

    first = _vehicle_info(recorded.adapter(start), None)
    last = _vehicle_info(recorded.adapter(end, newest=True), (first or {}).get("manufacturer"))
    status_at = [f["t"] for f in facts if f["kind"] == "status"]
    saving = next((e["t"] for e in recorded.events if e.get("ev") == "logger" and e.get("what") == "saving"), None)
    if saving is not None:
        # The logger said where its read at the end begins: a look at the codes after that is it.
        fresh = bool(status_at) and status_at[-1] >= saving
    elif by_recorder:
        fresh = bool(status_at)  # no start-up and end read: the codes are looked at all along
    else:
        # One look at the codes in the whole journal is the start-up read, however short the drive was.
        fresh = len(status_at) > 1 and end - status_at[-1] <= END_READ_S
    info, when, read_t = first, "start of recording (the truck stopped answering before the end)", status_at[:1]
    end_read = False
    if last is not None and last.get("status") is not None and fresh:
        end_read = bool(last.get("tests"))
        info, when, read_t = (_filled_in(last, first) if first else last), "end of recording", status_at[-1:]
        if by_recorder:
            when = f"last look at the codes, {end - status_at[-1]:.0f} s before the end of the recording"
    summary = report.summarize_log(data, data[-1][0] - data[0][0] if data else 0.0)
    mpg = economy.summarize(data, speed_factor)
    notes = header.get("notes") or ""
    if info is None:
        doc = report.offline_report(summary, "log.csv", notes=notes, fuel_economy=mpg)
    else:
        if not info.get("snapshot") and first and first.get("snapshot"):
            info = {**info, "snapshot": first["snapshot"]}
        doc = report.assemble_report(info, summary, "log.csv", notes=notes, fuel_economy=mpg)
        read_at = _iso(rows.wall(read_t[0])) if read_t else None
        doc["vehicle_data_read_at"] = f"{read_at} ({when})"
    doc["generated_at"] = _iso(rows.wall(end)) or doc["generated_at"]
    doc["data_source"] = header.get("source")
    doc["built_from"] = {"file": journal.PACKED, "journal": header.get("journal"), "drive_id": header.get("drive_id"),
                         "logger_version": header.get("logger_version"), "logger_build": header.get("logger_build")}
    if not doc["snapshot"]:
        newest: dict[str, float] = {}
        for _, values in data:
            newest.update(values)
        doc["snapshot"] = {k: {"value": round(v, 2), "unit": report._label(k)[1], "name": report._label(k)[0]}
                           for k, v in newest.items()}
        doc["snapshot_source"] = "last recorded values"
    doc["not_reported"] = _not_reported(recorded.adapter(start), (first or {}).get("manufacturer") or [], data)
    doc["sampling"] = _sampling(facts, data)
    if header.get("tires"):
        doc["tire_correction"] = {**header["tires"], "speed_factor": round(speed_factor, 4)}
    doc["code_checks"], code_table = _code_checks(facts, recorded, zero)
    doc["drive"] = drives.drive_summary(data, speed_factor)
    trace = [(t - zero, rpm, volts) for t, rpm, volts in rows.voltage] if key_on else []
    contact = _contact([f for f in facts if saving is None or f["t"] < saving], zero, key_on)
    doc["cranking"] = _crank(trace, contact["spans"]) if trace else None
    if contact["crank_gaps"]:
        doc["crank_contact_gaps"] = contact["crank_gaps"]
    if contact["gaps"]:
        doc["contact_gaps"] = contact["gaps"]
    if contact["lost_at"] is not None:
        doc["contact_lost_at_s"] = contact["lost_at"]
    if contact["failed"]:
        names = {**{k: p.name for k, p in PIDS.items()}}
        doc["readings_failed"] = [{"key": f["key"], "name": names.get(f["key"], f["key"]),
                                   **{x: f[x] for x in ("failures", "first_s", "last_s", "error")}}
                                  for f in contact["failed"].values()]
    doc["drive"]["cranking_min_v"] = (doc["cranking"] or {}).get("cranking_min_v")
    checks.add_to_report(doc, data, speed_factor)
    # The first read of the self-tests is the start-up read's, and after "saving" comes the end's.
    tests = _self_tests(facts, recorded, rows, start, end + 1 if saving is None else saving)
    if first and first.get("tests"):
        tests = tests[1:]
    if saving is None and end_read:
        tests = tests[:-1]
    if tests:
        report.add_self_tests(doc, tests, SELF_TEST_S, first, end_read)
    if key_on and not any(v.get("rpm", 0) > battery.RUNNING_RPM for _, v in data):
        doc["key_on_no_start"] = battery.no_start(trace)
        ended = next((e for e in reversed(recorded.events) if e.get("ev") == "logger" and e.get("what") == "ended"), {})
        if ended.get("reason"):
            doc["key_on_no_start"]["end_reason"] = ended["reason"]
    doc["markers"] = markers
    doc["segments_between_markers"] = report.segments_between(data, markers, speed_factor)
    doc["not_built_from_the_journal_yet"] = list(NOT_YET)

    files = {"log.csv": rows.log_csv(car), "report.json": report.to_json(doc), "report.md": report.to_markdown(doc)}
    if trace:
        files[VOLTAGE_FILE] = _csv(["elapsed_s", "rpm", "volts_at_port"],
                                   [[f"{t:.3f}", "" if rpm is None else f"{rpm:.0f}", f"{volts:.2f}"] for t, rpm, volts in trace])
    if code_table:
        files["codes.csv"] = _csv(["elapsed_s", "mil_on", "dtc_count", "pending", "changed"], code_table)
    items = _items(facts, rows)
    if items:
        files[ITEMS_FILE] = _csv(["elapsed_s", "module", "item", "raw"], items)
    return Drive(header, car, rows, doc, files)


def _items(facts: list[dict], rows: rows_mod.Rows) -> list[list]:
    """Every answer of a module to a request for one of its own items, as it came, stamped with the
    time of the row nearest to it as log.csv writes it (the decoder pairs the two by that; a row's
    time is that of its engine speed). The readings that are columns of log.csv are in it too:
    the journal doesn't say who asked."""
    starts = [t for t, _ in rows.samples]
    out = []
    for f in facts:
        if f["kind"] != "reading" or not f.get("items") or f.get("module") is None:
            continue
        at = bisect.bisect_right(starts, f["t"])
        if not starts:
            continue  # no row to pair it with
        if at == len(starts) or (at and f["t"] - starts[at - 1] <= starts[at] - f["t"]):
            at -= 1
        for key, raw in f["items"].items():
            out.append([f"{starts[at] - rows.zero:.3f}", f"{f['module']:03X}", f"{key[:2]}:{key[2:]}", raw])
    return out


def from_folder(folder: Path) -> Drive:
    """Build from the journal in a drive's folder (``FileNotFoundError`` when it has none)."""
    folder = Path(folder)
    found = journal.find(folder)
    if found is None:
        raise FileNotFoundError(f"no journal in {folder}")
    try:
        markers = json.loads((folder / "markers.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        markers = []
    drive = build(journal.read(found), markers if isinstance(markers, list) else [])
    # What the Pi noted about the hidden items and the PID search comes with the drive.
    for name in ("pi-drive.json", "meta.json"):
        try:
            meta = json.loads((folder / name).read_text(encoding="utf-8"))
            noted = {part: meta[part] for part in NOT_YET if meta.get(part)}
            whole = bool(meta.get("recorder"))  # it notes all it did: what is not there was not done on this drive
        except (OSError, ValueError, AttributeError):
            continue
        if noted or whole:
            doc = {**drive.report, **noted}
            doc["not_built_from_the_journal_yet"] = [x for x in doc.get("not_built_from_the_journal_yet") or []
                                                     if x not in noted and not whole]
            files = {**drive.files, "report.json": report.to_json(doc), "report.md": report.to_markdown(doc)}
            return Drive(drive.header, drive.car, drive.rows, doc, files)
    return drive


def write(drive: Drive, folder: Path) -> list[Path]:
    """Write the built files into ``folder`` (made if missing). Returns what was written."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for name, text in drive.files.items():
        path = folder / name
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        out.append(path)
    return out
