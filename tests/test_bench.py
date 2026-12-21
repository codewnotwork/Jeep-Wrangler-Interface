"""The desk bench: safety guard, ISO-TP, the fake engine computer, and a whole session."""

from __future__ import annotations

import csv
import json

import pytest

from wrangler_obd.bench import guard as G
from wrangler_obd.bench import isotp
from wrangler_obd.bench.ecu import FakeEcu
from wrangler_obd.bench.link import Event, parse
from wrangler_obd.bench.runner import Bench, describe, refuse_on_pi


# -- the guard ---------------------------------------------------------------------
def test_guard_needs_time_and_a_request_before_arming():
    g = G.Guard(0.0)
    assert "listening" in g.why_not(1.0)
    assert "no request" in g.why_not(3.5)
    g.heard(0x7DF, False, 3.6)
    assert g.why_not(3.7) == "" and g.arm(3.7) and g.state == G.ARMED


def test_guard_refuses_when_a_real_engine_computer_answers():
    """On the truck the PCM answers the gauge's first request: never arm there."""
    g = G.Guard(0.0)
    g.heard(0x7DF, False, 0.5)
    g.heard(0x7E8, False, 0.51)
    assert "another computer" in g.why_not(4.0)
    assert not g.arm(4.0)


def test_guard_refuses_a_bus_with_other_traffic():
    g = G.Guard(0.0)
    g.heard(0x7DF, False, 0.5)
    g.heard(0x2B0, False, 1.0)
    assert not g.arm(4.0)


def test_guard_trips_and_stays_tripped_if_anything_else_answers_while_armed():
    g = G.Guard(0.0)
    g.heard(0x7E0, False, 1.0)
    assert g.arm(3.5)
    assert g.heard(0x7E8, False, 4.0) is True
    assert g.state == G.TRIPPED and "reset" in g.why_not(10.0)
    assert not g.arm(20.0)


def test_guard_goes_quiet_when_the_pc_stops_checking_in():
    g = G.Guard(0.0)
    g.heard(0x7DF, False, 1.0)
    assert g.arm(3.5)
    g.checkin(4.0)
    assert not g.check_quiet(8.0)
    assert g.check_quiet(9.5) and g.state == G.LISTENING


def test_guard_only_ever_sends_replies():
    assert G.may_send(0x7E8) and G.may_send(0x7EF)
    for can_id in (0x7DF, 0x7E0, 0x7E7, 0x000, 0x7F0, 0x2B0):
        assert not G.may_send(can_id)
    assert not G.may_send(0x18DAF110, True)


def test_bench_refuses_to_run_on_the_pi(monkeypatch):
    import platform

    monkeypatch.setattr(platform, "machine", lambda: "aarch64")
    assert "Raspberry Pi" in refuse_on_pi()
    monkeypatch.setattr(platform, "machine", lambda: "AMD64")
    assert refuse_on_pi() == ""


# -- ISO-TP ------------------------------------------------------------------------
def test_isotp_round_trip_long_message():
    payload = bytes(range(20))
    frames = isotp.segment(payload)
    assert frames[0][:2] == bytes([0x10, 20]) and all(len(f) == 8 for f in frames)
    r = isotp.Reassembler()
    out = None
    for f in frames:
        kind, got = r.feed(f)
        out = got or out
    assert out == payload


def test_isotp_single_frame():
    assert isotp.segment(b"\x41\x0c\x0a\xc8") == [bytes([4, 0x41, 0x0C, 0x0A, 0xC8, 0, 0, 0])]
    assert isotp.Reassembler().feed(bytes([2, 0x01, 0x0C, 0, 0, 0, 0, 0])) == ("single", b"\x01\x0c")


# -- the fake engine computer ---------------------------------------------------------
def test_ecu_supports_what_the_truck_supports():
    ecu = FakeEcu()
    reply = ecu.answer(b"\x01\x00", functional=True)
    bitmap = int.from_bytes(reply[2:6], "big")
    supported = {i for i in range(1, 33) if bitmap & (1 << (32 - i))}
    assert 0x0C in supported and 0x05 in supported
    assert 0x10 not in supported  # the truck has no MAF sensor
    assert ecu.answer(b"\x01\x10", functional=True) is None


