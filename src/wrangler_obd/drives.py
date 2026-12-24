"""One line per drive, so the same commute can be compared over weeks.

``drive_summary`` reduces a recording to the numbers worth tracking from
drive to drive: mpg, how long the engine took to warm up and how
much fuel went into that, idle quality and the fuel corrections at idle and
at cruise. ``recordings`` collects those lines from every saved recording.

Fuel figures come from the PCM's own fuel mass where a drive has it, else from the
air flow estimate (``mpg_from``: "pcm" or "estimate", see ``economy.py``). Compare
drives of the same kind with each other.
"""

from __future__ import annotations

import json
import os
import re
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Sequence

from . import battery, checks, economy, troubleshoot

Sample = tuple[float, Mapping[str, float]]

WARM_C = 80.0          #: "warmed up": the PCM's fuel and idle settle from here
STARTED_WARM_C = 70.0  #: a recording that starts above this missed the warm-up
L_PER_GALLON = 3.785411784
KM_PER_MILE = 1.609344
MIN_DRIVE_S = 120.0
#: A recording made in the app, or a drive from a Pi (" 2" when two began in the same minute). A key
#: on without a start is named "... no start" and stays out.
_RECORDING = re.compile(r" (monitor|drive)( \d+)?$")
MADE_IN_APP = re.compile(r" monitor( \d+)?$")
#: The same, and the key ons without a start.
ANY_RECORDING = re.compile(r"^\d{4}-\d\d-\d\d \d{4} .*\b(monitor|drive|no start)( \d+)?$")


def _litres(samples: Sequence[Sample], flows: Sequence[float | None]) -> float:
    total = 0.0
    for (t0, _), (t1, _), flow in zip(samples, samples[1:], flows):
        if 0 < t1 - t0 <= 30 and flow is not None:
            total += flow * (t1 - t0) / 3600.0
    return total


def _mean_trim(rows: Sequence[Mapping[str, float]], kind: str) -> float | None:
    vals = [r[f"{kind}_{b}"] for r in rows for b in ("b1", "b2") if f"{kind}_{b}" in r]
    return round(statistics.fmean(vals), 1) if vals else None


def drive_summary(samples: Sequence[Sample], speed_factor: float = 1.0) -> dict:
    """The numbers to compare between drives. Fields are None when the data is missing."""
    samples = list(samples)
    out: dict = {"duration_min": None, "miles": None, "mpg_est": None, "gallons_est": None, "mpg_from": None,
                 "start_coolant_f": None, "warmup_min": None, "warmup_gallons_est": None, "warmup_fuel_pct": None,
                 "idle_ltft": None, "cruise_ltft": None, "idle_rpm_stdev": None}
    out.update(checks.trend_numbers({}))
    if len(samples) < 2:
        return out
    out["duration_min"] = round((samples[-1][0] - samples[0][0]) / 60, 1)
    eco = economy.summarize(samples, speed_factor)
    if eco:
        out["miles"], out["mpg_est"] = eco.get("distance_miles"), eco.get("mpg")
        out["gallons_est"], out["mpg_from"] = eco.get("fuel_gallons"), eco.get("source")

    coolant = [(t, v["coolant_temp"]) for t, v in samples if "coolant_temp" in v]
    if coolant:
        start = coolant[0][1]
        out["start_coolant_f"] = round(start * 9 / 5 + 32)
        if start < STARTED_WARM_C:
            warm_at = next((t for t, c in coolant if c >= WARM_C), None)
            if warm_at is not None:
                # From the engine start, not from key on (the logger starts recording before the crank).
                t0 = next((t for t, v in samples if v.get("rpm", 0) >= 400), samples[0][0])
                out["warmup_min"] = round((warm_at - t0) / 60, 1)
                _, flows = economy.fuel_flows(samples)
                warm_l = _litres([s for s in samples if s[0] <= warm_at], flows)
                total_l = _litres(samples, flows)
                out["warmup_gallons_est"] = round(warm_l / L_PER_GALLON, 3)
                out["warmup_fuel_pct"] = round(100 * warm_l / total_l) if total_l > 0 else None

    rest = troubleshoot.rest_levels([v for _, v in samples])
    idle = [v for _, v in troubleshoot.settled_idle(samples, rest)]
    cruise = [v for _, v in troubleshoot.steady_cruise(samples, rest)]
    out["idle_ltft"], out["cruise_ltft"] = _mean_trim(idle, "ltft"), _mean_trim(cruise, "ltft")
    rpm = [v["rpm"] for v in idle if "rpm" in v]
    if len(rpm) >= 10:
        out["idle_rpm_stdev"] = round(statistics.pstdev(rpm), 1)
    doc = {"fuel_trims": checks.fuel_trims(samples), "coast_down": checks.coast_down(samples, speed_factor),
           "trans_temp_b010": checks.trans_temp(samples), "charging": battery.charging(samples)}
    out.update(checks.trend_numbers(doc))
    return out


