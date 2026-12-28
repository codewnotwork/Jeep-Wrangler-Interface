"""The readings in a journal as rows, the way ``log.csv`` has them.

A row begins with each reading of the engine speed and holds everything that was read from
then until the next one (the first row begins with the first reading of anything). Engine speed is asked for most often, so this gives the finest rows
that still have an engine speed in each. ``elapsed_s`` counts from ``zero``, a time on the journal's clock.

``voltage`` is the adapter's own voltage at the port with the engine speed read nearest
before it, as ``voltage.csv`` has it: (seconds, rpm or None, volts).
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterable

from .. import cars
from ..pids import PIDS


@dataclass
class Rows:
    #: (the journal's time of the row, {column: value}), oldest first.
    samples: list[tuple[float, dict[str, float]]] = field(default_factory=list)
    #: (the journal's time, rpm from the same moment or None, volts at the port).
    voltage: list[tuple[float, float | None, float]] = field(default_factory=list)
    #: (journal time, wall clock) pairs from the journal's "clock" lines and its header.
    clock: list[tuple[float, float]] = field(default_factory=list)
    #: The journal's time at which ``elapsed_s`` is 0.
    zero: float = 0.0

    def elapsed(self) -> list[tuple[float, dict[str, float]]]:
        """The samples with their time counted from ``zero``, as the report functions take them."""
        return [(round(t - self.zero, 3), values) for t, values in self.samples]

    def wall(self, t: float) -> float | None:
        """The wall clock at journal time ``t``, from the nearest note of it at or after ``t`` (after a
        correction of the Pi's clock the later note is the one to trust), else the last before."""
        if not self.clock:
            return None
        later = [(jt, w) for jt, w in self.clock if jt >= t]
        jt, w = later[0] if later else self.clock[-1]
        return w - (jt - t)

    def columns(self, car: cars.Car) -> list[str]:
        """The columns that have a value somewhere: standard readings in their usual order, then the car's own."""
        seen = {k for _, values in self.samples for k in values}
        own = [r.column for r in car.readings if r.column in seen]
        return [k for k in PIDS if k in seen] + list(dict.fromkeys(own))

    def log_csv(self, car: cars.Car) -> str:
        """The rows as ``log.csv`` text: the same header and number format the logger writes."""
        units = {k: p.unit for k, p in PIDS.items()}
        units.update({r.column: r.unit for r in car.readings})
        columns = self.columns(car)
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\r\n")
        writer.writerow(["timestamp", "elapsed_s"] + [f"{k} ({units[k]})" for k in columns])
        for t, values in self.samples:
            wall = self.wall(t)
            stamp = "" if wall is None else datetime.fromtimestamp(wall, tz=timezone.utc).isoformat(timespec="milliseconds")
            writer.writerow([stamp, f"{t - self.zero:.3f}"] + [f"{values[k]:.3f}" if k in values else "" for k in columns])
        return out.getvalue()


def build(facts: Iterable[dict], zero: float = 0.0) -> Rows:
    out = Rows(zero=zero)
    row: dict[str, float] | None = None
    last_rpm: float | None = None
    for fact in facts:
        kind, t = fact["kind"], fact["t"]
        if kind == "event" and fact.get("ev") == "clock" and "wall" in fact:
            out.clock.append((t, float(fact["wall"])))
        elif kind == "volts":
            out.voltage.append((t, last_rpm, fact["value"]))
        elif kind == "reading":
            values = {k: v for k, v in fact["values"].items() if v is not None}
            if "rpm" in fact["values"]:
                last_rpm = values.get("rpm")
            # A second engine speed in the same millisecond is the same row: no two rows of log.csv
            # carry the same time (the decoder pairs the hidden items with the rows by it).
            if values and ("rpm" in values or row is None) and not (
                    row is not None and f"{t - zero:.3f}" == f"{out.samples[-1][0] - zero:.3f}"):
                row = {}
                out.samples.append((t, row))
            if row is not None:
                row.update(values)
        elif kind in ("error", "silent"):
            last_rpm = None  # the car or the adapter stopped answering: the last engine speed is old news
    return out
