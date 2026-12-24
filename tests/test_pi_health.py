"""The fixed CAN setting, the key-off label after the engine stopped, and the Pi's health log."""

import json
import logging
import threading

import pytest

from wrangler_obd import carlogger, health, monitor as monitor_mod, vehicles
from wrangler_obd.elm327 import Elm327, ElmError
from wrangler_obd.simulator import SimulatedTransport
from wrangler_obd.transport import TransportError

from test_adapter_faults import Scripted
from test_bug_check_2 import Faulty
from test_carlogger import logger_for, pc  # noqa: F401 - pc is a fixture


# -- the CAN setting ---------------------------------------------------------------------------


@pytest.mark.parametrize("car", ["jeep", "trax"])
def test_only_the_cars_own_setting_is_used(car):
    before = vehicles.current().key
    try:
        vehicles.use(car)
        elm = Elm327(Scripted())
        elm.connect()
        assert [c for c in elm.transport.asked if c.startswith("ATSP")] == ["ATSP6"]
        assert elm.protocol_code == "6" and "500 kbaud" in elm.protocol
    finally:
        vehicles.use(before)


def test_a_silent_truck_is_not_searched_for():
    t = Scripted()
    t.ignition_on = False
    with pytest.raises(ElmError, match="did not answer.*6 to 7E0"):
        Elm327(t).connect()
    assert set(c for c in t.asked if c.startswith("ATSP")) == {"ATSP6"} and t.asked.count("0100") == 3


def test_one_garbled_first_answer_is_not_a_silent_truck():
    elm = Elm327(Scripted({"0100": ["CAN ERROR"]}))
    elm.connect()
    assert elm.read_pid("rpm") is not None


def test_every_setting_is_still_tried_when_asked():
    t = Scripted()
    t.auto_search_fails = True
    Elm327(t).connect(search=True)
    assert [c for c in t.asked if c.startswith("ATSP")] == ["ATSP0", "ATSP6"]


# -- how a drive ended -----------------------------------------------------------------------------


def _monitor_with(samples, off_since=None):
    m = monitor_mod.Monitor(None, "nowhere")
    for t, values in samples:
        m._note_engine(t, values.get("rpm"))
        m.samples.append((t, values))
    return m


def test_a_speed_from_before_the_engine_stopped_is_not_the_last_speed():
    rolling = [(0.0, {"rpm": 700, "speed": 20.0}), (1.0, {"rpm": 700, "speed": 12.0})]
    stopped = [(t / 2, {"rpm": 0.0}) for t in range(4, 12)]
    assert _monitor_with(rolling + stopped).last_readings() == {"rpm": 0.0}
    # Only just seen at 0: may be one bad reading.
    assert _monitor_with(rolling + stopped[:3]).last_readings()["speed"] == 12.0
    # A speed read after it stopped is a truck that rolls with a dead engine.
    rolls = _monitor_with(rolling + stopped + [(6.0, {"rpm": 0.0, "speed": 60.0})])
    assert rolls.last_readings()["speed"] == 60.0


def test_engine_off_then_quiet_is_a_key_off(tmp_path):
    lg, vehicle = logger_for(tmp_path, engine_off_s=30, drive_ride_through_s=1, key_off_probe_s=0.5)
    real, state = vehicle.values, {"quiet": False}
    vehicle.values = lambda: {**real(), **({} if vehicle.engine_off else {"speed": 25.0})}
    transport = Faulty(vehicle, lambda c: "CAN ERROR" if state["quiet"] and not c.startswith("AT") else None)
    lg.open_elm = lambda: Elm327(transport)
    elm = lg._connect()
    threading.Timer(3, lambda: setattr(vehicle, "engine_off", True)).start()
    threading.Timer(6, lambda: state.update(quiet=True)).start()
    meta = json.loads((lg.record(elm) / "meta.json").read_text())
    assert meta["end_reason"] == carlogger.KEY_OFF_QUIET