def read_log(path: Path) -> list[Sample]:
    """Read a log.csv written by the monitor or the logger back into samples (metric)."""
    samples: list[Sample] = []
    with open(path, newline="", encoding="utf-8", errors="replace") as fh:
        reader = battery.csv_rows(fh)
        header = next(reader, None)
        if not header or header[:2] != ["timestamp", "elapsed_s"]:
            return []
        keys = [h.split(" (")[0] for h in header[2:]]
        for row in reader:
            try:
                t = float(row[1])
            except (IndexError, ValueError):
                continue
            values = {}
            for key, cell in zip(keys, row[2:]):
                if cell:
                    try:
                        values[key] = float(cell)
                    except ValueError:
                        pass
            samples.append((t, values))
    return samples


@dataclass
class Recording:
    folder: Path
    summary: dict   #: ``drive_summary``'s numbers
    report: dict    #: report.json, {} without one
    pi: dict        #: pi-drive.json, {} for a recording made in the app


def read_doc(path: Path) -> dict:
    """A saved JSON object, or {} when it is missing or damaged."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def recordings(data_dir: Path) -> list[Recording]:
    """Every saved recording with its numbers, oldest first.

    Uses the ``drive`` block saved in each report.json; older recordings
    without one are worked out from their log.csv once and cached.
    """
    data_dir = Path(data_dir)
    cache_file = data_dir / "history-cache.json"
    cache, changed, out = read_doc(cache_file), False, []
    for folder in sorted(p for p in data_dir.iterdir() if p.is_dir()) if data_dir.exists() else []:
        log = folder / "log.csv"
        if not log.exists() or not (_RECORDING.search(folder.name) or ANY_RECORDING.search(folder.name)):
            continue
        doc = read_doc(folder / "report.json")
        summary = doc.get("drive")
        if not isinstance(summary, dict):
            key = f"{folder.name}|{log.stat().st_mtime_ns}"
            if key not in cache:
                cache[key] = drive_summary(read_log(log))
                changed = True
            summary = cache[key]
        elif "running_avg_v" not in summary:
            # Saved before reports had the charging numbers: work them out from the log, once.
            key = f"charging|{folder.name}|{log.stat().st_mtime_ns}"
            if key not in cache:
                cache[key] = battery.charging_trend(battery.charging(read_log(log), doc.get("cranking")))
                changed = True
            summary = {**summary, **cache[key]}
        out.append(Recording(folder, summary, doc, read_doc(folder / "pi-drive.json")))
    if changed:
        tmp = cache_file.with_name(f"{cache_file.name}.{os.getpid()}.tmp")
        try:
            tmp.write_text(json.dumps(cache), encoding="utf-8")
            os.replace(tmp, cache_file)  # whole or not at all: the receiver and the app both write it
        except OSError:
            tmp.unlink(missing_ok=True)
    return out


def history(data_dir: Path, found: list[Recording] | None = None) -> list[dict]:
    """One line per drive worth comparing (two minutes or more), oldest first, for the app's charts."""
    out = []
    for rec in recordings(data_dir) if found is None else found:
        minutes, name = rec.summary.get("duration_min"), rec.folder.name
        if minutes is None or minutes * 60 < MIN_DRIVE_S or not _RECORDING.search(name):
            continue
        out.append({"folder": name, "when": name[:15], "notes": (rec.report.get("owner_notes") or "")[:120], **rec.summary})
    return out
