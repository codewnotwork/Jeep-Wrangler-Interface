"""Telling a key off apart from a real loss of contact when the truck stops answering.

On a JK the OBD port keeps its 12 V after key off until a door opens, so the
bus goes quiet (CAN ERROR) first and the power board sees the power go later.
"""

import json
import threading

from wrangler_obd import carlogger, survey
from wrangler_obd.elm327 import Elm327, ElmError
from wrangler_obd.simulator import SimulatedTransport, SimulatedVehicle


class IdlingVehicle(SimulatedVehicle):
    """Parked and idling, or moving when ``moving`` is set."""

    def __init__(self):
        super().__init__(seed=3)
        self.moving = False

    def values(self):
        v = super().values()
        v["rpm"] = 1800.0 if self.moving else 700.0
        v["speed"] = 50.0 if self.moving else 0.0
        return v


class QuietTransport(SimulatedTransport):
    """The simulator, where the bus can go quiet: every OBD request gets CAN ERROR."""

    def __init__(self, vehicle):
        super().__init__(vehicle)
        self.quiet = False
        self.asked: list[str] = []

    def _handle(self, cmd):
        if not cmd.startswith("AT"):
            self.asked.append(cmd)
            if self.quiet:
                return "CAN ERROR"
        return super()._handle(cmd)


class FakeBoard:
    name = "fake"

    def setup(self, cfg):
        pass

    def external(self):
        return None

    def details(self):
        return {}


def make_logger(tmp_path, board=None, **cfg):
    vehicle = IdlingVehicle()
    transport = QuietTransport(vehicle)
    config = {**carlogger.DEFAULTS, "data_dir": str(tmp_path / "pi"), "token": "t", "pc_hosts": ["127.0.0.1"],
              "receiver_port": 1, "led": False, "engine_off_s": 30, "min_drive_s": 1, "survey": False,
              "key_off_power_wait_s": 1, "key_off_probe_s": 1, "key_off_probe_every_s": 0.2,
              "drive_ride_through_s": 1, **cfg}
    lg = carlogger.CarLogger(config, open_elm=lambda: Elm327(transport),
                             power=board or carlogger.NoPowerBoard(), poweroff=lambda: None)
    elm = lg._connect()
    assert elm is not None
    return lg, vehicle, transport, elm


def test_drive_ending_with_the_bus_going_quiet_at_idle_is_a_key_off(tmp_path):
    lg, vehicle, transport, elm = make_logger(tmp_path)
    threading.Timer(3, lambda: setattr(transport, "quiet", True)).start()
    folder = lg.record(elm)
    meta = json.loads((folder / "meta.json").read_text())
    assert meta["end_reason"] == carlogger.KEY_OFF_QUIET
    assert meta["error"].startswith("Lost contact with the truck")  # the raw error is kept


def test_power_going_a_moment_after_the_bus_is_a_key_off_by_power(tmp_path):
    lg, vehicle, transport, elm = make_logger(tmp_path, board=FakeBoard(), key_off_power_wait_s=3)
    transport.quiet = True
    transport.asked.clear()
    threading.Timer(0.5, lg.power_lost.set).start()
    reason = lg.end_reason(elm, ElmError("CANERROR"), {"rpm": 700.0, "speed": 0.0})
    assert reason == carlogger.KEY_OFF_POWER
    assert transport.asked == []  # decided before asking the truck anything


def test_lost_contact_while_moving_stays_lost_contact(tmp_path):
    lg, vehicle, transport, elm = make_logger(tmp_path)
    transport.quiet = True
    reason = lg.end_reason(elm, ElmError("CANERROR"), {"rpm": 1800.0, "speed": 50.0})
    assert reason == "lost contact with the truck: CANERROR"


def test_engine_still_running_after_the_dropout_stays_lost_contact(tmp_path):
    lg, vehicle, transport, elm = make_logger(tmp_path)
    transport.asked.clear()
    reason = lg.end_reason(elm, ElmError("CANERROR"), {"rpm": 700.0, "speed": 0.0})
    assert reason == "lost contact with the truck: CANERROR"
    # The probe only asks for rpm and speed (service 01, read-only).
    assert set(transport.asked) <= {"010C", "010D", "010C1", "010D1"}


def test_key_off_probe_reads_only_rpm_and_speed(tmp_path):
    lg, vehicle, transport, elm = make_logger(tmp_path)
    transport.quiet = True
    transport.asked.clear()
    assert lg.end_reason(elm, ElmError("CANERROR"), None) == carlogger.KEY_OFF_QUIET
    assert transport.asked and set(transport.asked) <= {"010C", "010D", "010C1", "010D1"}


def test_survey_report_and_meta_agree_on_a_key_off(tmp_path, monkeypatch):
    monkeypatch.setattr(survey, "SWEEP_LAST", 0x7FF)
    lg, vehicle, transport, elm = make_logger(tmp_path, survey=True, survey_listen_s=1)
    transport.bus_frames = []  # the Jeep's port carries none of its own traffic
    threading.Timer(2, lambda: setattr(transport, "quiet", True)).start()
    folder = lg.survey(elm)
    meta = json.loads((folder / "meta.json").read_text())
    drive = json.loads((folder / "survey-drive.json").read_text())
    assert meta["end_reason"] == carlogger.KEY_OFF_QUIET == drive["ended"]
    assert f"Ended: {carlogger.KEY_OFF_QUIET}." in (folder / "report.md").read_text()
    assert any("lost contact" in e for e in drive["errors"])  # the raw error is still listed


def test_survey_rewrites_its_report_when_the_power_goes_after(tmp_path, monkeypatch):
    monkeypatch.setattr(survey, "SWEEP_LAST", 0x7FF)
    lg, vehicle, transport, elm = make_logger(tmp_path, survey=True, survey_listen_s=1)
    transport.bus_frames = []  # the Jeep's port carries none of its own traffic
    real = lg.end_reason

    def then_power_goes(*a, **k):
        reason = real(*a, **k)
        lg.power_lost.set()
        return reason

    lg.end_reason = then_power_goes
    threading.Timer(2, lambda: setattr(transport, "quiet", True)).start()
    folder = lg.survey(elm)
    meta = json.loads((folder / "meta.json").read_text())
    drive = json.loads((folder / "survey-drive.json").read_text())
    assert meta["end_reason"] == carlogger.KEY_OFF_POWER == drive["ended"]
    assert f"Ended: {carlogger.KEY_OFF_POWER}." in (folder / "report.md").read_text()
