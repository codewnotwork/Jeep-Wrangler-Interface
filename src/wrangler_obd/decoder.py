"""Work out what the truck's hidden data items are, from the drives the Pi recorded.

On normal drives the Pi reads a few hidden items on every pass (``itemwatch.py``)
and writes them to ``items.csv`` next to ``log.csv``, stamped with the pass's
time. Here each answer is paired with the standard readings of the same pass,
across the most recent drives, and every item that changes is tried against
every reading. An item's bytes are read the usual ways: each byte on its own
(A, B, ...), each pair as one number (AB, BC, ...; also signed when it swings
around zero) and four bytes as one (ABCD).

* **Match**: a straight-line fit with correlation 0.97 or better over enough
  samples. The fitted scale and offset say how to read it, in the nicest units
  (e.g. "AB / 4 = rpm", "AB / 64 = °F").
* **State**: a handful of values that split the readings into clear groups, such
  as a gear (each value with its own engine rpm per mph) or an on/off.
* **Flag**: one bit of a byte that goes with a reading (closed throttle, a fan).
* **Counter**: only ever counts up, within drives and from one drive to the next.
* **Learned**: steady within each drive but different between drives, like the
  adaptive values the computer keeps (fuel trims, idle, the transmission's
  clutch volume indexes).
* **Possible**: a weaker fit (0.85 to 0.97), worth a look.
* **Unexplained**: changes, but fits nothing yet.

Items that never changed are only counted, apart from text (part numbers,
calibration names). Findings are leads, not facts: they come with their
strength and sample counts. A strong match becomes a named reading in
``extras.py`` once it is checked against something independent.

The report goes to ``<data_dir>/decoder/decoder-report.md`` and ``.json``.
Standard library only, like the rest of the app.
"""

from __future__ import annotations

import csv
import json
import math
import time
from collections import Counter, defaultdict
from datetime import datetime
from itertools import compress
from operator import itemgetter, mul
from pathlib import Path
from typing import Iterable, Sequence

from .pids import PIDS, to_imperial

SCHEMA = "wrangler-decoder/1"
ITEMS_FILE = "items.csv"
FOLDER = "decoder"
REPORT_JSON = "decoder-report.json"
REPORT_MD = "decoder-report.md"
MAX_DRIVES = 30          #: the most recent drives with hidden items that are analysed
MAX_BYTES = 32           #: longer answers are looked at in their first 32 bytes
MIN_PAIRS = 20           #: fewest paired samples for a match or a state
MIN_DISTINCT = 6         #: a reading or an item needs this many different values to fit a line
MATCH_R = 0.97
POSSIBLE_R = 0.85
STATE_ETA = 0.6          #: share of a reading's spread explained by an item's few values (3 to 8 of them)
SPLIT = 0.9              #: an on/off value or bit that splits a reading this cleanly (0 = not at all, 1 = fully)
MAX_STATE_VALUES = 8
MIN_SHARE = 0.05         #: a flag bit must be on (and off) at least this share of the time
KMH_PER_MPH = 1.609344
GEARING = "rpm_per_mph"  #: derived: engine rpm per mph, which steps with the gear
MIN_GEARING_KMH = 10.0

LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_NICE = (1, 2, 4, 5, 8, 10, 16, 20, 32, 40, 50, 64, 100, 128, 200, 256, 500, 512, 1000, 1024, 2048, 4096,
         10000, 65536)
_SPECIAL = ((100 / 255, "× 100 / 255"), (100 / 128, "× 100 / 128"), (255 / 100, "× 2.55"))
#: Other units a reading may be stored in: (unit, factor, offset) from the metric unit.
_VIEWS = {"°C": (("°F", 1.8, 32.0),), "km/h": (("mph", 1 / KMH_PER_MPH, 0.0),), "kPa": (("psi", 0.145038, 0.0),)}


# -- reading the drives -------------------------------------------------------------


def drives_with_items(data_dir: Path, max_drives: int = MAX_DRIVES) -> list[Path]:
    """The most recent drive folders that have both items.csv and log.csv, oldest first."""
    data_dir = Path(data_dir)
    if not data_dir.is_dir():
        return []
    found = sorted(p for p in data_dir.iterdir() if p.is_dir() and (p / ITEMS_FILE).is_file() and (p / "log.csv").is_file())
    return found[-max_drives:] if max_drives else found


