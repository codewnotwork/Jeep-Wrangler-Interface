"""What a car's data folder holds besides its drives: a table of all of them, a repair log, notes.

- ``all-drives.csv``: one row per recording (drives, key ons without a start, recordings made in
  the app), worked out from what each folder already holds. It is made again whenever a drive
  arrives or the app opens, so edits to it don't last.
- ``repair-log.csv``: what was done to the car and when. Rows are only ever added here; the file
  is the owner's to edit.
- ``drive-notes.txt`` in a drive's folder: the owner's notes on it. The report is left as it is.

Both tables start with a byte-order mark, so that Excel reads them as UTF-8.
"""

from __future__ import annotations

import csv
import io
import logging
import os
import re
import threading
from datetime import date, datetime
from pathlib import Path

from . import drives

ALL_DRIVES = "all-drives.csv"
REPAIR_LOG = "repair-log.csv"
DRIVE_NOTES = "drive-notes.txt"
MAX_TEXT = 2000
REPAIR_COLUMNS = ("date", "odometer_mi", "work_done", "entered_at")

log = logging.getLogger("wrangler-receiver")
_lock = threading.Lock()  #: one writer at a time in this program (the receiver and the app are two)

#: Column names, US units like the app's Drive history. A blank cell was not measured or not read;
#: "none" in a code column means the codes were read and there were none.
_FROM_SUMMARY = {
    "minutes": "duration_min", "miles": "miles", "mpg": "mpg_est", "mpg_from": "mpg_from", "gallons": "gallons_est",
    "start_coolant_f": "start_coolant_f", "warmup_min": "warmup_min", "warmup_fuel_pct": "warmup_fuel_pct",
    "idle_rpm_stdev": "idle_rpm_stdev", "idle_ltft_b1_pct": "idle_ltft_b1", "idle_ltft_b2_pct": "idle_ltft_b2",
    "idle_total_trim_b1_pct": "idle_total_b1", "idle_total_trim_b2_pct": "idle_total_b2",
    "cruise_ltft_b1_pct": "cruise_ltft_b1", "cruise_ltft_b2_pct": "cruise_ltft_b2",
    "cruise_total_trim_b1_pct": "cruise_total_b1", "cruise_total_trim_b2_pct": "cruise_total_b2",
    "coast_mph_per_s": "coast_mph_s", "trans_max_f": "trans_max_f",
    "resting_v": "resting_v", "cranking_min_v": "cranking_min_v", "crank_s": "crank_s",
    "charging_after_s": "charging_after_s", "running_avg_v": "running_avg_v", "running_min_v": "running_min_v",
    "below_13v_s": "below_13v_s",
}
COLUMNS = ("folder", "date", "time", "kind", *_FROM_SUMMARY, "no_start_lowest_v", "check_engine_light",
           "stored_codes", "pending_codes", "permanent_codes", "code_changes", "how_it_ended", "notes")


def _codes(found) -> str:
    if found is None:
        return ""
    return " ".join(str(c.get("code") if isinstance(c, dict) else c) for c in found) or "none"


def _row(rec: drives.Recording) -> dict:
    doc, pi, s = rec.report, rec.pi, dict(rec.summary)
    name = rec.folder.name
    no_start = "no start" in name
    cranking = doc.get("cranking") or {}
    s.setdefault("cranking_min_v", cranking.get("cranking_min_v"))
    s["crank_s"] = cranking.get("crank_s")
    if s.get("mpg_est") is not None and not s.get("mpg_from"):
        s["mpg_from"] = "estimate"  # saved before drives could use the PCM's fuel mass
    codes = doc.get("trouble_codes") or {}
    light = doc.get("check_engine_light_on")
    changes = (doc.get("code_checks") or {}).get("changes")
    return {
        "folder": name, "date": name[:10], "time": f"{name[11:13]}:{name[13:15]}",
        "kind": "no start" if no_start else "app recording" if drives.MADE_IN_APP.search(name) else "drive",
        **{column: s.get(key) for column, key in _FROM_SUMMARY.items()},
        "no_start_lowest_v": (doc.get("key_on_no_start") or {}).get("lowest_v"),
        "check_engine_light": None if light is None else "on" if light else "off",
        "stored_codes": _codes(codes.get("stored")), "pending_codes": _codes(codes.get("pending")),
        "permanent_codes": _codes(codes.get("permanent")),
        "code_changes": None if changes is None else len(changes),
        "how_it_ended": pi.get("end_reason"),
        "notes": " | ".join(t for t in (doc.get("owner_notes"), read_notes(rec.folder)) if t),
    }


def _cell(value) -> str:
    """One cell. Text goes on one line, and never starts like a formula (Excel would run it)."""
    if value is None:
        return ""
    if not isinstance(value, str):
        return str(value)
    text = " ".join(value.split())
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def _csv(rows) -> str:
    out = io.StringIO()
    csv.writer(out).writerows([_cell(v) for v in row] for row in rows)
    return out.getvalue()


def _replace(path: Path, data: bytes) -> None:
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


# -- all drives ------------------------------------------------------------------------------


