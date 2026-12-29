"""What each exchange in a journal was, and what it says.

``Decoder.feed`` takes the journal's lines one by one, in order, and returns facts: plain
dictionaries with ``t`` (the journal's clock) and ``kind``. It needs the order because the
adapter keeps settings between requests: which module is being asked (ATSH), whether the
sender is shown in front of every line (ATH1).

Kinds of fact:

* ``reading``: ``values`` holds standard readings by key (``rpm``, ``coolant_temp``) and
  manufacturer readings by their column name (``x_trans_temp_b010``). None is the
  computer's own "not available". ``items`` holds the raw bytes of manufacturer items.
* ``volts``: the adapter's own voltage reading at the port (ATRV).
* ``status``: check engine light, code count and readiness (01 01).
* ``codes``: one list of codes (``list``: stored, pending or permanent).
* ``setting``: a command to the adapter itself; ``ok`` says whether it took it.
* ``wake``: tester present.
* ``answer``: an answer nothing here makes anything of yet (``messages`` are its bytes).
* ``refused``: the module said no (``code`` is its reason, e.g. 0x31).
* ``no_data``: the adapter got no reply from the car in its waiting time.
* ``cut``: an answer came, but part of it is missing or garbled, so nothing is made of it.
* ``error``: the adapter said CAN ERROR and the like, or restarted (``why``).
* ``silent``: the adapter itself did not answer, or the request could not be sent (``why``).
* ``event``: a line that is not an exchange (``ev`` and its fields).

A value is only taken from an answer that is whole: a value cut short must not pass for
the value, and one answer to several readings counts only when every one of them is in it.
"""

from __future__ import annotations

from typing import Iterable, Iterator

from .. import cars, dtc as dtc_mod
from ..elm327 import ElmError, _ID_BITS, _VOLTS, _clean_lines, _parse, parse_with_headers
from ..pids import PIDS, decode_monitor_status

_BY_NUMBER = {p.pid: p for p in PIDS.values()}
_CODE_LISTS = {0x03: "stored", 0x07: "pending", 0x0A: "permanent"}
_SUPPORT_LISTS = {0x00, 0x20, 0x40, 0x60, 0x80, 0xA0, 0xC0, 0xE0}


def _reply_text(rx: str, cmd: str) -> str:
    """The adapter's answer without its prompt and without an echo of the command."""
    lines = [ln for ln in rx.replace(">", "").replace("\r", "\n").split("\n") if ln.strip() and ln.strip() != cmd]
    return "\n".join(lines).strip()


