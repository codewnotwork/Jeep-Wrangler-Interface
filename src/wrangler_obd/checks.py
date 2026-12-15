"""Per-drive checks that compare across drives: fuel trims by bank, coast-down, trans temp.

``fuel_trims`` puts long-term and total (short + long) fuel correction for each
bank at warm settled idle next to the same numbers at steady cruise (25 mph or
more). On a speed-density engine like the 3.8L (no air flow sensor), the
pattern says where to look: lean at idle that goes away at cruise is unmetered
air (a vacuum leak, or an exhaust leak ahead of the upstream O2 sensor, which
reads lean most at idle); lean at idle and cruise alike is fuel delivery
(pump, filter, regulator, injectors) or the MAP sensor.

``coast_down`` finds stretches where the truck slowed from about 45 to 25 mph
with the foot off the accelerator, and reports how fast it slowed. A dragging
brake makes the truck slow faster, and worse as the brake heats up over a
drive. OBD has no brake pedal signal and no wind or grade, so this is a trend
to watch across drives, not proof on its own.

``trans_temp`` reads the transmission temperature found at 22 B010 (scale
provisional: raw / 64 = °F) and, when the drive started cold-soaked, checks
the first reading against the intake air temperature: after a night parked,
the fluid should read near the outside air.

All inputs are metric samples ``(elapsed_s, {key: value})``.
"""

from __future__ import annotations

import statistics
from typing import Mapping, Sequence

from . import troubleshoot

Sample = tuple[float, Mapping[str, float]]

KMH_PER_MPH = 1.609344
MIN_SECONDS = troubleshoot.MIN_SECONDS

# -- fuel trims ---------------------------------------------------------------

LEAN = 8.0          #: total correction, percent, that counts as lean (matches troubleshoot.TRIM_LIMIT)
IDLE_GAP = 5.0      #: idle this much leaner than cruise: the leak pattern
BANK_GAP = 6.0      #: banks this far apart


def _f(c: float) -> float:
    return c * 9 / 5 + 32


def _mean(vals: list[float]) -> float | None:
    return round(statistics.fmean(vals), 1) if vals else None


def _bank_numbers(rows: Sequence[Mapping[str, float]], bank: str) -> dict:
    ltft = [r[f"ltft_{bank}"] for r in rows if f"ltft_{bank}" in r]
    total = [r[f"ltft_{bank}"] + r[f"stft_{bank}"] for r in rows if f"ltft_{bank}" in r and f"stft_{bank}" in r]
    return {"ltft": _mean(ltft), "total": _mean(total)}


def fuel_trims(samples: Sequence[Sample]) -> dict:
    """Long-term and total fuel correction by bank, at warm idle and at steady cruise."""
    samples = list(samples)
    rest = troubleshoot.rest_levels([v for _, v in samples])
    out: dict = {}
    for name, part in (("idle", troubleshoot.settled_idle(samples, rest)),
                       ("cruise", troubleshoot.steady_cruise(samples, rest))):
        rows = [v for _, v in part]
        out[name] = {"seconds": round(troubleshoot._seconds(samples, part)),
                     "b1": _bank_numbers(rows, "b1"), "b2": _bank_numbers(rows, "b2")}
    out["reading"] = trim_reading(out)
    return out