def _signal_names(drives: Sequence["Drive"]) -> dict[str, tuple[str, str]]:
    """(name, unit) of every reading in the drives' logs, plus the derived rpm per mph."""
    from . import extras

    extra_names = {f"x_{e.key}": e.name for e in extras.EXTRAS + extras.TRAX}
    out: dict[str, tuple[str, str]] = {}
    for drive in drives:
        for key, unit in drive.units.items():
            if key in out:
                continue
            if key in PIDS:
                out[key] = (PIDS[key].name, PIDS[key].unit)
            elif key == GEARING:
                out[key] = ("Engine rpm per mph (steps with the gear)", "rpm/mph")
            else:
                out[key] = (extra_names.get(key, key), unit)
    return dict(sorted(out.items()))


class Drive:
    """One drive's standard readings, by pass, with gaps filled from the nearest reading."""

    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)
        self.name = self.folder.name
        self.row_of: dict[str, int] = {}
        self.columns: dict[str, list[float]] = {}
        self.units: dict[str, str] = {}
        self._read_log()

    def _read_log(self) -> None:
        with open(self.folder / "log.csv", newline="", encoding="utf-8") as fh:
            reader = csv.reader(fh)
            header = next(reader, None)
            if not header or header[:2] != ["timestamp", "elapsed_s"]:
                return
            keys, units = [], []
            for h in header[2:]:
                key, _, unit = h.partition(" (")
                keys.append(key)
                units.append(unit.rstrip(")"))
            cols: list[list[float]] = [[] for _ in keys]
            nan = math.nan
            for row in reader:
                if len(row) < 2 or not row[1]:
                    continue
                self.row_of[row[1]] = len(self.row_of)
                cells = row[2:]
                for i, col in enumerate(cols):
                    cell = cells[i] if i < len(cells) else ""
                    try:
                        col.append(float(cell) if cell else nan)
                    except ValueError:
                        col.append(nan)
        for key, unit, col in zip(keys, units, cols):
            if any(v == v for v in col):
                _fill(col)
                self.columns[key] = col
                self.units[key] = unit
        rpm, speed = self.columns.get("rpm"), self.columns.get("speed")
        if rpm and speed:
            self.columns[GEARING] = [r / (s / KMH_PER_MPH) if s >= MIN_GEARING_KMH and r == r else math.nan
                                     for r, s in zip(rpm, speed)]
            self.units[GEARING] = "rpm/mph"


def _fill(col: list[float]) -> None:
    """Fill gaps with the last reading before them (the first reading for the start)."""
    last = next((v for v in col if v == v), math.nan)
    for i, v in enumerate(col):
        if v == v:
            last = v
        else:
            col[i] = last


def read_items(folder: Path) -> Iterable[tuple[str, str, str]]:
    """(elapsed_s as written, "module item", raw hex) for each answer in items.csv."""
    with open(Path(folder) / ITEMS_FILE, newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader, None)
        if not header or header[:4] != ["elapsed_s", "module", "item", "raw"]:
            return
        for row in reader:
            if len(row) >= 4 and row[3]:
                yield row[0], f"{row[1]} {row[2]}", row[3]


# -- the maths ------------------------------------------------------------------------


def _fit(xs: Sequence[float], ys: Sequence[float], sx: float | None = None, sxx: float | None = None) -> tuple[float, float, float] | None:
    """(r, a, b) for ys ≈ a·xs + b, or None when either side does not vary."""
    n = len(xs)
    if n < 3:
        return None
    sx = sum(xs) if sx is None else sx
    sxx = sum(map(mul, xs, xs)) if sxx is None else sxx
    sy, syy, sxy = sum(ys), sum(map(mul, ys, ys)), sum(map(mul, xs, ys))
    vx, vy, cxy = sxx - sx * sx / n, syy - sy * sy / n, sxy - sx * sy / n
    if vx <= 1e-9 * max(1.0, abs(sxx)) or vy <= 1e-9 * max(1.0, abs(syy)):
        return None
    r = max(-1.0, min(1.0, cxy / math.sqrt(vx * vy)))
    a = cxy / vx
    return r, a, (sy - a * sx) / n


