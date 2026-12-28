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

import json
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from .. import battery, cars, checks, drives, economy, extras, journal, report, vehicles
from ..elm327 import ElmError
from ..monitor import CODE_CHECK_S, VOLTAGE_FILE, _filled_in
from ..pids import PIDS
from ..transport import TransportError
from . import decode, replay, rows as rows_mod

#: Report parts the logger makes while it drives that ``build`` does not make yet.
NOT_YET = ("readings_failed", "item_watch", "self_tests", "contact_gaps", "crank_contact_gaps", "contact_lost_at_s")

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
            "group_failures": sum(f["kind"] == "cut" and "left_out" in f for f in facts),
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
    key_on = bool(header.get("started_at_key_on"))
    end = recorded.last_t or start

    first = _vehicle_info(recorded.adapter(start), None)
    last = _vehicle_info(recorded.adapter(end, newest=True), (first or {}).get("manufacturer"))
    status_at = [f["t"] for f in facts if f["kind"] == "status"]
    # One look at the codes in the whole journal is the start-up read, however short the drive was.
    fresh = len(status_at) > 1 and end - status_at[-1] <= END_READ_S
    info, when, read_t = first, "start of recording (the truck stopped answering before the end)", status_at[:1]
    if last is not None and last.get("status") is not None and fresh:
        info, when, read_t = (_filled_in(last, first) if first else last), "end of recording", status_at[-1:]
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
    doc["cranking"] = battery.crank_from_trace(trace) if trace else None
    doc["drive"]["cranking_min_v"] = (doc["cranking"] or {}).get("cranking_min_v")
    checks.add_to_report(doc, data, speed_factor)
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
    return Drive(header, car, rows, doc, files)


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
    return build(journal.read(found), markers if isinstance(markers, list) else [])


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
