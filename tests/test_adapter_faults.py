"""Adapter replies, the live console's guard, key-off labels and long drives (12/23/2026 debug).

Each test is one fault found in that debug: the adapter or a second computer answers in a way the
code did not expect, or a recording outgrows the memory kept for it."""

import csv
import json
import socket
import threading
import time

import pytest

from wrangler_obd import carlogger, live, monitor as monitor_mod, vehicles
from wrangler_obd.elm327 import Elm327, ElmError, parse_response, parse_with_headers
from wrangler_obd.simulator import SimulatedTransport
from wrangler_obd.transport import TcpTransport, TransportError

from test_carlogger import logger_for
from test_key_off import FakeBoard, make_logger


class Scripted(SimulatedTransport):
    """The simulator with some replies replaced: ``{command: [reply, reply, ...]}``, None: the real one."""

    def __init__(self, replies=None, vehicle=None):
        super().__init__(vehicle)
        self.replies = {k: list(v) for k, v in (replies or {}).items()}
        self.asked = []

    def _handle(self, cmd):
        self.asked.append(cmd)
        left = self.replies.get(cmd)
        reply = left.pop(0) if left else None
        return super()._handle(cmd) if reply is None else reply


def elm_with(**replies):
    elm = Elm327(Scripted())
    elm.connect()
    elm.transport.replies = {k.lstrip("_"): list(v) for k, v in replies.items()}
    elm.transport.asked.clear()
    return elm


# -- 11: the live console only sends reads -----------------------------------------------


@pytest.mark.parametrize("cmd", [
    "ATCAF0",                               # raw frames: 0104 would then go out as a 1-byte 04, clear codes
    "ATRTR", "ATCEA04", "ATWM8110F13E", "ATSPB", "ATSPAB", "ATTPC", "ATSPA", "STP31", "STP51", "STP61",
    "ATFCSD0104000000", "ATFCSD04", "ATPB8001", "ATSW00", "ATIB10", "ATAMC", "ATCSM0X", "ATLP",
    "ATI\r04", "ATI\n04", "0100\r04", "ATSH7E0\r04", "STI\r04", "01\t04\r04",
    "0211010000000000", "2101000000000000",  # longer than one request
])
def test_nothing_that_can_turn_into_another_command_is_sent(cmd):
    with pytest.raises(live.Refused):
        live.check(cmd)


@pytest.mark.parametrize("cmd", [
    "ATI", "AT@1", "ATRV", "ATDP", "ATDPN", "ATD", "ATZ", "ATE0", "ATL1", "ATS0", "ATH1", "ATCAF1", "ATAL",
    "ATSH784", "ATSH18DAF1", "ATCRA", "ATCRA7E8", "ATCRA7EX", "ATAR", "ATCF7E8", "ATCM7F8", "ATFCSH784",
    "ATFCSD300000", "ATFCSM1", "ATFCSM0", "ATSP6", "ATSPA6", "ATTP7", "ATST64", "ATAT1", "STP33", "STP53",
    "STPBR125000", "010C0D0B", "22B010B012B013",
])
def test_the_adapter_settings_the_console_needs_still_work(cmd):
    assert live.check(cmd) == cmd


def test_a_line_end_after_a_command_is_only_tidied():
    assert live.check(" 01 00\r\n") == "0100"


def test_a_drive_question_cannot_carry_a_second_command():
    with pytest.raises(live.Refused):
        live.check_in_drive("ATSH7E0\r04")
    assert live.check_in_drive("ATSH7E0") == "ATSH7E0"


# -- 13: the voltage reading ----------------------------------------------------------------


def test_an_adapter_restart_is_not_read_as_327_volts():
    elm = elm_with(ATRV=["\r\rELM327 v1.4b"])
    with pytest.raises(ElmError, match="reset itself"):
        elm.battery_voltage()
    assert 11 < elm.battery_voltage() < 15


def test_a_late_reply_is_not_read_as_a_voltage():
    elm = elm_with(ATRV=["410C0BB8", "41 0D 00", "12.6V", "12.6 V", "9.8"])
    assert [elm.battery_voltage() for _ in range(5)] == [None, None, 12.6, 12.6, 9.8]


