"""Fuel use and mpg from the engine readings.

Two ways, and one drive never mixes them (``source`` in the result says which):

* ``pcm``: the Jeep's own number. The PCM reports how much fuel it injects per
  injection (22 0255, cylinder 1, read on every pass). Every cylinder injects once
  every two revolutions, so fuel per second = that mass x cylinders x rpm / 120.
  When the PCM cuts the fuel (coasting) the mass reads zero, and so does the fuel used.
  No correction is applied. What is inferred: the unit (mg; one sample on the truck on
  12/15/2026 read 16.0 where the air flow estimate gave 17.1), and that the other
  cylinders get the same as cylinder 1.
* ``estimate``: for drives without that reading (older ones, the Trax, short runs of
  the ``report`` command). The 3.8L has no mass air flow sensor, so air flow is worked
  out from manifold pressure, RPM and intake temperature (the "speed-density" method)
  with an assumed volumetric efficiency, ``VOLUMETRIC_EFFICIENCY``, and the fuel follows
  from the air/fuel ratio the PCM holds in closed loop. Coasting with the fuel cut off
  still counts as burning fuel here.

Both turn grams into gallons with ``FUEL_DENSITY_G_PER_L``.
"""

from __future__ import annotations

from typing import Mapping, Sequence

DISPLACEMENT_L = 3.778        #: Chrysler 3.8L EGH V6
VOLUMETRIC_EFFICIENCY = 0.80  #: assumed; see module docstring
AIR_GAS_CONSTANT = 287.05     #: J/(kg K), dry air
AIR_FUEL_RATIO = 14.1         #: ideal mixture for E10 pump gasoline (pure gasoline is 14.7)
FUEL_DENSITY_G_PER_L = 745.0  #: gasoline, approximate
CYLINDERS = 6
MASS_KEY = "x_fuel_mass_cyl1" #: fuel mass per injection, cylinder 1, mg (``extras.py``)
MASS_HOLD_S = 3.0             #: a missed reading of it (or of the speed) is taken from the one before for this long
PCM_SHARE = 0.9               #: it must cover this much of the engine's running time to be used
TURNING_RPM = 100.0           #: below this the engine is off
MAX_STEP_S = 30.0             #: a longer gap between two samples is not counted
KM_PER_MILE = 1.609344
PCM, ESTIMATE = "pcm", "estimate"
L_PER_GALLON = 3.785411784

BANDS = [("stopped", 0, 1), ("under 30 mph", 1, 48.3), ("30 to 55 mph", 48.3, 88.5), ("over 55 mph", 88.5, 1e9)]


def air_flow_gps(values: Mapping[str, float]) -> float | None:
    """Air entering the engine in grams per second, or None if it cannot be worked out."""
    if "maf" in values:
        return values["maf"]
    if not all(k in values for k in ("rpm", "map", "intake_temp")):
        return None
    # A four-stroke fills each cylinder once every two revolutions.
    litres_per_s = values["rpm"] / 120.0 * DISPLACEMENT_L * VOLUMETRIC_EFFICIENCY
    density_g_per_l = values["map"] * 1000.0 / (AIR_GAS_CONSTANT * (values["intake_temp"] + 273.15))
    return litres_per_s * density_g_per_l


def fuel_flow_lph(values: Mapping[str, float]) -> float | None:
    """Fuel use in litres per hour, estimated from the air flow."""
    air = air_flow_gps(values)
    if air is None:
        return None
    # Use the mixture the PCM says it is commanding when it reports one
    # (1.0 is the ideal mixture, below 1.0 is richer).
    lam = values.get("lambda_cmd") or 1.0
    return air / (AIR_FUEL_RATIO * lam) / FUEL_DENSITY_G_PER_L * 3600.0


def pcm_flow_lph(mass_mg: float, rpm: float) -> float:
    """Fuel use in litres per hour from the PCM's fuel mass per injection."""
    return mass_mg / 1000.0 * CYLINDERS * rpm / 120.0 / FUEL_DENSITY_G_PER_L * 3600.0


def fuel_flows(samples: Sequence[tuple[float, Mapping[str, float]]]) -> tuple[str, list[float | None]]:
    """(source, litres per hour at every sample): all from the PCM's fuel mass, or all estimated.

    The PCM's number is used when it covers nearly all of the time the engine ran. A pass
    without it (the request failed) takes the one before, for up to ``MASS_HOLD_S``; None
    marks what is left uncovered."""
    pcm: list[float | None] = []
    ran = covered = 0.0
    mass, read_at = None, 0.0
    for i, (t, v) in enumerate(samples):
        rpm = v.get("rpm")
        if MASS_KEY in v:
            mass, read_at = v[MASS_KEY], t
        flow = None
        if rpm is not None and rpm < TURNING_RPM:
            flow, mass = 0.0, None  # engine off
        elif rpm is not None and mass is not None and t - read_at <= MASS_HOLD_S:
            flow = pcm_flow_lph(mass, rpm)
        pcm.append(flow)
        dt = samples[i + 1][0] - t if i + 1 < len(samples) else 0.0
        if rpm is not None and rpm >= TURNING_RPM and 0 < dt <= MAX_STEP_S:
            ran += dt
            covered += dt if flow is not None else 0.0
    if ran > 0 and covered >= PCM_SHARE * ran:
        return PCM, pcm
    return ESTIMATE, [0.0 if v.get("rpm", TURNING_RPM) < TURNING_RPM and fuel_flow_lph(v) is not None
                      else fuel_flow_lph(v) for _, v in samples]


