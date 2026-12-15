"""Diagnostic report: everything a person or an LLM needs to assess the engine.

``build_report`` collects one-shot data (codes, freeze frame, readiness,
Mode 06 results, a snapshot of every PID) and, optionally, statistics from a
recorded log. ``to_markdown`` renders the same data for reading or pasting
into a chat. All numbers in the report are metric (SAE native units).
"""

from __future__ import annotations

import json
import statistics
from datetime import datetime, timezone
from typing import Iterable, Mapping

from . import __version__, alerts, extras, vehicles
from . import dtc as dtc_mod
from .elm327 import DtcReport, Elm327, ElmError
from .pids import PIDS

SCHEMA = "wrangler-obd-report/1"

#: Readings that barely change during a drive. They are in the snapshot but
#: left out of the recorded log so the fast-moving ones are sampled more often.
SLOW_PIDS = {"dist_mil_on", "warmups_since_clear", "dist_since_clear", "baro", "ambient_temp", "fuel_level"}

Sample = Mapping[str, float]


def _label(key: str) -> tuple[str, str]:
    """(name, unit) for a standard PID key or an ``x_`` manufacturer reading."""
    if key in PIDS:
        return PIDS[key].name, PIDS[key].unit
    for e in extras.active():
        if key == f"x_{e.key}":
            return e.name, e.unit
    return key, ""


def _round(value: float) -> float:
    return round(value, 2)


def _stats(values: list[float]) -> dict:
    return {"min": _round(min(values)), "mean": _round(statistics.fmean(values)), "max": _round(max(values))}


def summarize_log(samples: Iterable, duration_s: float | None = None) -> dict:
    """Reduce a recorded log to statistics, split by operating condition.

    ``samples`` are ``(seconds, values)`` pairs, or bare value dicts (then
    evenly spaced over ``duration_s`` is assumed). Segments: ``idle`` (warm,
    stopped, foot off the pedal, settled) and ``cruise`` (warm, 25 mph or
    more, foot on the pedal, not coasting). Fuel trims mean different things
    in each: a lean trim only at idle points to a vacuum leak, lean
    everywhere points to fuel delivery or the MAP sensor.
    """
    from . import troubleshoot

    items = list(samples)
    if items and not isinstance(items[0], tuple):
        step = (duration_s / len(items)) if duration_s else 0.5
        items = [(i * step, v) for i, v in enumerate(items)]
    rows = [v for _, v in items]
    summary: dict = {"samples": len(rows)}
    if duration_s is not None:
        summary["duration_s"] = _round(duration_s)
    if not rows:
        return summary

    def collect(part: list[Sample]) -> dict:
        out = {}
        for key in list(PIDS) + [f"x_{e.key}" for e in extras.active()]:
            vals = [r[key] for r in part if key in r]
            if vals:
                out[key] = _stats(vals)
        return out

    summary["overall"] = collect(rows)
    rest = troubleshoot.rest_levels(rows)
    idle = [v for _, v in troubleshoot.settled_idle(items, rest)]
    cruise = [v for _, v in troubleshoot.steady_cruise(items, rest)]
    trim_keys = ("stft_b1", "ltft_b1", "stft_b2", "ltft_b2", "rpm", "map", "maf", "engine_load")
    segments = {}
    for name, part in (("idle", idle), ("cruise", cruise)):
        if part:
            stats = collect(part)
            segments[name] = {"samples": len(part), **{k: stats[k] for k in trim_keys if k in stats}}
            if name == "idle" and len(part) >= 2 and "rpm" in stats:
                segments[name]["rpm"]["stdev"] = _round(statistics.pstdev(r["rpm"] for r in part if "rpm" in r))
    summary["segments"] = segments

    # Upstream O2 sensors should swing rich/lean constantly once warm.
    warm = [s for s in rows if s.get("coolant_temp", 0) >= 80]
    o2 = {}
    for key in ("o2_b1s1", "o2_b2s1"):
        vals = [s[key] for s in warm if key in s]
        if len(vals) >= 10:
            crossings = sum(1 for a, b in zip(vals, vals[1:]) if (a - 0.45) * (b - 0.45) < 0)
            o2[key] = {"min": _round(min(vals)), "max": _round(max(vals)), "crossings_of_0.45V": crossings}
    if o2:
        summary["o2_switching"] = o2

    notes = []
    if troubleshoot.catalyst_temps_estimated(rows):
        notes.append("Catalyst temperatures are identical on both banks, so they are the PCM's estimate, "
                     "not measured by a sensor.")
    if notes:
        summary["notes"] = notes

    findings: dict[tuple[str, str], alerts.Alert] = {}
    for s in rows:
        for alert in alerts.check(s):
            if alert.key.startswith("fuel_trim") or "overcharging" in alert.message:
                continue  # judged below on averages and sustained values, not single samples
            findings.setdefault((alert.key, alert.severity), alert)
    high = troubleshoot.sustained_volts(items)
    if high is not None:
        alert = alerts.high_volts_alert(high[0], high[1], sustained=True)
        if alert:
            findings[("module_voltage_high", alert.severity)] = alert
    for name, seg in segments.items():
        for bank in ("b1", "b2"):
            if f"ltft_{bank}" in seg:
                total = seg[f"ltft_{bank}"]["mean"] + seg.get(f"stft_{bank}", {"mean": 0})["mean"]
                alert = alerts.trim_alert(bank, total)
                if alert:
                    findings[(f"{alert.key}_{name}", alert.severity)] = alerts.Alert(
                        alert.severity, alert.key, f"At {name}: {alert.message}"
                    )
    summary["findings"] = [a.as_dict() for a in findings.values()]
    return summary


