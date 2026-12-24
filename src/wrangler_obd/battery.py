"""Battery and charging numbers: rest, the dip while cranking, a key on without a start, charging.

When a recording starts with the key on and the engine off, the monitor
reads the adapter's voltage (ATRV) as fast as it can until the engine
runs, and records the resting voltage before the start, the lowest voltage
while cranking and how long the crank took, for every attempt (``CrankWatch``).
It watches again whenever the engine stops during the recording (a stall).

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
from typing import Iterator, Mapping, Sequence

CRANK_RPM = 100.0       #: below this the engine is off
RUNNING_RPM = 400.0     #: above this it has started
STOPPED_RPM = 30.0      #: at or below this it is not turning (a weak battery cranks slowly)
DIP_V = 0.8             #: a drop this far below rest, engine still off, counts as cranking
MAX_CRANK_S = 20.0   #: a dip this long that can't be told from a load is one
FALSE_ALARM_S = 3.0  #: a dip with no engine rotation this long after it began is not a crank
LOAD_MAX_V = 2.0     #: a load switched on pulls the voltage down by less than this; a crank usually by more
UNSEEN_S = 1.5       #: no voltage reading for this long during a crank: its length was not measured
SETTLE_S = 2.0       #: after the engine stops, the voltage falls from charging to resting this long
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
    """Feed it (time, rpm, volts) from key-on until ``done``: the engine is seen running.
    ``again`` starts it over when the engine stops during the recording.

    Each attempt to start is kept in ``attempts``. One ends when the engine speed is back to zero
    with the voltage up from its low, not when the voltage is back at rest: a weak battery stays
    well below its resting voltage after a failed try, and that is the reading that matters."""

    def __init__(self) -> None:
        self.rest: list[float] = []          #: recent readings outside a crank
        self.resting_v: float | None = None  #: at rest before the first attempt
        self.attempts: list[dict] = []
        self.done = False
        self.result: dict | None = None
        #: Seconds the truck or the adapter did not answer during the crank (the dip can do that).
        self.lost_s = 0.0
        self._ran = False                    # the engine was seen running after the first start
        self._after_running = False          # watching again after the engine had run
        self._settled_at = 0.0               # until then the voltage is still coming down from charging
        self._volts_at: float | None = None  # when the voltage was last read
        self._clear()

    def again(self, t: float) -> None:
        """The engine had been running and stopped: watch for it being started again."""
        self.done, self._after_running, self._settled_at = False, True, t + SETTLE_S
        self.rest, self._volts_at = [], None
        self._clear()

    def _clear(self) -> None:
        self.crank_start: float | None = None
        self.min_v: float | None = None
        self._base: float | None = None   # the voltage just before this attempt
        self._turned = False              # rpm was seen during it
        self._dipped = False              # the voltage fell far enough to be a crank
        self._blind = False               # the truck did not answer part of it
        self._up_at: float | None = None  # back up since then, while the truck was not answering
        self._still_at: float | None = None  # answering "not turning" since then
        self._dipped_before = False       # ... and the voltage had fallen before that
        self._down: list[tuple[float, float]] = []  # the readings since it fell, engine not turning
        self._unseen = 0.0                # the longest time without a voltage reading

    @property
    def watching(self) -> bool:
        return not self.done

    def _level(self) -> float | None:
        return statistics.median(self.rest[-20:]) if self.rest else None

    def _begin(self, t: float) -> None:
        self.crank_start, self._base = t, self._level()

    def _not_a_load(self, t: float, turning: bool, volts: float | None) -> None:
        """The voltage was down because of a load (blower, headlights) and only now comes the crank:
        begin the attempt here, not where the load was switched on."""
        if self._turned or self._blind or t - self.crank_start <= FALSE_ALARM_S or not self._down:
            return
        level = statistics.median(v for _, v in self._down)
        if self._base is None or self._base - level >= LOAD_MAX_V:
            return
        if not turning and (volts is None or volts >= level - DIP_V):
            return
        start, lows = t, []
        while self._down and self._down[-1][1] < level - LISTED_DIP_V:
            start, low = self._down.pop()
            lows.append(low)
        if self.resting_v is None:
            self.resting_v = self._base  # at rest means without the load
        rest = [v for _, v in self._down]
        self._clear()
        self.rest = rest or [level]
        self._begin(start)
        self.min_v = min(lows, default=None)

    def _is_up(self, volts: float) -> bool:
        """Back above halfway between this attempt's low and the voltage before it: the starter let go."""
        if self._base is None:
            return True
        if self.min_v is None:
            return volts >= self._base - DIP_V / 2
        return volts >= min(self._base - DIP_V / 2, (self._base + self.min_v) / 2)

    def feed(self, t: float, rpm: float | None, volts: float | None, asked: bool = True) -> None:
        """One look. ``asked`` False: the engine speed was not asked for (the codes are being read),
        so a missing one doesn't mean that the truck went quiet."""
        if self.done:
            return
        if volts is not None and volts <= PORT_DEAD_V:
            volts = None  # the port lost its power (key off, a door opened): not a battery reading
        if volts is not None:
            if self.crank_start is not None:
                self._unseen = max(self._unseen, t - max(self._volts_at or 0.0, self.crank_start))
            self._volts_at = t
        if rpm is not None and rpm > RUNNING_RPM:
            self.finish(t, ran=True)
            return
        if self.crank_start is None and t < self._settled_at and (rpm is None or rpm < CRANK_RPM):
            return
        if self.crank_start is None:
            level = self._level()
            if (rpm is not None and rpm >= CRANK_RPM) or (
                    volts is not None and level is not None and volts < level - DIP_V):
                self._begin(t)
            else:
                if volts is not None:
                    self.rest.append(volts)
                return
        turning = rpm is not None and rpm > STOPPED_RPM
        self._not_a_load(t, turning, volts)
        if volts is not None and not turning:
            self._down.append((t, volts))
        self._turned = self._turned or turning
        self._blind = self._blind or (rpm is None and asked)
        up = volts is not None and self._is_up(volts)
        if turning or rpm is None:
            self._still_at = None
        elif self._still_at is None:
            self._still_at, self._dipped_before = t, self._dipped
        if turning or (volts is not None and not up):
            self._up_at = None
        elif volts is not None and self._up_at is None:
            self._up_at = t
        if volts is not None and (turning or not up or self.min_v is None):
            self.min_v = volts if self.min_v is None else min(self.min_v, volts)
            if self._base is not None and volts < self._base - DIP_V:
                self._dipped = True
        if turning or volts is None:
            return  # still cranking; without a voltage reading there is nothing to tell
        long = t - self.crank_start
        if rpm is not None and self._up_at is not None:
            if self._turned or self._blind:
                # It stopped turning, or was already still when the truck answered again.
                self.rest = [volts] if self._end(t, started=False) else [*self.rest, volts]
            elif long > FALSE_ALARM_S:
                self._clear()  # a load switched on with the key on (headlights, blower): keep watching
                self.rest.append(volts)
        elif self._blind and self._still_at is not None and t - self._still_at > FALSE_ALARM_S:
            # Still since the truck answered again, at a voltage that stays down: whatever happened
            # in the gap was over by then. A dip that only began after it is a load.
            self._up_at, self._dipped = self._still_at, self._dipped_before
            self._end(t, started=False)
            self.rest = [volts]
        elif long > MAX_CRANK_S:
            if self._turned or self._blind:
                self._end(t, started=False)
            else:
                self._clear()  # never turned: a load left on
            self.rest = [volts]  # the level to measure from now

    def lost(self, t: float, seconds: float) -> None:
        """No answer at ``t`` for ``seconds`` while watching: the crank, if nothing else marked its start."""
        if self.done:
            return
        if self.crank_start is None and self.rest:
            self._begin(t)
        self._blind = True
        if not self._after_running:
            self.lost_s += seconds

    def _end(self, t: float, started: bool) -> bool:
        """Keep this attempt. A gap in contact without a dip or a turning engine was not one (False)."""
        kept = self._dipped or self._turned or started
        if kept:
            if self.resting_v is None:
                self.resting_v = self._base
            end = t if self._up_at is None else self._up_at
            if self._up_at is None:
                self._unseen = max(self._unseen, t - max(self._volts_at or 0.0, self.crank_start))
            seen = self._unseen <= UNSEEN_S
            length = round(end - self.crank_start, 1)
            self.attempts.append({
                "at_s": round(self.crank_start, 1),
                "resting_v": None if self._base is None else round(self._base, 2),
                "cranking_min_v": None if self.min_v is None else round(self.min_v, 2),
                "crank_s": length if seen else None, "started": started,
                # Nobody looked for part of it: it may have been much shorter.
                **({} if seen else {"crank_s_at_most": length}),
                **({"after_running": True} if self._after_running else {}),
            })
        self._clear()
        return kept

    def finish(self, t: float, ran: bool = False) -> None:
        """Stop watching at ``t``. ``ran``: the engine was seen running.

        A crank whose every voltage reading was lost still counts once the engine runs (its
        lowest voltage is then None). ``result`` describes the last attempt of the first start, with
        the resting voltage from before the first; ``attempts`` lists them all, those after a stall
        too, when there is more to tell."""
        self.done = True
        self._ran = self._ran or (ran and not self._after_running)
        if self.crank_start is not None:
            self._end(t, started=ran)
        if not self.attempts:
            return
        last = self.first_start()[-1]
        self.result = {
            "resting_v": None if self.resting_v is None else round(self.resting_v, 2),
            "cranking_min_v": last["cranking_min_v"], "crank_s": last["crank_s"],
        }
        if "crank_s_at_most" in last:
            self.result["crank_s_at_most"] = last["crank_s_at_most"]
        if self.lost_s:
            self.result["lost_contact_s"] = round(self.lost_s, 1)
        if len(self.attempts) > 1 or last.get("after_running") or (self._ran and not last["started"]):
            self.result["attempts"] = list(self.attempts)

    def first_start(self) -> list[dict]:
        """The attempts before the engine first ran, or all of them when it ran from the beginning."""
        return [a for a in self.attempts if not a.get("after_running")] or self.attempts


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
    watch, asked = CrankWatch(), False
    for t, rpm, volts in trace:
        asked = asked or rpm is not None  # until then the codes were being read
        if watch.done and rpm is not None and rpm <= STOPPED_RPM:
            watch.again(t)
        watch.feed(t, rpm, volts, asked)
    if trace and not watch.done:
        watch.finish(trace[-1][0])
    return watch.result


def csv_rows(fh) -> Iterator[list[str]]:
    """Rows of a CSV file (opened with ``newline=""``) that a power cut may have damaged: a line the
    reader can't take is left out, and so is a last line without its end. Its last number may be cut
    short and still look like one (12.6 V as "12" or "1")."""
    reader = csv.reader(line for line in fh if "\0" not in line and line[-1:] in ("\n", "\r"))
    while True:
        try:
            yield next(reader)
        except StopIteration:
            return
        except csv.Error:
            continue


def read_trace(path: Path) -> list[tuple[float, float | None, float | None]]:
    """A ``voltage.csv`` back into (seconds, rpm, volts); a line cut short by a power loss is left out."""
    out = []
    try:
        with open(path, newline="", encoding="utf-8", errors="replace") as fh:
            for row in csv_rows(fh):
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