def update_all_drives(data_dir: Path, found: "list[drives.Recording] | None" = None) -> bool:
    """Bring ``all-drives.csv`` up to date. False when it could not be written (open in Excel, say):
    the next time makes up for it. Never raises: the drives themselves matter more."""
    data_dir = Path(data_dir)
    path = data_dir / ALL_DRIVES
    try:
        with _lock:
            found = drives.recordings(data_dir) if found is None else found
            if not found:
                return False
            rows = [list(COLUMNS)]
            for rec in found:
                try:
                    row = _row(rec)
                except (AttributeError, TypeError, ValueError):  # a report from elsewhere, or damaged
                    log.warning("%s: its report can't be put in %s", rec.folder.name, ALL_DRIVES)
                    row = {"folder": rec.folder.name, "date": rec.folder.name[:10]}
                rows.append([row.get(c) for c in COLUMNS])
            data = b"\xef\xbb\xbf" + _csv(rows).encode("utf-8")
            old = path.read_bytes() if path.exists() else None
            if old is not None and not old.startswith((b"\xef\xbb\xbffolder,", b"folder,", b"folder;")):
                return False  # a file of the owner's own with that name
            if data != old:  # an unchanged file isn't touched, so nothing syncs or backs it up again
                _replace(path, data)
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("%s was not updated: %r", ALL_DRIVES, exc)
        return False


# -- notes on a drive --------------------------------------------------------------------------


def _drive_folder(data_dir: Path, name) -> Path:
    folder = Path(data_dir) / str(name)
    if not name or Path(str(name)).name != str(name) or not drives.ANY_RECORDING.search(str(name)) or not folder.is_dir():
        raise ValueError("There is no drive with that name.")
    return folder


def read_notes(folder: Path) -> str:
    try:
        return (Path(folder) / DRIVE_NOTES).read_text(encoding="utf-8-sig", errors="replace").strip()
    except OSError:
        return ""


def save_notes(data_dir: Path, name, text) -> str:
    """Keep the owner's notes on one drive, in a file beside its report."""
    folder = _drive_folder(data_dir, name)
    text = str(text or "").strip()[:MAX_TEXT]
    if text != read_notes(folder):
        try:
            _replace(folder / DRIVE_NOTES, (text + "\n" if text else "").encode("utf-8"))
        except OSError as exc:
            raise ValueError(f"The notes could not be saved: {exc}") from exc
    return text


# -- repairs -------------------------------------------------------------------------------------


def _read_table(path: Path) -> tuple[list[str], list[list[str]], str]:
    """(columns, rows, delimiter) of a table the owner may have saved again from Excel."""
    text = path.read_bytes().decode("utf-8-sig", errors="replace")
    first = text.split("\n", 1)[0]
    delimiter = ";" if first.count(";") > first.count(",") else ","
    rows = [r for r in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter) if any(c.strip() for c in r)]
    return ([c.strip() for c in rows[0]], rows[1:], delimiter) if rows else ([], [], delimiter)


def repairs(data_dir: Path) -> list[dict]:
    """The repair log as it stands, newest entry last."""
    try:
        columns, rows, _ = _read_table(Path(data_dir) / REPAIR_LOG)
    except (OSError, csv.Error):
        return []
    out = []
    for row in rows:
        entry = dict(zip(columns, row))
        out.append({c: re.sub(r"^'(?=[=+\-@])", "", entry.get(c) or "") for c in REPAIR_COLUMNS})
    return out


def add_repair(data_dir: Path, when, odometer, work) -> dict:
    """Add one line to the repair log. The lines already there are not touched."""
    work = " ".join(str(work or "").split())[:MAX_TEXT]
    if not work:
        raise ValueError("Write what was done.")
    try:
        when = date.fromisoformat(str(when or "").strip() or f"{date.today()}").isoformat()
    except ValueError:
        raise ValueError("The date should look like 2026-12-24.") from None
    miles = re.sub(r"[,\s]|mi(les)?\.?$", "", str("" if odometer is None else odometer).strip().lower())
    if miles and not re.fullmatch(r"\d{1,7}(\.\d+)?", miles):
        raise ValueError("The odometer should be a number of miles, or left empty.")
    entry = dict(zip(REPAIR_COLUMNS, (when, miles, work, f"{datetime.now():%Y-%m-%d %H:%M}")))
    path = Path(data_dir) / REPAIR_LOG
    try:
        with _lock:
            columns, delimiter, before = list(REPAIR_COLUMNS), ",", b""
            if path.exists() and path.stat().st_size:
                columns, _, delimiter = _read_table(path)
                if "work_done" not in columns:
                    raise ValueError(f"{REPAIR_LOG} has no work_done column any more, so nothing was added. "
                                     f"Its first line should be: {','.join(REPAIR_COLUMNS)}")
                with open(path, "rb") as fh:
                    fh.seek(-1, os.SEEK_END)
                    before = b"" if fh.read(1) in b"\r\n" else b"\r\n"
            else:
                before = b"\xef\xbb\xbf" + _csv([columns]).encode("utf-8")
            line = io.StringIO()
            csv.writer(line, delimiter=delimiter).writerow([_cell(entry.get(c)) for c in columns])
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "ab") as fh:
                fh.write(before + line.getvalue().encode("utf-8"))
    except PermissionError:
        raise ValueError(f"{REPAIR_LOG} is open in another program. Close it there and try again.") from None
    except (OSError, csv.Error) as exc:
        raise ValueError(f"The entry could not be saved: {exc}") from exc
    return entry