def tire_speed_factor(actual_in: float, calibrated_in: float) -> float:
    """Correction for tires of a different diameter than the PCM is set up for."""
    return actual_in / calibrated_in


def summarize(samples: Sequence[tuple[float, Mapping[str, float]]], speed_factor: float = 1.0) -> dict | None:
    """Integrate distance and fuel over timestamped samples: ``[(seconds, values), ...]``.

    ``speed_factor`` multiplies the speed the PCM reports (see
    ``tire_speed_factor``). Returns None if the readings needed are missing.
    """
    samples = list(samples)
    source, flows = fuel_flows(samples)
    fuel_l = dist_km = seconds = cut_s = other_l = 0.0
    bands = {name: {"seconds": 0.0, "km": 0.0, "litres": 0.0} for name, _, _ in BANDS}
    last_speed, speed_at = None, 0.0
    for (t0, v0), (t1, _), flow in zip(samples, samples[1:], flows):
        dt = t1 - t0
        if "speed" in v0:
            last_speed, speed_at = v0["speed"], t0
        elif v0.get("rpm", TURNING_RPM) < TURNING_RPM:
            last_speed, speed_at = 0.0, t0  # after a stall only rpm and the voltage are read for a while
        elif t0 - speed_at > MASS_HOLD_S:
            last_speed = None
        if flow is None or last_speed is None or dt <= 0 or dt > MAX_STEP_S:
            continue
        speed = last_speed * speed_factor
        litres, km = flow * dt / 3600.0, speed * dt / 3600.0
        fuel_l, dist_km, seconds = fuel_l + litres, dist_km + km, seconds + dt
        if source == PCM and v0.get("rpm", 0) >= TURNING_RPM:
            cut_s += dt if flow == 0 else 0.0
            other_l += (fuel_flow_lph(v0) or 0.0) * dt / 3600.0
        for name, lo, hi in BANDS:
            if lo <= speed < hi:
                b = bands[name]
                b["seconds"], b["km"], b["litres"] = b["seconds"] + dt, b["km"] + km, b["litres"] + litres
    if seconds == 0:
        return None

    def mpg(km: float, litres: float) -> float | None:
        return round((km / KM_PER_MILE) / (litres / L_PER_GALLON), 1) if litres > 0 and km > 0 else None

    out = {
        "source": source,
        "method": ("the PCM's own fuel mass per injection (22 0255)" if source == PCM
                   else "estimated from measured air flow" if any("maf" in v for _, v in samples)
                   else "estimated from MAP, RPM and intake temperature"),
        "is_estimate": source != PCM,
        "speed_factor": round(speed_factor, 4),
        "seconds": round(seconds, 1),
        "distance_miles": round(dist_km / KM_PER_MILE, 2),
        "fuel_gallons": round(fuel_l / L_PER_GALLON, 3),
        "mpg": mpg(dist_km, fuel_l),
        "l_per_100km": round(fuel_l / dist_km * 100, 1) if dist_km > 0 else None,
        "average_fuel_gallons_per_hour": round(fuel_l / L_PER_GALLON / seconds * 3600, 2),
        "by_speed": {},
    }
    if source == PCM:
        out["fuel_cut_s"] = round(cut_s, 1)
        out["air_flow_estimate_gallons"] = round(other_l / L_PER_GALLON, 3)
        out["inferred"] = "the unit of the fuel mass (mg), and the same mass for all six cylinders"
    for name, b in bands.items():
        if b["seconds"] > 0:
            out["by_speed"][name] = {
                "share_of_time_pct": round(b["seconds"] / seconds * 100, 1),
                "share_of_fuel_pct": round(b["litres"] / fuel_l * 100, 1) if fuel_l > 0 else None,
                "miles": round(b["km"] / KM_PER_MILE, 2),
                "mpg": mpg(b["km"], b["litres"]),
                "gallons_per_hour": round(b["litres"] / L_PER_GALLON / b["seconds"] * 3600, 2),
            }
    return out


def to_markdown(e: dict) -> list[str]:
    out = [
        "## Fuel economy" + (" (estimate)" if e["is_estimate"] else ""), "",
        f"{e['distance_miles']} miles on {e['fuel_gallons']} gallons: **{e['mpg']} mpg** "
        f"({e['l_per_100km']} L/100 km). Fuel use averaged {e['average_fuel_gallons_per_hour']} gallons per hour.",
        "",
        f"Method: {e['method']}. Speed correction {e['speed_factor']}, no fuel correction.",
    ]
    if e["is_estimate"]:
        out[-1] += " It assumes how completely the cylinders fill, so the absolute numbers are approximate."
    else:
        out[-1] += (f" Inferred: {e['inferred']}. The fuel was cut off for {e['fuel_cut_s']} s with the engine turning. "
                    f"For comparison, the air flow estimate gives {e['air_flow_estimate_gallons']} gallons.")
    out += [
        "",
        "| Speed | Time (%) | Fuel (%) | Miles | mpg | Gallons per hour |",
        "|---|---|---|---|---|---|",
    ]
    for name, b in e["by_speed"].items():
        out.append(
            f"| {name} | {b['share_of_time_pct']} | {b['share_of_fuel_pct']} | {b['miles']} | "
            f"{b['mpg'] if b['mpg'] is not None else ''} | {b['gallons_per_hour']} |"
        )
    return out
