"""How the in-Jeep Pi itself was doing during a drive: its temperature, its power supply, the
adapter's dropouts and resets, restarts of the logger, and the logger's own messages.

One line per event goes into ``pi-health.jsonl`` in the drive's folder as it happens, so a power
cut loses nothing, and the drive carries it to the PC. ``summary`` reduces the file to a few
numbers for ``meta.json`` (``pi-drive.json`` on the PC). It records; it does not judge.

Everything here is extra: whatever goes wrong in it, the drive is recorded as usual.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable

from . import durable

FILE = "pi-health.jsonl"
STARTS_FILE = "health-starts.json"
SAMPLE_S = 30.0
KEPT_MESSAGES = 100     #: messages kept from before the drive (the start, the last upload)
MAX_LINES = 5000        #: per drive: a message that repeats all day must not fill the card

ADAPTER_RESET, ADAPTER_REOPENED, ADAPTER_FAILED = "adapter set up again", "adapter reopened", "adapter not back"

#: Bits of the Pi's "throttled" value. Now, and the same 16 higher: at some time since it booted.
_THROTTLE = {0: "low voltage", 1: "processor slowed", 2: "throttled", 3: "temperature limit"}

_BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
_TEMP = Path("/sys/class/thermal/thermal_zone0/temp")
_THROTTLED = Path("/sys/devices/platform/soc/soc:firmware/get_throttled")

log = logging.getLogger(__name__)


def cpu_temp_c() -> float | None:
    try:
        return round(int(_TEMP.read_text().strip()) / 1000, 1)
    except (OSError, ValueError):
        return None


def throttled() -> int | None:
    """The firmware's low voltage and temperature flags, or None where there are none (not a Pi)."""
    try:
        return int(_THROTTLED.read_text().strip(), 16)
    except (OSError, ValueError):
        pass
    try:
        out = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"throttled=0x([0-9a-fA-F]+)", out)
    return int(m.group(1), 16) if m else None


def flags(value: int, since_boot: bool = False) -> list[str]:
    return [name for bit, name in _THROTTLE.items() if value >> (bit + (16 if since_boot else 0)) & 1]


def _uptime_s() -> float | None:
    try:
        return float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return None


