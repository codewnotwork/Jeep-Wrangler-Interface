"""The survey on a car whose network is always busy at the port, like the Trax on 12/30: it must stop
before it sends a single test message, because the car's warning lights came on during that survey.

The adapter's memory fills in a fraction of a second while it listens ("BUFFER FULL"), and a question
asked with every id let through never ends. A carriage return on its own repeats the last command, and
anything sent while traffic pours in only stops it: "STOPPED". The ids and data are made up."""

import json
import time

import pytest

from wrangler_obd import survey
from wrangler_obd.elm327 import Elm327
from wrangler_obd.simulator import SimulatedTransport
from wrangler_obd.transport import SerialTransport, TransportError, _no_prompt
from test_survey import ParkedVehicle

FRAME = "0AA2BFA2D6840529800\r"


class BusyCar(SimulatedTransport):
    def __init__(self, traffic=(0x0AA,), hidden=()):
        super().__init__(ParkedVehicle())
        self.traffic, self.hidden = {*traffic, *hidden}, set(hidden)
        self.quiet_while_listening = False
        self.last, self.everything, self.only = "", False, None
        self.pouring, self.floods, self.sent = False, 0, []

    def write(self, data):
        cmd = data.decode().strip()
        if self.pouring:
            self.pouring = False
            self._pending = b"STOPPED\r\r>"
            return
        cmd = cmd or self.last
        self.last = cmd
        self.sent.append(cmd)
        if cmd == "ATCM000":
            self.everything = True
        elif cmd.startswith("ATCRA"):
            self.everything, self.only = False, int(cmd[5:], 16) if cmd[5:] else None
        elif cmd == "ATMA" or (not cmd.startswith("AT") and (self.everything and self.traffic or self.only in self.traffic)):
            self.pouring = True
            return
        super().write(data if data.strip() else cmd.encode())

    def read_until_prompt(self, timeout):
        if self.pouring:
            self.floods += 1
            raise _no_prompt((FRAME * 3000).encode())
        return super().read_until_prompt(timeout)

    def read_for(self, seconds):
        if self.quiet_while_listening:
            return b""
        time.sleep(0.01)
        self.pouring = False
        return (FRAME * 180 + "BUFFER FULL\r\r>").encode()


def run(car, tmp_path, state=None, last=0x24F, monkeypatch=None):
    monkeypatch.setattr(survey, "SWEEP_FIRST", 0x238)
    monkeypatch.setattr(survey, "SWEEP_LAST", last)
    path = tmp_path / "state.json"
    if state:
        path.write_text(json.dumps(state))
    (tmp_path / "d").mkdir()
    elm = Elm327(car)
    elm.connect()
    holder = {}
    job = survey.Survey(elm, path, tmp_path / "d", listen_s=0.1,
                        keep_going=lambda: holder["job"].state["sweep_next"] <= last)
    holder["job"] = job
    reason = job.run(lambda ctx: True, session=True)
    return json.loads(path.read_text()), reason, elm


def asked_unknown(car):
    """Addresses a test message was sent to, other than the usual broadcast."""
    return [c for c in car.sent if c.startswith("ATSH") and c not in ("ATSH7DF", "ATSH7E0")]


def test_nothing_is_sent_to_unknown_addresses_on_a_busy_network(tmp_path, monkeypatch):
    car = BusyCar()
    state, reason, elm = run(car, tmp_path, monkeypatch=monkeypatch)
    assert reason == survey.LIVE and not asked_unknown(car) and car.floods == 0
    assert state["modules"] == {} and not survey.work_left(state)
    assert elm.query("010C")  # and the adapter is back on its usual settings


def test_a_few_frames_are_enough_to_stop_it(tmp_path, monkeypatch):
    car = BusyCar()
    car.read_for = lambda seconds: FRAME.encode()
    monkeypatch.setattr(car, "read_until_prompt", lambda timeout: SimulatedTransport.read_until_prompt(car, timeout))
    state, reason, _ = run(car, tmp_path, monkeypatch=monkeypatch)
    assert state["bus"]["frames"] == 1 and reason == survey.LIVE and not asked_unknown(car)


def test_lines_the_adapter_marks_as_errors_count_as_traffic():
    """On the Trax 23 addresses were only ever heard on such lines, and were then sent test messages."""
    car = BusyCar()
    elm = Elm327(car)
    elm.connect()
    car.read_for = lambda seconds: b"1E544FFDB10<DATA ERROR\rBUFFER FULL\r\r>"
    assert set(elm.monitor(0.001)) == {"1E544FFDB10"}


@pytest.mark.parametrize("stage", ["map", "watch"])
def test_a_survey_already_under_way_on_such_a_car_goes_no_further(tmp_path, monkeypatch, stage):
    old = {**survey.new_state(), "stage": stage, "sweep_mode": "plus8", "sweep_next": 0x240,
           "bus": {"listened_s": 30.0, "heard_s": 30.0, "overflows": 100, "frames": 9000, "ids": {"0AA": {}}}}
    car = BusyCar()
    _, reason, _ = run(car, tmp_path, old, monkeypatch=monkeypatch)
    assert not asked_unknown(car) and (reason == survey.LIVE or stage == "watch")


def test_a_quiet_survey_under_way_is_left_alone():
    """The Jeep's: nothing heard at the port. It must not start over."""
    state = {**survey.new_state(), "stage": "map", "sweep_mode": "all", "sweep_next": 0x500,
             "bus": {"listened_s": 30.0, "frames": 0, "frames_per_s": 0.0, "ids": {}}}
    assert survey._listen_again(json.loads(json.dumps(state))) == state


def test_traffic_that_starts_later_stops_it_at_once(tmp_path, monkeypatch):
    car = BusyCar()
    car.quiet_while_listening = True
    state, reason, elm = run(car, tmp_path, monkeypatch=monkeypatch)
    assert reason == survey.LIVE and car.floods == 1 and asked_unknown(car) == ["ATSH238"]
    assert elm.query("010C")


def test_a_dead_adapter_still_ends_the_survey(tmp_path, monkeypatch):
    car = BusyCar(traffic=())
    car.quiet_while_listening = True
    real = car.read_until_prompt

    def dies(timeout):
        if car.last == "3E01" and car.header == 0x243:
            raise TransportError("timed out waiting for adapter prompt (got b'')")
        return real(timeout)
    car.read_until_prompt = dies
    _, reason, _ = run(car, tmp_path, monkeypatch=monkeypatch)
    assert reason.startswith("lost contact")


def test_the_error_does_not_carry_the_whole_flood():
    exc = _no_prompt(b"x" * 60_000)
    assert exc.got == 60_000 and len(str(exc)) < 200 and "59,920 more bytes" in str(exc)


@pytest.mark.parametrize("tail, long", [(b"BUFFER FULL\r\r>", False), (b"", True)])
def test_listening_ends_early_when_the_adapter_stops_by_itself(tail, long):
    port = SerialTransport.__new__(SerialTransport)

    class Ser:
        in_waiting, left = 0, [FRAME.encode(), tail]

        def read(self, n):
            time.sleep(0.01)
            return self.left.pop(0) if self.left else b""
    port._ser = Ser()
    began = time.monotonic()
    assert port.read_for(0.3).endswith(tail or b"\r")
    assert (time.monotonic() - began >= 0.3) is long