# -- the health log ------------------------------------------------------------------------------------


@pytest.fixture
def pi(tmp_path, monkeypatch):
    """Files that stand in for the Pi's temperature and power flags."""
    for name, attr, text in (("temp", "_TEMP", "61234\n"), ("throttled", "_THROTTLED", "50005\n"),
                             ("boot", "_BOOT_ID", "boot-1\n")):
        (tmp_path / name).write_text(text)
        monkeypatch.setattr(health, attr, tmp_path / name)
    return tmp_path


def test_a_drive_carries_the_pis_health(tmp_path, pi, pc):
    data, port = pc
    lg, vehicle = logger_for(tmp_path, port)
    lg.health.sample_s = 1
    lg.power.details = lambda: {"board_input_mv": 5010}
    first = [1]

    def rule(cmd):
        if cmd.startswith("010C") and lg.monitor and lg.monitor.count == 10 and first:
            first.clear()
            return TransportError
        return None
    transport = Faulty(vehicle, rule)
    lg.open_elm = lambda: Elm327(transport)
    lg.health.attach()
    try:
        logging.getLogger("wrangler-logger").warning("before the drive")
        elm = lg._connect()
        threading.Timer(5, lambda: setattr(vehicle, "engine_off", True)).start()
        folder = lg.record(elm)
    finally:
        lg.health.detach()
    lines = health.read(folder)
    kinds = [x["kind"] for x in lines]
    assert kinds.count("sample") >= 4 and health.ADAPTER_RESET in kinds
    before = next(x for x in lines if x.get("text") == "before the drive")
    assert before["t"] <= 0 and before["level"] == "warning"
    assert all("mono" not in x for x in lines)
    meta = json.loads((folder / "meta.json").read_text())["pi_health"]
    assert meta["cpu_temp_max_c"] == 61.2 and meta["adapter_resets"] == 1
    assert meta["flags_seen"] == ["low voltage", "throttled"] == meta["flags_since_boot"]
    assert meta["logger_starts_since_boot"] == 1
    lg.upload_round()
    (there,) = data.glob("* jeep drive")
    assert health.read(there) == lines and json.loads((there / "pi-drive.json").read_text())["pi_health"] == meta


def test_restarts_are_counted_until_the_pi_boots_again(pi):
    counts = []
    for boot in ("a", "a", "a", "b"):
        (pi / "boot").write_text(boot)
        h = health.HealthLog(pi)
        h.attach()
        h.detach()
        counts.append(h.starts)
    assert counts == [1, 2, 3, 1]


def test_not_a_pi_and_a_failing_board_cost_nothing(tmp_path, monkeypatch):
    for attr in ("_TEMP", "_THROTTLED", "_BOOT_ID"):
        monkeypatch.setattr(health, attr, tmp_path / "missing")
    h = health.HealthLog(tmp_path, details=lambda: 1 / 0)
    h.attach()
    h.begin(tmp_path)
    h.event("sample")
    h.end()
    h.end()
    h.detach()
    assert health.summary(tmp_path)["cpu_temp_max_c"] is None
    h.begin(tmp_path / "no such folder")  # and the drive goes on
    h.event("x")
    h.end()


def test_a_message_that_repeats_does_not_fill_the_card(tmp_path, monkeypatch):
    monkeypatch.setattr(health, "MAX_LINES", 50)
    h = health.HealthLog(tmp_path)
    h.begin(tmp_path)
    for i in range(500):
        h.event("message", text=str(i))
    h.end()
    assert len(health.read(tmp_path)) == 50


def test_a_line_cut_short_by_a_power_loss_is_left_out(tmp_path):
    (tmp_path / health.FILE).write_text('{"t": 1.0, "kind": "sample", "cpu_temp_c": 50.0}\n{"t": 2.0, "kin')
    assert len(health.read(tmp_path)) == 1 and health.summary(tmp_path)["cpu_temp_max_c"] == 50.0
    assert health.summary(tmp_path / "nothing") is None
