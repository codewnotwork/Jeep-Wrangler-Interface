"""The survey on a car whose network is always busy at the port, like the Trax on 12/30.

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
        elif cmd == "ATMA" or (not cmd.startswith("AT") and (self.everything or self.only in self.traffic)):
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


def test_a_busy_network_is_seen_as_busy_and_the_sweep_gets_through(tmp_path, monkeypatch):
    car = BusyCar()
    state, reason, elm = run(car, tmp_path, monkeypatch=monkeypatch)
    assert reason == "stopped" and car.floods == 0
    assert state["sweep_mode"] == "plus8" and state["bus"]["overflows"] > 1
    assert state["bus"]["heard_s"] >= 0.1 and state["bus"]["frames_per_s"] > 1000
    assert state["modules"]["241"]["resp"] == "641"  # GM's body computers answer 400 higher
    assert elm.query("010C")  # and the adapter is back on its usual settings


def test_a_survey_that_took_it_for_quiet_listens_again(tmp_path, monkeypatch):
    """What is on the Trax's Pi since 12/30: 189 frames "in 30 s", and the first 8 addresses given up."""
    old = {**survey.new_state(), "stage": "map", "sweep_mode": "all", "sweep_next": 0x240,
           "bus": {"listened_s": 30.0, "frames": 189, "frames_per_s": 6.3, "ids": {"0AA": {}}}}
    state, reason, _ = run(BusyCar(), tmp_path, old, monkeypatch=monkeypatch)
    assert reason == "stopped" and state["sweep_mode"] == "plus8" and "241" in state["modules"]
    assert state["drives"] == 1 and "listened" in " ".join(json.loads(
        (tmp_path / "d" / "survey-drive.json").read_text())["did"])


def test_a_quiet_survey_under_way_is_left_alone():
    """The Jeep's: nothing heard at the port. It must not start over."""
    state = {**survey.new_state(), "stage": "map", "sweep_mode": "all", "sweep_next": 0x500,
             "bus": {"listened_s": 30.0, "frames": 0, "frames_per_s": 0.0, "ids": {}}}
    assert survey._listen_again(json.loads(json.dumps(state))) == state


def test_a_network_that_gets_busy_later_changes_the_way_of_asking(tmp_path, monkeypatch):
    car = BusyCar()
    car.quiet_while_listening = True
    state, reason, elm = run(car, tmp_path, monkeypatch=monkeypatch)
    assert reason == "stopped" and car.floods == 1
    assert state["sweep_mode"] == "plus8" and "241" in state["modules"]
    assert elm.query("010C")


def test_traffic_on_a_reply_address_costs_only_that_address(tmp_path, monkeypatch):
    car = BusyCar(hidden=(0x248,))  # not heard while listening; 240 + 8
    state, reason, _ = run(car, tmp_path, monkeypatch=monkeypatch)
    assert reason == "stopped" and car.floods == 1 and "241" in state["modules"]


def test_a_dead_adapter_still_ends_the_survey(tmp_path, monkeypatch):
    car = BusyCar()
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
