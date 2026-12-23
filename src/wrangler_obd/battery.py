"""Battery and charging numbers: rest, the dip while cranking, a key on without a start, charging.

When a recording starts with the key on and the engine off, the monitor
reads the adapter's voltage (ATRV) as fast as it can until the engine
runs, and records the resting voltage before the start, the lowest voltage
while cranking and how long the crank took (``CrankWatch``).

``no_start`` reduces the voltage trace of a key on that never became a running
engine to numbers, including every dip (a starter click, a slow crank, a load
switched on). ``charging`` does the same for the voltage with the engine
running: how long until it was charging, average, low, time below 13 V.

They record only; what the numbers mean is left to whoever reads the report.
"""

from __future__ import annotations

import csv
import statistics
from pathlib import Path
from typing import Mapping, Sequence

CRANK_RPM = 100.0       #: below this the engine is off
RUNNING_RPM = 400.0     #: above this it has started
DIP_V = 0.8             #: a drop this far below rest, engine still off, counts as cranking
MAX_CRANK_S = 20.0
FALSE_ALARM_S = 3.0  #: a dip with no engine rotation this long after it began is not a crank
PORT_DEAD_V = 3.0    #: the adapter (on USB power) reads this or less once the OBD port itself has no power

CHARGING_V = 13.0        #: "charging": the voltage held at or above this...
CHARGING_HOLD_S = 3.0    #: ...for this long
START_KNOWN_S = 60.0     #: a recording that began longer than this after the start can't time the charging
MAX_GAP_S = 10.0         #: a longer gap between two readings is not counted as time

LISTED_DIP_V = 0.3       #: a drop this far below the voltage just before it is listed as a dip
LISTED_DIP_END_V = 0.15  #: it is over once the voltage is back within this of where it was
LONG_DIP_S = 20.0        #: still down after this long: a load left on, and the new level to measure from
MAX_DIPS = 50


class CrankWatch:
    """Feed it (time, rpm, volts) from key-on until ``done``."""

    def __init__(self) -> None:
        self.rest: list[float] = []
        self.crank_start: float | None = None
        self.min_v: float | None = None
        self.done = False
        self.result: dict | None = None
        #: Seconds the truck or the adapter did not answer during the crank (the dip can do that).
        self.lost_s = 0.0

    @property
    def watching(self) -> bool:
        return not self.done

    def feed(self, t: float, rpm: float | None, volts: float | None) -> None:
        if self.done:
            return
        if volts is not None and volts <= PORT_DEAD_V:
            volts = None  # the port lost its power (key off, a door opened): not a battery reading
        if rpm is not None and rpm > RUNNING_RPM:
            if self.crank_start is None and not self.rest:
                self.done = True  # already running when the recording started
                return
            self.finish(t, ran=True)
            return
        if volts is None:
            # The PCM often goes quiet mid-crank; a missing voltage just isn't a sample.
            if rpm is not None and rpm >= CRANK_RPM and self.crank_start is None:
                self.crank_start = t
            return
        cranking = (rpm is not None and rpm >= CRANK_RPM) or (
            self.rest and volts < statistics.median(self.rest[-20:]) - DIP_V)
        if cranking:
            if self.crank_start is None:
                self.crank_start = t
            self.min_v = volts if self.min_v is None else min(self.min_v, volts)
        elif self.crank_start is None:
            self.rest.append(volts)
        elif (rpm is not None and rpm < CRANK_RPM and t - self.crank_start > FALSE_ALARM_S
              and self.rest and volts >= statistics.median(self.rest[-20:]) - DIP_V / 2):
            # A dip with the engine never turning, and the voltage back near rest: a load switched
            # on with the key on (headlights, blower), not a crank. Keep watching.
            self.crank_start = self.min_v = None
            self.rest.append(volts)
        if self.crank_start is not None and t - self.crank_start > MAX_CRANK_S:
            self.finish(t)

    def lost(self, t: float, seconds: float) -> None:
        """No answer at ``t`` for ``seconds`` while watching: the crank, if nothing else marked its start."""
        if self.done:
            return
        if self.crank_start is None and self.rest:
            self.crank_start = t
        self.lost_s += seconds

    def finish(self, t: float, ran: bool = False) -> None:
        """Stop watching at ``t``. ``ran``: the engine was seen running.

        A crank whose every voltage reading was lost still counts once the engine runs (its
        lowest voltage is then None); without the engine running it needs a voltage dip."""
        self.done = True
        if self.crank_start is None or (self.min_v is None and not ran):
            return
        rest = round(statistics.median(self.rest[-20:]), 2) if self.rest else None
        self.result = {
            "resting_v": rest,
            "cranking_min_v": None if self.min_v is None else round(self.min_v, 2),
            "crank_s": round(t - self.crank_start, 1),
        }
        if self.lost_s:
            self.result["lost_contact_s"] = round(self.lost_s, 1)


