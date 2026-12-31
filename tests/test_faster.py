"""The faster pace: how many frames to wait for, and the way back when requests fail."""

import json

from wrangler_obd import monitor, transport
from wrangler_obd.elm327 import COUNT_MISSES, Elm327, ElmError, _answers
from wrangler_obd.simulator import SimulatedTransport
from test_sampling_mpg import _drive
from test_survey import ParkedVehicle

SIX = ["rpm", "speed", "coolant_temp", "map", "engine_load", "module_voltage"]


class Counting(SimulatedTransport):
    def __init__(self):
        super().__init__(ParkedVehicle())
        self.asked, self.cut = [], False

    def _handle(self, cmd):
        self.asked.append(cmd)
        reply = super()._handle(cmd)
        if self.cut and len(cmd) % 2 and "0:" in reply:   # an adapter that counts otherwise
            return "\r".join(reply.split("\r")[:2])
        return reply


def adapter(**more):
    truck = Counting()
    elm = Elm327(truck)
    elm.connect()
    elm.fast = True
    return elm, truck


def test_the_second_grouped_request_says_how_many_frames():
    elm, truck = adapter()
    first, second = elm.read_group(SIX, ""), elm.read_group(SIX, "")
    a, b = truck.asked[-2:]
    assert set(first) == set(second) == set(SIX)
    assert b == a + "3" and elm.counted == 1 and elm.count_misses == 0


def test_an_answer_cut_by_the_count_is_asked_again_and_the_count_given_up():
    elm, truck = adapter()
    truck.cut = True
    for _ in range(20):
        assert set(elm.read_group(SIX, "")) == set(SIX)   # never a missing reading
    assert elm.count_misses == COUNT_MISSES and elm.count_frames is False
    assert len(truck.asked[-1]) % 2 == 0


def test_two_computers_are_waited_for():
    elm, truck = adapter()
    elm._modules = 2
    elm.read_group(SIX, "")
    elm.read_group(SIX, "")
    assert elm.counted == 0


def test_an_adapter_without_the_fast_mode_still_works():
    class Port:
        def set_low_latency_mode(self, on):
            raise NotImplementedError

    transport._low_latency(Port())
    transport._low_latency(object())


def test_requests_that_keep_failing_bring_back_the_slower_pace(tmp_path):
    elm, _ = adapter()
    mon = monitor.Monitor(elm, tmp_path / "m")
    for t in (0, 20, 40, 60, 80):       # five, but over 80 s
        mon._slip(t)
    assert mon.calm_at is None and elm.count_frames
    mon._slip(90)                       # the last five: 20 to 90
    assert mon.calm_at is None
    mon._slip(95)
    assert mon.calm_at == 95 and elm.count_frames is False
    from wrangler_obd import extras
    before = sum(len(extras.due(extras.EXTRAS, n)) for n in range(1200))
    calm = 0
    for mon.count in range(1200):
        calm += len(mon._extras_due(extras.EXTRAS))
    assert before / 4.5 < calm < before / 3.5


def test_a_drive_reports_the_counted_answers(tmp_path):
    folder, doc, _ = _drive(tmp_path)
    assert doc["sampling"]["frames_counted"] > 20 and doc["sampling"]["frames_cut"] == 0
    assert "slowed_at_s" not in doc["sampling"]


class Late(SimulatedTransport):
    """The Jeep's brake computer on 12/30: when the adapter stops after fewer frames than the answer has,
    the answer's last frame comes in place of the next one's. The text in it is made up."""

    WHOLE = ["013", "0:619054455354", "1:4E554D42455230", "2:303030303031AA"]

    def __init__(self):
        super().__init__(ParkedVehicle())
        self.asked, self.late = [], False

    def _handle(self, cmd):
        if not cmd.startswith("2190"):
            return super()._handle(cmd)
        self.asked.append(cmd)
        if self.late:
            self.late = False
            return "22303030303031AA"
        frames = int(cmd[4:] or "F", 16)
        self.late = frames < 3
        return "\r".join(self.WHOLE[: 1 + frames])


def test_a_frame_that_comes_late_is_not_taken_for_the_next_answer():
    truck = Late()
    elm = Elm327(truck)
    elm.connect()
    elm.fast = True
    whole = [list(bytes.fromhex("6190544553544E554D42455230303030303031AA"))[:19]]
    for _ in range(10):
        assert elm.query_one("784", "2190") == whole
    assert truck.asked == ["21901", "2190", "2190"] + ["21903"] * 9
    assert elm.count_misses == 0 and elm.count_frames


def test_answers_that_do_not_name_their_item_still_count():
    assert _answers([0x58, 1, 0x01, 0x61, 0x20], "1800FF00")
    assert _answers([0x63, 1, 2, 3, 4], "230C000004")
    assert _answers([0x7F, 0x22, 0x12], "220255") and _answers([0x62, 0x02, 0x55, 9], "220255")
    assert _answers([0x41, 0x04, 0x30, 0x0C, 1, 2], "010C04")
    assert not _answers([0x22, 0x30, 0x30], "2190") and not _answers([0x61, 0x91, 0x30], "2190")
