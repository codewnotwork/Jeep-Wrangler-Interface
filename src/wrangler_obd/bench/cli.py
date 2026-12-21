"""``wrangler-obd bench`` and ``wrangler-obd bench-files``."""

from __future__ import annotations

import shutil
import string
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from . import link as link_mod
from .runner import Bench, refuse_on_pi

FEATHER_FILES = Path(__file__).parent / "feather"
#: Files that go on the CIRCUITPY drive, from this package.
BOARD_FILES = {"code.py": FEATHER_FILES / "code.py", "boot.py": FEATHER_FILES / "boot.py",
               "guard.py": Path(__file__).parent / "guard.py"}
#: Libraries the firmware needs in CIRCUITPY/lib. Shipped here as .py source (MIT, from
#: Adafruit), so they work on any CircuitPython version and no bundle download is needed.
LIBRARIES = ["adafruit_mcp2515", "adafruit_bus_device"]
LIB_FILES = FEATHER_FILES / "lib"


def default_out() -> Path:
    return Path.home() / "Documents" / "jeep-data" / datetime.now().strftime("bench-%Y-%m-%d %H%M")


def find_circuitpy() -> Path | None:
    roots = [Path(f"{d}:/") for d in string.ascii_uppercase] if sys.platform == "win32" else \
        [p for base in (Path("/media"), Path("/run/media"), Path("/Volumes")) if base.exists() for p in base.rglob("CIRCUITPY")]
    for root in roots:
        try:
            if (root / "boot_out.txt").exists() and (root.name == "CIRCUITPY" or "CircuitPython" in (root / "boot_out.txt").read_text(errors="ignore")):
                return root
        except OSError:
            continue
    return None


def install(drive: Path, echo=print) -> int:
    for name, src in BOARD_FILES.items():
        shutil.copyfile(src, drive / name)
        echo(f"Copied {name}")
    lib = drive / "lib"
    lib.mkdir(exist_ok=True)
    for name in LIBRARIES:
        # an .mpy copy from a bundle would be found first and may not match this
        # CircuitPython version, so the source copy replaces any older one
        shutil.rmtree(lib / name, ignore_errors=True)
        shutil.copytree(LIB_FILES / name, lib / name, ignore=shutil.ignore_patterns("__pycache__", "LICENSE"))
        echo(f"Copied lib/{name}")
    missing = [name for name in LIBRARIES if not (lib / name / "__init__.py").exists()]
    if missing:
        echo("Could not copy to CIRCUITPY/lib: " + ", ".join(missing) + ". Is the drive full or read-only?")
        return 1
    echo("Done. Press the board's reset button once so the new boot.py takes effect.")
    return 0


def run_script(lines, bench, stop, echo=print, sleep=time.sleep) -> None:
    """Run bench commands from a script. ``wait <seconds>`` pauses; # starts a comment."""
    for raw in lines:
        line = raw.split("#", 1)[0].strip()
        if not line or stop.is_set():
            continue
        if line.lower() in ("quit", "exit", "q"):
            break
        parts = line.split()
        if parts[0].lower() == "wait" and len(parts) == 2:
            end = time.monotonic() + float(parts[1])
            while time.monotonic() < end and not stop.is_set():
                sleep(min(0.2, max(0.0, end - time.monotonic())))
            continue
        echo("> " + line)
        reply = bench.command(line)
        if reply:
            echo(reply)


def main(args) -> int:
    if args.command == "bench-files":
        drive = Path(args.drive) if args.drive else find_circuitpy()
        if drive is None:
            print("Could not find the CIRCUITPY drive. Plug the Feather in, or pass --drive E:\\", file=sys.stderr)
            return 2
        return install(drive)

    why = refuse_on_pi()
    if why:
        print("Not starting: " + why, file=sys.stderr)
        return 2
    board = link_mod.find_bench([args.board] if args.board else None)
    if board is None:
        print("Could not find the bench board. Check that the Feather is plugged in and has the bench "
              "program (wrangler-obd bench-files), then try again.", file=sys.stderr)
        return 2
    out = Path(args.out) if args.out else default_out()
    bench = Bench(board, out_dir=out)
    print(f"Bench board on {board.port}. Logging to {out}")
    print("Switch the gauge on. The board answers only once it has heard the gauge ask and nobody else answer.")
    print("Type help for commands, quit to finish.")

    stop = threading.Event()

    def scripted() -> None:
        run_script(Path(args.script).read_text(encoding="utf-8").splitlines(), bench, stop)
        stop.set()

    def keyboard() -> None:
        for line in sys.stdin:
            line = line.strip()
            if line.lower() in ("quit", "exit", "q"):
                break
            reply = bench.command(line)
            if reply:
                print(reply, flush=True)
        stop.set()

    threading.Thread(target=scripted if getattr(args, "script", None) else keyboard, daemon=True).start()
    try:
        bench.run(stop.is_set)
    except KeyboardInterrupt:
        pass
    summary = bench.close()
    print(f"Saved {out}: {len(summary['requests'])} kinds of request in {summary['duration_s']} s")
    time.sleep(0.1)
    return 0