# -- key on, no start -----------------------------------------------------------

Trace = Sequence["tuple[float, float | None, float | None]"]  #: (seconds, rpm, volts at the port)


def dips(trace: Trace) -> list[dict]:
    """Every drop in the voltage: when it began, from what, how low, how long.

    Smaller and shorter than a crank counts too: a click of the starter relay shows here."""
    out: list[dict] = []
    level: list[float] = []  # recent readings outside any dip
    dip: dict | None = None
    last_t = 0.0
    for t, _, volts in trace:
        if volts is None or volts <= PORT_DEAD_V:
            continue
        base = statistics.median(level[-20:]) if level else volts
        if dip is not None and (volts >= base - LISTED_DIP_END_V or t - dip["at_s"] > LONG_DIP_S):
            held = volts < base - LISTED_DIP_END_V
            dip["seconds"] = round(t - dip["at_s"], 1)
            if held:
                dip["still_down"] = True
                level = []
            out.append(dip)
            dip = None
        if dip is None and level and volts < base - LISTED_DIP_V:
            dip = {"at_s": round(t, 1), "from_v": round(base, 2), "low_v": round(volts, 2)}
        elif dip is not None:
            dip["low_v"] = round(min(dip["low_v"], volts), 2)
        else:
            level.append(volts)
        last_t = t
    if dip is not None:  # the trace ended inside it
        dip["seconds"] = round(last_t - dip["at_s"], 1)
        dip["still_down"] = True
        out.append(dip)
    return out[:MAX_DIPS]


def crank_from_trace(trace: Trace) -> dict | None:
    """``CrankWatch.result`` worked out again from a saved trace (a recording cut off by a power loss)."""
    watch = CrankWatch()
    for t, rpm, volts in trace:
        watch.feed(t, rpm, volts)
    if trace and not watch.done:
        watch.finish(trace[-1][0])
    return watch.result


def read_trace(path: Path) -> list[tuple[float, float | None, float | None]]:
    """A ``voltage.csv`` back into (seconds, rpm, volts); a line cut short by a power loss is left out."""
    out = []
    try:
        with open(path, newline="", encoding="utf-8", errors="replace") as fh:
            for row in csv.reader(fh):
                try:
                    t, rpm, volts = row
                    out.append((float(t), float(rpm) if rpm else None, float(volts) if volts else None))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


def no_start(trace: Trace) -> dict:
    """The numbers of a key on whose engine never ran, from its voltage trace."""
    trace = list(trace)
    volts = [v for _, _, v in trace if v is not None and v > PORT_DEAD_V]
    rpm = [r for _, r, _ in trace if r is not None]
    # The adapter's own voltage reading outlives the key: count up to the PCM's last answer.
    answered = [t for t, r, _ in trace if r is not None] or [t for t, _, _ in trace]
    return {
        "seconds": round(answered[-1], 1) if answered else 0.0,
        "first_v": round(volts[0], 2) if volts else None,
        "median_v": round(statistics.median(volts), 2) if volts else None,
        "lowest_v": round(min(volts), 2) if volts else None,
        "last_v": round(volts[-1], 2) if volts else None,
        "highest_rpm": round(max(rpm)) if rpm else None,
        "dips": dips(trace),
    }


def no_start_markdown(n: dict) -> list[str]:
    def v(x):
        return "not read" if x is None else f"{x} V"

    out = ["## Key on, no start", "",
           f"The key was on for {n['seconds']} s and the engine never ran"
           + (f" (recording ended: {n['end_reason']})." if n.get("end_reason") else "."), "",
           f"- Voltage at the OBD port: first {v(n['first_v'])}, median {v(n['median_v'])}, "
           f"lowest {v(n['lowest_v'])}, last {v(n['last_v'])}.",
           f"- Highest engine speed seen: {'not read' if n['highest_rpm'] is None else str(n['highest_rpm']) + ' rpm'}.",
           "- Every voltage reading is in `voltage.csv`.", ""]
    if n["dips"]:
        out += [f"Drops of more than {LISTED_DIP_V} V:", "",
                "| Seconds in | From V | Lowest V | Seconds long |", "|---|---|---|---|"]
        out += [f"| {d['at_s']} | {d['from_v']} | {d['low_v']} | {d['seconds']}"
                f"{' (still down)' if d.get('still_down') else ''} |" for d in n["dips"]]
    else:
        out.append(f"No drop of more than {LISTED_DIP_V} V.")
    return out


