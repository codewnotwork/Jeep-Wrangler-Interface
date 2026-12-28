"""Diagnostic report: everything a person or an LLM needs to assess the engine.

``build_report`` collects one-shot data (codes, freeze frame, readiness,
Mode 06 results, a snapshot of every PID) and, optionally, statistics from a
recorded log. ``to_markdown`` renders the same data for reading or pasting
into a chat. All numbers in the report are metric (SAE native units).

The report collects and tidies; it does not judge. There are no alerts, scores,
likely causes or "this looks bad" sentences in it: the diagnostic LLM that reads
the report does all of that. The only pass/fail in it is the PCM's own (Mode 06,
readiness, the check engine light).
"""

from __future__ import annotations

import json
import statistics
import time
from datetime import datetime, timezone
from typing import Callable, Iterable, Mapping

from . import __version__, extras, vehicles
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
    more, foot on the pedal, not coasting).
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
        for key in [k for k in PIDS if k != "fuel_status"] + [f"x_{e.key}" for e in extras.active()]:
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
        notes.append("Catalyst temperature bank 1 and bank 2 were within 1 °C of each other in at least 95% "
                     "of the samples.")
    if notes:
        summary["notes"] = notes

    high = troubleshoot.sustained_volts(items)
    if high is not None:
        # Highest rolling-median charging voltage with the engine running, and the air temperature then.
        summary["sustained_volts"] = {"volts": _round(high[0]),
                                      "air_temp_c": None if high[1] is None else _round(high[1])}
    return summary


def frame_dict(frame) -> dict | None:
    """A freeze frame as the report stores it."""
    if frame is None:
        return None
    return {
        "code": frame.dtc,
        "description": dtc_mod.describe(frame.dtc),
        "values": {k: {"value": _round(r.value), "unit": r.unit, "name": r.pid.name} for k, r in frame.readings.items()},
    }


def _codes(codes: list[str] | None) -> list[dict] | None:
    """None stays None: that list was not read, which is not the same as no codes."""
    return None if codes is None else [{"code": c, "description": dtc_mod.describe(c)} for c in codes]


SIMULATED = ("SIMULATED DATA. Every number here was made up by this program's simulator. "
             "It is not a reading from the car and says nothing about it.")


def data_source(elm: Elm327) -> str:
    """"simulator" when the adapter is this program's own simulator, otherwise "vehicle"."""
    return "simulator" if getattr(elm.transport, "simulated", False) else "vehicle"