class HealthLog(logging.Handler):
    """One for the logger's whole life; ``begin`` and ``end`` around each drive."""

    def __init__(self, data_dir: Path, details: Callable[[], dict] | None = None, sample_s: float = SAMPLE_S) -> None:
        super().__init__(logging.INFO)
        self.data_dir, self.details, self.sample_s = Path(data_dir), details, sample_s
        self.started = time.monotonic()
        self.starts: int | None = None   #: times the logger was started since the Pi booted
        self._before: deque[dict] = deque(maxlen=KEPT_MESSAGES)
        self._mutex = threading.Lock()
        self._fh = None
        self._t0 = 0.0
        self._lines = 0
        self._over: threading.Event | None = None

    # -- the logger's life -------------------------------------------------------------

    def attach(self) -> None:
        """From now on the logger's messages are kept, and this start is counted."""
        logging.getLogger().addHandler(self)
        self.starts = self._count_start()

    def detach(self) -> None:
        logging.getLogger().removeHandler(self)

    def _count_start(self) -> int | None:
        try:
            boot = _BOOT_ID.read_text().strip()
            path = self.data_dir / STARTS_FILE
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                doc = {}
            n = int(doc.get("starts") or 0) + 1 if isinstance(doc, dict) and doc.get("boot") == boot else 1
            durable.write_text(path, json.dumps({"boot": boot, "starts": n}))
            return n
        except (OSError, ValueError, TypeError):
            return None

    # -- one drive ---------------------------------------------------------------------

    def begin(self, folder: Path) -> None:
        try:
            with self._mutex:
                self._t0, self._lines = time.monotonic(), 0
                self._fh = open(Path(folder) / FILE, "w", encoding="utf-8")
                for line in self._before:
                    at = line.pop("mono")
                    self._put({**line, "t": round(at - self._t0, 1)})
                self._before.clear()
            self.event("start", logger_up_s=round(time.monotonic() - self.started), pi_up_s=_uptime_s(),
                       logger_starts_since_boot=self.starts)
            self._over = threading.Event()
            threading.Thread(target=self._sample_loop, args=(self._over,), daemon=True).start()
        except Exception as exc:  # noqa: BLE001 - never at the cost of the drive
            self._fh = None
            log.warning("no health log for this drive: %r", exc)

    def end(self) -> None:
        """Close the drive's file. Safe to call twice."""
        if self._over is not None:
            self._over.set()
            self._over = None
        with self._mutex:
            fh, self._fh = self._fh, None
        if fh is not None:
            try:
                fh.close()
            except OSError:
                pass

    def event(self, kind: str, **data) -> None:
        now = time.monotonic()
        line = {"t": round(now - self._t0, 1), "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "kind": kind, **data}
        with self._mutex:
            if self._fh is not None:
                self._put(line)
            elif kind != "sample":
                self._before.append({**line, "mono": now})

    def _put(self, line: dict) -> None:
        self._lines += 1
        if self._lines > MAX_LINES:
            return
        try:
            self._fh.write(json.dumps(line) + "\n")
            self._fh.flush()
            if line["kind"] != "message":
                os.fsync(self._fh.fileno())
        except (OSError, ValueError):
            pass  # a full or bad card: the drive's own files say so

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.event("message", level=record.levelname.lower(), text=record.getMessage()[:500])
        except Exception:  # noqa: BLE001 - a message must never stop what it is about
            pass

    def _sample_loop(self, over: threading.Event) -> None:
        while True:
            try:
                self.sample()
            except Exception as exc:  # noqa: BLE001
                log.warning("health sample failed: %r", exc)
            if over.wait(self.sample_s):
                return

    def sample(self) -> None:
        value = throttled()
        extra = self.details() if self.details is not None else {}
        self.event("sample", cpu_temp_c=cpu_temp_c(), throttled=None if value is None else f"0x{value:X}", **extra)


def read(folder: Path) -> list[dict]:
    """The lines of a drive's health log; one cut short by a power loss is left out."""
    out = []
    try:
        text = (Path(folder) / FILE).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for line in text.split("\n"):
        try:
            doc = json.loads(line)
        except ValueError:
            continue
        if isinstance(doc, dict):
            out.append(doc)
    return out


def summary(folder: Path) -> dict | None:
    """The numbers for ``meta.json``; None without a health log."""
    lines = read(folder)
    if not lines:
        return None
    during = [x for x in lines if (x.get("t") or 0) >= 0]
    samples = [x for x in during if x.get("kind") == "sample"]
    start = next((x for x in during if x.get("kind") == "start"), {})
    temps = [x["cpu_temp_c"] for x in samples if isinstance(x.get("cpu_temp_c"), (int, float))]
    values = [int(x["throttled"], 16) for x in samples if x.get("throttled")]
    count = lambda kind: sum(x.get("kind") == kind for x in during)  # noqa: E731
    return {
        "file": FILE,
        "cpu_temp_max_c": max(temps, default=None), "cpu_temp_min_c": min(temps, default=None),
        "flags_seen": sorted({f for v in values for f in flags(v)}) if values else None,
        "flags_since_boot": flags(values[-1], since_boot=True) if values else None,
        "adapter_resets": count(ADAPTER_RESET), "adapter_reopened": count(ADAPTER_REOPENED),
        "adapter_not_back": count(ADAPTER_FAILED),
        "logger_starts_since_boot": start.get("logger_starts_since_boot"), "pi_up_s": start.get("pi_up_s"),
        "warnings": sum(x.get("level") in ("warning", "error", "critical") for x in during),
    }