class Decoder:
    def __init__(self, car: cars.Car, protocol: str | None = None) -> None:
        self.car = car
        self.protocol = protocol or car.can_protocol
        #: The recorder's journals: an answer to several readings that leaves some out counts once
        #: the same request, asked again at once, left the same ones out (``recorder.Recorder``
        #: does that), and from then on until that request is answered whole.
        self.settled_gaps = False
        self._gaps: dict[tuple[int, ...], tuple[str, ...]] = {}
        self._gap_before: tuple | None = None   #: the gap in the answer to the request just before this one
        self._gap_now: tuple | None = None
        self._reset()

    def _reset(self) -> None:
        self.header = self.car.broadcast   #: who is being asked (ATSH)
        self.headers_on = False            #: the sender is shown in front of every line (ATH1)

    @property
    def _can(self) -> bool:
        return self.protocol in _ID_BITS

    # -- one line --------------------------------------------------------------

    def feed(self, line: dict) -> list[dict]:
        t = line.get("t", 0.0)
        if "ev" in line:
            return [{**{k: v for k, v in line.items() if k != "t"}, "t": t, "kind": "event"}]
        if "journal" in line:
            self.settled_gaps = bool(line.get("recorder"))
            return []
        self._gap_before, self._gap_now = self._gap_now, None
        cmd = str(line.get("tx") or "").strip().upper()
        if not cmd:
            return []  # something the adapter sent without being asked: the answer it belongs to is gone
        base = {"t": t, "tx": cmd}
        if "ms" in line:
            base["ms"] = line["ms"]
        if "err" in line or "rx" not in line:
            return [{**base, "kind": "silent", "why": line.get("err") or "no reply was read"}]
        text = _reply_text(str(line["rx"]), cmd)
        try:
            if cmd.startswith(("AT", "ST")):
                return [{**base, **self._adapter(cmd, text)}]
            return [{**base, **fact} for fact in self._request(cmd, text)]
        except ElmError as exc:
            return [{**base, "kind": "error", "why": str(exc)}]
        except (ValueError, IndexError) as exc:  # not a request this knows how to take apart
            return [{**base, "kind": "cut", "why": f"could not be read: {exc}"}]

    def facts(self, lines: Iterable[dict]) -> Iterator[dict]:
        for line in lines:
            yield from self.feed(line)

    # -- the adapter's own commands ----------------------------------------------

    def _adapter(self, cmd: str, text: str) -> dict:
        if cmd in ("ATZ", "ATWS", "ATI"):  # its answer is its name, which anywhere else means it restarted
            if cmd != "ATI":
                self._reset()
            return {"kind": "setting", "ok": bool(text), "reply": " ".join(text.split())}
        lines = _clean_lines(text)  # raises for CAN ERROR and for a restart
        ok = "OK" in lines
        if cmd == "ATRV":
            for ln in lines:
                m = _VOLTS.fullmatch(ln)
                if m:
                    return {"kind": "volts", "value": float(m.group(1))}
            return {"kind": "cut", "why": "not a voltage"}
        if cmd == "ATD" and ok:
            self._reset()
        elif cmd.startswith("ATSH") and ok:
            self.header = int(cmd[4:], 16)
        elif cmd in ("ATH1", "ATH0") and ok:
            self.headers_on = cmd == "ATH1"
        elif cmd.startswith("ATSP") and ok and cmd[4:] not in ("", "0", "00"):
            self.protocol = cmd[4:].lstrip("A") or self.protocol
        return {"kind": "setting", "ok": ok, "reply": " ".join(lines)}

    # -- requests to the car ---------------------------------------------------------

    def _messages(self, text: str):
        """(every message, something is missing, two modules' frames are mixed)."""
        if self.headers_on and self._can:
            by_sender = parse_with_headers(text, _ID_BITS[self.protocol])
            return [m for sender in sorted(by_sender) for m in by_sender[sender]], False, False
        got = _parse(text)
        return got.messages, got.cut, got.mixed

    def _request(self, cmd: str, text: str) -> list[dict]:
        body = cmd[2:]
        if len(cmd) % 2:  # a last odd digit tells the adapter how many replies to wait for
            body = body[:-1]
        mode, ident = int(cmd[:2], 16), list(bytes.fromhex(body))
        messages, cut, mixed = self._messages(text)
        refused = [m for m in messages if len(m) >= 3 and m[0] == 0x7F and m[1] == mode]
        positive = [m for m in messages if m and m[0] == mode + 0x40]
        if not messages:
            return [{"kind": "cut", "why": "nothing whole came"} if cut else {"kind": "no_data"}]
        if refused and not positive:
            return [{"kind": "refused", "code": refused[0][2]}]
        if mode == 0x01 and self.header != self.car.broadcast:
            # Asked of one computer by the PID search: its own value, not the reading the log has a column for.
            return [{"kind": "answer", "what": "one computer's reading", "messages": positive}]
        if mode == 0x01 and len(ident) == 1 and ident[0] == 0x01:
            return [self._status(positive, cut)]
        if mode == 0x01 and len(ident) == 1 and ident[0] in _SUPPORT_LISTS:
            return [{"kind": "cut", "why": "part of the answer is missing"} if cut
                    else {"kind": "answer", "what": "supported", "messages": positive}]
        if mode == 0x01:
            return [self._standard(ident, positive, cut, mixed)]
        if mode in _CODE_LISTS:
            return [self._codes(mode, positive, cut)]
        if mode in (0x21, 0x22):
            return [self._item(mode, ident, positive, cut)]
        if mode == 0x3E:
            return [{"kind": "wake", "ok": bool(positive)}]
        if cut:
            return [{"kind": "cut", "why": "part of the answer is missing"}]
        return [{"kind": "answer", "what": f"service {mode:02X}", "messages": messages}]

    def _status(self, positive: list[list[int]], cut: bool) -> dict:
        found = [m for m in positive if len(m) >= 6 and m[1] == 0x01]
        if cut or not found:
            return {"kind": "cut", "why": "part of the answer is missing"}
        # With two computers: the light is on when any says so, the counts are added up, and the
        # readiness monitors are those of the one that has the most (the engine computer).
        each = [decode_monitor_status(m[2:6]) for m in sorted(found)]
        engine = max(each, key=lambda s: len(s["monitors"]))
        return {"kind": "status", **engine, "mil_on": any(s["mil_on"] for s in each),
                "dtc_count": sum(s["dtc_count"] for s in each), "computers": len(each)}

    def _standard(self, wanted: list[int], positive: list[list[int]], cut: bool, mixed: bool) -> dict:
        if cut or mixed:
            return {"kind": "cut", "why": "cut off" if cut else "two computers' answers are mixed"}
        values: dict[str, float | None] = {}
        if len(wanted) == 1:
            pid = _BY_NUMBER.get(wanted[0])
            if pid is None:
                return {"kind": "answer", "what": f"reading {wanted[0]:02X}", "messages": positive}
            for m in positive:
                if len(m) >= 2 + pid.nbytes and m[1] == pid.pid:
                    data = m[2 : 2 + pid.nbytes]
                    values[pid.key] = None if pid.is_no_data(data) else pid.decode(data)
                    break
            return {"kind": "reading", "values": values} if values else {"kind": "no_data"}
        pids = {n: _BY_NUMBER[n] for n in wanted if n in _BY_NUMBER}
        for m in positive:
            i = 1
            while i < len(m):
                pid = pids.get(m[i])
                if pid is None or i + 1 + pid.nbytes > len(m):
                    return {"kind": "cut", "why": "the answer could not be told apart"}
                data = m[i + 1 : i + 1 + pid.nbytes]
                values.setdefault(pid.key, None if pid.is_no_data(data) else pid.decode(data))
                i += 1 + pid.nbytes
        missing = [p.key for p in pids.values() if p.key not in values]
        asked = tuple(wanted)
        if missing:
            gap = (asked, tuple(missing))
            self._gap_now = gap
            if self.settled_gaps and (self._gaps.get(asked) == gap[1] or self._gap_before == gap):
                # The same ones twice running: that is how the car answers (some readings only
                # while the engine runs), not bytes lost on the way.
                self._gaps[asked] = gap[1]
                return {"kind": "reading", "values": values, "asked_together": len(wanted), "left_out": missing}
            # Bytes lost on the way can look like this too, so none of it counts.
            return {"kind": "cut", "why": f"the answer left out {', '.join(missing)}", "left_out": missing}
        self._gaps.pop(asked, None)
        return {"kind": "reading", "values": values, "asked_together": len(wanted)}

    def _codes(self, mode: int, positive: list[list[int]], cut: bool) -> dict:
        name = _CODE_LISTS[mode]
        if not positive:
            return {"kind": "no_data", "list": name}
        short = self._can and any(len(m) < 2 or len(m) < 2 + 2 * m[1] for m in positive)
        if cut or short:
            return {"kind": "cut", "list": name, "why": "part of the list is missing"}
        codes: list[str] = []
        for m in positive:
            payload = m[1 : 2 + 2 * m[1]] if self._can and len(m) > 1 else m[1:]
            for code in dtc_mod.decode_dtc_payload(payload):
                if code not in codes:
                    codes.append(code)
        return {"kind": "codes", "list": name, "codes": codes, "computers": len(positive)}

    def _item(self, service: int, ident: list[int], positive: list[list[int]], cut: bool) -> dict:
        skip = 1 + len(ident)
        item = int.from_bytes(bytes(ident), "big")
        where = {"module": self.header, "service": service, "item": item}
        for m in positive:
            if m[1:skip] == ident:
                if cut:
                    break
                data = m[skip:]
                values = {r.column: r.decode(data) for r in self.car.readings_for(self.header, service, item)}
                # A value outside what the reading can be is "not this reading": left out, as the logger does.
                values = {k: v for k, v in values.items() if v is not None}
                return {"kind": "reading", **where, "values": values, "items": {f"{service:02X}{item:0{2 * len(ident)}X}": bytes(data).hex().upper()}}
        return {"kind": "cut", **where, "why": "part of the answer is missing"} if cut else {"kind": "no_data", **where}