def read_vehicle(elm: Elm327, manufacturer: list | None = None, ask: "Callable[[Callable], object] | None" = None) -> dict:
    """Ask the truck for everything that is read once: codes, readiness, Mode 06, snapshot.

    The most important items are read first, so if the connection drops
    part way through, what was read is kept. A failed item is left as None and named
    in ``not_read``.
    A lost connection (``TransportError``) still stops it. ``ask`` makes each
    read (default: just call it); the logger watches the battery voltage there
    at key on, and asks again when the start of the engine interrupts a read.
    """
    info: dict = {"read_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "not_read": []}
    steps = (
        ("status", elm.monitor_status), ("stored", elm.stored_dtcs), ("pending", elm.pending_dtcs),
        ("permanent", elm.permanent_dtcs), ("tests", elm.test_results),
        ("frame", elm.freeze_frame), ("vin", elm.vin), ("fuel_system", elm.fuel_system_status),
        ("battery", elm.battery_voltage), ("snapshot", lambda: elm.read_pids(list(PIDS))),
    )
    for name, read in steps:
        try:
            info[name] = read() if ask is None else ask(read)
        except ElmError:
            info[name] = None
            info["not_read"].append(name)
    info["dtcs"] = DtcReport(info.pop("stored"), info.pop("pending"), info.pop("permanent"),
                             mil_on=(info["status"] or {}).get("mil_on"))
    info["protocol"], info["adapter"] = elm.protocol, elm.version
    info["data_source"] = data_source(elm)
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

    incomplete = [m["name"] for m in status.get("monitors", []) if not m["complete"]]

    report = {
        "schema": SCHEMA,
        "data_source": info.get("data_source"),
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
        "freeze_frame": frame_dict(frame),
        "freeze_frame_read": "frame" not in info.get("not_read", ()),
        "readiness": {
            "monitors": status.get("monitors", []),
            "incomplete": incomplete,
            "ready_for_emissions_test": not incomplete if status else None,
        },
        "fuel_system_status": info.get("fuel_system"),
        "snapshot": {k: {"value": _round(r.value), "unit": r.unit, "name": r.pid.name} for k, r in snapshot.items()},
        "manufacturer_readings": info.get("manufacturer") or [],
        "onboard_tests": [t.as_dict() for t in tests],
    }
    if fuel_economy is not None:
        report["fuel_economy"] = fuel_economy
    if idle_check is not None:
        report["idle_check"] = {"file": log_file, **idle_check}
    if log_summary is not None:
        report["log"] = {"file": log_file, **log_summary}
    return report


def offline_report(log_summary: dict, log_file: str, notes: str = "", fuel_economy: dict | None = None) -> dict:
    """A report built from a recording alone, for when the truck can no longer be asked."""
    doc = {
        "schema": SCHEMA,
        "data_source": None,  # not known from the log alone; a caller that still has the adapter fills it in
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tool_version": __version__,
        "units": "metric (°C, km/h, kPa, g/s, km)",
        "vehicle": {"description": vehicles.current().description, "vin": None, "protocol": "not read (connection lost before saving)",
                    "adapter": None, "battery_voltage_at_port": None},
        "owner_notes": notes,
        "check_engine_light_on": None,
        "trouble_codes": {"stored": None, "pending": None, "permanent": None},
        "freeze_frame": None,
        "freeze_frame_read": False,
        "readiness": {"monitors": [], "incomplete": [], "ready_for_emissions_test": None},
        "fuel_system_status": None,
        "snapshot": {},
        "manufacturer_readings": [],
        "onboard_tests": [],
        "log": {"file": log_file, **log_summary},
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


def self_test_reading(elm: Elm327, t: float) -> dict | None:
    """The PCM's own test results (Mode 06, misfire counts included) and readiness, read during a drive.

    None when it answered neither."""
    started = time.monotonic()
    status, tests = elm.monitor_status(), elm.test_results()
    if status is None and not tests:
        return None
    return {"t": round(t, 1), "read_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "took_s": round(time.monotonic() - started, 1),
            "monitors": (status or {}).get("monitors", []), "onboard_tests": [x.as_dict() for x in tests]}


def add_self_tests(doc: dict, readings: list[dict], every_s: float, start: dict | None = None,
                   end_read: bool = False) -> None:
    """Put the self-test readings taken during the drive in the report.

    ``start`` is what ``read_vehicle`` returned at the start. ``end_read``: the document already
    holds results read at the end of the drive; otherwise the newest reading takes their place
    (the start-of-drive results would hide a misfire counted since)."""
    points = [{"label": "start", "tests": [x.as_dict() for x in (start or {}).get("tests") or []]}]
    points += [{"label": f"{r['t'] / 60:.1f} min", "tests": r["onboard_tests"]} for r in readings]
    if end_read:
        points.append({"label": "end", "tests": doc["onboard_tests"]})
    points = [p for p in points if p["tests"]]
    rows: dict[tuple, dict] = {}
    for p in points:
        for x in p["tests"]:
            row = rows.setdefault((x["mid"], x["tid"]), {"monitor": x["monitor"], "test": x["test"],
                                                         "mid": x["mid"], "tid": x["tid"], "unit": x["unit"], "values": {}})
            row["values"][p["label"]] = x["value"]
    doc["self_tests"] = {
        "every_s": every_s, "read_at": [p["label"] for p in points],
        "readings": [{"t": r["t"], "took_s": r["took_s"],
                      "incomplete": [m["name"] for m in r["monitors"] if not m["complete"]]} for r in readings],
        "changed": [r for r in rows.values() if len(set(r["values"].values())) > 1],
    }
    if readings and not end_read:
        last = readings[-1]
        if last["onboard_tests"]:
            doc["onboard_tests"] = last["onboard_tests"]
        if last["monitors"]:
            incomplete = [m["name"] for m in last["monitors"] if not m["complete"]]
            doc["readiness"] = {"monitors": last["monitors"], "incomplete": incomplete,
                                "ready_for_emissions_test": not incomplete}
        doc["self_tests"]["results_from"] = f"{last['read_at']} ({last['t'] / 60:.1f} min into the recording)"


def _self_tests_markdown(s: dict) -> list[str]:
    out = [f"Read again about every {s['every_s'] / 60:.0f} minutes during the recording "
           f"({len(s['readings'])} times).", ""]
    if s["changed"]:
        out += ["Results that changed during the recording:", ""]
        out += _table(["Test"] + [x.capitalize() for x in s["read_at"]],
                      [[f"{r['monitor']}: {r['test']} ({r['unit']})"] + [r["values"].get(x, "") for x in s["read_at"]]
                       for r in s["changed"]])
    else:
        out.append("No result changed during the recording.")
    return out + [""]


LLM_PROMPT = (
    "You are helping diagnose this vehicle. Using the data below, list the most likely "
    "problems in order of likelihood, the evidence for each, what to check or test next, "
    "and anything that looks healthy and can be ruled out. Say what extra data would help."
)


def _crank_length(attempt: dict) -> str:
    if attempt["crank_s"] is not None:
        return f"{attempt['crank_s']} s"
    if attempt.get("crank_s_at_most") is not None:
        return f"at most {attempt['crank_s_at_most']} s"
    return "an unknown time"


def _drive_markdown(d: dict, crank: dict | None) -> list[str]:
    out = ["## Warm-up and battery", ""]
    if d.get("start_coolant_f") is not None:
        out.append(f"- Coolant at the start: {d['start_coolant_f']} °F")
    if d.get("warmup_min") is not None:
        pct = f", {d['warmup_fuel_pct']}% of this drive's fuel" if d.get("warmup_fuel_pct") is not None else ""
        out.append(f"- Time to full temperature (176 °F): {d['warmup_min']} min, using about "
                   f"{d['warmup_gallons_est']} gal (estimate){pct}.")
    elif d.get("start_coolant_f") is not None and d["start_coolant_f"] >= 158:
        out.append("- The engine was already at 158 °F or more when recording started: no warm-up measured.")
    elif d.get("start_coolant_f") is not None:
        out.append("- The engine did not reach full temperature during this recording.")
    if d.get("idle_ltft") is not None or d.get("cruise_ltft") is not None:
        out.append(f"- Long-term fuel correction: {d.get('idle_ltft')}% at idle, {d.get('cruise_ltft')}% at steady "
                   "cruise (average of both banks; positive means the PCM is adding fuel).")
    if d.get("idle_rpm_stdev") is not None:
        out.append(f"- Idle steadiness: rpm varied by {d['idle_rpm_stdev']} (standard deviation) at settled idle.")
    if crank:
        rest = f"resting {crank['resting_v']} V, " if crank.get("resting_v") is not None else ""
        low = ("lowest not read (no answer during the dip)" if crank.get("cranking_min_v") is None
               else f"lowest {crank['cranking_min_v']} V")
        lost = (f" Lost contact during the crank for {crank['lost_contact_s']} s."
                if crank.get("lost_contact_s") else "")
        early = (" The engine was cranked while the codes were still being read, so the voltage was read only "
                 "now and then." if crank.get("before_ready") else "")
        out.append(f"- Battery at engine start: {rest}{low} while cranking for {_crank_length(crank)}.{lost}{early}")
        if crank.get("attempts"):
            again = any(a.get("after_running") for a in crank["attempts"])
            out += ["", "Every attempt to start" + (" (\"again\": after the engine had run and stopped)" if again else "")
                    + ":", ""] + _table(
                ["Seconds in", "Voltage before", "Lowest V", "Seconds long", "Started"],
                [[f"{a['at_s']}{' (again)' if a.get('after_running') else ''}",
                  *("not read" if a[k] is None else a[k] for k in ("resting_v", "cranking_min_v")),
                  _crank_length(a).removesuffix(" s"), "yes" if a["started"] else "no"] for a in crank["attempts"]])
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
        *([f"> **{SIMULATED}**", ""] if report.get("data_source") == "simulator" else []),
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
    if (report.get("self_tests") or {}).get("results_from"):
        out.append(f"- Readiness and on-board tests below were read later: {report['self_tests']['results_from']}")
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

    if report.get("key_on_no_start"):
        from . import battery

        out += [""] + battery.no_start_markdown(report["key_on_no_start"])

    if report.get("segments_between_markers"):
        segs = report["segments_between_markers"]
        keys = [k for k in COMPARE_KEYS if any(k in s["means"] for s in segs)]
        out += ["", "## Before and after each marker", "",
                "Average of each reading in the part of the recording that follows each marker.", ""]
        head = ["Part", "Seconds", "mpg"] + ["{} ({})".format(*_label(k)) for k in keys]
        rows = [[s["after_marker"], round(s["to_s"] - s["from_s"]), s["mpg"] if s["mpg"] is not None else ""]
                + [s["means"].get(k, "") for k in keys] for s in segs]
        out += _table(head, rows)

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
        out.append(f"- {label.capitalize()}: " + codes_text(codes))
        out += [f"  - {c['code']}: {c['description']}" for c in codes or []]

    code_checks = report.get("code_checks")
    if code_checks:
        out += ["", f"Checked every {code_checks['every_s']:.0f} s during the recording ({code_checks['checks']} checks)."]
        for e in code_checks.get("changes", []):
            b = e["before"]
            line = (f"- At {e['t']} s: check engine light {'ON' if e['mil_on'] else 'off'} (was "
                    f"{'ON' if b['mil_on'] else 'off'}), stored code count {e['dtc_count']} (was {b['dtc_count']}), "
                    f"pending before {_code_list(b['pending'])}.")
            codes = e.get("codes")
            if codes:
                when = f" (read at {e['codes_read_at_s']} s)" if e.get("codes_read_at_s") else ""
                line += f" Now{when}: " + "; ".join(f"{k} {_code_list(v)}" for k, v in codes.items()) + "."
            if e.get("read_error"):
                line += f" The codes could not all be read then ({e['read_error']})."
            if e.get("freeze_frame"):
                line += f" Freeze frame for {e['freeze_frame']['code']}: " + ", ".join(
                    f"{x['name']} {x['value']} {x['unit']}" for x in e["freeze_frame"]["values"].values()) + "."
            out.append(line)
        if not code_checks.get("changes"):
            out.append("No change in the check engine light, code count or pending codes.")

    if report.get("contact_gaps") or report.get("contact_lost_at_s") is not None or report.get("readings_failed"):
        out += _contact_markdown(report)

    out += ["", "## Freeze frame", ""]
    frame = report["freeze_frame"]
    if frame:
        out += [f"Conditions when {frame['code']} ({frame['description']}) set:", ""]
        out += _table(["Reading", "Value"], [[x["name"], f"{x['value']} {x['unit']}"] for x in frame["values"].values()])
    else:
        out.append("Not read (no answer)." if report.get("freeze_frame_read") is False else "No freeze frame stored.")

    out += ["", "## Readiness monitors", ""]
    monitors = report["readiness"]["monitors"]
    if monitors:
        out += [f"- {m['name']}: {'complete' if m['complete'] else 'NOT complete'}" for m in monitors]
    else:
        out.append("Not reported.")

    out += ["", "## On-board test results (Mode 06)", ""]
    tests = report["onboard_tests"]
    if report.get("self_tests"):
        out += _self_tests_markdown(report["self_tests"])
    if tests:
        out += ["The PCM's own tests, with its own pass/fail. \"Limit used\" is how far the value has gone "
                "toward the limit that applies (0% far from it, 100% at it). Chrysler does not publish what its "
                "numbered tests (TID 80 and up) measure.", ""]
        groups: dict[str, list[dict]] = {}
        for t in tests:
            groups.setdefault(t["monitor"], []).append(t)
        for monitor, items in groups.items():
            out += [f"**{monitor}**" + (f": {items[0]['checks']}" if items[0].get("checks") else "")]
            out += [f"- {t['test']}: {t.get('result') or ('pass' if t['passed'] else 'FAIL')}" for t in items]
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
                "From Chrysler-specific requests. \"Confirmed\" means the reading has been checked against an "
                "independent measurement on this truck.", ""]
        out += _table(["Reading", "Value", "Request", "Confirmed"], [
            [x["name"], f"{x['value']} {x['unit']}", x["request"], "yes" if x["confirmed"] else "no"]
            for x in report["manufacturer_readings"]
        ])

    log = report.get("log")
    if log and log.get("samples"):
        out += ["", "## Recorded log", "", f"{log['samples']} samples"
                + (f" over {log['duration_s']:.0f} s" if "duration_s" in log else "")
                + (f", raw data in `{log['file']}`." if log.get("file") else ".")]
        out += _sampling_markdown(report.get("sampling"))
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


def _sampling_markdown(s: dict | None) -> list[str]:
    if not s:
        return []
    n = s["readings_per_request"]
    out = [f"Standard readings were asked for {'one at a time' if n == 1 else f'up to {n} per request'}"
           f"{' (' + s['why'] + ')' if s.get('why') else ''}."]
    if s.get("rows_per_s") is not None:
        out[0] += f" {s['rows_per_s']} rows per second on average"
        if s.get("median_row_s_running") is not None:
            out[0] += f", one every {s['median_row_s_running']} s (median) with the engine running"
        out[0] += "."
    return out


def codes_text(codes: list | None) -> str:
    return "not read (no answer)" if codes is None else "" if codes else "none"


def _code_list(codes: list[str] | None) -> str:
    return "not read" if codes is None else ", ".join(codes) or "none"


def _contact_markdown(report: dict) -> list[str]:
    out = ["", "## Gaps in contact", ""]
    if report.get("contact_gaps"):
        out += ["The truck or the adapter did not answer; the recording carried on after.", ""]
        out += _table(["From (s)", "To (s)"], [[g["from_s"], g["to_s"]] for g in report["contact_gaps"]])
        out.append("")
    if report.get("contact_lost_at_s") is not None:
        out += [f"No more answers from {report['contact_lost_at_s']} s on: the recording ends there "
                "(a key off looks like this too).", ""]
    if report.get("readings_failed"):
        out += ["Requests that failed while the truck still answered others. After a few failures in a row one is "
                "left alone for a while and then tried again:", ""]
        out += _table(["Request", "Failures", "First at (s)", "Last at (s)", "Last error"], [
            [r["name"], r["failures"], r["first_s"], r["last_s"], r["error"]] for r in report["readings_failed"]])
    return out


def _stat_table(stats: Mapping[str, Mapping[str, float]]) -> list[str]:
    rows = [["{} ({})".format(*_label(k)), s["min"], s["mean"], s["max"]] for k, s in stats.items()]
    return _table(["Reading", "Min", "Mean", "Max"], rows)


def _table(head: list[str], rows: list[list]) -> list[str]:
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return lines
