"""ELM327 adapter driver: setup, request/response parsing and OBD services."""

from __future__ import annotations

import re
import time
from contextlib import contextmanager
from dataclasses import dataclass, field

from . import dtc as dtc_mod
from . import mode06, vehicles
from .pids import PIDS, PIDS_BY_NUMBER, Pid, decode_fuel_system, decode_monitor_status, decode_supported
from .transport import Transport, TransportError

_HEX_LINE = re.compile(r"^[0-9A-F]+$")
_FRAME_INDEX = re.compile(r"^([0-9A-F]):([0-9A-F]*)$")
_BYTE_COUNT = re.compile(r"^[0-9A-F]{3}$")
#: The adapter's answer to ATRV, such as "12.5V". Nothing else it prints looks like this.
_VOLTS = re.compile(r"(\d{1,2}\.\d{1,2})V?")
#: A reply with headers on: who sent it (11 or 29-bit CAN id), then the frame.
_WITH_HEADER = {11: re.compile(r"([0-9A-F]{3})((?:[0-9A-F]{2})+)"), 29: re.compile(r"([0-9A-F]{8})((?:[0-9A-F]{2})+)")}
_ID_BITS = {"6": 11, "7": 29, "8": 11, "9": 29}  #: by protocol number

# Lines the ELM327 prints instead of data.
_NO_DATA = {"NODATA", "SEARCHING...", "OK"}
#: "STOPPED" (interrupted), "?" (a garbled request): the answer is missing, which is not "no data".
_NOT_ANSWERED = {"STOPPED", "?"}
#: What an adapter prints when it restarts on its own (low voltage), instead of an answer.
_RESETS = ("LVRESET", "ELM327V")
_RESET_ASKED_FOR = ("ATZ", "ATWS", "ATI")  #: these are answered with the adapter's name
_ERRORS = ("UNABLETOCONNECT", "BUSERROR", "CANERROR", "BUSINIT:...ERROR", "FBERROR", "DATAERROR", "BUFFERFULL")

#: Tried in order by ``connect(search=True)``: automatic, then each CAN variant. Normally only the
#: car's own setting is used (``vehicles.Vehicle.can_protocol``).
SEARCH_PROTOCOLS = ("0", "6", "7", "8", "9")
#: Times the first request is sent on the car's own setting: a garbled answer is not a silent car.
CONNECT_TRIES = 2

PROTOCOLS = {
    "0": "Automatic",
    "1": "SAE J1850 PWM",
    "2": "SAE J1850 VPW",
    "3": "ISO 9141-2",
    "4": "ISO 14230-4 KWP (5 baud init)",
    "5": "ISO 14230-4 KWP (fast init)",
    "6": "ISO 15765-4 CAN (11 bit, 500 kbaud)",
    "7": "ISO 15765-4 CAN (29 bit, 500 kbaud)",
    "8": "ISO 15765-4 CAN (11 bit, 250 kbaud)",
    "9": "ISO 15765-4 CAN (29 bit, 250 kbaud)",
    "A": "SAE J1939 CAN",
}


#: CAN addresses (11-bit). Requests to BROADCAST reach every emissions module.
BROADCAST = 0x7DF
ENGINE = 0x7E0
TRANSMISSION = 0x7E1


#: After a prompt with nothing before it, the real answer gets this long to arrive.
STRAY_WAIT_S = 2.0
#: Times to ask for one part of the list of supported readings before giving up on it.
LIST_TRIES = 3
#: Readings that fit in one request: the service and six numbers are one CAN frame.
GROUP_MAX = 6
#: Times to ask for codes or the light when a computer that should answer doesn't.
ASK_TRIES = 3
#: A computer that has gone missing this often in a row is no longer waited for.
GONE_AFTER = 3


class ElmError(RuntimeError):
    """The adapter or vehicle reported an error."""


class Cancelled(KeyboardInterrupt):
    """Raised by ``Elm327.command`` after ``stop()``, so long jobs end the same way Ctrl+C ends them."""


@dataclass
class Reading:
    pid: Pid
    value: float

    @property
    def unit(self) -> str:
        return self.pid.unit


@dataclass
class FreezeFrame:
    """Sensor values the PCM saved at the moment a trouble code set."""

    dtc: str
    readings: dict[str, Reading] = field(default_factory=dict)


@dataclass
class DtcReport:
    """Trouble codes. None means the list was not read (no answer): never the same as an empty one."""

    stored: list[str] | None = None
    pending: list[str] | None = None
    permanent: list[str] | None = None
    mil_on: bool | None = None


