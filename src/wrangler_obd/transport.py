"""Byte transports for talking to an ELM327 adapter.

Every transport exposes the same two calls: ``write`` sends a command and
``read_until_prompt`` returns everything up to the ELM327 ``>`` prompt.
"""

from __future__ import annotations

import socket
import time
from contextlib import contextmanager
from typing import Iterator, Protocol

try:
    from termios import error as _TermiosError
except ImportError:  # Windows
    class _TermiosError(Exception):  # type: ignore[no-redef]
        """Stands in for ``termios.error``, which only exists on Linux and macOS."""

PROMPT = b">"


class TransportError(IOError):
    """Raised when the adapter cannot be reached or stops answering."""

    got = 0  #: how many bytes came before the wait for a prompt ran out


def _no_prompt(buf: bytes) -> TransportError:
    """A busy network can fill the whole wait: say how much came, and show only the start of it."""
    shown = bytes(buf[:80])
    exc = TransportError(f"timed out waiting for adapter prompt (got {shown!r}"
                         + (f" and {len(buf) - 80:,} more bytes)" if len(buf) > 80 else ")"))
    exc.got = len(buf)
    return exc


@contextmanager
def _link(what: str) -> Iterator[None]:
    """Turn whatever the port raises when it goes away into ``TransportError``.

    A USB adapter that drops off shows up as pyserial's ``SerialException`` (an ``OSError``), as a
    plain ``OSError`` from the driver, or as ``termios.error``, which is neither. A read on a port
    whose other end vanished part way through can also raise ``TypeError`` inside pyserial."""
    try:
        yield
    except TransportError:
        raise
    except (OSError, _TermiosError, TypeError) as exc:
        raise TransportError(f"{what}: {exc}") from exc


class Transport(Protocol):
    def write(self, data: bytes) -> None: ...

    def read_until_prompt(self, timeout: float) -> bytes: ...

    def close(self) -> None: ...


#: Rates tried by auto-detection, most common first. OBDLink adapters default to
#: 115200, most ELM327 clones to 38400.
BAUD_RATES = (115200, 38400, 9600, 230400, 57600, 500000)


def detect_baud(ser, rates=BAUD_RATES, probe_timeout: float = 0.5) -> int | None:
    """Find the rate at which the adapter answers with a prompt. Leaves ``ser`` set to it."""
    for rate in rates:
        ser.baudrate = rate
        ser.reset_input_buffer()
        # Two DEL bytes abort any half-sent command; the ELM327 answers CR with a prompt.
        ser.write(b"\x7f\x7f\r")
        ser.flush()
        buf = bytearray()
        deadline = time.monotonic() + probe_timeout
        while time.monotonic() < deadline:
            buf.extend(ser.read(ser.in_waiting or 1))
            if PROMPT in buf:
                return rate
    return None


def _low_latency(ser) -> None:
    """Have the USB chip hand over an answer at once instead of collecting bytes for up to 16 ms.

    Linux only, and only some drivers have it (the OBDLink EX's does). Without it all works as before."""
    try:
        ser.set_low_latency_mode(True)
    except (AttributeError, NotImplementedError, ValueError, OSError, _TermiosError):
        pass


class SerialTransport:
    """USB or Bluetooth (rfcomm / COM port) ELM327 adapter.

    ``baudrate=None`` auto-detects the adapter's rate.
    """

    def __init__(self, port: str, baudrate: int | None = None) -> None:
        try:
            import serial  # pyserial
        except ImportError as exc:  # pragma: no cover - depends on environment
            raise TransportError("pyserial is required for serial adapters: pip install pyserial") from exc
        try:
            self._ser = serial.Serial(port, baudrate=baudrate or BAUD_RATES[0], timeout=0.1)
        except serial.SerialException as exc:
            raise TransportError(f"cannot open {port}: {exc}") from exc
        if baudrate is None:
            try:
                with _link(f"lost {port} while finding its speed"):
                    found = detect_baud(self._ser)
            except TransportError:
                self.close()
                raise
            if found is None:
                self._ser.close()
                raise TransportError(
                    f"no ELM327 answered on {port} at {', '.join(map(str, BAUD_RATES))} baud; "
                    "check the adapter is plugged in and the key is on"
                )
        self.baudrate = self._ser.baudrate
        _low_latency(self._ser)

    def write(self, data: bytes) -> None:
        with _link("lost the adapter"):
            self._ser.reset_input_buffer()
            # No flush(): it waits until the bytes have left, and the answer is waited for anyway.
            self._ser.write(data)

    def read_until_prompt(self, timeout: float) -> bytes:
        buf = bytearray()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with _link("lost the adapter"):
                chunk = self._ser.read(self._ser.in_waiting or 1)
            if chunk:
                buf.extend(chunk)
                if PROMPT in chunk:
                    return bytes(buf)
        raise _no_prompt(buf)

    def read_for(self, seconds: float) -> bytes:
        """Everything the adapter sends for ``seconds`` while it monitors the bus, or until it stops by itself."""
        buf = bytearray()
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            with _link("lost the adapter"):
                chunk = self._ser.read(self._ser.in_waiting or 1)
            buf.extend(chunk)
            if PROMPT in chunk:
                break
        return bytes(buf)

    def close(self) -> None:
        try:
            self._ser.close()
        except (OSError, _TermiosError):
            pass  # already gone


class TcpTransport:
    """Wi-Fi ELM327 adapter (usually 192.168.0.10:35000)."""

    def __init__(self, host: str, port: int = 35000, connect_timeout: float = 5.0) -> None:
        try:
            self._sock = socket.create_connection((host, port), timeout=connect_timeout)
        except OSError as exc:
            raise TransportError(f"cannot connect to {host}:{port}: {exc}") from exc

    def write(self, data: bytes) -> None:
        with _link("lost the adapter"):
            self._drop_leftovers()
            self._sock.sendall(data)

    def _drop_leftovers(self) -> None:
        """Throw away what an earlier command left behind, as the serial transport does."""
        self._sock.setblocking(False)
        try:
            while self._sock.recv(4096):
                pass
        except (BlockingIOError, InterruptedError):
            pass
        finally:
            self._sock.setblocking(True)

    def read_until_prompt(self, timeout: float) -> bytes:
        buf = bytearray()
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise _no_prompt(buf)
            self._sock.settimeout(remaining)
            try:
                chunk = self._sock.recv(1024)
            except socket.timeout:
                continue
            except OSError as exc:
                raise TransportError(f"lost the adapter: {exc}") from exc
            if not chunk:
                raise TransportError("adapter closed the connection")
            buf.extend(chunk)
            if PROMPT in chunk:
                return bytes(buf)

    def read_for(self, seconds: float) -> bytes:
        """Everything the adapter sends for ``seconds`` while it monitors the bus, or until it stops by itself."""
        buf = bytearray()
        deadline = time.monotonic() + seconds
        while (remaining := deadline - time.monotonic()) > 0:
            self._sock.settimeout(remaining)
            try:
                chunk = self._sock.recv(4096)
            except socket.timeout:
                break
            except OSError as exc:
                raise TransportError(f"lost the adapter: {exc}") from exc
            buf.extend(chunk)
            if not chunk or PROMPT in chunk:
                break
        return bytes(buf)

    def close(self) -> None:
        self._sock.close()