def test_ecu_values_can_be_changed():
    ecu = FakeEcu()
    ecu.set("rpm", 2500)
    assert ecu.answer(b"\x01\x0c", True) == bytes([0x41, 0x0C, 0x27, 0x10])
    ecu.set("coolant_temp", 95)
    assert ecu.answer(b"\x01\x05", True) == bytes([0x41, 0x05, 95 + 40])
    with pytest.raises(KeyError):
        ecu.set("maf", 3)  # not on the truck


def test_ecu_trans_temp_needs_the_wake_up_like_the_truck():
    ecu = FakeEcu()
    assert ecu.answer(b"\x22\xb0\x10", False) == bytes([0x7F, 0x22, 0x12])
    assert ecu.answer(b"\x3e\x00", False) == bytes([0x7F, 0x3E, 0x12])
    assert ecu.answer(b"\x3e\x01", False) == bytes([0x7E, 0x01])
    assert ecu.answer(b"\x22\xb0\x10", False) == bytes([0x62, 0xB0, 0x10, 0x21, 0x62])


def test_ecu_trouble_codes_and_check_engine_light():
    ecu = FakeEcu()
    ecu.set_codes(["P0456"])
    assert ecu.answer(b"\x03", True) == bytes([0x43, 1, 0x04, 0x56])
    assert ecu.answer(b"\x01\x01", True)[2] == 0x81
    assert ecu.answer(b"\x04", True) == b"\x44" and ecu.stored == []


# -- a whole session, with a pretend board and a pretend gauge -----------------------
class FakeBoard:
    """Behaves like feather/code.py: a guard, frames in, frames out."""

    def __init__(self, clock, other_ecu: bool = False):
        self.clock = clock
        self.guard = G.Guard(clock())
        self.events: list[Event] = []
        self.wire: list[tuple[int, bytes]] = []   # frames the board transmitted
        self.other_ecu = other_ecu
        self.closed = False

    def bus(self, can_id: int, data: bytes) -> None:
        """A frame appears on the bus (from the gauge or someone else)."""
        now = self.clock()
        self.events.append(Event("frame", now, can_id, False, data))
        if self.guard.heard(can_id, False, now):
            self.events.append(Event("refused", text="tripped: " + self.guard.reason))
        if self.other_ecu and can_id in (0x7DF, 0x7E0):
            self.bus(0x7E8, bytes([0x06, 0x41, 0x00, 0xBE, 0x3E, 0xB8, 0x11, 0]))

    def send(self, line: str) -> None:
        now = self.clock()
        cmd, *rest = line.split()
        self.guard.checkin(now)
        if cmd == "PING":
            self.events.append(Event("pong", text=f"wrangler-bench 1 {self.guard.state}"))
        elif cmd == "ARM":
            why = self.guard.why_not(now)
            if why:
                self.events.append(Event("refused", text=why))
            else:
                self.guard.arm(now)
                self.events.append(Event("ok", text="armed"))
        elif cmd == "T":
            can_id, data = int(rest[0], 16), bytes.fromhex(rest[1])
            assert self.guard.state == G.ARMED and G.may_send(can_id)
            self.wire.append((can_id, data))

    def get(self, timeout):
        return self.events.pop(0) if self.events else None

    def close(self, safe=True):
        self.closed = True


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def run(bench, clock, seconds):
    end = clock.t + seconds
    while clock.t < end:
        bench.step(0)
        clock.t += 0.05


def test_session_answers_the_gauge_and_logs_it(tmp_path):
    clock = Clock()
    board = FakeBoard(clock)
    bench = Bench(board, out_dir=tmp_path, echo=lambda s: None, clock=clock)
    board.bus(0x7DF, isotp.single(b"\x01\x00"))   # the gauge's first question, while listening
    run(bench, clock, 3.6)
    assert bench.state == G.ARMED
    board.wire.clear()

    board.bus(0x7DF, isotp.single(b"\x01\x0c"))
    run(bench, clock, 0.1)
    assert board.wire[-1] == (0x7E8, isotp.single(bytes([0x41, 0x0C, 0x0A, 0xC8])))  # 690 rpm

    # The VIN is a long reply: first frame, then the rest after the gauge's flow control.
    board.wire.clear()
    board.bus(0x7DF, isotp.single(b"\x09\x02"))
    run(bench, clock, 0.1)
    assert board.wire[0][1][0] == 0x10 and len(board.wire) == 1
    board.bus(0x7E0, isotp.flow_control())
    run(bench, clock, 0.1)
    r = isotp.Reassembler()
    vin = None
    for _, f in board.wire:
        vin = r.feed(f)[1] or vin
    assert vin[3:].decode() == bench.ecu.vin

    # Trans temp the way the truck wants it asked.
    board.bus(0x7E0, isotp.single(b"\x3e\x01"))
    board.bus(0x7E0, isotp.single(b"\x22\xb0\x10"))
    run(bench, clock, 0.2)
    assert board.wire[-1][1][:6] == bytes([5, 0x62, 0xB0, 0x10, 0x21, 0x62])

    assert bench.command("set rpm 1500").startswith("rpm = 1500")
    assert bench.command("mark pressed the left button") == "marked: pressed the left button"
    summary = bench.close()
    assert {"01 00", "01 0C", "09 02", "3E 01", "22 B010"} <= {r["request"] for r in summary["requests"]}
    rows = list(csv.reader(open(tmp_path / "requests.csv", encoding="utf-8")))
    assert rows[0] == ["t_s", "can_id", "request", "reply", "note"]
    assert any(r[2] == "010c" and r[3].startswith("410c") for r in rows)
    assert json.loads((tmp_path / "summary.json").read_text())["markers"][0]["note"] == "pressed the left button"
    assert (tmp_path / "summary.md").exists() and board.closed