def _eta2(groups: Sequence[float], ys: Sequence[float]) -> tuple[float, dict]:
    """Share of the spread of ``ys`` explained by the groups, and each group's (count, mean)."""
    acc: dict = defaultdict(lambda: [0, 0.0])
    for g, y in zip(groups, ys):
        a = acc[g]
        a[0] += 1
        a[1] += y
    n = len(ys)
    mean = sum(ys) / n
    total = sum((y - mean) ** 2 for y in ys)
    if total <= 1e-12:
        return 0.0, {}
    between = sum(c * (s / c - mean) ** 2 for c, s in acc.values())
    return between / total, {g: (c, s / c) for g, (c, s) in acc.items()}


def _ranks(ys: Sequence[float]) -> list[float]:
    """Rank of each value from 1 (smallest), equal values sharing the middle rank."""
    order = sorted(range(len(ys)), key=ys.__getitem__)
    ranks = [0.0] * len(ys)
    i, n = 0, len(ys)
    while i < n:
        j, y = i, ys[order[i]]
        while j + 1 < n and ys[order[j + 1]] == y:
            j += 1
        mid = (i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[order[k]] = mid
        i = j + 1
    return ranks


def _split(on: Sequence[int], ranks: Sequence[float]) -> float:
    """How cleanly an on/off value splits a reading: 1 when every "on" reading is above (or
    below) every "off" one, 0 when they are mixed at random. Twice the distance of the
    rank-sum AUC from one half."""
    n1 = sum(on)
    n0 = len(on) - n1
    if not n1 or not n0:
        return 0.0
    auc = (sum(compress(ranks, on)) - n1 * (n1 + 1) / 2) / (n1 * n0)
    return abs(auc - 0.5) * 2


def _nice_scale(a: float) -> tuple[str, float] | None:
    m = abs(a)
    for k in _NICE:
        if abs(m * k - 1) <= 0.02:
            return ("" if k == 1 else f"/ {k}"), 1 / k
        if k > 1 and abs(m / k - 1) <= 0.02:
            return f"× {k}", float(k)
    for v, text in _SPECIAL:
        if abs(m / v - 1) <= 0.02:
            return text, v
    return None


def _round_offset(b: float, tol: float) -> float | None:
    """The roundest number within ``tol`` of ``b``: zero, else the nearest multiple of 100, 10, 5 or 1.

    A fitted offset carries a little noise (a reading taken a moment before the item, a value
    truncated on the way in), so 1.2 rpm on an item that spans 1,800 rpm is read as no offset.
    """
    if abs(b) <= tol:
        return 0.0
    for step in (100, 10, 5, 1):
        v = round(b / step) * step
        if abs(b - v) <= tol:
            return float(v)
    return None


def _number(v: float) -> str:
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return f"{v:.4g}"


def formula(part: str, a: float, b: float, unit: str, spread: float) -> dict:
    """How to read the item: the nicest of ``a·raw + b`` in the reading's own unit or a common other one."""
    best = None
    for name, factor, offset in ((unit, 1.0, 0.0),) + _VIEWS.get(unit, ()):
        a2, b2 = a * factor, b * factor + offset
        tol = max(0.02 * spread * abs(factor), 0.5 if abs(factor) >= 1 else 0.05)
        scale = _nice_scale(a2)
        b_round = _round_offset(b2, tol)
        b_nice = b_round is not None
        score = (0 if scale else 2) + (0 if b_nice else 1) + (0 if name == unit else 0.1)
        if best is None or score < best[0]:
            best = (score, name, a2, b2, scale, b_round if b_nice else b2, b_nice)
    _, name, a2, b2, scale, b_shown, b_nice = best
    sign = "−" if a2 < 0 else ""
    if scale:
        text = f"{sign}{part} {scale[0]}".strip() if scale[0] else f"{sign}{part}"
    else:
        text = f"{sign}{part} × {abs(a2):.4g}"
    if b_nice and b_shown == 0:
        pass
    elif b_shown < 0:
        text += f" − {_number(abs(b_shown))}"
    else:
        text += f" + {_number(b_shown)}"
    return {"formula": text, "unit": name, "scale": round(a2, 6), "offset": round(b2, 3), "tidy": bool(scale and b_nice)}


# -- one item ------------------------------------------------------------------------------


def _parts(raws: Sequence[bytes]) -> list[tuple[str, list[float]]]:
    """The ways of reading the bytes that change: (name, values)."""
    length = min(len(raws[0]), MAX_BYTES)
    varies = [len({r[i] for r in raws}) > 1 for i in range(length)]
    out: list[tuple[str, list[float]]] = []
    for i in range(length):
        if not varies[i]:
            continue
        one = [float(r[i]) for r in raws]
        out.append((LETTERS[i] if i < 26 else f"byte {i + 1}", one))
        if min(one) < 0x40 and max(one) >= 0xC0:
            out.append((f"{LETTERS[i] if i < 26 else f'byte {i + 1}'} signed", [v - 256 if v >= 128 else v for v in one]))
        if i + 1 < length:
            two = [float(r[i] << 8 | r[i + 1]) for r in raws]
            name = (LETTERS[i] + LETTERS[i + 1]) if i + 1 < 26 else f"bytes {i + 1}-{i + 2}"
            out.append((name, two))
            if min(two) < 0x4000 and max(two) >= 0xC000:
                out.append((f"{name} signed", [v - 65536 if v >= 32768 else v for v in two]))
    if length == 4 and (varies[0] or varies[1]):
        out.append(("ABCD", [float(int.from_bytes(r[:4], "big")) for r in raws]))
    return out


def _text(raw: bytes) -> str | None:
    if len(raw) < 4:
        return None
    printable = sum(0x20 <= b < 0x7F for b in raw)
    if printable / len(raw) < 0.8:
        return None
    return "".join(chr(b) if 0x20 <= b < 0x7F else "·" for b in raw).strip()


def analyse_item(key: str, samples: list[tuple[int, int, bytes]], drives: list["Drive"],
                 names: dict[str, tuple[str, str]]) -> dict:
    """Everything worth saying about one item.

    ``samples`` are (drive index, row in that drive's log, answer), in time order: drive by
    drive, oldest first.
    """
    length = Counter(len(r) for _, _, r in samples).most_common(1)[0][0]
    samples = [s for s in samples if len(s[2]) == length]
    raws = [r for _, _, r in samples]
    module, item = key.split(" ", 1)
    per_drive = Counter(d for d, _, _ in samples)
    out: dict = {"item": key, "module": module, "request": item.replace(":", ""), "bytes": length,
                 "samples": len(samples), "drives": len(per_drive), "class": "unexplained"}
    distinct = set(raws)
    hexes = [r.hex().upper() for r in raws]
    out["values"] = {"distinct": len(distinct), "last": hexes[-1], "min": min(hexes), "max": max(hexes)}
    if len(distinct) == 1:
        out["class"] = "still"
        text = _text(raws[0])
        if text:
            out["class"], out["text"] = "text", text
        return out

    # Learned: one value all through each drive, different from drive to drive.
    by_drive: dict[int, set] = defaultdict(set)
    for d, _, r in samples:
        by_drive[d].add(r)
    steady = [d for d in by_drive if per_drive[d] >= 3]
    if (len(steady) >= 2 and all(len(v) == 1 for v in by_drive.values())
            and len({next(iter(by_drive[d])) for d in steady}) >= 2):
        out["class"] = "learned"
        out["learned"] = [{"drive": drives[d].name, "raw": next(iter(v)).hex().upper(), "samples": per_drive[d]}
                          for d, v in sorted(by_drive.items())]
        return out

    # Each reading at the moment of each answer (samples are already in drive order).
    rows_by_drive: dict[int, list[int]] = defaultdict(list)
    for d, row, _ in samples:
        rows_by_drive[d].append(row)
    signals = []   # (signal, positions with a reading or None for all, readings there)
    for sig in names:
        values: list[float] = []
        for d, rows in rows_by_drive.items():
            col = drives[d].columns.get(sig)
            if col is None:
                values.extend([math.nan] * len(rows))
            elif len(rows) == 1:
                values.append(col[rows[0]])
            else:
                values.extend(itemgetter(*rows)(col))
        if all(v == v for v in values):
            signals.append((sig, None, values))
        else:
            keep = [i for i, v in enumerate(values) if v == v]
            if len(keep) >= MIN_PAIRS:
                signals.append((sig, keep, [values[i] for i in keep]))
    parts = _parts(raws)
    rank_cache: dict[int, list[float]] = {}

    def ranks(idx: int) -> list[float]:
        if idx not in rank_cache:
            rank_cache[idx] = _ranks(signals[idx][2])
        return rank_cache[idx]

    fits = []        # (|r|, part, signal, r, a, b, pairs, spread of the reading)
    for sig, keep, ys in signals:
        if len(ys) < MIN_PAIRS or len(set(ys)) < MIN_DISTINCT:
            continue
        spread = max(ys) - min(ys)
        for name, xs_all in parts:
            xs = xs_all if keep is None else [xs_all[i] for i in keep]
            if len(set(xs)) < MIN_DISTINCT:
                continue
            fit = _fit(xs, ys)
            if fit:
                fits.append((abs(fit[0]), name, sig, fit[0], fit[1], fit[2], len(xs), spread))
    fits.sort(key=lambda f: -f[0])
    if fits:
        # Parts that differ only by a byte that never changed (C and CD, or B and AB) fit equally
        # well. Show the tidiest way to read it: a round scale, then the smallest offset, then
        # the fewest bytes.
        tied = [(formula(f[1], f[4], f[5], names[f[2]][1], f[7]), f) for f in fits if fits[0][0] - f[0] <= 1e-9]
        how, best = min(tied, key=lambda x: (not x[0]["tidy"], round(abs(x[0]["offset"])), len(x[1][1])))
        r_abs, part, sig, r, a, b, n, spread = best
        out["best"] = {"part": part, "signal": sig, "name": names[sig][0], "r": round(r, 4), "samples": n, **how}
        seen, also = {sig}, []
        for f in fits:
            if f is not best and f[1] == part and f[2] not in seen:
                seen.add(f[2])
                also.append({"signal": f[2], "name": names[f[2]][0], "r": round(f[3], 3)})
                if len(also) == 3:
                    break
        out["also"] = also
        if r_abs >= MATCH_R:
            out["class"] = "match"
        elif r_abs >= POSSIBLE_R:
            out["class"] = "possible"

    # States: an item (or one byte of it) with a few values that split a reading into groups.
    if out["class"] != "match":
        state = _best_state(parts, signals, names, ranks)
        if state:
            out["state"] = state
            out["class"] = "state"

    # Counters: only ever count up, within each drive and from one drive to the next.
    if out["class"] not in ("match", "state") and len(per_drive) >= 2:
        counter = _counter(parts)
        if counter:
            out["counter"] = counter
            out["class"] = "counter"

    # Flags: single bits that go with a reading.
    if out["class"] in ("unexplained", "possible"):
        flags = _flags(raws, signals, names, ranks)
        if flags:
            out["flags"] = flags
            if out["class"] == "unexplained":
                out["class"] = "flags"
    return out


def _best_state(parts, signals, names, ranks) -> dict | None:
    """The part with 2 to 8 values that best splits one of the readings into groups.

    Two values (on/off) are judged by how cleanly they split the reading (``_split``), three
    or more by the share of the reading's spread the groups explain (eta squared).
    """
    best = None      # (strength, measure, part, signal index, values of the part)
    for name, xs_all in parts:
        if " signed" in name:
            continue
        counts = Counter(xs_all)
        if not 2 <= len(counts) <= MAX_STATE_VALUES or sum(1 for c in counts.values() if c >= 2) < 2:
            continue
        for idx, (sig, keep, ys) in enumerate(signals):
            if len(set(ys)) < 3:
                continue
            xs = xs_all if keep is None else [xs_all[i] for i in keep]
            if len(counts) == 2:
                high = max(counts)
                strength, measure = _split([1 if x == high else 0 for x in xs], ranks(idx)), "split"
                ok = strength >= SPLIT
            else:
                strength, measure = _eta2(xs, ys)[0], "eta2"
                ok = strength >= STATE_ETA
            if ok and (best is None or strength > best[0]):
                best = (strength, measure, name, idx, xs)
    if best is None:
        return None
    strength, measure, name, idx, xs = best
    sig, _, ys = signals[idx]
    unit = names[sig][1]
    _, groups = _eta2(xs, ys)
    shown = []
    for value in sorted(groups):
        count, mean = groups[value]
        v, u = to_imperial(mean, unit)
        shown.append({"value": int(value), "count": count, "mean": round(v, 1), "unit": u})
    return {"part": name, "signal": sig, "name": names[sig][0], "strength": round(strength, 3), "measure": measure,
            "groups": shown}


def _counter(parts) -> dict | None:
    """A part that never goes down, over every answer in time order (drives oldest first)."""
    for name, xs in parts:
        if " signed" in name or len(set(xs)) < 4:
            continue
        ups = 0
        for x0, x1 in zip(xs, xs[1:]):
            if x1 < x0:
                break
            ups += x1 > x0
        else:
            if ups >= 3:
                return {"part": name, "increments": ups, "first": int(xs[0]), "last": int(xs[-1])}
    return None


def _flags(raws, signals, names, ranks) -> list[dict]:
    """Single bits, in bytes with 3 to 32 values, that split a reading cleanly (on/off flags)."""
    out = []
    length = min(len(raws[0]), MAX_BYTES)
    n = len(raws)
    for i in range(length):
        column = [r[i] for r in raws]
        if not 3 <= len(set(column)) <= 32:
            continue
        for bit in range(8):
            bits_all = [b >> bit & 1 for b in column]
            on_all = sum(bits_all)
            if not MIN_SHARE * n <= on_all <= (1 - MIN_SHARE) * n:
                continue
            best = None
            for idx, (sig, keep, ys) in enumerate(signals):
                if len(set(ys)) < 3:
                    continue
                bits = bits_all if keep is None else [bits_all[j] for j in keep]
                strength = _split(bits, ranks(idx))
                if strength >= SPLIT and (best is None or strength > best[0]):
                    best = (strength, sig, bits, ys)
            if best:
                strength, sig, bits, ys = best
                unit = names[sig][1]
                on = sum(bits)
                when_on = to_imperial(sum(compress(ys, bits)) / on, unit)
                when_off = to_imperial((sum(ys) - sum(compress(ys, bits))) / (len(bits) - on), unit)
                out.append({"part": LETTERS[i] if i < 26 else f"byte {i + 1}", "bit": bit, "signal": sig,
                            "name": names[sig][0], "strength": round(strength, 3), "on_share": round(on_all / n, 3),
                            "mean_when_on": round(when_on[0], 1), "mean_when_off": round(when_off[0], 1),
                            "unit": when_on[1]})
    out.sort(key=lambda f: -f["strength"])
    return out[:4]


# -- the whole report ---------------------------------------------------------------------------

CLASS_ORDER = ("match", "state", "counter", "learned", "flags", "possible", "unexplained", "text", "still")


def survey_item_count(data_dir: Path) -> int | None:
    """How many items the newest survey found (from survey-catalog.json in a survey drive), if any."""
    newest = None
    for path in Path(data_dir).glob("*/survey-catalog.json"):
        if newest is None or path.stat().st_mtime > newest.stat().st_mtime:
            newest = path
    if newest is None:
        return None
    try:
        state = json.loads(newest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return sum(1 for m in state.get("modules", {}).values() for k in m.get("items", {}) if k[:2] in ("21", "22"))


def analyse(data_dir: Path, max_drives: int = MAX_DRIVES) -> dict:
    """Pair every hidden-item answer in the recent drives with its pass's readings and look at each item."""
    started = time.monotonic()
    folders = drives_with_items(data_dir, max_drives)
    drives: list[Drive] = []
    items: dict[str, list[tuple[int, int, bytes]]] = defaultdict(list)
    reads = unmatched = 0
    for folder in folders:
        try:
            drive = Drive(folder)
        except (OSError, csv.Error, UnicodeDecodeError):
            continue
        d = len(drives)
        drives.append(drive)
        try:
            for t, key, raw in read_items(folder):
                row = drive.row_of.get(t)
                try:
                    data = bytes.fromhex(raw)
                except ValueError:
                    continue
                if row is None:
                    unmatched += 1
                    continue
                items[key].append((d, row, data))
                reads += 1
        except (OSError, csv.Error, UnicodeDecodeError):
            continue
    names = _signal_names(drives)
    results = [analyse_item(key, samples, drives, names) for key, samples in sorted(items.items()) if samples]
    rank = {c: i for i, c in enumerate(CLASS_ORDER)}

    def strength(r: dict) -> float:
        if "state" in r:
            return r["state"]["strength"]
        if "flags" in r and r["class"] == "flags":
            return r["flags"][0]["strength"]
        if "best" in r:
            return abs(r["best"]["r"])
        return 0.0

    results.sort(key=lambda r: (rank.get(r["class"], 99), -strength(r), r["item"]))
    counts = Counter(r["class"] for r in results)
    return {
        "schema": SCHEMA, "generated_at": datetime.now().isoformat(timespec="seconds"),
        "seconds": round(time.monotonic() - started, 1),
        "drives": [d.name for d in drives], "reads": reads, "reads_without_a_log_row": unmatched,
        "survey_items": survey_item_count(data_dir), "items_seen": len(results),
        "counts": {c: counts.get(c, 0) for c in CLASS_ORDER},
        "items": results,
    }


def run(data_dir: Path, max_drives: int = MAX_DRIVES) -> dict:
    """Analyse and save the report (JSON and Markdown) under ``<data_dir>/decoder``. Returns the report."""
    doc = analyse(data_dir, max_drives)
    out = Path(data_dir) / FOLDER
    out.mkdir(parents=True, exist_ok=True)
    (out / REPORT_JSON).write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / REPORT_MD).write_text(to_markdown(doc), encoding="utf-8")
    return doc


def load(data_dir: Path) -> dict | None:
    try:
        return json.loads((Path(data_dir) / FOLDER / REPORT_JSON).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def stale(data_dir: Path, doc: dict | None = None) -> bool:
    """True when there are drives with hidden items that the saved report has not looked at."""
    folders = [p.name for p in drives_with_items(data_dir)]
    if not folders:
        return False
    doc = load(data_dir) if doc is None else doc
    return doc is None or folders[-1] not in doc.get("drives", [])


def summary(doc: dict | None, top: int = 12) -> dict | None:
    """The part of the report the app shows: counts and the strongest findings of each kind."""
    if not doc:
        return None
    by_class: dict[str, list] = defaultdict(list)
    for r in doc["items"]:
        by_class[r["class"]].append(r)
    keep = {c: by_class[c][:top] for c in ("match", "state", "counter", "learned", "flags", "possible")}
    return {k: doc[k] for k in ("generated_at", "drives", "reads", "survey_items", "items_seen", "counts")} | {"top": keep}


# -- words -------------------------------------------------------------------------------------------------


def _range(r: dict) -> str:
    v = r["values"]
    return f"{v['min']}–{v['max']} ({v['distinct']} values)"


def _strength(r: float) -> str:
    return f"{abs(r):.3f}" + (" (falls as it rises)" if r < 0 else "")


def _n(count: int, one: str, many: str) -> str:
    return f"{count:,} {one if count == 1 else many}"


def to_markdown(doc: dict) -> str:
    c = doc["counts"]
    survey = doc.get("survey_items")
    drives = doc["drives"]
    span = f" ({drives[0]} to {drives[-1]})" if len(drives) > 1 else (f" ({drives[0]})" if drives else "")
    never = c["still"] + c["text"]
    lines = ["# Hidden engine data: what the items seem to be", "",
             f"From {_n(len(drives), 'drive', 'drives')}{span}, {_n(doc['reads'], 'answer', 'answers')}. "
             f"Items read so far: {doc['items_seen']:,}" + (f" of the {survey:,} the survey found." if survey else ".") + " "
             f"{_n(c['match'], 'matches a reading', 'match a reading')}, {_n(c['state'], 'looks like a state', 'look like states')}, "
             f"{_n(c['counter'], 'counts up', 'count up')}, "
             f"{_n(c['learned'], 'looks learned', 'look learned')} (steady in a drive, different between drives), "
             f"{_n(c['flags'], 'has flag bits', 'have flag bits')}, {_n(c['possible'], 'is a possible match', 'are possible matches')}, "
             f"{_n(c['unexplained'], 'changes but fits nothing yet', 'change but fit nothing yet')}, and "
             f"{_n(never, 'has never changed', 'have never changed')}"
             + (f" ({_n(c['text'], 'holds', 'hold')} text)." if c["text"] else "."), "",
             "These are leads, not facts. A match is only as good as the drives behind it: one drive that just "
             "warmed up makes every temperature, the run time and the fuel level look alike. Check a strong one "
             "against something independent before relying on it.", ""]
    items = doc["items"]

    def section(title: str, cls: str, header: list[str], row) -> None:
        chosen = [r for r in items if r["class"] == cls]
        if not chosen:
            return
        lines.extend([f"## {title} ({len(chosen)})", "", "| " + " | ".join(header) + " |",
                      "|" + "---|" * len(header)])
        for r in chosen:
            lines.append("| " + " | ".join(row(r)) + " |")
        lines.append("")

    def best_text(r: dict) -> list[str]:
        b = r["best"]
        also = ", ".join(f"{a['name']} {abs(a['r']):.2f}" for a in r.get("also", []))
        return [f"`{r['item']}`", b["name"], f"{b['unit']} = {b['formula']}", _strength(b["r"]),
                f"{b['samples']} ({r['drives']} drive{'s' if r['drives'] != 1 else ''})", also]

    section("Matches", "match", ["Item", "Follows", "How to read it", "Strength (r)", "Samples", "Also close"], best_text)

    def state_text(r: dict) -> list[str]:
        s = r["state"]
        groups = "; ".join(f"{g['value']}: {g['mean']} {g['unit']} ({g['count']}×)" for g in s["groups"])
        return [f"`{r['item']}`", f"{s['part']}", s["name"], f"{s['strength']:.2f}", groups]

    section("States", "state", ["Item", "Part", "Splits", "Strength", "Value: average reading (count)"], state_text)

    def counter_text(r: dict) -> list[str]:
        k = r["counter"]
        hint = f"{r['best']['name']} {abs(r['best']['r']):.2f}" if "best" in r else ""
        return [f"`{r['item']}`", k["part"], f"{k['first']} → {k['last']}", str(k["increments"]), hint]

    section("Counters", "counter", ["Item", "Part", "From → to", "Steps up", "Closest reading"], counter_text)

    def learned_text(r: dict) -> list[str]:
        vals = ", ".join(f"{x['drive'][:15]}: {x['raw']}" for x in r["learned"][-6:])
        return [f"`{r['item']}`", vals]

    section("Learned values", "learned", ["Item", "Value by drive (newest 6)"], learned_text)

    def flag_text(r: dict) -> list[str]:
        f = r["flags"][0]
        return [f"`{r['item']}`", f"{f['part']} bit {f['bit']}", f["name"], f"{f['strength']:.2f}",
                f"{f['mean_when_on']} on / {f['mean_when_off']} off {f['unit']}", f"{f['on_share'] * 100:.0f}%"]

    section("Flag bits", "flags", ["Item", "Bit", "Goes with", "Strength", "Average reading", "Time on"], flag_text)
    section("Possible matches", "possible", ["Item", "Closest", "How it would read", "Strength (r)", "Samples", "Also close"],
            best_text)

    def unexplained_text(r: dict) -> list[str]:
        hint = f"{r['best']['name']} {abs(r['best']['r']):.2f}" if "best" in r else "nothing"
        return [f"`{r['item']}`", str(r["bytes"]), _range(r), str(r["samples"]), hint]

    section("Changes but fits nothing yet", "unexplained", ["Item", "Bytes", "Values (hex)", "Samples", "Closest"],
            unexplained_text)

    def text_text(r: dict) -> list[str]:
        return [f"`{r['item']}`", r["text"].replace("|", "/")]

    section("Text", "text", ["Item", "Reads as"], text_text)
    lines += ["## How to read this", "",
              "- **Item** is the module's request address and the request, e.g. `7E0 22:B010` is service 22, "
              "item B010 of the engine computer (7E0).",
              "- **Part** letters name the bytes of the answer: A is the first, AB the first two read as one "
              "number (A × 256 + B), ABCD four bytes.",
              "- **How to read it** turns the raw number into the reading, in the unit where the numbers come out "
              "round (the truck often stores °F, or mph, even though OBD reports °C and km/h).",
              "- **Strength** is the correlation: 1.000 is a perfect straight line. Above 0.97 with a few hundred "
              "samples over several drives is a strong lead.",
              "- **Strength** for a state or a flag bit: for on/off, 1.00 means every reading with it on is above "
              "(or below) every reading with it off; for 3 to 8 values, the share of the reading's spread the "
              "values explain. 0.9 or more is clean.",
              "- **States** list each value with the average of the reading it splits. For the 42RLE's gear, "
              "engine rpm per mph steps down with each gear (about 114, 63, 40 and 28 in 1st to overdrive with "
              "3.73 gears and the converter locked).",
              "- Items never read yet are not listed: the Pi works through them a few per pass.", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    import argparse

    from .app import default_data_dir

    parser = argparse.ArgumentParser(prog="wrangler-decode", description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", help="folder with the drives (default: Documents/jeep-data)")
    parser.add_argument("--max-drives", type=int, default=MAX_DRIVES)
    args = parser.parse_args(argv)
    data_dir = Path(args.data_dir) if args.data_dir else default_data_dir()
    doc = run(data_dir, args.max_drives)
    print(f"Looked at {doc['items_seen']} items in {len(doc['drives'])} drives: "
          + ", ".join(f"{v} {k}" for k, v in doc["counts"].items() if v))
    print(f"Report: {data_dir / FOLDER / REPORT_MD}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
