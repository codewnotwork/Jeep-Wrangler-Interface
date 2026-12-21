"""The bench session: answer the gauge, log everything it asks, take commands.

Every request the gauge makes is written to ``requests.csv`` with the time,
the request and the reply. ``summary.md`` / ``summary.json`` (written when the
session ends) list each kind of request, how many times it was asked and how
often. That is the raw material for working out what the gauge does.

Speed matters: a scan tool waits only about 50 ms for an answer before it asks
again, and a round trip over USB to this program can take longer. So the bench
keeps the board loaded with a table of ready one-frame answers (every Mode 01
reading, the trouble-code lists...) and the board answers those itself, at once.
Anything else (long replies, clearing codes, manufacturer items) still comes here.
"""

from __future__ import annotations

import csv
import json
import platform
import time
from collections import defaultdict
from pathlib import Path
from typing import Callable

from . import guard, isotp
from .ecu import ENGINE_REPLY, ENGINE_REQUEST, FakeEcu
from .link import Event

PING_EVERY = 1.0
ARM_EVERY = 1.0
FC_WAIT = 1.0
REPEAT_S = 0.25   # the same request again this soon counts as a repeat (a retry, or asking twice)
TABLE_VERSION = 2  # board program version that answers from a table


def request_key(payload: bytes) -> str:
    """The board's table key for a request: its single-frame PCI byte plus payload, hex."""
    return bytes([len(payload), *payload]).hex()


def refuse_on_pi() -> str:
    """Why the bench must not run on this computer, or "" if it may."""
    machine = platform.machine().lower()
    if machine.startswith(("arm", "aarch64")):
        return ("this looks like the Raspberry Pi. The bench pretends to be the engine computer, "
                "so it only runs on the desk PC, never in the Jeep.")
    return ""


def describe(payload: bytes) -> str:
    """A short name for a request: service plus what it asks for, e.g. '01 0C' or '22 B010'."""
    if not payload:
        return "?"
    sid = payload[0]
    if sid == 0x01:
        return "01 " + " ".join(f"{b:02X}" for b in payload[1:])
    if sid == 0x22 and len(payload) >= 3:
        return f"22 {payload[1]:02X}{payload[2]:02X}"
    return " ".join(f"{b:02X}" for b in payload[:2])


