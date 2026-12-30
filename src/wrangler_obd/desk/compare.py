"""Does a drive built from its journal say what the logger in the car said about it?

Two checks, both against the files the logger wrote itself:

* ``rows``: every value in the logger's ``log.csv`` must be in the journal, at that row's
  time. A value that isn't means the journal missed an answer, or it is read differently here.
* ``report``: the report built from the journal, part by part, against the logger's.

Some differences are expected, and ``EXPECTED`` says why. Anything else is a finding.
"""

from __future__ import annotations

import bisect
import csv
import io
import json
import math
import re
from datetime import datetime, timedelta
from pathlib import Path

from .. import journal
from . import build as build_mod, decode

#: Report parts that differ by design, and the reason.
EXPECTED = {
    "generated_at": "when each report was made",
    "log": "rows are cut differently: here one begins at every engine speed reading, so the start-up and "
           "end-of-drive reads and the grouping test are rows too",
    "sampling": "the logger's own account of its grouping test is not in the journal; the counts come from the rows",
    "code_checks": "here every look at the light after the first is counted, the end-of-drive read included",
    "built_from": "only in a report built from a journal",
    "data_source": "not in the logger's reports from before it wrote where the data came from",
    "not_built_from_the_journal_yet": "only in a report built from a journal",
    **{name: "not built from the journal yet" for name in build_mod.NOT_YET},
    "readings_failed": "the same requests, with the reason in this code's words",
}
#: Parts timed by the request that failed, where the logger has the start of its pass.
TIMED = ("contact_gaps", "crank_contact_gaps", "contact_lost_at_s", "cranking", "self_tests", "markers", "key_on_no_start")
#: Parts made from the rows: with the rows cut differently their numbers move a little.
FROM_ROWS = ("log", "fuel_economy", "drive", "charging", "fuel_trims", "coast_down", "trans_temp_b010",
             "segments_between_markers", "sampling", "snapshot")
WHOLE_SECOND = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+\d\d:\d\d")
SLACK_S = 0.002  # both clocks are written to the millisecond


def _differences(a, b, path: str = "") -> list[tuple[str, object, object]]:
    """Every place two documents differ, as (where, in a, in b)."""
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b), key=str):
            out += _differences(a.get(k, "(missing)"), b.get(k, "(missing)"), f"{path}.{k}" if path else str(k))
        return out
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [d for i, (x, y) in enumerate(zip(a, b)) for d in _differences(x, y, f"{path}[{i}]")]
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return [] if math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9) else [(path, a, b)]
    return [] if a == b or _same_second(a, b) else [(path, a, b)]


def _same_second(a, b) -> bool:
    """Two texts alike but for a time written in whole seconds, one second apart: each side rounded its own
    look at the clock, and a second can turn between the two."""
    if not (isinstance(a, str) and isinstance(b, str)):
        return False
    x, y = WHOLE_SECOND.match(a), WHOLE_SECOND.match(b)
    if not (x and y) or a[x.end():] != b[y.end():]:
        return False
    return abs(datetime.fromisoformat(x[0]) - datetime.fromisoformat(y[0])) <= timedelta(seconds=1)


def _relative(a, b) -> float | None:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return abs(a - b) / max(abs(a), abs(b), 1e-9)
    return None


def rows(folder: Path, drive: build_mod.Drive | None = None) -> dict:
    """Look for every value of the logger's ``log.csv`` in the journal at its row's time."""
    folder = Path(folder)
    drive = drive or build_mod.from_folder(folder)
    lines = list(journal.read(journal.find(folder)))
    readings = [f for f in decode.Decoder(drive.car).facts(lines) if f["kind"] == "reading"]
    times = [f["t"] for f in readings]
    with open(folder / "log.csv", newline="", encoding="utf-8") as fh:
        table = list(csv.reader(fh))
    head, table = table[0], [r for r in table[1:] if len(r) == len(table[0])]
    keys = [h.split(" (")[0] for h in head[2:]]
    ticks = [float(r[1]) + drive.rows.zero for r in table]
    cells = found = 0
    missing: list[dict] = []
    for i, row in enumerate(table):
        # A row's readings were asked between its time and the next row's. Both clocks are written
        # to the millisecond, so a reading in the very millisecond of the next row's time can be
        # this row's last (it ran long, and the next began at once): the edges overlap by SLACK_S.
        lo = bisect.bisect_left(times, ticks[i] - SLACK_S)
        hi = bisect.bisect_right(times, ticks[i + 1] + SLACK_S) if i + 1 < len(ticks) else len(times)
        seen: dict[str, set[str]] = {}
        for f in readings[lo:hi]:
            for k, v in f["values"].items():
                if v is not None:
                    seen.setdefault(k, set()).add(f"{v:.3f}")
        for k, cell in zip(keys, row[2:]):
            if cell == "":
                continue
            cells += 1
            if cell in seen.get(k, ()):
                found += 1
            elif len(missing) < 20:
                missing.append({"elapsed_s": row[1], "reading": k, "log_csv": cell, "journal": sorted(seen.get(k, ()))})
    return {"rows": len(table), "values": cells, "found_in_journal": found, "not_found": cells - found,
            "examples_not_found": missing, "rows_built_here": len(drive.rows.samples)}