def trim_reading(t: dict) -> str:
    """One plain sentence on what the idle-versus-cruise pattern points at."""
    idle, cruise = t["idle"], t["cruise"]
    if idle["seconds"] < MIN_SECONDS or cruise["seconds"] < MIN_SECONDS:
        missing = [n for n, p in (("warm idle", idle), ("steady cruise", cruise)) if p["seconds"] < MIN_SECONDS]
        return (f"Not enough {' or '.join(missing)} in this drive to compare (needs about {MIN_SECONDS:.0f} s "
                "of each with the engine warm).")
    notes = []
    for bank, label in (("b1", "Bank 1"), ("b2", "Bank 2")):
        i, c = idle[bank]["total"], cruise[bank]["total"]
        if i is None or c is None:
            continue
        if i >= LEAN and i - c >= IDLE_GAP and c < LEAN:
            notes.append(f"{label} is lean at idle ({i:+.1f}%) but not at cruise ({c:+.1f}%): the leak pattern "
                         "(vacuum or intake leak, or an exhaust leak ahead of that bank's upstream O2 sensor).")
        elif i >= LEAN and c >= LEAN:
            notes.append(f"{label} is lean at idle ({i:+.1f}%) and at cruise ({c:+.1f}%): points at fuel delivery "
                         "(pressure, filter, injectors) or the MAP sensor rather than a leak.")
        elif c >= LEAN:
            notes.append(f"{label} is lean at cruise only ({c:+.1f}%): more fuel needed under load points at fuel "
                         "delivery (pump or filter).")
        elif i <= -LEAN or c <= -LEAN:
            notes.append(f"{label} is rich ({i:+.1f}% idle, {c:+.1f}% cruise): the PCM is taking fuel away.")
    gaps = [(n, abs(t[n]["b1"]["total"] - t[n]["b2"]["total"])) for n in ("idle", "cruise")
            if t[n]["b1"]["total"] is not None and t[n]["b2"]["total"] is not None]
    split = [f"{n} ({g:.1f} points)" for n, g in gaps if g >= BANK_GAP]
    if split:
        notes.append("The banks differ at " + " and ".join(split) + ": something on one side only (a leak on "
                     "that side, an injector, or that bank's O2 sensor or exhaust).")
    return " ".join(notes) or "Fuel correction is within ±8% at idle and cruise on both banks: normal."


def trims_markdown(t: dict) -> list[str]:
    def cell(x):
        return "–" if x is None else f"{x:+.1f}"

    out = ["## Fuel correction: idle versus cruise, by bank", "",
           "Positive means the PCM is adding fuel (it sees lean). Total is short-term plus long-term.", "",
           "| | Seconds | Bank 1 long-term % | Bank 1 total % | Bank 2 long-term % | Bank 2 total % |",
           "|---|---|---|---|---|---|"]
    for name, title in (("idle", "Warm idle"), ("cruise", "Steady cruise, 25 mph+")):
        p = t[name]
        out.append(f"| {title} | {p['seconds']} | {cell(p['b1']['ltft'])} | {cell(p['b1']['total'])} | "
                   f"{cell(p['b2']['ltft'])} | {cell(p['b2']['total'])} |")
    out += ["", t["reading"]]
    return out


# -- coast-down -----------------------------------------------------------------

COAST_TOP_MPH = 45.0
COAST_BOTTOM_MPH = 25.0
COAST_MIN_DROP_MPH = 8.0   #: a stretch must lose at least this much speed inside the window
COAST_MIN_S = 4.0
COAST_MAX_GAP_S = 3.0      #: a gap in the log longer than this breaks a stretch
COAST_BRAKING_MPH_S = 2.5  #: faster than this the brakes were surely on: left out
COAST_REGAIN_MPH = 1.0     #: speed creeping back up this much (downhill) ends a stretch
TREND_PCT = 15.0           #: late stretches this much quicker than early ones is worth a mention

COAST_CAVEAT = ("OBD has no brake pedal signal, wind or road grade: a light touch of the brake, a headwind or "
                "an uphill makes a stretch slow faster. Stretches slowing more than 2.5 mph per second are left "
                "out as braking. In Drive the transmission adds some engine braking. Compare drives on the same "
                "road; an IR thermometer on each wheel after a drive is the confirmation.")


def _slope(points: list[tuple[float, float]]) -> float:
    """Least-squares slope of (t, value)."""
    mt = statistics.fmean(t for t, _ in points)
    mv = statistics.fmean(v for _, v in points)
    den = sum((t - mt) ** 2 for t, _ in points)
    return sum((t - mt) * (v - mv) for t, v in points) / den if den else 0.0


