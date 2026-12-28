"""The journal: every byte the logger and the adapter exchange, kept as it was.

``log.csv`` holds values after their formulas were applied, so a wrong formula, or a reply
that was misread, is baked into the drive. The journal keeps what was actually sent and
what actually came back, with the time, one line each, so the PC can work a drive out
again from the truck's own words.

The file is ``journal.jsonl`` in the drive's folder while it is recorded, and
``journal.jsonl.gz`` once the drive is saved (``pack``). Every line is one JSON object:

* The first line is the header: ``{"journal": 1, "source": "vehicle", "t": ..., "wall": ...}``
  plus whatever the logger says about the drive. ``source`` is "vehicle" or "simulator".
* An exchange: ``{"t": 12.345, "tx": "010C1\\r", "rx": "41 0C 0B B8 \\r\\r>", "ms": 41}``.
  ``tx`` and ``rx`` are the bytes as text, one character per byte. ``err`` in place of ``rx``
  when nothing came back; ``"at": "write"`` when the request itself could not be sent.
  A line with ``rx`` but no ``tx`` is something the adapter sent without being asked again.
* An event: ``{"t": ..., "ev": "power", ...}``. ``ev`` "clock" gives the wall clock
  (``wall``, unix time) for that ``t``, at the start and about every 30 s, so a correction of
  the Pi's clock shows as a jump between two of them.

``t`` is seconds on the monotonic clock (it never jumps, and starts anywhere).

Lines from before a file was open (the adapter being set up, the reading that showed the
key was on) are kept in memory and written first when a drive begins.

Everything here is extra. Whatever goes wrong in it (a full card, a file that can't be
written), the drive is recorded as usual: no call here raises, and the fault is in ``error``.
"""

from __future__ import annotations

import gzip
import json
import logging
import os
import shutil
import threading
import time
import zlib
from collections import deque
from pathlib import Path
from typing import Callable, Iterator

FILE = "journal.jsonl"
PACKED = FILE + ".gz"
VERSION = 1
KEEP_LINES = 400       #: lines from before a file is open that are kept for it
SYNC_S = 5.0           #: how often the file is forced onto the card
CLOCK_S = 30.0         #: how often the wall clock is noted
MAX_BYTES = 64 * 1024 * 1024  #: per journal: something that repeats all day must not fill the card
#: Why a journal stopped at ``MAX_BYTES``. A recorder's recording then carries on in a new one.
AT_ITS_LIMIT = "stopped: the journal reached its size limit"

log = logging.getLogger(__name__)


def _text(data: bytes) -> str:
    """Bytes as text, one character per byte, so nothing is lost or changed."""
    return bytes(data).decode("latin-1")