def test_a_restart_during_the_crank_leaves_no_false_voltage(tmp_path):
    from test_checks import KeyOnVehicle, _key_on_logger

    class Restarting(SimulatedTransport):
        def _handle(self, cmd):
            if cmd == "ATRV" and self.vehicle.engine_state() == "cranking":
                return "\r\rELM327 v1.4b"
            return super()._handle(cmd)

    vehicle = KeyOnVehicle(start_at=4.0)
    lg = _key_on_logger(tmp_path, vehicle)
    lg.open_elm = lambda: Elm327(Restarting(vehicle))
    elm = lg._connect()
    threading.Timer(9, lg.quit.set).start()
    folder = lg.record(elm, key_on=True)
    with open(folder / "voltage.csv", newline="") as fh:
        volts = [float(r["volts_at_port"]) for r in csv.DictReader(fh) if r["volts_at_port"]]
    assert volts and max(volts) < 20


# -- 14: stray prompts and cut-off replies ----------------------------------------------------


def test_a_reply_cut_in_the_middle_of_a_byte_does_not_crash_the_parser():
    assert parse_response("00A\n0:4101\n1:0") == [[0x41, 0x01]]
    assert parse_response("00A\n0:") == []
    assert parse_response("00A") == []


class StrayPrompt(SimulatedTransport):
    """Once, before the reply to ``at``, a prompt left over from something earlier comes in."""

    def __init__(self, at, vehicle=None):
        super().__init__(vehicle)
        self.at, self.stray = at, False

    def write(self, data):
        super().write(data)
        if data.strip().decode() == self.at:
            self.at, self.stray = None, True

    def read_until_prompt(self, timeout):
        if self.stray:
            self.stray = False
            return b">"
        return super().read_until_prompt(timeout)


@pytest.mark.parametrize("at", ["ATZ", "ATE0", "0100"])
def test_a_stray_prompt_does_not_break_the_connection(at):
    elm = Elm327(StrayPrompt(at))
    elm.connect()
    assert elm.version.startswith("ELM327") and elm.protocol_code == "6"
    assert elm.read_pid("rpm").value > 0


def test_an_adapter_that_says_nothing_is_an_adapter_error():
    class Mute(SimulatedTransport):
        def _handle(self, cmd):
            return ""

    with pytest.raises(ElmError):
        Elm327(Mute()).connect()


def test_leftovers_on_a_wifi_adapter_are_dropped_before_the_next_command():
    srv = socket.create_server(("127.0.0.1", 0))
    t = TcpTransport("127.0.0.1", srv.getsockname()[1])
    conn, _ = srv.accept()
    try:
        conn.sendall(b"410C0BB8\r\r>")  # a late reply nobody waited for
        time.sleep(0.2)
        t.write(b"ATRV\r")
        assert conn.recv(100) == b"ATRV\r"
        conn.sendall(b"12.6V\r\r>")
        assert t.read_until_prompt(2) == b"12.6V\r\r>"
    finally:
        t.close(), conn.close(), srv.close()


CUT = "00A\r0:430401710300"
WHOLE = "00A\r0:430401710300\r1:04200455"


def test_half_a_list_of_codes_is_asked_for_again():
    elm = elm_with(_03=[CUT, WHOLE])
    assert elm._read_dtcs("03") == ["P0171", "P0300", "P0420", "P0455"]


def test_half_a_list_of_codes_never_passes_for_the_whole_list():
    elm = elm_with(_03=[CUT, CUT])
    with pytest.raises(ElmError, match="cut off"):
        elm._read_dtcs("03")


# -- 15: one missed answer to "which readings do you have" ------------------------------------


def test_one_no_data_does_not_empty_the_list_of_readings():
    elm = elm_with(_0100=["NO DATA"])
    assert 0x0C in elm.supported_pids()


def test_a_missed_later_part_of_the_list_is_asked_again():
    whole = elm_with().supported_pids()
    assert elm_with(_0120=["NO DATA"]).supported_pids() == whole
    assert elm_with(_0140=["NO DATA"]).supported_pids() == whole


def test_an_incomplete_list_is_not_remembered():
    elm = elm_with(_0100=["NO DATA"] * 3)
    assert elm.supported_pids() == set()
    assert 0x0C in elm.supported_pids()


def test_recording_starts_at_once_when_the_first_list_request_gets_no_data(tmp_path):
    lg, vehicle = logger_for(tmp_path, engine_off_s=30)

    def opened():
        elm = Elm327(Scripted({"0100": [None, "NO DATA"]}, vehicle))  # connect's own 0100 is answered
        return elm

    lg.open_elm = opened
    began = []
    t0 = time.monotonic()
    lg.record = lambda *a, **k: (began.append(time.monotonic() - t0), lg.quit.set())[0]
    threading.Timer(15, lg.quit.set).start()
    lg._drive_loop()
    assert began and began[0] < 10


# -- 18: key off seen from the power board --------------------------------------------------------


class Board(FakeBoard):
    outside = True

    def external(self):
        return self.outside