def coast_down(samples: Sequence[Sample], speed_factor: float = 1.0) -> dict:
    """Slow-down rate (mph per second) of each foot-off coast from about 45 to 25 mph."""
    samples = [(t, v) for t, v in samples if "speed" in v]
    rest = troubleshoot.rest_levels([v for _, v in samples])
    out: dict = {"stretches": [], "left_out_braking": 0, "median_mph_s": None, "early_median_mph_s": None,
                 "late_median_mph_s": None, "reading": "", "caveat": COAST_CAVEAT}
    if not rest:
        out["reading"] = "The truck did not report pedal or relative throttle position, so coasting can't be found."
        return out
    if len(samples) < 2:
        out["reading"] = "No speed data."
        return out
    t_first, t_last = samples[0][0], samples[-1][0]
    mid = (t_first + t_last) / 2

    def coasting(v: Mapping[str, float]) -> bool:
        return troubleshoot.foot_off(v, rest) is True and v.get("rpm", 0) > 400

    run: list[tuple[float, float]] = []

    def close_run() -> None:
        inside = [(t, s) for t, s in run if COAST_BOTTOM_MPH - 1 <= s <= COAST_TOP_MPH + 1]
        if len(inside) < 3:
            return
        drop = inside[0][1] - inside[-1][1]
        seconds = inside[-1][0] - inside[0][0]
        if drop < COAST_MIN_DROP_MPH or seconds < COAST_MIN_S:
            return
        rate = -_slope(inside)
        stretch = {"at_min": round((inside[0][0] - t_first) / 60, 1), "from_mph": round(inside[0][1], 1),
                   "to_mph": round(inside[-1][1], 1), "seconds": round(seconds, 1), "mph_per_s": round(rate, 2),
                   "half": "early" if inside[0][0] < mid else "late"}
        if rate > COAST_BRAKING_MPH_S:
            out["left_out_braking"] += 1
            return
        if rate > 0:
            out["stretches"].append(stretch)

    prev_t = None
    low = None
    for t, v in samples:
        mph = v["speed"] * speed_factor / KMH_PER_MPH
        broken = prev_t is not None and t - prev_t > COAST_MAX_GAP_S
        regained = low is not None and mph > low + COAST_REGAIN_MPH
        if not coasting(v) or broken or regained:
            close_run()
            run, low = [], None
        if coasting(v):
            run.append((t, mph))
            low = mph if low is None else min(low, mph)
        prev_t = t
    close_run()

    rates = [s["mph_per_s"] for s in out["stretches"]]
    early = [s["mph_per_s"] for s in out["stretches"] if s["half"] == "early"]
    late = [s["mph_per_s"] for s in out["stretches"] if s["half"] == "late"]
    if rates:
        out["median_mph_s"] = round(statistics.median(rates), 2)
    if early:
        out["early_median_mph_s"] = round(statistics.median(early), 2)
    if late:
        out["late_median_mph_s"] = round(statistics.median(late), 2)
    if not rates:
        out["reading"] = ("No usable coast from 45 to 25 mph with the foot off the pedal in this drive. "
                          "Letting the truck roll down from 45 mph on a flat, quiet road gives one.")
    elif len(early) >= 2 and len(late) >= 2:
        e, l = out["early_median_mph_s"], out["late_median_mph_s"]
        change = (l - e) / e * 100 if e else 0.0
        if change >= TREND_PCT:
            out["reading"] = (f"Coasts slowed {change:.0f}% faster in the second half of the drive ({e} → {l} mph/s): "
                              "what a brake that drags more as it heats up would do (or different roads).")
        else:
            out["reading"] = f"No build-up over the drive (early {e}, late {l} mph/s)."
    else:
        out["reading"] = (f"{len(rates)} usable coast(s), median {out['median_mph_s']} mph/s. Not enough in each half "
                          "of the drive to compare early with late.")
    return out


def coast_markdown(c: dict) -> list[str]:
    out = ["## Coast-down (brake drag check)", "",
           "Each row is a stretch where the truck slowed from about 45 to 25 mph with the foot off the pedal. "
           "Higher mph per second means it slowed faster. Compare with other drives on the same road.", ""]
    if c["stretches"]:
        out += ["| Minutes in | From mph | To mph | Seconds | mph per second | Half of drive |",
                "|---|---|---|---|---|---|"]
        out += [f"| {s['at_min']} | {s['from_mph']} | {s['to_mph']} | {s['seconds']} | {s['mph_per_s']} | {s['half']} |"
                for s in c["stretches"]]
        out.append("")
    if c.get("left_out_braking"):
        out.append(f"{c['left_out_braking']} stretch(es) left out as braking.")
    out += [c["reading"], "", f"_{c['caveat']}_"]
    return out


# -- transmission temperature (22 B010) -------------------------------------------

TRANS_KEY = "x_trans_temp_b010"
COLD_SOAK_GAP_F = 10.0    #: coolant within this of intake air at the start: the truck sat long enough
COLD_SOAK_MAX_F = 100.0   #: ...and below this
SCALE_FITS_F = 15.0       #: first trans reading within this of intake air: the scale fits
FIRST_READ_S = 180.0