def report(folder: Path, drive: build_mod.Drive | None = None) -> dict:
    """The report built from the journal against the logger's, part by part."""
    folder = Path(folder)
    drive = drive or build_mod.from_folder(folder)
    theirs = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    ours = drive.report
    parts: dict[str, dict] = {}
    for name in sorted(set(theirs) | set(ours)):
        diffs = _differences(theirs.get(name, "(missing)"), ours.get(name, "(missing)"), name)
        if not diffs:
            parts[name] = {"result": "same"}
            continue
        shifts = [r for r in (_relative(a, b) for _, a, b in diffs) if r is not None]
        part = {"result": "expected" if name in EXPECTED else "moved" if name in FROM_ROWS or (
                    name in TIMED and shifts and len(shifts) == len(diffs) and max(abs(a - b) for _, a, b in diffs) <= 1.0)
                else "different",
                "differences": len(diffs), "examples": [{"where": w, "logger": a, "journal": b} for w, a, b in diffs[:5]]}
        if shifts:
            part["largest_shift_pct"] = round(100 * max(shifts), 3)
        if name in EXPECTED:
            part["why"] = EXPECTED[name]
        parts[name] = part
    return {"parts": parts, "same": sorted(k for k, v in parts.items() if v["result"] == "same"),
            "expected": sorted(k for k, v in parts.items() if v["result"] == "expected"),
            "moved": sorted(k for k, v in parts.items() if v["result"] == "moved"),
            "different": sorted(k for k, v in parts.items() if v["result"] == "different")}


def compare(folder: Path) -> dict:
    drive = build_mod.from_folder(folder)
    return {"folder": str(folder), "drive_id": drive.header.get("drive_id"), "source": drive.header.get("source"),
            "rows": rows(folder, drive), "report": report(folder, drive)}


def to_text(result: dict) -> str:
    r, rep = result["rows"], result["report"]
    out = io.StringIO()
    print(f"{result['folder']}", file=out)
    print(f"  recorded from: {result['source']}", file=out)
    print(f"  log.csv: {r['found_in_journal']} of {r['values']} values in {r['rows']} rows are in the journal"
          + ("" if not r["not_found"] else f" ({r['not_found']} are NOT)"), file=out)
    for m in r["examples_not_found"]:
        print(f"    not found: {m['reading']} at {m['elapsed_s']} s is {m['log_csv']} in log.csv, "
              f"the journal has {', '.join(m['journal']) or 'nothing'}", file=out)
    print(f"  rows built from the journal: {r['rows_built_here']} (the logger wrote {r['rows']})", file=out)
    print(f"  report parts the same: {len(rep['same'])}", file=out)
    for kind, title in (("different", "DIFFERENT"), ("moved", "moved a little (rows cut differently)"), ("expected", "expected to differ")):
        for name in rep[kind]:
            part = rep["parts"][name]
            shift = f", largest shift {part['largest_shift_pct']} %" if "largest_shift_pct" in part else ""
            print(f"  {title}: {name} ({part['differences']} values{shift})" + (f": {part['why']}" if "why" in part else ""), file=out)
            if kind != "expected":
                for e in part["examples"][:3]:
                    print(f"      {e['where']}: logger {e['logger']!r}, journal {e['journal']!r}", file=out)
    return out.getvalue()


def main(argv: list[str]) -> int:
    """``wrangler-obd from-journal <drive folder> [--write]``."""
    import argparse

    p = argparse.ArgumentParser(prog="wrangler-obd from-journal")
    p.add_argument("folder", nargs="+", help="a drive's folder (it must hold journal.jsonl.gz)")
    p.add_argument("--write", action="store_true",
                   help="also write the files built from the journal into a 'from-journal' folder inside the drive's folder")
    args = p.parse_args(argv)
    worst = 0
    for folder in map(Path, args.folder):
        try:
            result = compare(folder)
        except FileNotFoundError as exc:
            print(f"{folder}: {exc}")
            worst = max(worst, 2)
            continue
        print(to_text(result), end="")
        if args.write:
            written = build_mod.write(build_mod.from_folder(folder), folder / "from-journal")
            print(f"  wrote {', '.join(p.name for p in written)} to {folder / 'from-journal'}")
        if result["rows"]["not_found"] or result["report"]["different"]:
            worst = max(worst, 1)
    return worst