def _codes(codes: list[str]) -> list[dict]:
    return [{"code": c, "description": dtc_mod.describe(c)} for c in codes]


def read_vehicle(elm: Elm327, manufacturer: list | None = None) -> dict:
    """Ask the truck for everything that is read once: codes, readiness, Mode 06, snapshot.

    The most important items are read first, so if the connection drops
    part way through, what was read is kept. A failed item is left as None.
    A lost connection (``TransportError``) still stops it.
    """
    info: dict = {"read_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    steps = (
        ("status", elm.monitor_status), ("dtcs", elm.read_dtcs), ("tests", elm.test_results),
        ("frame", elm.freeze_frame), ("vin", elm.vin), ("fuel_system", elm.fuel_system_status),
        ("battery", elm.battery_voltage), ("snapshot", lambda: elm.read_pids(list(PIDS))),
    )
    for name, read in steps:
        try:
            info[name] = read()
        except ElmError:
            info[name] = None
    info["protocol"], info["adapter"] = elm.protocol, elm.version
    info["manufacturer"] = manufacturer if manufacturer is not None else extras.probe(elm)
    return info


def build_report(
    elm: Elm327,
    log_summary: dict | None = None,
    log_file: str | None = None,
    notes: str = "",
    idle_check: dict | None = None,
    fuel_economy: dict | None = None,
) -> dict:
    """Query the vehicle and assemble the report dictionary."""
    return assemble_report(read_vehicle(elm), log_summary, log_file, notes, idle_check, fuel_economy)