# -- charging ----------------------------------------------------------------------

VOLTS_KEY = "module_voltage"


def _engine_start(samples: Sequence[tuple[float, Mapping[str, float]]]) -> float | None:
    """When the engine started, on the recording's clock; None if that can't be told."""
    seen_off = False
    first = None
    for t, v in samples:
        rpm = v.get("rpm")
        if rpm is None:
            continue
        if rpm >= RUNNING_RPM:
            if seen_off:
                return t
            first = t
            break
        seen_off = True
    if first is None:
        return None
    # Already running when the recording began: the PCM's own clock says for how long.
    return next((t - v["run_time"] for t, v in samples if t >= first and "run_time" in v), None)


def charging(samples: Sequence[tuple[float, Mapping[str, float]]], crank: dict | None = None) -> dict | None:
    """Charging numbers from the PCM's voltage (PID 42) with the engine running, or None without any.

    ``crank`` is ``CrankWatch.result``, for the resting and cranking voltage beside them."""
    samples = list(samples)
    running = [(t, v[VOLTS_KEY]) for t, v in samples if v.get("rpm", 0) >= RUNNING_RPM and VOLTS_KEY in v]
    if not running:
        return None
    volts = [v for _, v in running]
    start = _engine_start(samples)
    known = start is not None and running[0][0] - start <= START_KNOWN_S
    out: dict = {
        "resting_v": (crank or {}).get("resting_v"), "cranking_min_v": (crank or {}).get("cranking_min_v"),
        "charging_means": f"{CHARGING_V} V or more held for {CHARGING_HOLD_S:.0f} s",
        "start_known": known, "first_reading_s": round(max(0.0, running[0][0] - start), 1) if known else None,
        "seconds_to_charging": None, "charging_seen": False,
        "running_avg_v": round(statistics.fmean(volts), 2), "running_min_v": round(min(volts), 2),
        "running_max_v": round(max(volts), 2),
        "below_13v_s": round(sum(b - a for (a, v), (b, _) in zip(running, running[1:])
                                 if v < CHARGING_V and b - a <= MAX_GAP_S)),
        "running_s": round(sum(b - a for (a, _), (b, _) in zip(running, running[1:]) if b - a <= MAX_GAP_S)),
    }
    since = None  # start of the current stretch at or above CHARGING_V
    before = None
    for t, v in running:
        if v < CHARGING_V or (before is not None and t - before > MAX_GAP_S):
            since = None
        if v >= CHARGING_V and since is None:
            since = t
        before = t
        if since is not None and t - since >= CHARGING_HOLD_S:
            out["charging_seen"] = True
            if known:
                out["seconds_to_charging"] = round(max(0.0, since - start), 1)
            break
    return out


def charging_markdown(c: dict) -> list[str]:
    def v(x):
        return "not measured" if x is None else f"{x} V"

    if not c["charging_seen"]:
        when = "not seen in this recording"
    elif not c["start_known"]:
        when = "seen, but the engine start was not recorded, so it can't be timed"
    elif c["first_reading_s"] and c["seconds_to_charging"] <= c["first_reading_s"]:
        when = f"already so at the first reading, {c['first_reading_s']} s after the engine started"
    else:
        when = f"{c['seconds_to_charging']} s after the engine started"
    return ["## Charging voltage", "",
            f"- Resting before the start: {v(c['resting_v'])}; lowest while cranking: {v(c['cranking_min_v'])} "
            "(at the OBD port).",
            f"- Charging ({c['charging_means']}): {when}.",
            f"- Engine running, as the PCM reads it: average {v(c['running_avg_v'])}, lowest {v(c['running_min_v'])}, "
            f"highest {v(c['running_max_v'])}.",
            f"- Below {CHARGING_V:.0f} V: {c['below_13v_s']} s of {c['running_s']} s running."]


def charging_trend(c: dict | None) -> dict:
    """The numbers Drive history charts."""
    c = c or {}
    late = bool(c.get("first_reading_s")) and c["first_reading_s"] > CHARGING_HOLD_S \
        and c.get("seconds_to_charging") is not None and c["seconds_to_charging"] <= c["first_reading_s"]
    return {
        "resting_v": c.get("resting_v"),
        # Already charging at a first reading taken late says only "sooner than that": not a point to chart.
        "charging_after_s": None if late else c.get("seconds_to_charging"),
        "running_avg_v": c.get("running_avg_v"), "running_min_v": c.get("running_min_v"),
        "below_13v_s": c.get("below_13v_s"),
    }
