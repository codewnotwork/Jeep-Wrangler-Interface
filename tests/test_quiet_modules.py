"""A module that stops answering part way, or only says "busy", is left alone (Jeep's airbag computer, 12/30)."""

import json

import pytest

from wrangler_obd import survey, vehicles
from wrangler_obd.elm327 import Elm327
from wrangler_obd.simulator import SimulatedTransport
from wrangler_obd.transport import TransportError
from test_survey import ParkedVehicle

JEEP = "jeep"


class Car(SimulatedTransport):
    """An engine computer and a module at 6E0 or 620. ``trip`` makes that module go quiet for ``out`` requests."""

    def __init__(self, req=0x620, trip="1A00", out=12, busy=None):
        super().__init__(ParkedVehicle())
        self.modules[req] = 0x51C
        self.req, self.trip, self.out, self.busy = req, trip, out, busy
        self.left, self.asked, self.pouring = 0, [], False

    def _handle(self, cmd):
        if self.header != self.req or cmd.startswith("AT"):
            return super()._handle(cmd)
        self.asked.append(cmd)
        if self.left:
            self.left -= 1
            return "NO DATA"
        if self.trip and cmd.startswith(self.trip) and len(cmd) <= len(self.trip) + 1:
            self.left = self.out
            return "NO DATA"
        if self.busy and cmd.startswith(self.busy):
            self.pouring = True
            return ""
        if cmd.startswith("3E01"):
            return "7E"
        if cmd[:4] in ("1092", "1081"):
            return f"50{cmd[2:4]}"
        return f"7F{cmd[:2]}12"

    def write(self, data):
        if self.pouring:
            self.pouring, self._pending = False, b"STOPPED\r\r>"
            return
        super().write(data)

    def read_until_prompt(self, timeout):
        if self.pouring:
            raise TransportError("timed out waiting for adapter prompt (got b'7F2378\\r7F2378\\r')")
        return super().read_until_prompt(timeout)


def run(car, tmp_path, monkeypatch, req):
    monkeypatch.setattr(survey, "LAST_22", 0x02FF)
    state = {**survey.new_state(), "stage": "map", "sweep_mode": "all", "sweep_next": survey.SWEEP_LAST + 1,
             "places": {p: {"result": "done"} for p in survey.OTHER_PLACES},
             "recheck": {f"{a:03X}": "done" for a in survey.RECHECK}}
    survey._module(state, req, 0x51C)
    path = tmp_path / "state.json"
    path.write_text(json.dumps(state))
    (tmp_path / "d").mkdir()
    elm = Elm327(car)
    elm.connect()
    reason = survey.Survey(elm, path, tmp_path / "d", keep_going=lambda: True).run(lambda ctx: True, session=True)
    return json.loads(path.read_text()), reason


def test_an_airbag_computer_gets_only_the_usual_questions(tmp_path, monkeypatch):
    car = Car(0x6E0)
    state, reason = run(car, tmp_path, monkeypatch, 0x6E0)
    assert reason == "mapping finished"
    codes = {int(c[2:4], 16) for c in car.asked if c.startswith("1A")}
    assert codes == set(range(0x80, 0xA0)) and any(c.startswith("21") for c in car.asked)
    assert not [c for c in car.asked if c[:2] in ("10", "23")]
    assert "6E0" not in state.get("late", {})


def test_a_module_that_goes_quiet_is_left_alone(tmp_path, monkeypatch):
    car = Car(0x620)
    state, reason = run(car, tmp_path, monkeypatch, 0x620)
    mod = state["modules"]["620"]
    assert reason == "mapping finished" and len(mod["quiet"]) == 1 and "1A00" in mod["quiet"][0]
    assert not any(c.startswith("1A05") for c in car.asked)            # that step ended
    assert any(c.startswith("21FF") for c in car.asked)                # the next ones went on
    assert not [c for c in car.asked if c[:2] in ("10", "23")]         # no sessions, no memory
    assert "left out" in (tmp_path / "d" / "survey-drive.json").read_text()


def test_a_module_that_never_comes_back_does_not_hold_things_up(tmp_path, monkeypatch):
    monkeypatch.setattr(survey, "QUIET_WAIT_S", 0.05)
    car = Car(0x620, out=10**6)
    state, reason = run(car, tmp_path, monkeypatch, 0x620)
    assert reason == "mapping finished" and len(state["modules"]["620"]["quiet"]) == 2
    assert not [c for c in car.asked if c[:2] in ("10", "23")]


def test_endless_busy_ends_the_step_and_not_the_survey(tmp_path, monkeypatch):
    car = Car(0x620, trip=None, busy="2336000004")
    state, reason = run(car, tmp_path, monkeypatch, 0x620)
    assert reason == "mapping finished" and "busy" in state["modules"]["620"]["quiet"][0]
    assert not any(c.startswith("2337") for c in car.asked)


def test_the_jeeps_unfinished_survey_no_longer_asks_the_airbag_computer():
    state = survey.new_state()
    for req in (0x6E0, 0x784, 0x7E0):
        survey._module(state, req, req + 8)
    assert {k for k, _ in survey.late_left(state)} == {"784", "7E0"}


def test_on_the_trax_only_engine_and_transmission_get_sessions(monkeypatch):
    before = vehicles.current().key
    vehicles.use("trax")
    try:
        state = survey.new_state()
        for req in (0x241, 0x247, 0x7E0, 0x7E2):
            survey._module(state, req, req + 8)
        assert {k for k, _ in survey.late_left(state)} == {"7E0", "7E2"}
    finally:
        vehicles.use(before)