class _Multi:
    """One multi-frame message being put together."""

    def __init__(self, length: int) -> None:
        self.length, self.data, self.next = length, [], 0
        self.damaged = False

    def add(self, frame: list[int]) -> None:
        self.data.extend(frame)
        self.next += 1

    @property
    def whole(self) -> bool:
        return len(self.data) >= self.length and not self.damaged


@dataclass
class _Parsed:
    messages: list[list[int]] = field(default_factory=list)
    whole: list[list[int]] = field(default_factory=list)  #: only the ones with nothing missing
    cut: bool = False    #: something of the answer is missing or damaged
    mixed: bool = False  #: the frames of two modules' multi-frame messages came in between each other


def _bytes(text: str) -> tuple[list[int], bool]:
    """The whole bytes in ``text``, and whether it stops half way through one."""
    even = len(text) - len(text) % 2
    return list(bytes.fromhex(text[:even])), even != len(text)


def _clean_lines(raw: str) -> list[str]:
    """The adapter's lines without spaces and prompts. Raises ``ElmError`` for its error messages."""
    lines = []
    for line in raw.replace("\r", "\n").split("\n"):
        line = line.replace(" ", "").replace(">", "").strip().upper()
        if line:
            lines.append(line)

    for line in lines:
        if any(line.startswith(e) for e in _ERRORS):
            raise ElmError(line)
        if any(line.startswith(r) for r in _RESETS):
            # The adapter restarted mid-request (a voltage dip): it has lost its settings.
            raise ElmError(f"the adapter reset itself ({line})")
    return lines


def _parse(raw: str) -> _Parsed:
    out = _Parsed()
    multis: list[_Multi] = []
    order: list[list[int] | _Multi] = []  # as they came in
    for line in _clean_lines(raw):
        if line in _NO_DATA or line.startswith("BUSINIT"):
            continue
        if line in _NOT_ANSWERED:
            out.cut = True
            continue
        if _BYTE_COUNT.match(line):
            out.mixed = out.mixed or any(not m.whole for m in multis)
            multis.append(_Multi(int(line, 16)))
            order.append(multis[-1])
            continue
        m = _FRAME_INDEX.match(line)
        if m and multis:
            index = int(m.group(1), 16)
            # The first message still waiting for this frame. With two modules answering at once
            # that is a guess (they normally keep their order); ``Elm327`` then asks who sent what.
            waiting = [x for x in multis if not x.whole and x.next % 16 == index]
            if not waiting:
                out.cut = True  # a frame before this one never came
                continue
            data, half = _bytes(m.group(2))
            waiting[0].add(data)
            waiting[0].damaged = waiting[0].damaged or half
            continue
        if _HEX_LINE.match(line) and len(line) % 2 == 0:
            order.append(list(bytes.fromhex(line)))
        else:
            # Half a byte missing, "<DATA ERROR" or "<RX ERROR" behind the data, a frame whose
            # first line is missing, or a late answer to something else.
            out.cut = True
    for x in order:
        if isinstance(x, _Multi):
            out.cut = out.cut or not x.whole
            if x.data:
                out.messages.append(x.data[:x.length])
            if x.whole:
                out.whole.append(x.data[:x.length])
        else:
            out.messages.append(x)
            out.whole.append(x)
    return out


def parse_response(raw: str) -> list[list[int]]:
    """Split raw ELM327 output into one byte list per ECU message.

    Handles single-frame replies (one line per ECU) and ISO-TP multi-frame
    replies (a 3-digit byte count, then ``0:``, ``1:`` ... lines), also when two
    modules' frames alternate. A reply that was cut off gives the bytes that came.
    Assumes headers off. Spaces are ignored.
    """
    return _parse(raw).messages


def parse_with_headers(raw: str, id_bits: int = 11) -> dict[str, list[list[int]]]:
    """The messages in a CAN reply made with headers on (ATH1), by the id of the module that sent them.

    Raises ``ElmError`` when part of a message is missing."""
    out: dict[str, list[list[int]]] = {}
    open_: dict[str, _Multi] = {}
    for line in _clean_lines(raw):
        m = _WITH_HEADER[id_bits].fullmatch(line)
        if not m:
            continue
        sender, frame = m.group(1), list(bytes.fromhex(m.group(2)))
        kind, low = frame[0] >> 4, frame[0] & 0x0F
        if kind == 0:
            out.setdefault(sender, []).append(frame[1 : 1 + low])
        elif kind == 1 and len(frame) >= 2:
            open_[sender] = _Multi(low * 256 + frame[1])
            open_[sender].add(frame[2:])
        elif kind == 2 and sender in open_ and open_[sender].next % 16 == low:
            open_[sender].add(frame[1:])
        if sender in open_ and open_[sender].whole:
            whole = open_.pop(sender)
            out.setdefault(sender, []).append(whole.data[: whole.length])
    if open_:
        raise ElmError(f"the answer from {', '.join(sorted(open_))} was cut off")
    return out