def assemble_report(
    info: dict,
    log_summary: dict | None = None,
    log_file: str | None = None,
    notes: str = "",
    idle_check: dict | None = None,
    fuel_economy: dict | None = None,
) -> dict:
    """Build the report from what ``read_vehicle`` returned (possibly earlier in the drive)."""
    status = info.get("status") or {}
    dtcs = info.get("dtcs") or DtcReport()
    frame = info.get("frame")
    snapshot = info.get("snapshot") or {}
    tests = info.get("tests") or []

    findings = [a.as_dict() for a in alerts.check({k: r.value for k, r in snapshot.items()})]
    for t in tests:
        if not t.passed:
            findings.append({
                "severity": "warning", "key": f"mode06_{t.mid:02X}_{t.tid:02X}",
                "message": f"On-board test failing: {t.monitor}, {t.test}",
            })
        elif t.mid >= 0xA1 and t.unit == "counts" and t.value > 0:
            findings.append({
                "severity": "warning", "key": f"misfire_{t.mid:02X}",
                "message": f"{t.monitor}: {t.value:.0f} misfire(s) counted ({t.test.lower()})",
            })
    incomplete = [m["name"] for m in status.get("monitors", []) if not m["complete"]]
    if log_summary:
        findings += [f for f in log_summary.get("findings", []) if f not in findings]

    report = {
        "schema": SCHEMA,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tool_version": __version__,
        "units": "metric (°C, km/h, kPa, g/s, km)",
        "vehicle": {
            "description": vehicles.current().description,
            "vin": info.get("vin"),
            "protocol": info.get("protocol") or None,
            "adapter": info.get("adapter") or None,
            "battery_voltage_at_port": info.get("battery"),
        },
        "vehicle_data_read_at": info.get("read_at"),
        "owner_notes": notes,
        "check_engine_light_on": dtcs.mil_on,
        "trouble_codes": {
            "stored": _codes(dtcs.stored),
            "pending": _codes(dtcs.pending),
            "permanent": _codes(dtcs.permanent),
        },
        "freeze_frame": None if frame is None else {
            "code": frame.dtc,
            "description": dtc_mod.describe(frame.dtc),
            "values": {k: {"value": _round(r.value), "unit": r.unit, "name": r.pid.name} for k, r in frame.readings.items()},
        },
        "readiness": {
            "monitors": status.get("monitors", []),
            "incomplete": incomplete,
            "ready_for_emissions_test": not incomplete if status else None,
        },
        "fuel_system_status": info.get("fuel_system"),
        "snapshot": {k: {"value": _round(r.value), "unit": r.unit, "name": r.pid.name} for k, r in snapshot.items()},
        "manufacturer_readings": info.get("manufacturer") or [],
        "onboard_tests": [t.as_dict() for t in tests],
        "findings": findings,
    }
    if fuel_economy is not None:
        report["fuel_economy"] = fuel_economy
    if idle_check is not None:
        report["idle_check"] = {"file": log_file, **idle_check}
    if log_summary is not None:
        report["log"] = {"file": log_file, **{k: v for k, v in log_summary.items() if k != "findings"}}
    return report


def offline_report(log_summary: dict, log_file: str, notes: str = "", fuel_economy: dict | None = None) -> dict:
    """A report built from a recording alone, for when the truck can no longer be asked."""
    doc = {
        "schema": SCHEMA,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tool_version": __version__,
        "units": "metric (°C, km/h, kPa, g/s, km)",
        "vehicle": {"description": vehicles.current().description, "vin": None, "protocol": "not read (connection lost before saving)",
                    "adapter": None, "battery_voltage_at_port": None},
        "owner_notes": notes,
        "check_engine_light_on": None,
        "trouble_codes": {"stored": [], "pending": [], "permanent": []},
        "freeze_frame": None,
        "readiness": {"monitors": [], "incomplete": [], "ready_for_emissions_test": None},
        "fuel_system_status": None,
        "snapshot": {},
        "manufacturer_readings": [],
        "onboard_tests": [],
        "findings": list(log_summary.get("findings", [])),
        "log": {"file": log_file, **{k: v for k, v in log_summary.items() if k != "findings"}},
    }
    if fuel_economy is not None:
        doc["fuel_economy"] = fuel_economy
    return doc


COMPARE_KEYS = (
    "rpm", "speed", "coolant_temp", "stft_b1", "ltft_b1", "stft_b2", "ltft_b2", "map", "engine_load",
    "timing_advance", "module_voltage", "x_trans_temp",
)


