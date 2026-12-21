"""Talking to the bench Feather over its second USB serial port."""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass

MAGIC = "wrangler-bench"
ADAFRUIT_VID = 0x239A


@dataclass
class Event:
    kind: str            #: frame, state, ok, refused, hello, pong, text
    t: float = 0.0       #: board's clock, seconds (frames only)
    can_id: int = 0
    extended: bool = False
    data: bytes = b""
    text: str = ""
    answered: bool = False  #: the board already answered this request from its table


def parse(line: str) -> Event:
    parts = line.strip().split(" ")
    head = parts[0] if parts else ""
    if head == "R" and len(parts) >= 3:
        ident = parts[2]
        ext = ident.startswith("x")
        data = bytes.fromhex(parts[3]) if len(parts) > 3 and parts[3] else b""
        answered = len(parts) > 4 and parts[4] == "A"
        return Event("frame", float(parts[1]), int(ident.lstrip("x"), 16), ext, data, answered=answered)
    rest = line.strip()[len(head):].strip()
    kinds = {"STATE": "state", "OK": "ok", "REFUSED": "refused", "HELLO": "hello", "PONG": "pong"}
    return Event(kinds.get(head, "text"), text=rest if head in kinds else line.strip())


class FeatherLink:
    """The serial link. Lines from the board arrive on a queue, read by a thread."""

    def __init__(self, port: str) -> None:
        import serial  # pyserial

        self.port = port
        self._ser = serial.Serial(port, 115200, timeout=0.1)
        self._q: queue.Queue[Event] = queue.Queue()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._reader, daemon=True)
        self._thread.start()

    def _reader(self) -> None:
        buf = b""
        while not self._stop.is_set():
            try:
                chunk = self._ser.read(256)
            except Exception:  # noqa: BLE001 - unplugged: the bench notices the silence
                time.sleep(0.2)
                continue
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                text = raw.decode(errors="replace").strip()
                if text:
                    self._q.put(parse(text))

    def send(self, line: str) -> None:
        self._ser.write((line + "\n").encode())

    def get(self, timeout: float) -> Event | None:
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None

    def close(self, safe: bool = True) -> None:
        """Stop. ``safe`` first tells the board to stop answering (only for the bench board)."""
        self._stop.set()
        if safe:
            try:
                self.send("SAFE")
            except Exception:  # noqa: BLE001
                pass
        self._ser.close()


def candidate_ports() -> list[str]:
    """Serial ports belonging to an Adafruit board, data port first."""
    from serial.tools import list_ports

    ports = [p for p in list_ports.comports() if p.vid == ADAFRUIT_VID]
    # CircuitPython's data port is interface 2 (the console is 0); on Windows the
    # interface shows at the end of the location, e.g. "1-3:x.2".
    ports.sort(key=lambda p: 0 if (p.location or "").endswith(".2") or "CDC2" in (p.interface or "") else 1)
    return [p.device for p in ports]


def find_bench(ports: list[str] | None = None, wait: float = 2.0, opener=FeatherLink) -> FeatherLink | None:
    """Open the port that answers PING with the bench's name. Never talks to anything else."""
    for port in ports if ports is not None else candidate_ports():
        try:
            link = opener(port)
        except Exception:  # noqa: BLE001 - busy or not a serial port
            continue
        link.send("PING")
        end = time.monotonic() + wait
        while time.monotonic() < end:
            ev = link.get(0.1)
            if ev and ev.kind == "pong" and ev.text.startswith(MAGIC):
                return link
        link.close(safe=False)
    return None