def _answers(message: list[int], request: str) -> bool:
    """Whether a message is an answer to ``request``: the item it asked for, or a refusal. Only these
    services name the item in their answer (a group of standard readings can come in another order)."""
    asked = bytes.fromhex(request[: len(request) // 2 * 2])
    if message[:1] == [0x7F]:
        return message[1:2] == [asked[0]]
    same = {0x09: 2, 0x1A: 2, 0x21: 2, 0x22: 3}.get(asked[0], 1)
    return message[:same] == [asked[0] + 0x40, *asked[1:same]]


COUNT_MISSES = 5   #: see ``Elm327.count_frames``


class Elm327:
    """High-level connection to the vehicle through an ELM327 adapter."""

    def __init__(self, transport: Transport, timeout: float = 5.0) -> None:
        self.transport = transport
        self.timeout = timeout
        self.version = ""
        self.protocol = ""
        self.protocol_code = ""  #: the ATDPN number ``connect`` found (6 on the JK)
        self._supported: set[int] | None = None
        self.was_cut = False   #: part of the last ``query_one`` answer never came, even when asked again
        self._long: set[str] = set()  #: "header request" of answers that take more than one frame (``query_one``)
        #: Say how many frames an answer has, once that is known, so the adapter doesn't wait for more
        #: after the last one. Turned off after ``COUNT_MISSES`` answers that were cut because of it.
        self.count_frames = True
        self.counted = self.count_misses = 0   #: answers asked for that way, and those that were cut
        self._frames: dict[str, int] = {}
        self._modules = 0  #: how many computers answered the first list request (two on the Trax)
        self._from: dict[str, int] = {}     #: by request: how many computers have answered it at once
        self._missing: dict[str, int] = {}  #: by request: times in a row that one of them didn't
        self._stop_requested = False
        self._asked = ""  #: the module chosen with ``ecu``
        self.heard_s, self.overflows = 0.0, 0  #: how the last ``monitor`` went
        #: When True, PID reads tell the adapter to stop waiting after one
        #: reply instead of waiting out its timeout, which is much faster.
        self.fast = False
        #: When set (``journal.Journal``), every byte to and from the adapter is noted there as it
        #: was, before anything is made of it. The in-car logger sets it; it never raises.
        self.journal = None
        #: The adapter said it restarted on its own (a voltage dip): it is on its default settings
        #: until ``reinit``. Whoever runs a recording looks at this between passes, because the
        #: failed request itself is often just one reading left out of a pass.
        self.lost_settings = False

    # -- low level -------------------------------------------------------

    def _send(self, data: bytes) -> None:
        journal = self.journal
        try:
            self.transport.write(data)
        except BaseException as exc:
            if journal is not None:
                journal.sent(data, error=exc)
            raise
        if journal is not None:
            journal.sent(data)

    def _receive(self, timeout: float, read=None) -> bytes:
        """Everything up to the adapter's prompt (or, with ``read``, whatever that returns)."""
        journal = self.journal
        try:
            raw = (read or self.transport.read_until_prompt)(timeout)
        except BaseException as exc:
            if journal is not None:
                journal.received(None, error=exc)
            raise
        if journal is not None:
            journal.received(raw)
        return raw

    def stop(self) -> None:
        """Ask a running job to stop: the next command raises ``Cancelled`` (once)."""
        self._stop_requested = True

    def command(self, cmd: str, timeout: float | None = None) -> str:
        """Send one command and return the raw text before the prompt."""
        if self._stop_requested:
            self._stop_requested = False
            raise Cancelled()
        self._send((cmd + "\r").encode("ascii"))
        reply = self._reply_text(self._receive(timeout or self.timeout), cmd)
        if not reply:
            # A prompt with nothing before it is left over from something earlier (a cable
            # glitch, a cancelled command): the answer to this command is still on its way.
            try:
                reply = self._reply_text(self._receive(min(timeout or self.timeout, STRAY_WAIT_S)), cmd)
            except TransportError:
                pass
        if cmd.upper() not in _RESET_ASKED_FOR and any(
                line.replace(" ", "").upper().startswith(_RESETS) for line in reply.split("\n")):
            self.lost_settings = True
        return reply

    @staticmethod
    def _reply_text(raw: bytes, cmd: str) -> str:
        text = raw.decode("ascii", errors="replace").replace(">", "")
        # Drop an echoed copy of the command if echo is still on.
        lines = [ln for ln in text.replace("\r", "\n").split("\n") if ln.strip() and ln.strip() != cmd]
        return "\n".join(lines).strip()

    def query(self, cmd: str, timeout: float | None = None) -> list[list[int]]:
        """Send an OBD request (hex string like ``010C``) and return parsed messages.

        An answer with something missing is asked for once more, and what is still damaged then
        is left out: a value cut short must not pass for the value."""
        got = self._query(cmd, timeout)
        if got.cut and not cmd.startswith("04"):
            got = self._query(cmd, timeout)
        return got.whole

    def query_one(self, module: str, request: str) -> list[list[int]]:
        """Ask one module for one item without waiting out the adapter's timeout.

        "1" behind a request tells the adapter to stop after one frame, not one answer: of a longer
        answer only the start arrives (on the Jeep 21 2D is 114 bytes, and 4 of them came). Such an
        item is asked for again in full, and at once in full from then on."""
        key = f"{module} {request}"
        self.was_cut = False
        if key not in self._long:
            got = self._query(request + "1")
            if not got.cut:
                return got.whole
            self._long.add(key)
        got = self._query_counted(key, request)
        if got.cut:
            got = self._query(request)
        self.was_cut = got.cut
        return got.whole

    def _query_counted(self, key: str, request: str) -> _Parsed:
        """``request`` with the number of frames its last answer had. Asked again without it when that
        was too few. For requests that one computer answers."""
        n = self._frames.get(key) if self.count_frames and self.fast else None
        if n:
            got = self._query(f"{request}{n:X}")
            self.counted += 1
            if not (got.cut or got.mixed):
                return got
            self.count_misses += 1
            del self._frames[key]
            self.count_frames = self.count_misses < COUNT_MISSES
        got = self._query(request)
        if got.messages and not any(_answers(m, request) for m in got.messages):
            # The last frame of the answer that was stopped a moment ago came late. Taken for this answer
            # it gave the wrong count, and the Jeep logged a whole recording at a third of its speed (12/30).
            got = self._query(request)
        if not got.cut and not got.mixed and len(got.messages) == 1 and _answers(got.messages[0], request):
            length = len(got.messages[0])
            frames = 1 if length <= 7 else 1 + -(-(length - 6) // 7)
            if frames <= 15:  # the count is one hex digit
                self._frames[key] = frames
        return got

    def _query(self, cmd: str, timeout: float | None = None) -> _Parsed:
        got = _parse(self.command(cmd, timeout))
        if got.mixed and self.protocol_code in _ID_BITS and not cmd.startswith("04"):
            # Two modules answered at once and nothing says whose line is whose: ask again with
            # the sender in front of every line.
            by_sender: dict[str, list[list[int]]] = {}
            try:
                for _ in range(ASK_TRIES):
                    by_sender.update(self._ask_with_headers(cmd, timeout))
                    if sum(map(len, by_sender.values())) >= len(got.messages):
                        break
            except ElmError:
                if not by_sender:
                    return got
            if by_sender:
                found = [m for sender in sorted(by_sender) for m in by_sender[sender]]
                return _Parsed(found, found, cut=len(found) < len(got.messages))
        return got

    def _ask_with_headers(self, cmd: str, timeout: float | None = None) -> dict[str, list[list[int]]]:
        try:
            self.command("ATH1")
            return parse_with_headers(self.command(cmd, timeout), _ID_BITS[self.protocol_code])
        finally:
            if "OK" not in self.command("ATH0") and "OK" not in self.command("ATH0"):
                # With headers left on nothing could be read any more: have the adapter set up again.
                raise TransportError("the adapter did not turn its headers off again")

    def _service_response(self, cmd: str, timeout: float | None = None) -> list[list[int]]:
        """Return messages whose first byte is the positive reply to ``cmd``'s mode.

        An answer with a part missing is asked for once more; if that one is cut off too,
        ``ElmError``: half a list of codes must not pass for the whole list."""
        mode = int(cmd[:2], 16)
        got = self._query(cmd, timeout)
        if got.cut and mode != 0x04:
            got = self._query(cmd, timeout)
            if got.cut:
                raise ElmError(f"the answer to {cmd} was cut off")
        return [m for m in got.messages if m and m[0] == mode + 0x40]

    # -- setup -----------------------------------------------------------

    def connect(self, search: bool = False) -> None:
        """Reset the adapter, configure it for parsing, and check that the vehicle answers.

        The CAN setting is the one in the vehicle's profile, so nothing is searched for: a search
        takes up to a minute when the key is off, and can settle on the wrong setting. ``search``
        tries them all, for finding out what an unknown car uses."""
        banner = self.command("ATZ", timeout=max(self.timeout, 5.0)).splitlines()
        if not banner:
            raise ElmError("the adapter did not answer the reset")
        self.version = banner[-1].strip()
        # ATD undoes settings another OBD program may have left behind (not stored).
        for cmd in ("ATD", "ATE0", "ATL0", "ATS0", "ATH0"):
            reply = self.command(cmd)
            if "OK" not in reply:
                raise ElmError(f"adapter rejected {cmd}: {reply!r}")
        self.lost_settings = False
        # When searching, automatic comes first, then the CAN settings one by one: some adapters
        # give up on the automatic search with UNABLE TO CONNECT even though the
        # truck answers on a fixed setting.
        own = vehicles.current().can_protocol
        tried = []
        for proto in SEARCH_PROTOCOLS if search else (own,) * CONNECT_TRIES:
            reply = self.command(f"ATSP{proto}")
            if "OK" not in reply:
                raise ElmError(f"adapter rejected ATSP{proto}: {reply!r}")
            # 0100 forces protocol detection; the first one can take several seconds.
            raw = self.command("0100", timeout=max(self.timeout, 10.0))
            try:
                if any(m and m[0] == 0x41 for m in parse_response(raw)):
                    break
            except ElmError:
                pass
            text = " ".join(raw.split())[:40] or "nothing"
            tried.append(f"{'auto' if proto == '0' else proto}: {text}")
        else:
            # One more data point for diagnosis: ask the engine computer by its own address.
            self.command(f"ATSP{own}")
            self.command("ATSH7E0")
            raw = self.command("0100", timeout=max(self.timeout, 10.0))
            self.command("ATSH7DF")
            tried.append(f"{own} to 7E0: " + (" ".join(raw.split())[:40] or "nothing"))
            try:
                volts = self.battery_voltage()
            except ElmError:
                volts = None
            power = f" The adapter reads {volts:.1f} V at the plug." if volts else ""
            raise ElmError(
                f"the adapter works but the engine computer did not answer. "
                f"Adapter replies: {'; '.join(tried)}.{power} "
                "Turn the key to ON or start the engine, push the plug firmly into the port"
            )
        self.protocol_code = self._protocol_number() or ("" if proto == "0" else proto)
        self.protocol = PROTOCOLS.get(self.protocol_code, "unknown")

    def _protocol_number(self) -> str:
        """The number of the protocol in use (ATDPN: "6", or "A6" when it was found by the search)."""
        for _ in range(2):  # a late answer to something else is not a protocol
            m = re.fullmatch(r"A?([1-9A-C])", self.command("ATDPN").replace(" ", "").upper())
            if m:
                return m.group(1)
        return ""

    def reinit(self) -> None:
        """Reset the adapter and set it up again on the protocol ``connect`` found, without the search.

        For a quick recovery when the adapter has reset itself or garbled a reply (a voltage dip
        while cranking): it doesn't wait for the vehicle to answer.
        Sends only adapter settings, nothing to the truck."""
        self.command("ATZ", timeout=max(self.timeout, 5.0))
        for cmd in ("ATD", "ATE0", "ATL0", "ATS0", "ATH0", f"ATSP{self.protocol_code or vehicles.current().can_protocol}"):
            reply = self.command(cmd)
            if "OK" not in reply:
                raise ElmError(f"adapter rejected {cmd}: {reply!r}")
        self.lost_settings = False

    def close(self) -> None:
        self.transport.close()

    def battery_voltage(self) -> float | None:
        """Voltage at the OBD port as measured by the adapter (ATRV).

        None when the reply is anything but a voltage, such as a late answer to an earlier
        request; ``ElmError`` when the adapter restarted instead of answering."""
        for line in _clean_lines(self.command("ATRV")):
            m = _VOLTS.fullmatch(line)
            if m:
                return float(m.group(1))
        return None

    # -- Mode 01 ---------------------------------------------------------

    def supported_pids(self) -> set[int]:
        """The mode 01 readings the vehicle says it has.

        Every part of the list is asked for at least twice and the answers are put together: on a
        car with two computers one of them can miss a request, and its readings must not be left
        out for the whole drive. When a part that was announced never comes, the readings in it
        are tried one by one. Remembered once the vehicle has answered; empty when it didn't."""
        if self._supported is not None:
            return self._supported
        supported: set[int] = set()
        base = 0x00
        while base <= 0xC0:
            answers, part = 0, set()
            for n in range(LIST_TRIES):
                try:
                    found = [m for m in self._service_response(f"01{base:02X}") if len(m) >= 6 and m[1] == base]
                except ElmError:
                    if base == 0x00:
                        raise
                    found = []  # tried one by one below; that raises if the vehicle is gone
                except TransportError:
                    if base == 0x00:
                        raise
                    break  # this request silences the adapter
                for m in found:
                    part |= decode_supported(base, m[2:6])
                if base == 0x00:
                    self._modules = max(self._modules, sum(1 in decode_supported(0, m[2:6]) for m in found))
                answers += bool(found)
                # Without engine speed the engine computer's own list is still missing.
                if answers >= 2 and (base != 0x00 or PIDS["rpm"].pid in part):
                    break
            if not answers:
                if base == 0x00:
                    return supported  # the vehicle didn't say: ask again next time
                part = self._try_readings(base)
            supported |= part
            if base + 0x20 not in supported:
                break
            base += 0x20
        if PIDS["rpm"].pid in supported:
            self._supported = supported
        return supported

    def _try_readings(self, base: int) -> set[int]:
        """The known readings of one part of the list that answer when asked for directly."""
        found: set[int] = set()
        for number in sorted(n for n in PIDS_BY_NUMBER if base < n <= base + 0x20):
            try:
                if any(len(m) > 2 and m[1] == number for m in self._service_response(f"01{number:02X}")):
                    found.add(number)
            except ElmError:
                continue
        if not self._service_response(f"01{PIDS['rpm'].pid:02X}"):
            raise ElmError("the vehicle stopped answering while its list of readings was read")
        if any(number > base + 0x20 for number in PIDS_BY_NUMBER):
            found.add(base + 0x20)  # the next part may well be there
        return found

    def _from_all(self, cmd: str, wanted) -> list[list[int]]:
        """The replies ``wanted`` accepts to a request that every computer in the car should answer.

        Asked again while one of them is missing. Empty when none answers, or when one that has
        answered this before stays silent: half an answer would read as "light off" or "no codes".
        One that stays away is given up on after a while, and so is a service nobody ever answers."""
        known = self._from.get(cmd)
        expect = self._modules if known is None else known
        best: list[list[int]] = []
        for _ in range(ASK_TRIES if expect or known is None else 1):
            got = [m for m in self._service_response(cmd) if wanted(m)]
            best = max(best, got, key=len)
            if best and len(best) >= expect:
                break
        if len(best) < (known or 0):
            self._missing[cmd] = self._missing.get(cmd, 0) + 1
            if self._missing[cmd] < GONE_AFTER:
                return []
        self._missing[cmd] = 0
        self._from[cmd] = len(best)
        return best

    def read_pid(self, key: str) -> Reading | None:
        """Read one PID by key (see ``pids.PIDS``). Returns None if unsupported."""
        pid = PIDS[key]
        for m in self._service_response(pid.command + ("1" if self.fast else "")):
            if len(m) >= 2 + pid.nbytes and m[1] == pid.pid:
                data = m[2 : 2 + pid.nbytes]
                if pid.is_no_data(data):
                    return None  # the PCM answered with its "not available" value
                return Reading(pid, pid.decode(data))
        return None

    def read_group(self, keys: list[str], suffix: str | None = None) -> dict[str, Reading | None]:
        """Several readings (up to ``GROUP_MAX``) in one request, which CAN allows.

        A reading the answer leaves out is missing from the result; None means the PCM's "not
        available" value. ``ElmError`` when the answer is damaged or not laid out as it should be:
        the bytes only make sense when every one of them is accounted for."""
        wanted = {PIDS[k].pid: PIDS[k] for k in keys}
        cmd = "01" + "".join(f"{n:02X}" for n in wanted)
        if suffix == "" and self._modules < 2:
            got = self._query_counted(cmd, cmd)
        else:
            got = self._query(cmd + (("1" if self.fast else "") if suffix is None else suffix))
        if got.cut or got.mixed:  # two computers' frames in between each other: whose is whose is a guess
            raise ElmError(f"the answer to {cmd} was {'cut off' if got.cut else 'mixed with another'}")
        out: dict[str, Reading | None] = {}
        for m in got.messages:
            if not m or m[0] != 0x41:
                continue
            i = 1
            while i < len(m):
                pid = wanted.get(m[i])
                if pid is None or i + 1 + pid.nbytes > len(m):
                    raise ElmError(f"the answer to {cmd} could not be told apart")
                data = m[i + 1 : i + 1 + pid.nbytes]
                # With two computers the first one that has it counts, as in ``read_pid``.
                out.setdefault(pid.key, None if pid.is_no_data(data) else Reading(pid, pid.decode(data)))
                i += 1 + pid.nbytes
        return out

    def read_pids(self, keys: list[str]) -> dict[str, Reading]:
        supported = self.supported_pids()
        out = {}
        for key in keys:
            if PIDS[key].pid in supported:
                reading = self.read_pid(key)
                if reading is not None:
                    out[key] = reading
        return out

    def monitor_status(self) -> dict | None:
        """Check engine light, stored code count and readiness (PID 01).

        On a car where two computers answer (the Trax's engine and transmission), in either
        order: the light is on when any of them says so, the counts are added up, and the
        readiness monitors are those of the one that has the most (the engine computer)."""
        found = self._from_all("0101", lambda m: len(m) >= 6 and m[1] == 0x01)
        if not found:
            return None
        each = [decode_monitor_status(m[2:6]) for m in sorted(found)]
        engine = max(each, key=lambda s: len(s["monitors"]))
        return {**engine, "mil_on": any(s["mil_on"] for s in each), "dtc_count": sum(s["dtc_count"] for s in each)}

    def fuel_system_status(self) -> str | None:
        """Whether the PCM is in open or closed loop fuel control (PID 03)."""
        if 0x03 not in self.supported_pids():
            return None
        for m in self._service_response("0103"):
            if len(m) >= 3 and m[1] == 0x03:
                return decode_fuel_system(m[2:])
        return None

    # -- Mode 02: freeze frame -------------------------------------------

    def _supported_ids(self, prefix: str, suffix: str, skip: int) -> set[int]:
        """Walk the "supported" bitmaps of a service (ids 00, 20, 40 ...)."""
        mode = int(prefix, 16)
        supported: set[int] = set()
        base = 0x00
        while base <= 0xE0:
            found = False
            for m in self._service_response(f"{prefix}{base:02X}{suffix}"):
                if len(m) >= skip + 4 and m[0] == mode + 0x40 and m[1] == base:
                    supported |= decode_supported(base, m[skip : skip + 4])
                    found = True
            if not found or base + 0x20 not in supported:
                break
            base += 0x20
        return supported

    def freeze_frame(self) -> FreezeFrame | None:
        """Read freeze frame 0. Returns None when no frame is stored."""
        dtc = None
        for m in self._service_response("020200"):
            if len(m) >= 5 and m[1] == 0x02:
                dtc = dtc or dtc_mod.decode_dtc(m[3], m[4])  # a second computer without one says 0000
        if dtc is None:
            return None
        frame = FreezeFrame(dtc)
        for number in sorted(self._supported_ids("02", "00", skip=3)):
            pid = PIDS_BY_NUMBER.get(number)
            if pid is None:
                continue
            for m in self._service_response(f"02{number:02X}00"):
                if len(m) >= 3 + pid.nbytes and m[1] == number:
                    frame.readings[pid.key] = Reading(pid, pid.decode(m[3 : 3 + pid.nbytes]))
        return frame

    # -- Mode 06: on-board test results ----------------------------------

    def test_results(self) -> list[mode06.TestResult]:
        """Read every on-board monitoring test result the PCM reports."""
        results: list[mode06.TestResult] = []
        for mid in sorted(self._supported_ids("06", "", skip=2)):
            if mid % 0x20 == 0:
                continue
            for m in self._service_response(f"06{mid:02X}"):
                results.extend(r for r in mode06.decode_test_results(m[1:]) if r.mid == mid)
        return results

    # -- DTCs ------------------------------------------------------------

    def _read_dtcs(self, mode: str) -> list[str] | None:
        """The codes of one list (03 stored, 07 pending, 0A permanent), or None when nobody answered:
        that is not the same as "no codes"."""
        found = self._from_all(mode, lambda m: True)
        if self._codes_missing(found):
            found = self._from_all(mode, lambda m: True)
            if self._codes_missing(found):
                raise ElmError(f"the answer to {mode} was cut off")
        if not found:
            return None
        codes: list[str] = []
        for m in found:
            payload = m[1 : 2 + 2 * m[1]] if self._counts_codes and len(m) > 1 else m[1:]
            for code in dtc_mod.decode_dtc_payload(payload):
                if code not in codes:
                    codes.append(code)
        return codes

    @property
    def _counts_codes(self) -> bool:
        """On CAN the number of codes comes before them."""
        return self.protocol_code in _ID_BITS

    def _codes_missing(self, replies: list[list[int]]) -> bool:
        return self._counts_codes and any(len(m) < 2 or len(m) < 2 + 2 * m[1] for m in replies)

    def stored_dtcs(self) -> list[str] | None:
        """Mode 03: the codes that turned the light on. None when nobody answered."""
        return self._read_dtcs("03")

    def pending_dtcs(self) -> list[str] | None:
        """Mode 07: codes the PCM has seen once but not yet confirmed. None when nobody answered."""
        return self._read_dtcs("07")

    def permanent_dtcs(self) -> list[str] | None:
        """Mode 0A: codes that stay until the PCM itself clears them. None when nobody answered
        (cars from before about 2010 don't have the list)."""
        return self._read_dtcs("0A")

    def read_dtcs(self) -> DtcReport:
        status = self.monitor_status()
        return DtcReport(
            stored=self.stored_dtcs(),
            pending=self.pending_dtcs(),
            permanent=self.permanent_dtcs(),
            mil_on=status["mil_on"] if status else None,
        )

    def clear_dtcs(self) -> None:
        """Mode 04: clear codes, freeze frame and readiness monitors. Engine off, key on."""
        if not self._service_response("04", timeout=max(self.timeout, 10.0)):
            raise ElmError("vehicle did not confirm the clear")

    # -- Manufacturer data (services 0x21 and 0x22) ----------------------

    @contextmanager
    def ecu(self, address: int, reply: int | None = None):
        """Talk to one module directly, e.g. ``ENGINE`` or ``TRANSMISSION``.

        Normal OBD requests are broadcast to every emissions module. The
        manufacturer's own data has to be asked of one module by address.
        The broadcast address is restored afterwards.

        ``reply``: the address the module answers from, when it is not the usual
        request + 8 (a GM tire module asked at 241 answers on 641). The adapter is told
        to listen there (ATCRA, an adapter setting: nothing is sent to the vehicle) and
        set back to its automatic choice afterwards.
        """
        reply_cmd = self.command(f"ATSH{address:03X}")
        if "OK" not in reply_cmd:
            raise ElmError(f"adapter rejected the module address: {reply_cmd!r}")
        self._asked = f"{address:03X}"
        try:
            if reply is not None:
                answer = self.command(f"ATCRA{reply:03X}")
                if "OK" not in answer:
                    raise ElmError(f"adapter rejected the reply address: {answer!r}")
            yield
        finally:
            if reply is not None:
                self.command("ATCRA")
            back = f"ATSH{BROADCAST:03X}"
            if "OK" not in self.command(back) and "OK" not in self.command(back):
                # Every later request would go to this one module: have the adapter set up again.
                raise TransportError("the adapter did not go back to the usual address")

    def read_data(self, service: int, ident: int) -> list[int] | None:
        """Read one manufacturer data item from the module selected with ``ecu``.

        ``service`` is 0x21 (one-byte identifier) or 0x22 (two-byte
        identifier). Both only read; neither changes anything in the module.
        Returns the data bytes, or None if the module does not have the item.
        """
        if service == 0x21:
            request, skip = f"21{ident:02X}", 2
        elif service == 0x22:
            request, skip = f"22{ident:04X}", 3
        else:
            raise ValueError("service must be 0x21 or 0x22")
        want = list(bytes.fromhex(request[2:]))
        for m in self.query_one(self._asked, request) if self.fast else self.query(request):
            if m and m[0] == service + 0x40 and m[1:skip] == want:
                return m[skip:]
        return None

    def monitor(self, seconds: float) -> list[str] | None:
        """Listen to all traffic on the bus for ``seconds`` without sending anything.

        Returns one line per frame, "IIIDDDD..." (11-bit id, then data bytes in
        hex), or None if this connection cannot listen.

        A busy bus fills the adapter's memory in a fraction of a second, and it then stops by itself
        ("BUFFER FULL"). It is started again until the time is up. ``heard_s`` is how long it really
        listened, ``overflows`` how often it stopped.
        """
        self.heard_s, self.overflows = 0.0, 0
        read_for = getattr(self.transport, "read_for", None)
        if read_for is None:
            return None
        self.command("ATH1")
        try:
            raw = b""
            while self.heard_s < seconds:
                self._send(b"ATMA\r")
                began = time.monotonic()
                part = self._receive(seconds - self.heard_s, read_for)
                raw += part
                if b">" not in part:  # still listening when the time was up
                    self.heard_s = seconds
                    self._send(b"\r")  # any character stops it (one sent after it has stopped starts it again)
                    try:
                        raw += self._receive(3.0)
                    except TransportError:
                        pass
                    break
                self.heard_s += time.monotonic() - began
                if b"BUFFER FULL" not in part:
                    break
                self.overflows += 1
        finally:
            self.command("ATH0")
        lines = []
        for line in raw.decode("ascii", errors="replace").replace("\r", "\n").split("\n"):
            line = line.replace(" ", "").replace(">", "").strip().upper()
            line = line.removesuffix("<DATAERROR")  # traffic too: it only isn't laid out like a diagnostic answer
            if len(line) >= 3 and _HEX_LINE.match(line):
                lines.append(line)
        return lines

    # -- Mode 09 ---------------------------------------------------------

    def vin(self) -> str | None:
        try:
            msgs = self._service_response("0902")
        except (ElmError, TransportError):
            return None
        for m in msgs:
            if len(m) >= 3 and m[1] == 0x02:
                body = bytes(b for b in m[3:] if 0x20 < b < 0x7F)
                return body.decode("ascii")[-17:] or None
        return None