def segments_between(samples: list, markers: list[dict], speed_factor: float = 1.0) -> list[dict]:
    """Split a recording at its markers and average the key readings in each part.

    This is the before/after comparison: drop a marker when something is
    changed, and the parts either side of it can be compared directly.
    """
    if not samples or not markers:
        return []
    edges = [samples[0][0]] + [m["t"] for m in markers] + [samples[-1][0] + 0.001]
    names = ["Start"] + [m["text"] for m in markers]
    out = []
    for name, lo, hi in zip(names, edges, edges[1:]):
        part = [(t, v) for t, v in samples if lo <= t < hi]
        if len(part) < 2:
            continue
        means = {}
        for key in COMPARE_KEYS:
            vals = [v[key] for _, v in part if key in v]
            if vals:
                means[key] = _round(statistics.fmean(vals))
        mpg = economy_summary(part, speed_factor)
        out.append({
            "after_marker": name, "from_s": round(lo, 1), "to_s": round(hi, 1), "samples": len(part),
            "means": means, "mpg": mpg["mpg"] if mpg else None,
        })
    return out


def economy_summary(part: list, speed_factor: float = 1.0) -> dict | None:
    from . import economy

    return economy.summarize(part, speed_factor)


def to_json(report: dict) -> str:
    return json.dumps(report, indent=2, ensure_ascii=False) + "\n"


LLM_PROMPT = (
    "You are helping diagnose this vehicle. Using the data below, list the most likely "
    "problems in order of likelihood, the evidence for each, what to check or test next, "
    "and anything that looks healthy and can be ruled out. Say what extra data would help."
)


def _drive_markdown(d: dict, crank: dict | None) -> list[str]:
    out = ["## Warm-up and battery", ""]
    if d.get("start_coolant_f") is not None:
        out.append(f"- Coolant at the start: {d['start_coolant_f']} °F")
    if d.get("warmup_min") is not None:
        pct = f", {d['warmup_fuel_pct']}% of this drive's fuel" if d.get("warmup_fuel_pct") is not None else ""
        out.append(f"- Time to full temperature (176 °F): {d['warmup_min']} min, using about "
                   f"{d['warmup_gallons_est']} gal (estimate){pct}. A cold engine runs richer "
                   "until it is warm, so short trips cost more per mile.")
    elif d.get("start_coolant_f") is not None and d["start_coolant_f"] >= 158:
        out.append("- The engine was already warm when recording started, so there was no warm-up to measure.")
    elif d.get("start_coolant_f") is not None:
        out.append("- The engine did not reach full temperature during this recording.")
    if d.get("idle_ltft") is not None or d.get("cruise_ltft") is not None:
        out.append(f"- Long-term fuel correction: {d.get('idle_ltft')}% at idle, {d.get('cruise_ltft')}% at steady "
                   "cruise (average of both banks; positive means the PCM is adding fuel).")
    if d.get("idle_rpm_stdev") is not None:
        out.append(f"- Idle steadiness: rpm varied by {d['idle_rpm_stdev']} (standard deviation) at settled idle.")
    if crank:
        rest = f"resting {crank['resting_v']} V, " if crank.get("resting_v") is not None else ""
        out.append(f"- Battery at engine start: {rest}lowest {crank['cranking_min_v']} V while cranking "
                   f"for {crank['crank_s']} s. {crank['verdict']}")
    else:
        out.append("- Battery cranking check: not measured (start the recording with the key on and the engine "
                   "off, then start the engine, to record it).")
    return out