class Journal:
    """Notes every exchange with the adapter. One for the life of the logger; ``open`` per drive."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time,
                 min_free_mb: float = 0, max_bytes: int = MAX_BYTES,
                 free_mb: Callable[[Path], float] | None = None) -> None:
        self.clock, self.wall = clock, wall
        self.min_free_mb, self.max_bytes = min_free_mb, max_bytes
        self._free_mb = free_mb or _free_mb
        self.source = "vehicle"
        #: Why the journal of the drive being recorded (or the last one) is not whole; None when it is.
        self.error: str | None = None
        self.lines = 0     #: written to the open file (or the last one)
        self.started: float | None = None  #: this clock at the header of the open file (or the last one)
        self.bytes = 0
        self._lock = threading.RLock()
        self._recent: deque[str] = deque(maxlen=KEEP_LINES)
        self._fh = None
        self._path: Path | None = None
        self._pending: tuple[float, str] | None = None  #: a request whose reply has not come yet
        self._synced = self._clocked = 0.0

    # -- per drive -------------------------------------------------------------

    @property
    def recording(self) -> bool:
        return self._fh is not None

    def open(self, path: Path, **about) -> bool:
        """Start the journal of one drive at ``path``. False when it could not be started."""
        with self._lock:
            try:
                self._close()
                self.error, self.lines, self.bytes = None, 0, 0
                path = Path(path)
                if self.min_free_mb and self._free_mb(path.parent) < self.min_free_mb:
                    self.error = "not started: the card is nearly full"
                    return False
                self._fh = open(path, "a", encoding="utf-8", newline="\n")
                self._path = path
                now = self.clock()
                self._synced = self._clocked = self.started = now
                header = {"journal": VERSION, "source": self.source, "t": round(now, 3),
                          "wall": round(self.wall(), 3), **about}
                self._write(json.dumps(header, separators=(",", ":"), default=str))
                recent, self._recent = list(self._recent), deque(maxlen=KEEP_LINES)
                for line in recent:
                    self._write(line)
                self._sync(now)
                return True
            except Exception as exc:  # noqa: BLE001 - the drive is recorded without it
                self._fail(exc)
                return False

    def close(self) -> dict:
        """End the drive's journal and force it onto the card. Says what was written."""
        with self._lock:
            try:
                if self._fh is not None:
                    self._flush_pending()
                    self._put({"t": round(self.clock(), 3), "ev": "clock", "wall": round(self.wall(), 3)})
                self._close()
            except Exception as exc:  # noqa: BLE001
                self._fail(exc)
            return self.summary()

    def summary(self) -> dict:
        return {"lines": self.lines, "bytes": self.bytes, "error": self.error}

    # -- what is noted ---------------------------------------------------------

    def sent(self, data: bytes, error: BaseException | None = None) -> None:
        """A request went to the adapter (or, with ``error``, could not be sent)."""
        with self._lock:
            try:
                self._flush_pending()
                now = self.clock()
                if error is not None:
                    self._put({"t": round(now, 3), "tx": _text(data), "err": _why(error), "at": "write"})
                else:
                    self._pending = (now, _text(data))
            except Exception as exc:  # noqa: BLE001
                self._fail(exc)

    def received(self, data: bytes | None, error: BaseException | None = None) -> None:
        """What came back for the last request (or, with ``error``, that nothing did)."""
        with self._lock:
            try:
                now = self.clock()
                doc: dict = {"t": round(now, 3)}
                if self._pending is not None:
                    began, tx = self._pending
                    self._pending = None
                    doc = {"t": round(began, 3), "tx": tx, "ms": round((now - began) * 1000)}
                if error is not None:
                    doc["err"] = _why(error)
                else:
                    doc["rx"] = _text(data or b"")
                self._put(doc)
            except Exception as exc:  # noqa: BLE001
                self._fail(exc)

    def event(self, kind: str, **fields) -> None:
        """Something other than an exchange: the outside power, the adapter reopened, the drive's end."""
        with self._lock:
            try:
                self._put({"t": round(self.clock(), 3), "ev": kind, **fields})
            except Exception as exc:  # noqa: BLE001
                self._fail(exc)

    # -- inside ----------------------------------------------------------------

    def _flush_pending(self) -> None:
        if self._pending is not None:
            began, tx = self._pending
            self._pending = None
            self._put({"t": round(began, 3), "tx": tx})  # sent, and the next thing was another request

    def _put(self, doc: dict) -> None:
        line = json.dumps(doc, separators=(",", ":"), default=str)
        if self._fh is None:
            self._recent.append(line)
            return
        self._write(line)
        now = self.clock()
        if now - self._clocked >= CLOCK_S:
            self._clocked = now
            self._write(json.dumps({"t": round(now, 3), "ev": "clock", "wall": round(self.wall(), 3)},
                                   separators=(",", ":")))
        if now - self._synced >= SYNC_S:
            self._sync(now)
            if self.bytes >= self.max_bytes:
                self._stop(AT_ITS_LIMIT)
            elif self.min_free_mb and self._path is not None and self._free_mb(self._path.parent) < self.min_free_mb:
                self._stop("stopped: the card is nearly full")

    def _write(self, line: str) -> None:
        self._fh.write(line + "\n")
        self.lines += 1
        self.bytes += len(line) + 1

    def _sync(self, now: float) -> None:
        self._synced = now
        self._fh.flush()
        os.fsync(self._fh.fileno())

    def _stop(self, why: str) -> None:
        self._write(json.dumps({"t": round(self.clock(), 3), "ev": "journal", "what": why}, separators=(",", ":")))
        self._close()
        self.error = why
        log.warning("journal %s", why)

    def _close(self) -> None:
        fh, self._fh, self._path = self._fh, None, None
        if fh is not None:
            try:
                fh.flush()
                os.fsync(fh.fileno())
            finally:
                fh.close()

    def _fail(self, exc: BaseException) -> None:
        """A fault of the journal's own: stop writing this drive's file and say why. Never raises."""
        fh, self._fh, self._path, self._pending = self._fh, None, None, None
        if fh is not None:
            try:
                fh.close()
            except Exception:  # noqa: BLE001
                pass
        if self.error is None:
            log.warning("the journal stopped, the drive is recorded as usual: %r", exc)
        self.error = self.error or f"stopped: {exc!r}"


def _why(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:300]


def _free_mb(path: Path) -> float:
    try:
        return shutil.disk_usage(path).free / 1e6
    except OSError:
        return float("inf")


def pack(folder: Path) -> Path | None:
    """Compress a finished journal in ``folder`` (about a tenth of the size to keep and to send).

    Returns the file that is there afterwards: the packed one, the plain one if packing failed,
    or None when the folder has no journal. Never raises."""
    plain, packed = Path(folder) / FILE, Path(folder) / PACKED
    tmp = packed.with_name(packed.name + ".tmp")
    try:
        if not plain.is_file():
            return packed if packed.is_file() else None
        with open(plain, "rb") as src, open(tmp, "wb") as raw:
            with gzip.GzipFile(fileobj=raw, mode="wb", compresslevel=6, mtime=0) as dst:
                shutil.copyfileobj(src, dst, 1 << 16)
            raw.flush()
            os.fsync(raw.fileno())
        os.replace(tmp, packed)
        plain.unlink()
        return packed
    except Exception as exc:  # noqa: BLE001 - the plain file is as good, only larger
        log.warning("the journal was not compressed: %r", exc)
        try:
            tmp.unlink()
        except OSError:
            pass
        return plain if plain.is_file() else None


def read(path: Path) -> Iterator[dict]:
    """The lines of a journal, packed or not. A last line cut short by a power loss is left out,
    and so is anything else that is not a whole line."""
    path = Path(path)
    opener = gzip.open if path.name.endswith(".gz") else open
    try:
        with opener(path, "rt", encoding="utf-8", errors="replace", newline="\n") as fh:
            for line in fh:
                if not line.endswith("\n"):
                    break
                try:
                    doc = json.loads(line)
                except ValueError:
                    continue
                if isinstance(doc, dict):
                    yield doc
    except (OSError, EOFError, zlib.error):
        return  # a packed file cut short: what was read so far is what there is


def find(folder: Path) -> Path | None:
    """The journal in a drive's folder, or None for a drive from before there was one."""
    for name in (PACKED, FILE):
        if (Path(folder) / name).is_file():
            return Path(folder) / name
    return None