def _power_seen_off(lg):
    lg.check_power(time.monotonic(), False)
    assert not lg.power_lost.is_set()  # confirmed only after power_off_confirm_s, minutes later


def test_power_already_off_is_a_key_off_without_waiting_for_the_confirmation(tmp_path):
    lg, vehicle, transport, elm = make_logger(tmp_path, board=Board())
    transport.quiet = True
    _power_seen_off(lg)
    # The last speed was read while the truck was still rolling to a stop.
    assert lg.end_reason(elm, ElmError("CANERROR"), {"rpm": 750.0, "speed": 6.0}) == carlogger.KEY_OFF_POWER


def test_power_going_during_the_wait_is_a_key_off(tmp_path):
    lg, vehicle, transport, elm = make_logger(tmp_path, board=Board(), key_off_power_wait_s=4)
    transport.quiet = True
    threading.Timer(1, _power_seen_off, (lg,)).start()
    t0 = time.monotonic()
    assert lg.end_reason(elm, ElmError("CANERROR"), {"rpm": 700.0, "speed": 3.0}) == carlogger.KEY_OFF_POWER
    assert time.monotonic() - t0 < 3


def test_the_plug_coming_out_at_speed_stays_lost_contact(tmp_path):
    lg, vehicle, transport, elm = make_logger(tmp_path, board=Board())
    transport.quiet = True
    _power_seen_off(lg)
    reason = lg.end_reason(elm, ElmError("CANERROR"), {"rpm": 1800.0, "speed": 80.0})
    assert reason == "lost contact with the truck: CANERROR"


def test_rolling_with_the_power_still_on_stays_lost_contact(tmp_path):
    lg, vehicle, transport, elm = make_logger(tmp_path, board=Board())
    transport.quiet = True
    lg.check_power(time.monotonic(), True)
    reason = lg.end_reason(elm, ElmError("CANERROR"), {"rpm": 750.0, "speed": 6.0})
    assert reason == "lost contact with the truck: CANERROR"


# -- 19: a recording longer than the buffer ---------------------------------------------------------


def test_the_report_of_a_long_drive_covers_all_of_it(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor_mod, "BUFFER", 5)
    lg, vehicle = logger_for(tmp_path, engine_off_s=30)
    elm = lg._connect()
    threading.Timer(9, lg.quit.set).start()
    folder = lg.record(elm)
    rows = carlogger.read_log(folder / "log.csv")
    doc = json.loads((folder / "report.json").read_text())
    meta = json.loads((folder / "meta.json").read_text())
    length = rows[-1][0] - rows[0][0]
    assert len(rows) > 10
    assert doc["log"]["samples"] == meta["samples"] == len(rows)
    assert doc["log"]["duration_s"] == pytest.approx(length, abs=0.1)
    assert meta["duration_s"] == pytest.approx(length, abs=0.1)
    assert doc["drive"]["duration_min"] == pytest.approx(length / 60, abs=0.1)


# -- the Trax: two computers answer ------------------------------------------------------------------


ENGINE_CODES = [0x43, 4, 0x01, 0x71, 0x03, 0x00, 0x04, 0x20, 0x04, 0x55]
TRANS_CODES = [0x43, 4, 0x07, 0x00, 0x07, 0x20, 0x07, 0x40, 0x07, 0x50]
IN_ORDER = "00A\r0:430401710300\r00A\r0:430407000720\r1:04200455\r1:07400750"
SWAPPED = "00A\r0:430401710300\r00A\r0:430407000720\r1:07400750\r1:04200455"
ALL_EIGHT = {"P0171", "P0300", "P0420", "P0455", "P0700", "P0720", "P0740", "P0750"}


class TwoComputers(Scripted):
    """Codes from two computers at once, their lines alternating; with headers on, each with its sender."""

    lines = IN_ORDER

    def _handle(self, cmd):
        if cmd == "03":
            self.asked.append(cmd)
            if self.headers:
                return "7E8100A430401710300\r7EA100A430407000720\r7EA2107400750\r7E82104200455"
            return self.lines
        return super()._handle(cmd)


def test_two_answers_with_alternating_lines_are_put_together_rightly():
    assert parse_response(IN_ORDER) == [ENGINE_CODES, TRANS_CODES]


@pytest.mark.parametrize("lines", [IN_ORDER, SWAPPED])
def test_codes_from_two_computers_are_told_apart_by_sender(lines):
    transport = TwoComputers()
    transport.lines = lines
    elm = Elm327(transport)
    elm.connect()
    assert set(elm._read_dtcs("03")) == ALL_EIGHT
    assert not transport.headers  # and the headers are off again
    assert elm.read_pid("rpm").value > 0