def to_markdown(report: dict) -> str:
    """Render the report as Markdown, readable by a person and compact enough for an LLM."""
    v = report["vehicle"]
    out = [
        "# Diagnostic report",
        "",
        f"> {LLM_PROMPT}",
        "",
        f"- Vehicle: {v['description']}",
        f"- VIN: {v['vin'] or 'not reported'}",
        f"- Generated: {report['generated_at']} (wrangler-obd {report['tool_version']})",
        f"- Protocol: {v['protocol']}",
        f"- Units: {report['units']}",
    ]
    if report.get("vehicle_data_read_at"):
        out.append(f"- Codes, readiness and on-board tests read at: {report['vehicle_data_read_at']}")
    tires = report.get("tire_correction")
    if tires:
        out.append(f"- Tire size correction: speed and distance multiplied by {tires['speed_factor']} "
                   f"({tires['tire_in']} in tires, truck set for {tires['pcm_tire_in']} in). "
                   "Speeds in the log tables and log.csv are as the PCM reports them.")
    if v["battery_voltage_at_port"] is not None:
        out.append(f"- Battery voltage at OBD port: {v['battery_voltage_at_port']:.1f} V")
    if report["fuel_system_status"]:
        out.append(f"- Fuel system: {report['fuel_system_status']}")
    if report["owner_notes"]:
        out += ["", "## Owner's notes", "", report["owner_notes"]]

    causes = report.get("likely_causes")
    if causes is not None:
        out += ["", "## Likely causes (automatic pattern check)", ""]
        cov = causes.get("coverage", {})
        out.append(f"Based on {cov.get('warm_idle_s', 0)} s of warm idle and {cov.get('cruise_s', 0)} s of steady cruise. "
                   "These are leads to confirm, not a diagnosis.")
        if not causes["causes"]:
            out += ["", "No fault patterns matched."]
        for c in causes["causes"]:
            out += ["", f"### {c['title']} (score {c['score']}/100)", ""]
            out += [f"- {e}" for e in c["evidence"]]
            out.append(f"- Next check: {c['next_check']}")
        out += [""] + [f"_{n}_" for n in causes.get("notes", [])]

    if report.get("segments_between_markers"):
        segs = report["segments_between_markers"]
        keys = [k for k in COMPARE_KEYS if any(k in s["means"] for s in segs)]
        out += ["", "## Before and after each marker", "",
                "Average of each reading in the part of the recording that follows each marker.", ""]
        head = ["Part", "Seconds", "mpg"] + ["{} ({})".format(*_label(k)) for k in keys]
        rows = [[s["after_marker"], round(s["to_s"] - s["from_s"]), s["mpg"] if s["mpg"] is not None else ""]
                + [s["means"].get(k, "") for k in keys] for s in segs]
        out += _table(head, rows)

    out += ["", "## Findings", ""]
    if report["findings"]:
        out += [f"- **{f['severity']}**: {f['message']}" for f in report["findings"]]
    else:
        out.append("Nothing flagged automatically.")

    if report.get("idle_check"):
        from . import idle

        out += [""] + idle.to_markdown(report["idle_check"])

    if report.get("fuel_economy"):
        from . import economy

        out += [""] + economy.to_markdown(report["fuel_economy"])

    if report.get("drive") or report.get("cranking"):
        out += [""] + _drive_markdown(report.get("drive") or {}, report.get("cranking"))

    from . import checks

    out += checks.to_markdown(report)

    mil = report["check_engine_light_on"]
    out += ["", "## Trouble codes", "", f"Check engine light: {'unknown' if mil is None else 'ON' if mil else 'off'}", ""]
    for label in ("stored", "pending", "permanent"):
        codes = report["trouble_codes"][label]
        out.append(f"- {label.capitalize()}: " + ("none" if not codes else ""))
        out += [f"  - {c['code']}: {c['description']}" for c in codes]

    out += ["", "## Freeze frame", ""]
    frame = report["freeze_frame"]
    if frame:
        out += [f"Conditions when {frame['code']} ({frame['description']}) set:", ""]
        out += _table(["Reading", "Value"], [[x["name"], f"{x['value']} {x['unit']}"] for x in frame["values"].values()])
    else:
        out.append("No freeze frame stored.")

    out += ["", "## Readiness monitors", ""]
    monitors = report["readiness"]["monitors"]
    if monitors:
        out += [f"- {m['name']}: {'complete' if m['complete'] else 'NOT complete'}" for m in monitors]
    else:
        out.append("Not reported.")

    out += ["", "## On-board test results (Mode 06)", ""]
    tests = report["onboard_tests"]
    if tests:
        out += ["The PCM's own pass/fail tests. Chrysler does not publish what its numbered tests measure, "
                "so \"near the limit\" on those is a hint to watch, not a fault: a test only fails outside "
                "its limits.", ""]
        groups: dict[str, list[dict]] = {}
        for t in tests:
            groups.setdefault(t["monitor"], []).append(t)
        for monitor, items in groups.items():
            out += [f"**{monitor}**" + (f": {items[0]['checks']}" if items[0].get("checks") else "")]
            out += [f"- {t['test']}: {t.get('verdict') or ('pass' if t['passed'] else 'FAIL')}" for t in items]
            out.append("")
    else:
        out.append("None reported (they reset when codes are cleared).")

    out += ["", "## Snapshot of live data", ""]
    if report.get("snapshot_source"):
        out += [f"From the {report['snapshot_source']} (the truck could not be asked at the end).", ""]
    out += _table(["Reading", "Value"], [[x["name"], f"{x['value']} {x['unit']}"] for x in report["snapshot"].values()])

    if report.get("not_reported"):
        out += ["", "## Listed but not reported", "",
                "The truck says it supports these, but answered with \"no data\" or nothing during the "
                "recording. Treat them as unavailable, not as zero.", ""]
        out += [f"- {x['name']}" for x in report["not_reported"]]

    if report.get("manufacturer_readings"):
        out += ["", "## Manufacturer readings", "",
                "From Chrysler-specific requests. Unconfirmed ones have not been checked against the truck "
                "by an independent measurement, so treat them with caution.", ""]
        out += _table(["Reading", "Value", "Request", "Confirmed"], [
            [x["name"], f"{x['value']} {x['unit']}", x["request"], "yes" if x["confirmed"] else "no"]
            for x in report["manufacturer_readings"]
        ])

    log = report.get("log")
    if log and log.get("samples"):
        out += ["", "## Recorded log", "", f"{log['samples']} samples"
                + (f" over {log['duration_s']:.0f} s" if "duration_s" in log else "")
                + (f", raw data in `{log['file']}`." if log.get("file") else ".")]
        out += [f"_{n}_" for n in log.get("notes", [])]
        for name, title in (("idle", "Warm, settled idle"), ("cruise", "Steady warm cruise (not coasting)")):
            seg = log.get("segments", {}).get(name)
            if seg:
                out += ["", f"### {title} ({seg['samples']} samples)", ""]
                out += _stat_table({k: s for k, s in seg.items() if k != "samples"})
                if "stdev" in seg.get("rpm", {}):
                    out += ["", f"Idle speed standard deviation: {seg['rpm']['stdev']} rpm."]
        if log.get("o2_switching"):
            out += ["", "### Upstream O2 sensor switching (warm)", ""]
            rows = [[PIDS[k].name, s["min"], s["max"], s["crossings_of_0.45V"]] for k, s in log["o2_switching"].items()]
            out += _table(["Sensor", "Min V", "Max V", "Crossings of 0.45 V"], rows)
        out += ["", "### Whole log", ""]
        out += _stat_table(log.get("overall", {}))
    return "\n".join(out) + "\n"


def _stat_table(stats: Mapping[str, Mapping[str, float]]) -> list[str]:
    rows = [["{} ({})".format(*_label(k)), s["min"], s["mean"], s["max"]] for k, s in stats.items()]
    return _table(["Reading", "Min", "Mean", "Max"], rows)


def _table(head: list[str], rows: list[list]) -> list[str]:
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return lines
