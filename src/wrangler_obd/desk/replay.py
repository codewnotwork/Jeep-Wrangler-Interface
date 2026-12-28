"""An adapter that answers from a journal, so the code that reads a car can read a drive.

``Recorded`` files every exchange of a journal under what was asked and of which module.
``Recorded.adapter(at)`` gives an ``Elm327`` whose answers are the recorded ones: asked for
the codes, it gets what the car said when the logger asked for the codes. Nothing is sent
anywhere. A request the journal doesn't hold is answered NO DATA, which the reading code
already takes as "not read".

``adapter(at)`` answers each request with the first recorded answer at or after ``at``, and a
repeat of the request with the one after that (the reading code asks again when an answer
was cut short, and so did the logger). ``adapter(at, newest=True)`` answers with the last
one at or before ``at``.
"""

from __future__ import annotations

import bisect
import re
from typing import Iterable

from .. import cars
from ..elm327 import PROTOCOLS, Elm327
from ..transport import TransportError

#: The lists of what a car has: which readings (01), which of its own tests (06), which facts (09).
_WHAT_IT_HAS = re.compile(r"(01|06|09)[02468ACE]0$")
_OK = "OK\r\r>"
_NO_DATA = "NO DATA\r\r>"


def _asked(tx: str) -> str:
    """The request without the count of replies the logger adds to save waiting (``010C1`` is ``010C``)."""
    cmd = tx.strip().upper()
    if cmd and not cmd.startswith(("AT", "ST")) and len(cmd) % 2:
        cmd = cmd[:-1]
    return cmd


class _Settings:
    """What the adapter remembers between requests that decides who answers."""

    def __init__(self, broadcast: int) -> None:
        self.broadcast = broadcast
        self.reset()

    def reset(self) -> None:
        self.header, self.listen = f"{self.broadcast:03X}", ""

    def take(self, cmd: str) -> bool:
        """Note an adapter command. True when it is one that only changes these settings."""
        if cmd in ("ATZ", "ATD", "ATWS"):
            self.reset()
            return cmd == "ATD"
        if cmd.startswith("ATSH"):
            self.header = cmd[4:].lstrip("0").rjust(3, "0")
            return True
        if cmd.startswith("ATCRA"):
            self.listen = cmd[5:]
            return True
        return False

    def key(self, cmd: str) -> tuple[str, str, str]:
        return ("", "", cmd) if cmd.startswith(("AT", "ST")) else (self.header, self.listen, cmd)


class Recorded:
    def __init__(self, lines: Iterable[dict], car: cars.Car) -> None:
        self.car = car
        self.header: dict = {}
        self.events: list[dict] = []
        #: {(module asked, where it listens, request): ([time, ...], [reply text or None, ...])}
        self._by_key: dict[tuple, tuple[list[float], list[str | None]]] = {}
        self.first_t: float | None = None
        self.last_t: float | None = None
        settings = _Settings(car.broadcast)
        for line in lines:
            if "journal" in line:
                self.header = self.header or line
                continue
            t = line.get("t")
            if t is not None:
                self.first_t = t if self.first_t is None else min(self.first_t, t)
                self.last_t = t if self.last_t is None else max(self.last_t, t)
            if "ev" in line:
                self.events.append(line)
                continue
            cmd = _asked(str(line.get("tx") or ""))
            if not cmd:
                continue
            answered = "rx" in line and "err" not in line
            if settings.take(cmd) and answered and "OK" in str(line["rx"]):
                continue
            times, replies = self._by_key.setdefault(settings.key(cmd), ([], []))
            times.append(t)
            replies.append(str(line["rx"]) if answered else None)

    def _find(self, key: tuple, at: float, newest: bool, nth: int) -> str | None | bool:
        """The reply (None: the adapter itself was silent), or False when nothing was recorded."""
        times, replies = self._by_key.get(key, ((), ()))
        i = bisect.bisect_right(times, at) - 1 if newest else bisect.bisect_left(times, at) + nth
        if not newest and i >= len(times) and times and _WHAT_IT_HAS.match(key[2]):
            # What the car says it has does not change, and the logger asks once: in the car that is
            # while it waits for the engine, a moment before the recording begins.
            i = len(times) - 1
        return replies[i] if 0 <= i < len(times) else False

    def protocol_code(self) -> str:
        times, replies = self._by_key.get(("", "", "ATDPN"), ((), ()))
        for reply in replies:
            text = (reply or "").replace(">", "").replace("ATDPN", "").strip().upper().lstrip("A")
            if text in PROTOCOLS:
                return text
        return self.car.can_protocol

    def version(self) -> str:
        times, replies = self._by_key.get(("", "", "ATZ"), ((), ()))
        for reply in replies:
            found = [ln.strip() for ln in (reply or "").replace(">", "").replace("\r", "\n").split("\n")
                     if ln.strip() and ln.strip() != "ATZ"]
            if found:
                return found[-1]
        return ""

    def adapter(self, at: float, newest: bool = False) -> Elm327:
        elm = Elm327(_Replay(self, at, newest))
        elm.protocol_code = self.protocol_code()
        elm.protocol = PROTOCOLS.get(elm.protocol_code, "unknown")
        elm.version = self.version()
        return elm


class _Replay:
    """The ``Transport`` behind ``Recorded.adapter``."""

    simulated = False  # recorded from whatever the journal says it was recorded from

    def __init__(self, recorded: Recorded, at: float, newest: bool) -> None:
        self.recorded, self.at, self.newest = recorded, at, newest
        self.settings = _Settings(recorded.car.broadcast)
        self._asked: dict[tuple, int] = {}
        self._reply: str | None = _OK

    def write(self, data: bytes) -> None:
        cmd = _asked(data.decode("ascii", errors="replace"))
        if self.settings.take(cmd):
            self._reply = _OK
            return
        key = self.settings.key(cmd)
        nth = self._asked.get(key, 0)
        self._asked[key] = nth + 1
        found = self.recorded._find(key, self.at, self.newest, nth)
        if found is False:
            found = _OK if cmd.startswith(("AT", "ST")) else _NO_DATA
        self._reply = found

    def read_until_prompt(self, timeout: float) -> bytes:
        reply, self._reply = self._reply, ">"
        if reply is None:
            raise TransportError("the adapter did not answer (as recorded)")
        return reply.encode("latin-1")

    def close(self) -> None:
        pass