def test_one_answer_after_the_other_needs_no_second_request():
    transport = TwoComputers()
    transport.lines = "00A\r0:430401710300\r1:04200455\r00A\r0:430407000720\r1:07400750"
    elm = Elm327(transport)
    elm.connect()
    transport.asked.clear()
    assert set(elm._read_dtcs("03")) == ALL_EIGHT
    assert transport.asked == ["03"]


def test_headers_that_stay_on_have_the_adapter_set_up_again():
    class Stuck(TwoComputers):
        def _at(self, cmd):
            return "?" if cmd == "H0" and self.headers else super()._at(cmd)

    elm = Elm327(Stuck())
    elm.connect()
    with pytest.raises(TransportError):
        elm._read_dtcs("03")


def test_replies_with_29_bit_senders():
    got = parse_with_headers("18DAF110100A430401710300\r18DAF1102104200455\r18DAF118034300AA", 29)
    assert got == {"18DAF110": [ENGINE_CODES], "18DAF118": [[0x43, 0x00, 0xAA]]}
    with pytest.raises(ElmError):
        parse_with_headers("7E8100A430401710300")


ENGINE_STATUS, TRANS_STATUS = "410181076521", "410100040000"


@pytest.mark.parametrize("reply", [f"{ENGINE_STATUS}\r{TRANS_STATUS}", f"{TRANS_STATUS}\r{ENGINE_STATUS}"])
def test_the_light_does_not_depend_on_which_computer_answers_first(reply):
    status = elm_with(_0101=[reply]).monitor_status()
    assert status["mil_on"] is True and status["dtc_count"] == 1
    assert "Catalyst" in {m["name"] for m in status["monitors"]}


def test_a_computer_missed_once_is_asked_again():
    both = f"{ENGINE_STATUS}\r{TRANS_STATUS}"
    elm = elm_with(_0101=[both, TRANS_STATUS, both])
    assert elm.monitor_status() == elm.monitor_status()


def test_a_freeze_frame_survives_a_second_computer_without_one():
    elm = elm_with(_020200=["4202000456\r4202000000"])
    assert elm.freeze_frame().dtc == "P0456"


def test_no_false_code_changes_on_a_trax_drive(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor_mod, "CODE_CHECK_S", 0.5)
    before = vehicles.current().key

    class Trax(SimulatedTransport):
        n = 0

        def _handle(self, cmd):
            reply = super()._handle(cmd)
            if cmd == "0101" and self.header == 0x7DF:
                self.n += 1
                return f"{TRANS_STATUS}\r{reply}" if self.n % 2 == 0 else f"{reply}\r{TRANS_STATUS}"
            return reply

    try:
        lg, vehicle = logger_for(tmp_path, engine_off_s=30, vehicle="trax")
        vehicles.use("trax")
        lg.open_elm = lambda: Elm327(Trax(vehicle))
        elm = lg._connect()
        threading.Timer(9, lg.quit.set).start()
        folder = lg.record(elm)
    finally:
        vehicles.use(before)
    doc = json.loads((folder / "report.json").read_text())
    assert doc["code_checks"]["checks"] >= 4
    assert doc["code_checks"]["changes"] == []
    assert doc["check_engine_light_on"] is True


def test_an_adapter_that_says_it_reset_is_set_up_again_at_once(tmp_path):
    """One "LV RESET" and then answers as if nothing had happened: the adapter is on its default
    settings all the same, so it is set up again without waiting for a second miss."""
    import time

    from wrangler_obd.monitor import Monitor
    from wrangler_obd.simulator import SimulatedTransport, SimulatedVehicle

    transport = SimulatedTransport(SimulatedVehicle())
    real, seen = transport._handle, {"requests": 0, "set_up": 0}

    def handle(cmd):
        if cmd == "ATZ":
            seen["set_up"] += 1
        elif not cmd.startswith("AT"):
            seen["requests"] += 1
            if seen["requests"] == 80:  # once, in the middle of the drive
                transport.echo = transport.spaces = True
                return "LV RESET"
        return real(cmd)

    transport._handle = handle
    elm = Elm327(transport)
    elm.connect()
    before = seen["set_up"]
    monitor = Monitor(elm, tmp_path / "run", drive_ride_through_s=20)
    monitor.start()
    deadline = time.monotonic() + 20
    while seen["requests"] < 200 and time.monotonic() < deadline:
        time.sleep(0.05)
    monitor.stop()
    monitor.join(20)
    assert monitor.error is None and seen["requests"] >= 200
    assert seen["set_up"] == before + 1 and not transport.echo and not transport.spaces