def test_session_never_answers_on_a_real_vehicle(tmp_path):
    """Plugged into a car by mistake: the real PCM answers, so the bench never arms or sends."""
    clock = Clock()
    board = FakeBoard(clock, other_ecu=True)
    msgs = []
    bench = Bench(board, out_dir=tmp_path, echo=msgs.append, clock=clock)
    for _ in range(10):
        board.bus(0x7DF, isotp.single(b"\x01\x00"))
        run(bench, clock, 1.0)
    assert bench.state != G.ARMED and board.wire == []
    assert any("not the bench" in m for m in msgs)
    bench.close()


def test_link_parse_and_describe():
    ev = parse("R 12.5000 7DF 0201000000000000")
    assert (ev.kind, ev.can_id, ev.data[:2]) == ("frame", 0x7DF, b"\x02\x01")
    assert parse("R 1.0 x18DB33F1 0201").extended
    assert parse("REFUSED no request heard yet").kind == "refused"
    assert describe(b"\x01\x0c\x0d") == "01 0C 0D" and describe(b"\x22\xb0\x10") == "22 B010"


def test_firmware_files_are_packaged_and_valid_python():
    import py_compile
    from wrangler_obd.bench.cli import BOARD_FILES

    for name, path in BOARD_FILES.items():
        assert path.exists(), name
        py_compile.compile(str(path), doraise=True)