class Bench:
    def __init__(self, link, ecu: FakeEcu | None = None, out_dir: Path | None = None,
                 echo: Callable[[str], None] = print, clock: Callable[[], float] = time.monotonic) -> None:
        self.link = link
        self.ecu = ecu or FakeEcu()
        self.echo = echo
        self.clock = clock
        self.state = guard.LISTENING
        self.out_dir = Path(out_dir) if out_dir else None
        self._csv = None
        self._writer = None
        self._reasm = defaultdict(isotp.Reassembler)
        self._tx: list[bytes] = []      # consecutive frames waiting for the gauge's flow control
        self._tx_since = 0.0
        self._last_ping = -1e9
        self._last_arm = -1e9
        self._last_refusal = ""
        self.t0 = clock()
        self.counts: dict[str, int] = defaultdict(int)
        self.first_seen: dict[str, float] = {}
        self.last_seen: dict[str, float] = {}
        self.unanswered: dict[str, int] = defaultdict(int)
        self.markers: list[dict] = []
        self.order: list[str] = []      # first 200 requests in order, for the start-up sequence
        self.repeats = 0                # requests that repeat the one just before within REPEAT_S
        self.by_board = 0               # requests the board answered from its table
        self._prev: tuple[str, float] = ("", -1e9)
        self.board_version = 0
        self._table_sent: dict[str, str] = {}
        self._table_dirty = True
        if self.out_dir:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            self._csv = open(self.out_dir / "requests.csv", "w", newline="", encoding="utf-8")
            self._writer = csv.writer(self._csv)
            self._writer.writerow(["t_s", "can_id", "request", "reply", "note"])

    # -- the loop --------------------------------------------------------------
    def step(self, timeout: float = 0.05) -> None:
        """Handle at most one event from the board, then do anything that is due."""
        ev = self.link.get(timeout)
        if ev is not None:
            self.handle(ev)
        now = self.clock()
        if now - self._last_ping >= PING_EVERY:
            self.link.send("PING")
            self._last_ping = now
        if self.state == guard.LISTENING and now - self._last_arm >= ARM_EVERY:
            self.link.send("ARM")
            self._last_arm = now
        if self._table_dirty and self.board_version >= TABLE_VERSION:
            self.sync_table()
        if self._tx and now - self._tx_since > FC_WAIT:
            self._log("", "", "gauge never sent flow control; dropped the rest of the reply")
            self._tx = []

    def run(self, stop: Callable[[], bool]) -> None:
        while not stop():
            self.step()

    def handle(self, ev: Event) -> None:
        if ev.kind == "frame":
            self._frame(ev)
        elif ev.kind == "state":
            state = ev.text.split(" ", 1)[0]
            if state != self.state:
                self.state = state
                self.echo(f"Board is {ev.text}")
        elif ev.kind == "ok" and ev.text.startswith("armed"):
            if self.state != guard.ARMED:
                self.echo("Board is armed: answering as the engine computer.")
            self.state = guard.ARMED
        elif ev.kind == "refused":
            if ev.text.startswith("tripped"):
                self.state = guard.TRIPPED
                self.echo("STOPPED ANSWERING: " + ev.text)
            elif ev.text != self._last_refusal:
                self.echo("Waiting: " + ev.text)
            self._last_refusal = ev.text
        elif ev.kind in ("pong", "hello"):
            parts = ev.text.split()
            version = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0
            if ev.kind == "hello":
                self._table_sent = {}   # the board restarted with an empty table
                self._table_dirty = True
            if version != self.board_version:
                self.board_version = version
                self._table_dirty = True
                if version < TABLE_VERSION:
                    self.echo("Note: the board has an older bench program, so every answer goes through the PC "
                              "and may be slow. Run 'Gauge Bench - copy program to board' to update it.")
            if ev.kind == "pong" and len(parts) >= 3 and parts[2] != self.state:
                self.state = parts[2]

    # -- the board's table of ready answers --------------------------------------
    def table(self) -> dict[str, str]:
        """Every one-frame answer the board can give by itself: request key -> reply frame (hex).
        Only requests whose answer has no side effects (so not 04, 3E or 22)."""
        asks = [bytes([0x01, pid]) for pid in sorted(self.ecu.mode01)]
        asks += [bytes([0x01, base]) for base in range(0, 0x100, 0x20)]
        asks += [b"\x03", b"\x07", b"\x0a", b"\x09\x00"]
        out = {}
        for ask in asks:
            reply = self.ecu.answer(ask, True)
            if reply is not None and len(reply) <= 7:
                out[request_key(ask)] = isotp.single(reply).hex()
        return out

    def sync_table(self) -> None:
        """Send the board only what changed since last time."""
        want = self.table()
        for key in [k for k in self._table_sent if k not in want]:
            self.link.send(f"A {key}")
            del self._table_sent[key]
        for key, frame in want.items():
            if self._table_sent.get(key) != frame:
                self.link.send(f"A {key} {frame}")
                self._table_sent[key] = frame
        self._table_dirty = False

    # -- frames ----------------------------------------------------------------
    def _frame(self, ev: Event) -> None:
        t = self.clock() - self.t0
        if ev.extended or not guard.is_request(ev.can_id):
            self._log(f"{'x' if ev.extended else ''}{ev.can_id:X}", ev.data.hex(), "not a request to the engine computer")
            return
        functional = ev.can_id == guard.FUNCTIONAL
        if ev.can_id not in (guard.FUNCTIONAL, ENGINE_REQUEST):
            key = f"{ev.can_id:X} " + ev.data[1:3].hex().upper()
            self._count(key, t)
            self.unanswered[key] += 1
            self._log(f"{ev.can_id:X}", ev.data.hex(), "addressed to another module; the truck has none there")
            return
        kind, payload = self._reasm[ev.can_id].feed(ev.data)
        if kind == "flow":
            self._flow(ev.data)
            return
        if kind == "first":
            self._send(isotp.flow_control())
            return
        if payload is None:
            return
        self._request(ev.can_id, payload, functional, t, ev.answered)

    def _request(self, can_id: int, payload: bytes, functional: bool, t: float, answered: bool = False) -> None:
        key = describe(payload)
        self._count(key, t)
        if answered:
            # the board already sent this from its table; log what it sent
            self.by_board += 1
            reply = self.ecu.answer(payload, functional)
            self._log(f"{can_id:X}", payload.hex(), reply.hex() if reply else "", "answered by the board")
            return
        if self.state != guard.ARMED:
            self._log(f"{can_id:X}", payload.hex(), f"not answered: board is {self.state}")
            return
        reply = self.ecu.answer(payload, functional)
        if reply is None:
            self.unanswered[key] += 1
            self._log(f"{can_id:X}", payload.hex(), "no reply (the truck would not answer either)")
            return
        self._table_dirty = True  # e.g. clearing codes changes the 03 and 01 01 answers
        frames = isotp.segment(reply)
        self._send(frames[0])
        if len(frames) > 1:
            self._tx = frames[1:]
            self._tx_since = self.clock()
        self._log(f"{can_id:X}", payload.hex(), reply.hex())

    def _flow(self, fc: bytes) -> None:
        if not self._tx:
            return
        if fc[0] & 0x0F == 1:  # wait
            self._tx_since = self.clock()
            return
        if fc[0] & 0x0F != 0:  # overflow / abort
            self._tx = []
            return
        block = fc[1] if len(fc) > 1 else 0
        gap = isotp.st_min_seconds(fc[2] if len(fc) > 2 else 0)
        count = len(self._tx) if block == 0 else min(block, len(self._tx))
        for _ in range(count):
            self._send(self._tx.pop(0))
            if gap:
                time.sleep(gap)
        self._tx_since = self.clock()

    def _send(self, frame: bytes) -> None:
        self.link.send(f"T {ENGINE_REPLY:X} {frame.hex()}")

    def _count(self, key: str, t: float) -> None:
        prev_key, prev_t = self._prev
        if key == prev_key and t - prev_t <= REPEAT_S:
            self.repeats += 1
        self._prev = (key, t)
        self.counts[key] += 1
        self.first_seen.setdefault(key, t)
        self.last_seen[key] = t
        if len(self.order) < 200:
            self.order.append(f"{t:8.3f}  {key}")

    def _log(self, can_id: str, request: str, reply: str, note: str = "") -> None:
        if self._writer is None:
            return
        if not note and reply and not all(c in "0123456789abcdef" for c in reply):
            reply, note = "", reply
        self._writer.writerow([f"{self.clock() - self.t0:.3f}", can_id, request, reply, note])

    # -- commands from the person (or Claude) at the keyboard -----------------------
    HELP = (
        "Commands:\n"
        "  show                     what the bench is reporting now\n"
        "  set <reading> <value>    e.g. set rpm 2500, set coolant_temp 95 (°C), set speed 88 (km/h)\n"
        "  raw 01 <pid> <hex>       set the raw bytes of a Mode 01 reading, e.g. raw 01 0D 37\n"
        "  raw 22 <item> <hex>      set a manufacturer item, e.g. raw 22 B010 2400\n"
        "  codes P0456 P0171        set stored trouble codes (codes none to clear)\n"
        "  wake on|off              whether the 3E 01 wake-up has been received\n"
        "  mark <note>              note what you just did, e.g. mark pressed the left button\n"
        "  stats                    what the gauge has asked for so far\n"
        "  quit                     stop answering and save the summary"
    )

    def command(self, line: str) -> str:
        self._table_dirty = True
        parts = line.split()
        if not parts:
            return ""
        cmd, args = parts[0].lower(), parts[1:]
        try:
            if cmd in ("help", "?"):
                return self.HELP
            if cmd == "show":
                return "\n".join(f"  {k:20} {v}" for k, v in self.ecu.values().items()) + \
                    f"\n  woken (3E 01 seen)   {self.ecu.woken}\n  codes                {self.ecu.stored or 'none'}"
            if cmd == "set" and len(args) == 2:
                data = self.ecu.set(args[0], float(args[1]))
                return f"{args[0]} = {args[1]} (sent as {data.hex().upper()})"
            if cmd == "raw" and len(args) == 3:
                self.ecu.set_raw(int(args[0], 16), int(args[1], 16), bytes.fromhex(args[2]))
                return f"service {args[0]} item {args[1].upper()} = {args[2].upper()}"
            if cmd == "codes":
                self.ecu.set_codes([] if args == ["none"] else [a.upper() for a in args])
                return f"stored codes: {self.ecu.stored or 'none'}"
            if cmd == "wake" and args in (["on"], ["off"]):
                self.ecu.woken = args[0] == "on"
                return f"woken = {self.ecu.woken}"
            if cmd == "mark":
                note = " ".join(args)
                self.markers.append({"t_s": round(self.clock() - self.t0, 3), "note": note})
                self._log("", "", "", "MARK " + note)
                return f"marked: {note}"
            if cmd == "stats":
                return self.stats_text()
            if cmd == "wait" and len(args) == 1:
                return ""   # only means something in a script (see cli.py)
        except (KeyError, ValueError) as exc:
            return f"Not done: {exc}"
        return "Not understood. Type help for the list."

    # -- results ---------------------------------------------------------------
    def summary(self) -> dict:
        rows = []
        for key, n in sorted(self.counts.items(), key=lambda kv: -kv[1]):
            span = self.last_seen[key] - self.first_seen[key]
            rows.append({
                "request": key, "count": n, "unanswered": self.unanswered.get(key, 0),
                "first_s": round(self.first_seen[key], 3),
                "every_s": round(span / (n - 1), 3) if n > 1 else None,
            })
        total = sum(self.counts.values())
        return {"duration_s": round(self.clock() - self.t0, 1), "requests": rows,
                "total_requests": total, "answered_by_board": self.by_board,
                "repeats_within_250ms": self.repeats,
                "start_order": self.order, "markers": self.markers, "final_state": self.state}

    def stats_text(self) -> str:
        s = self.summary()
        lines = [f"{len(s['requests'])} kinds of request in {s['duration_s']} s "
                 f"({s['total_requests']} in all, {s['answered_by_board']} answered by the board, "
                 f"{s['repeats_within_250ms']} repeats):"]
        for r in s["requests"]:
            every = f"every {r['every_s']} s" if r["every_s"] else "once"
            lines.append(f"  {r['request']:14} x{r['count']:<5} {every}")
        return "\n".join(lines)

    def close(self) -> dict:
        s = self.summary()
        try:
            self.link.close()
        except Exception:  # noqa: BLE001
            pass
        if self._csv:
            self._csv.close()
        if self.out_dir:
            (self.out_dir / "summary.json").write_text(json.dumps(s, indent=2), encoding="utf-8")
            md = ["# Bench session", "", f"Duration: {s['duration_s']} s", "",
                  f"Requests: {s['total_requests']}, answered straight from the board: {s['answered_by_board']}, "
                  f"same request again within 0.25 s: {s['repeats_within_250ms']}", "",
                  "| Request | Count | Every (s) | First at (s) | Not answered |", "|---|---|---|---|---|"]
            for r in s["requests"]:
                md.append(f"| {r['request']} | {r['count']} | {r['every_s'] or ''} | {r['first_s']} | {r['unanswered']} |")
            md += ["", "## First requests after start", "", "```", *s["start_order"], "```"]
            if s["markers"]:
                md += ["", "## Markers", ""] + [f"- {m['t_s']} s: {m['note']}" for m in s["markers"]]
            (self.out_dir / "summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
        return s