def trans_temp(samples: Sequence[Sample]) -> dict | None:
    """Trans temp from 22 B010, with a scale check when the drive started cold-soaked."""
    samples = list(samples)
    trans = [(t, v[TRANS_KEY]) for t, v in samples if TRANS_KEY in v]
    if not trans:
        return None
    t0 = samples[0][0]
    out: dict = {"scale": "raw / 64 = °F", "provisional": True,
                 "first_f": round(_f(trans[0][1])), "first_at_s": round(trans[0][0] - t0),
                 "max_f": round(_f(max(x for _, x in trans))), "cold_soak": None}
    coolant = next((v["coolant_temp"] for _, v in samples if "coolant_temp" in v), None)
    intake = next((v["intake_temp"] for _, v in samples if "intake_temp" in v), None)
    if coolant is None or intake is None:
        out["cold_soak"] = {"checked": False, "why": "no coolant or intake air reading at the start"}
        return out
    cf, iff = _f(coolant), _f(intake)
    check: dict = {"coolant_f": round(cf), "intake_air_f": round(iff)}
    if trans[0][0] - t0 > FIRST_READ_S:
        check.update(checked=False, why="the first trans reading came too long after the start")
    elif abs(cf - iff) > COLD_SOAK_GAP_F or cf > COLD_SOAK_MAX_F:
        check.update(checked=False, why="not a cold-soak start (the engine was still warm from earlier)")
    else:
        diff = out["first_f"] - iff
        fits = abs(diff) <= SCALE_FITS_F
        check.update(checked=True, trans_minus_air_f=round(diff), scale_fits=fits)
    out["cold_soak"] = check
    return out


def trans_markdown(x: dict) -> list[str]:
    out = ["## Transmission temperature (22 B010, provisional)", "",
           f"- First reading {x['first_f']} °F ({x['first_at_s']} s after the recording started); "
           f"highest {x['max_f']} °F.",
           f"- Scale used: {x['scale']}. It fits the readings so far but stays provisional until a cold-soak "
           "start confirms it."]
    c = x.get("cold_soak") or {}
    if c.get("checked"):
        verdict = "fits: the scale looks right" if c["scale_fits"] else "does NOT fit: the scale needs another look"
        out.append(f"- Cold-soak check: fluid {x['first_f']} °F against intake air {c['intake_air_f']} °F and coolant "
                   f"{c['coolant_f']} °F ({c['trans_minus_air_f']:+d} °F). This {verdict}.")
    elif c:
        out.append(f"- Cold-soak check: not possible this drive ({c.get('why')}).")
    return out


# -- all of it ------------------------------------------------------------------------


def add_to_report(doc: dict, samples: Sequence[Sample], speed_factor: float = 1.0) -> None:
    """Put the three checks in a report document and their trend numbers in ``doc['drive']``."""
    samples = list(samples)
    doc["fuel_trims"] = fuel_trims(samples)
    doc["coast_down"] = coast_down(samples, speed_factor)
    doc["trans_temp_b010"] = trans_temp(samples)
    drive = doc.setdefault("drive", {})
    drive.update(trend_numbers(doc))


def trend_numbers(doc: dict) -> dict:
    """The per-drive numbers the app's Drive history charts."""
    t, c, x = doc.get("fuel_trims") or {}, doc.get("coast_down") or {}, doc.get("trans_temp_b010") or {}
    out = {}
    for part in ("idle", "cruise"):
        for bank in ("b1", "b2"):
            p = (t.get(part) or {}).get(bank) or {}
            out[f"{part}_ltft_{bank}"] = p.get("ltft")
            out[f"{part}_total_{bank}"] = p.get("total")
    out["coast_mph_s"] = c.get("median_mph_s")
    out["coast_late_minus_early"] = (round(c["late_median_mph_s"] - c["early_median_mph_s"], 2)
                                     if c.get("late_median_mph_s") is not None and c.get("early_median_mph_s") is not None
                                     else None)
    out["trans_max_f"] = x.get("max_f")
    return out


def to_markdown(doc: dict) -> list[str]:
    out: list[str] = []
    if doc.get("fuel_trims"):
        out += [""] + trims_markdown(doc["fuel_trims"])
    if doc.get("coast_down"):
        out += [""] + coast_markdown(doc["coast_down"])
    if doc.get("trans_temp_b010"):
        out += [""] + trans_markdown(doc["trans_temp_b010"])
    return out