def test_firmware_runs_with_stand_in_hardware(monkeypatch):
    """Run feather/code.py under CPython with stand-ins for the CircuitPython modules:
    the gauge asks, the board arms when told, answers, and trips when a real PCM appears."""
    import sys
    import types
    from pathlib import Path

    from wrangler_obd.bench.cli import BOARD_FILES

    class Stop(Exception):
        pass

    clock = {"t": 0.0}
    wire, out = [], []
    script = []   # (time, kind, value): frames arriving on the bus, lines from the PC

    class Msg:
        def __init__(self, id, data, extended=False):
            self.id, self.data, self.extended = id, data, extended

    class Listener:
        def __init__(self, bus):
            self.bus = bus

        def in_waiting(self):
            return len(self.bus.rx)

        def receive(self):
            return self.bus.rx.pop(0) if self.bus.rx else None

    buses = []

    class MCP2515:
        def __init__(self, spi, cs, baudrate, silent):
            assert baudrate == 500000
            assert silent is False, "the board must acknowledge frames or a lone gauge is never heard"
            self.silent, self.rx = silent, []
            buses.append(self)

        def listen(self, timeout=0):
            return Listener(self)

        def send(self, msg):
            assert not self.silent
            wire.append((msg.id, bytes(msg.data)))

    class Serial:
        def __init__(self):
            self.inbox = b""

        @property
        def in_waiting(self):
            return len(self.inbox)

        def read(self, n):
            data, self.inbox = self.inbox[:n], self.inbox[n:]
            return data

        def write(self, data):
            out.append(data.decode().strip())

    ser = Serial()
    loops = {"n": 0}

    def monotonic():
        loops["n"] += 1
        clock["t"] += 0.01
        while script and script[0][0] <= clock["t"]:
            _, kind, value = script.pop(0)
            if kind == "bus":
                buses[-1].rx.append(Msg(*value))
            else:
                ser.inbox += (value + "\n").encode()
        if clock["t"] > 12:
            raise Stop
        return clock["t"]

    lights: list[bytes] = []
    mods = {
        "board": types.SimpleNamespace(CAN_CS=object(), SPI=lambda: object(), NEOPIXEL=object(),
                                       NEOPIXEL_POWER=object()),
        "neopixel_write": types.SimpleNamespace(neopixel_write=lambda pin, buf: lights.append(bytes(buf))),
        "usb_cdc": types.SimpleNamespace(data=ser),
        "digitalio": types.SimpleNamespace(DigitalInOut=lambda pin: types.SimpleNamespace(switch_to_output=lambda **kw: None)),
        "adafruit_mcp2515": types.SimpleNamespace(MCP2515=MCP2515),
        "adafruit_mcp2515.canio": types.SimpleNamespace(Message=Msg),
        "guard": G,
        "time": types.SimpleNamespace(monotonic=monotonic),
    }
    for name, mod in mods.items():
        monkeypatch.setitem(sys.modules, name, mod)

    req = isotp.single(b"\x01\x0c")
    script += [
        (0.5, "bus", (0x7DF, req)),
        (1.0, "pc", "ARM"),                        # too early: refused
        (1.1, "pc", "T 7E8 04410c0ac8000000"),     # not armed: refused
        (3.5, "pc", "ARM"),
        (3.55, "pc", "A 02010c 04410c1000000000"),  # a ready answer in the table
        (3.6, "pc", "T 7E8 04410c0ac8000000"),
        (3.65, "bus", (0x7DF, req)),               # answered by the board itself, at once
        (3.66, "bus", (0x7DF, isotp.single(b"\x01\x0d"))),  # not in the table: left to the PC
        (3.67, "pc", "A 02010d 0941"),             # longer than a frame: refused
        (3.7, "pc", "T 7E0 0201000000000000"),     # a request: never sent
        (4.0, "pc", "PING"),
        (5.0, "bus", (0x7E8, bytes(8))),           # someone else answers: trip
        (5.5, "pc", "T 7E8 04410c0ac8000000"),     # refused after the trip
        (5.6, "bus", (0x7DF, req)),                # and the table is not used once tripped
        (6.0, "pc", "ARM"),                        # refused until reset
    ]
    src = Path(BOARD_FILES["code.py"]).read_text()
    with pytest.raises(Stop):
        exec(compile(src, "code.py", "exec"), {"__name__": "__main__"})

    assert wire == [(0x7E8, bytes.fromhex("04410c0ac8000000")), (0x7E8, bytes.fromhex("04410c1000000000"))]
    heard = [line for line in out if line.startswith("R ")]
    assert heard[1].endswith(" A") and not heard[2].endswith(" A") and not heard[-1].endswith(" A")
    text = "\n".join(out)
    assert out[0].startswith("HELLO wrangler-bench")
    assert "REFUSED still listening" in text and "REFUSED not armed" in text
    assert "OK armed" in text and "REFUSED the bench only sends replies" in text
    assert "REFUSED tripped" in text and "press the board's reset button" in text
    assert len(buses) >= 3  # re-opened (pending frames dropped) when armed and when tripped
    # status light (GRB, dimmed): blue while listening, then green when armed, then red when tripped
    assert lights[0] == bytes((0, 0, 25)) and bytes((25, 0, 0)) in lights and lights[-1] == bytes((0, 25, 0))


def test_bench_files_copies_program_and_libraries(tmp_path):
    from wrangler_obd.bench.cli import install
    (tmp_path / "lib" / "adafruit_mcp2515").mkdir(parents=True)
    (tmp_path / "lib" / "adafruit_mcp2515" / "__init__.mpy").write_bytes(b"old")  # stale bundle copy
    assert install(tmp_path, echo=lambda s: None) == 0
    for name in ("code.py", "boot.py", "guard.py", "lib/adafruit_mcp2515/__init__.py",
                 "lib/adafruit_mcp2515/canio/__init__.py", "lib/adafruit_bus_device/spi_device.py"):
        assert (tmp_path / name).exists(), name
    assert not (tmp_path / "lib" / "adafruit_mcp2515" / "__init__.mpy").exists()


