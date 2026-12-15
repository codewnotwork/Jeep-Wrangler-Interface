"""Battery check from the engine start: resting voltage and the dip while cranking.

When a recording starts with the key on and the engine off, the monitor
reads the adapter's voltage (ATRV) as fast as it can until the engine
runs, and records the resting voltage before the start, the lowest voltage
while cranking and how long the crank took. It records only; what the
numbers mean is left to whoever reads the report.
"""

from __future__ import annotations

import statistics

CRANK_RPM = 100.0       #: below this the engine is off
RUNNING_RPM = 400.0     #: above this it has started
DIP_V = 0.8             #: a drop this far below rest, engine still off, counts as cranking
MAX_CRANK_S = 20.0
FALSE_ALARM_S = 3.0  #: a dip with no engine rotation this long after it began is not a crank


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