def test_gauge_protocol_scan_29_bit_frames_do_not_block_arming():
    g = G.Guard(0.0)
    g.heard(0x18DB33F1, True, 0.1)   # standard 29-bit functional request
    g.heard(0x0F1B33F1, True, 0.2)   # seen from the UltraGauge's protocol scan on 12/21
    g.heard(0x7DF, False, 0.5)
    assert g.why_not(4.0) == "" and g.arm(4.0)
    g2 = G.Guard(0.0)
    g2.heard(0x18DAF110, True, 0.1)  # a 29-bit reply to the tester: a real computer
    g2.heard(0x7DF, False, 0.2)
    assert "not the bench" in g2.why_not(4.0)


class TableBoard(FakeBoard):
    """Like feather/code.py version 2: answers from the table the PC loads, by itself."""

    def __init__(self, clock):
        super().__init__(clock)
        self.table: dict[str, bytes] = {}

    def bus(self, can_id, data):
        now = self.clock()
        n = data[0]
        reply = self.table.get(data[: n + 1].hex()) if n <= 7 else None
        if self.guard.state == G.ARMED and reply is not None:
            self.wire.append((0x7E8, reply))
            self.events.append(Event("frame", now, can_id, False, data, answered=True))
        else:
            super().bus(can_id, data)

    def send(self, line):
        cmd, *rest = line.split()
        if cmd == "PING":
            self.guard.checkin(self.clock())
            self.events.append(Event("pong", text=f"wrangler-bench 2 {self.guard.state}"))
        elif cmd == "A":
            if len(rest) == 1:
                self.table.pop(rest[0], None)
            else:
                self.table[rest[0]] = bytes.fromhex(rest[1])
        else:
            super().send(line)


def test_board_answers_simple_requests_itself_and_keeps_up_with_changes(tmp_path):
    clock = Clock()
    board = TableBoard(clock)
    bench = Bench(board, out_dir=tmp_path, echo=lambda s: None, clock=clock)
    board.bus(0x7DF, isotp.single(b"\x01\x00"))
    run(bench, clock, 3.6)
    assert bench.state == G.ARMED and board.table["02010c"] == isotp.single(bytes([0x41, 0x0C, 0x0A, 0xC8]))
    assert "0104" not in board.table and "0103" in board.table   # never clear codes on its own

    # an rpm request: answered by the board, not sent again by the PC
    board.wire.clear()
    board.bus(0x7DF, isotp.single(b"\x01\x0c"))
    run(bench, clock, 0.1)
    assert board.wire == [(0x7E8, isotp.single(bytes([0x41, 0x0C, 0x0A, 0xC8])))]

    # a change at the keyboard reaches the board's table
    bench.command("set rpm 1500")
    bench.command("codes P0456")
    run(bench, clock, 0.1)
    assert board.table["02010c"][:5] == bytes([4, 0x41, 0x0C, 0x17, 0x70])
    assert board.table["0103"][:5] == bytes([4, 0x43, 0x01, 0x04, 0x56])

    # clearing codes goes through the PC, and the table follows
    board.wire.clear()
    board.bus(0x7DF, isotp.single(b"\x04"))
    run(bench, clock, 0.1)
    assert board.wire == [(0x7E8, isotp.single(b"\x44"))]
    assert board.table["0103"][:3] == bytes([2, 0x43, 0x00])

    # a repeat straight after is counted
    board.bus(0x7DF, isotp.single(b"\x01\x0d"))
    board.bus(0x7DF, isotp.single(b"\x01\x0d"))
    run(bench, clock, 0.1)
    s = bench.close()
    assert s["answered_by_board"] >= 3 and s["repeats_within_250ms"] == 1
    rows = list(csv.reader(open(tmp_path / "requests.csv", encoding="utf-8")))
    assert any(r[2] == "010c" and r[4] == "answered by the board" for r in rows)


def test_old_board_program_still_works_and_says_to_update(tmp_path):
    clock = Clock()
    board = FakeBoard(clock)   # version 1: no table
    msgs = []
    bench = Bench(board, out_dir=tmp_path, echo=msgs.append, clock=clock)
    run(bench, clock, 1.1)
    assert any("older bench program" in m for m in msgs)
    bench.close()


def test_bench_script_runs_commands_and_waits():
    import threading

    from wrangler_obd.bench.cli import run_script

    class B:
        def __init__(self):
            self.done = []

        def command(self, line):
            self.done.append(line)
            return "ok"

    b, said, slept = B(), [], []
    run_script(["set rpm 2000  # first", "", "wait 0", "mark rpm 2000", "quit", "set rpm 9"],
               b, threading.Event(), echo=said.append, sleep=slept.append)
    assert b.done == ["set rpm 2000", "mark rpm 2000"] and "> set rpm 2000" in said
