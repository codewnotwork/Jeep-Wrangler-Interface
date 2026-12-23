import json
import threading
import time

from wrangler_obd import battery, carlogger, checks, drives, extras, monitor as monitor_mod, survey, sync
from wrangler_obd.elm327 import Elm327
from wrangler_obd.simulator import SimulatedTransport, SimulatedVehicle

from test_carlogger import logger_for

MPH = checks.KMH_PER_MPH


def _idle(t, ltft1, ltft2, stft=0.0):
    return (t, {"rpm": 700, "speed": 0, "coolant_temp": 90, "pedal_d": 15, "ltft_b1": ltft1, "ltft_b2": ltft2,
                "stft_b1": stft, "stft_b2": stft})


def _cruise(t, ltft1, ltft2, stft=0.0):
    return (t, {"rpm": 1900, "speed": 100, "coolant_temp": 90, "pedal_d": 30, "throttle": 20, "engine_load": 60,
                "ltft_b1": ltft1, "ltft_b2": ltft2, "stft_b1": stft, "stft_b2": stft})


def test_fuel_trims_split_idle_from_cruise_and_read_the_leak_pattern():
    samples = [_idle(t, 12.5, 9.4, 1.0) for t in range(60)] + [_cruise(60 + t, 2.0, 1.5) for t in range(60)]
    t = checks.fuel_trims(samples)
    assert t["idle"]["b1"] == {"ltft": 12.5, "total": 13.5} and t["idle"]["b2"]["total"] == 10.4
    assert t["cruise"]["b1"]["ltft"] == 2.0 and t["cruise"]["seconds"] >= 50
    assert "reading" not in t  # numbers only: what they mean is left to the reader
    md = "\n".join(checks.trims_markdown(t))
    assert "| Warm idle |" in md and "+13.5" in md and "Less than" not in md

    no_cruise = checks.fuel_trims([_idle(t, 3, 3) for t in range(60)])
    assert "Less than 20 s of steady cruise" in "\n".join(checks.trims_markdown(no_cruise))

def _coast(t0, rate_mph_s, start_mph=48.0, end_mph=22.0):
    """Foot-off coast at a steady rate, 1 sample a second."""
    out, mph, t = [], start_mph, t0
    while mph > end_mph:
        out.append((t, {"rpm": 1200, "speed": mph * MPH, "pedal_d": 15, "coolant_temp": 90}))
        mph -= rate_mph_s
        t += 1
    return out


def _drive_bit(t0, seconds=30):
    return [(t0 + i, {"rpm": 1800, "speed": 60 * MPH, "pedal_d": 30, "coolant_temp": 90}) for i in range(seconds)]


def test_coast_down_finds_coasts_leaves_out_braking_and_sees_a_late_build_up():
    samples, t = [], 0
    for rate in (0.8, 0.8, 3.5, 1.2, 1.2):  # early, early, braking (early), late, late
        samples += _drive_bit(t)
        t += 30
        samples += _coast(t, rate)
        t = samples[-1][0] + 1
    c = checks.coast_down(samples)
    assert c["left_out_braking"] == 1 and len(c["stretches"]) == 4
    assert c["early_median_mph_s"] == 0.8 and c["late_median_mph_s"] == 1.2
    assert c["missing"] is None and "reading" not in c
    first = c["stretches"][0]
    assert first["from_mph"] <= 46 and first["to_mph"] >= 24 and first["mph_per_s"] == 0.8
    md = "\n".join(checks.coast_markdown(c))
    assert "| mph per second |" in md and "first half of the drive 0.8 mph/s, second half 1.2 mph/s" in md

    steady = checks.coast_down(sum((_drive_bit(i * 100) + _coast(i * 100 + 30, 0.9) for i in range(4)), []))
    assert steady["median_mph_s"] == 0.9

    # Foot back on the pedal partway down splits the coast; too short a piece is not used.
    broken = _coast(0, 1.0, 48, 40) + [(9, {"rpm": 1500, "speed": 40 * MPH, "pedal_d": 25})] + _coast(10, 1.0, 40, 36)
    assert checks.coast_down(broken)["stretches"] == []


def test_trans_temp_b010_scale_and_cold_soak_check():
    x = next(e for e in extras.EXTRAS if e.key == "trans_temp_b010")
    assert round(x.decode([0x21, 0x62]) * 9 / 5 + 32) == 134  # end of a long warm session, 12/10
    assert round(x.decode([0x19, 0x43]) * 9 / 5 + 32) == 101  # 7.5 min after a cold start, 12/12
    c = lambda f: (f - 32) * 5 / 9  # noqa: E731
    cold = [(0, {"coolant_temp": c(40), "intake_temp": c(38)}), (2, {"x_trans_temp_b010": c(41)}),
            (600, {"x_trans_temp_b010": c(120)})]
    r = checks.trans_temp(cold)
    assert r["provisional"] and r["first_f"] == 41 and r["max_f"] == 120
    assert r["cold_soak"]["checked"] and r["cold_soak"]["trans_minus_air_f"] == 3 and "scale_fits" not in r["cold_soak"]
    assert "trans minus air +3 °F" in "\n".join(checks.trans_markdown(r))
    off = checks.trans_temp([(0, {"coolant_temp": c(40), "intake_temp": c(38)}), (2, {"x_trans_temp_b010": c(90)})])
    assert off["cold_soak"]["checked"] and off["cold_soak"]["trans_minus_air_f"] == 52
    warm = checks.trans_temp([(0, {"coolant_temp": c(190), "intake_temp": c(80)}), (2, {"x_trans_temp_b010": c(150)})])
    assert not warm["cold_soak"]["checked"] and "not a cold-soak" in warm["cold_soak"]["why"]
    assert checks.trans_temp([(0, {"rpm": 700})]) is None


def test_drive_summary_carries_the_trend_numbers():
    samples = [_idle(t, 12.5, 9.4) for t in range(60)] + [_cruise(60 + t, 2.0, 1.5) for t in range(60)]
    samples += _drive_bit(200) + _coast(230, 1.0)
    d = drives.drive_summary(samples)
    assert d["idle_total_b1"] == 12.5 and d["cruise_ltft_b2"] == 1.5 and d["coast_mph_s"] == 1.0
    assert "trans_max_f" in d and d["coast_late_minus_early"] is None


def test_crank_watch_ignores_a_load_switched_on_with_the_key_on():
    w = battery.CrankWatch()
    for i in range(10):
        w.feed(i * 0.1, 0.0, 12.6)
    for i in range(50):  # headlights on: 1 V dip, engine never turns, voltage settles back near rest
        w.feed(1 + i * 0.1, 0.0, 11.5 if i < 5 else 12.4)
    assert w.watching and w.crank_start is None
    for t, v in ((7.0, 10.2), (7.3, 10.0)):
        w.feed(t, 200.0, v)
    w.feed(8.0, 750.0, 14.1)
    assert w.result["cranking_min_v"] == 10.0


class KeyOnVehicle(SimulatedVehicle):
    """Key on with the engine off, cranked after ``start_engine_at`` s; ``engine_off`` stops it."""

    def __init__(self, start_at):
        super().__init__(seed=2)
        self.start_engine_at = start_at
        self.engine_off = False

    def values(self):
        v = super().values()
        if self.engine_off:
            v.update(rpm=0.0, speed=0.0)
        return v


def _key_on_logger(tmp_path, vehicle, **cfg):
    lg, _ = logger_for(tmp_path, **cfg)
    lg.open_elm = lambda: Elm327(SimulatedTransport(vehicle))
    return lg


def test_logger_starts_at_key_on_catches_the_crank_and_carries_on_as_one_drive(tmp_path):
    vehicle = KeyOnVehicle(start_at=2.5)
    lg = _key_on_logger(tmp_path, vehicle)
    states = []
    elm = lg._connect()
    assert lg._rpm(elm) == 0.0

    def watch():
        while not vehicle.engine_off:
            states.append((lg.state, bool(lg.monitor and lg.monitor.ready_to_crank)))
            time.sleep(0.1)
    threading.Thread(target=watch, daemon=True).start()
    threading.Timer(7, lambda: setattr(vehicle, "engine_off", True)).start()
    folder = lg.record(elm, key_on=True)
    assert folder is not None
    doc = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    crank = doc["cranking"]
    assert crank and crank["resting_v"] > 12.3 and 10.0 <= crank["cranking_min_v"] < 10.8 and crank["crank_s"] > 0
    meta = json.loads((folder / "meta.json").read_text())
    assert meta["started_at_key_on"] and meta["engine_started"] and meta["end_reason"] == "engine off"
    assert any(s.startswith("ready to crank") and ready for s, ready in states)
    assert any(s == "recording a drive" for s, _ in states)
    trans = doc["trans_temp_b010"]
    assert trans["first_at_s"] < 2 and trans["cold_soak"]["checked"] and "trans_minus_air_f" in trans["cold_soak"]
    md = (folder / "report.md").read_text(encoding="utf-8")
    assert "while cranking" in md and "Fuel correction: idle versus cruise" in md and "Cold-soak start" in md


def test_a_brief_key_on_without_a_start_is_not_kept(tmp_path):
    vehicle = KeyOnVehicle(start_at=999)
    lg = _key_on_logger(tmp_path, vehicle, crank_wait_s=2)
    elm = lg._connect()
    assert lg.record(elm, key_on=True) is None
    assert list(lg.store.root.iterdir()) == []


def test_key_on_without_a_start_is_kept_once_per_key_on(tmp_path):
    vehicle = KeyOnVehicle(start_at=999)
    lg = _key_on_logger(tmp_path, vehicle, crank_wait_s=2, no_start_min_s=1)
    elm = lg._connect()
    folder = lg.record(elm, key_on=True)
    doc, meta = _crank_doc(folder)
    assert meta["kind"] == sync.NO_START and not meta["engine_started"] and meta["duration_s"] >= 1
    n = doc["key_on_no_start"]
    assert n["end_reason"] == carlogger.NOT_STARTED and n["lowest_v"] in (12.5, 12.6)
    assert n["dips"] == [] and n["highest_rpm"] == 0 and doc["cranking"] is None and doc["charging"] is None
    assert doc["trouble_codes"]["stored"][0]["code"] == "P0456"
    assert "## Key on, no start" in (folder / "report.md").read_text(encoding="utf-8")
    trace = battery.read_trace(folder / "voltage.csv")
    assert len(trace) > 10 and trace[0][1] is None and trace[-1][1] == 0  # from the code reading on
    # The key is still on: no second record of nothing, until the voltage does something.
    assert lg.record(elm, key_on=True) is None
    vehicle.port_voltage = lambda: 11.9 if 1.0 < (vehicle.elapsed() - t0) < 1.3 else 12.6
    t0 = vehicle.elapsed()
    again = lg.record(elm, key_on=True)
    doc, _ = _crank_doc(again)
    (dip,) = doc["key_on_no_start"]["dips"]
    assert dip["from_v"] == 12.6 and dip["low_v"] == 11.9 and dip["seconds"] < 1


def test_a_short_move_is_kept_with_its_crank_reading(tmp_path):
    vehicle = KeyOnVehicle(start_at=2.5)
    lg = _key_on_logger(tmp_path, vehicle, min_drive_s=600)
    elm = lg._connect()
    threading.Timer(6, lambda: setattr(vehicle, "engine_off", True)).start()
    folder = lg.record(elm, key_on=True)
    doc, meta = _crank_doc(folder)
    assert meta["duration_s"] < 60 and "kind" not in meta and doc["cranking"]["cranking_min_v"] < 10.8
    assert doc["charging"]["start_known"] and doc["charging"]["resting_v"] == doc["cranking"]["resting_v"]
    assert "key_on_no_start" not in doc


def test_power_cut_at_key_on_keeps_the_trace(tmp_path):
    store = carlogger.DriveStore(tmp_path / "drives")
    _, partial = store.new()
    (partial / "log.csv").write_text("timestamp,elapsed_s,rpm (rpm)\n")
    rows = [f"{i / 10:.3f},0,{9.1 if 30 <= i < 36 else 12.1}" for i in range(80)]
    (partial / "voltage.csv").write_text("elapsed_s,rpm,volts_at_port\n" + "\n".join(rows) + "\n8.0,0")
    (done,) = store.recover()
    doc, meta = _crank_doc(done)
    assert meta["kind"] == sync.NO_START and meta["recovered"] and meta["duration_s"] == 7.9
    assert doc["key_on_no_start"]["lowest_v"] == 9.1 and len(doc["key_on_no_start"]["dips"]) == 1


def test_dips_list_a_click_a_crank_and_a_load_left_on():
    volts = [12.4] * 20 + [11.9] + [12.4] * 20 + [8.0] * 15 + [12.2, 12.3] + [12.4] * 20 + [11.8] * 260
    found = battery.dips([(i / 10, 0.0, v) for i, v in enumerate(volts)])
    assert [(d["low_v"], d.get("still_down", False)) for d in found] == [(11.9, False), (8.0, False), (11.8, True)]
    assert found[1]["seconds"] == 1.6  # until it is back within 0.15 V
    # The port losing its power (key off, door opened) is not a dip, and not a crank.
    off = [(i / 10, None, 12.4 if i < 20 else 0.1) for i in range(60)]
    assert battery.dips(off) == [] and battery.crank_from_trace(off) is None


def _charge(t, volts, rpm=700, **kw):
    return t, {"rpm": rpm, "module_voltage": volts, **kw}


def test_charging_numbers():
    samples = [_charge(t, 12.4, rpm=0) for t in range(5)] + [_charge(t, 12.2) for t in range(5, 40)]
    samples += [_charge(40, 13.4), _charge(41, 12.3)]  # a flicker is not charging
    samples += [_charge(t, 14.4) for t in range(42, 100)]
    c = battery.charging(samples, {"resting_v": 12.5, "cranking_min_v": 9.8})
    assert c["seconds_to_charging"] == 37 and c["charging_seen"] and c["start_known"]
    assert c["below_13v_s"] == 36 and c["running_min_v"] == 12.2 and c["running_max_v"] == 14.4
    assert "37 s after the engine started" in "\n".join(battery.charging_markdown(c))
    # The recording began 10 s after the start: the PCM's run time says so (the 12/15 drive).
    late = [_charge(t, 12.2 if t < 38 else 14.6, run_time=t + 10.0) for t in range(80)]
    assert battery.charging(late)["seconds_to_charging"] == 48
    fine = battery.charging([_charge(t, 14.2, run_time=t + 10.0) for t in range(80)])
    assert fine["seconds_to_charging"] == 10 and battery.charging_trend(fine)["charging_after_s"] is None
    never = battery.charging([_charge(t, 12.1, run_time=float(t)) for t in range(80)])
    assert never["seconds_to_charging"] is None and never["below_13v_s"] == 79 and not never["charging_seen"]
    mid_drive = battery.charging([_charge(t, 14.2, run_time=t + 900.0) for t in range(80)])
    assert mid_drive["seconds_to_charging"] is None and mid_drive["charging_seen"]
    assert battery.charging([(0, {"rpm": 0.0, "module_voltage": 12.4})]) is None


def test_history_works_out_charging_for_older_drives(tmp_path):
    folder = tmp_path / "2026-12-15 1513 jeep drive 2"
    folder.mkdir()
    rows = [f"x,{t},700,{12.2 if t < 38 else 14.6},{t + 10}" for t in range(200)]
    (folder / "log.csv").write_text("timestamp,elapsed_s,rpm (rpm),module_voltage (V),run_time (s)\n" + "\n".join(rows))
    (folder / "report.json").write_text(json.dumps({"drive": {"duration_min": 3.3}, "cranking": None}))
    (tmp_path / "2026-12-15 1600 jeep no start").mkdir()
    (tmp_path / "2026-12-15 1600 jeep no start" / "log.csv").write_text("timestamp,elapsed_s\n")
    for _ in range(2):  # worked out, then from the cache
        (row,) = drives.history(tmp_path)
        assert row["charging_after_s"] == 48 and row["below_13v_s"] == 38 and row["running_min_v"] == 12.2


def test_self_tests_are_read_again_at_a_stop_and_replace_the_start_ones(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor_mod, "SELF_TEST_S", 1.0)
    monkeypatch.setattr(monitor_mod, "SELF_TEST_LATEST_S", 3.0)
    vehicle = SimulatedVehicle(seed=3)
    elm = Elm327(SimulatedTransport(vehicle))
    elm.connect()
    quiet = threading.Event()
    real = elm.transport._handle
    elm.transport._handle = lambda cmd: "CAN ERROR" if quiet.is_set() and not cmd.startswith("AT") else real(cmd)
    m = monitor_mod.Monitor(elm, tmp_path / "d")
    m.start()
    time.sleep(1.5)
    vehicle.test_results = [(mid, tid, u, 41 if mid == 0xA3 else v, lo, hi)
                            for mid, tid, u, v, lo, hi in vehicle.test_results]
    deadline = time.time() + 15
    while len(m.self_tests) < 2 and time.time() < deadline:
        time.sleep(0.05)
    quiet.set()  # key off: the bus goes quiet before anything can be read at the end
    m.join(30)
    doc = json.loads((tmp_path / "d" / "report.json").read_text(encoding="utf-8"))
    (cyl2,) = [t for t in doc["onboard_tests"] if t["mid"] == "A3"]
    assert cyl2["value"] == 41 and "start of recording" in doc["vehicle_data_read_at"]
    changed = {r["mid"]: r["values"] for r in doc["self_tests"]["changed"]}
    assert changed["A3"]["start"] == 3 and 41 in changed["A3"].values()
    lines = (tmp_path / "d" / "self-tests.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == len(m.self_tests) >= 2
    md = (tmp_path / "d" / "report.md").read_text(encoding="utf-8")
    assert "Results that changed during the recording" in md and "were read later" in md


def test_self_tests_wait_for_a_stop_but_not_forever(tmp_path):
    asked = []
    m = monitor_mod.Monitor(object(), tmp_path)
    m._self_test_due = 600.0
    m.elm = type("Elm", (), {"monitor_status": lambda s: asked.append(1), "test_results": lambda s: []})()
    m._read_self_tests(700.0, 55.0)
    assert asked == []
    m._read_self_tests(700.0, 0.0)
    assert len(asked) == 1 and m._self_test_due == 760.0  # nothing came back: again in a minute
    m._self_test_due = 600.0
    m._read_self_tests(900.0, 55.0)
    assert len(asked) == 2


class CrankFaultTransport(SimulatedTransport):
    """Like the truck in a hard crank: for ``seconds`` from the crank, requests to the truck
    fail (``kind`` "can": CAN ERROR; "reset": the adapter resets itself and forgets its
    settings; "usb": the USB link drops). The adapter's own voltage reading keeps working
    except when USB is gone."""

    def __init__(self, vehicle, kind="can", seconds=3.0):
        super().__init__(vehicle)
        self.kind, self.seconds = kind, seconds
        self.reinits = 0

    def faulty(self):
        v = self.vehicle
        return v.start_engine_at is not None and 0 <= v.elapsed() - v.start_engine_at < self.seconds

    def write(self, data):
        if self.kind == "usb" and self.faulty():
            from wrangler_obd.transport import TransportError
            raise TransportError("device reports readiness to read but returned no data")
        super().write(data)

    def _handle(self, cmd):
        if cmd == "ATZ":
            self.reinits += 1
        if not cmd.startswith("AT") and self.faulty():
            if self.kind == "reset":
                self.echo, self.spaces, self.header = True, True, 0x7DF
                return "LV RESET"
            return "CAN ERROR"
        return super()._handle(cmd)


def _faulty_key_on(tmp_path, kind, seconds, start_at=2.5, run_s=None, **cfg):
    vehicle = KeyOnVehicle(start_at=start_at)
    first = CrankFaultTransport(vehicle, kind, seconds)
    lg = _key_on_logger(tmp_path, vehicle, **cfg)
    elm = lg._connect()
    elm.transport = first  # the connection that sees the fault; a reopen gets a sound one
    if run_s:
        threading.Timer(run_s, lambda: setattr(vehicle, "engine_off", True)).start()
    return lg, elm, first


def _crank_doc(folder):
    return (json.loads((folder / "report.json").read_text(encoding="utf-8")),
            json.loads((folder / "meta.json").read_text(encoding="utf-8")))


def test_can_error_during_the_crank_is_ridden_through_as_one_drive(tmp_path):
    lg, elm, first = _faulty_key_on(tmp_path, "can", 2.0, run_s=9)
    folder = lg.record(elm, key_on=True)
    assert folder is not None and len(list(lg.store.root.iterdir())) == 1
    doc, meta = _crank_doc(folder)
    assert meta["engine_started"] and meta["end_reason"] == "engine off"
    crank = doc["cranking"]
    assert crank["resting_v"] > 12.3 and 10.0 <= crank["cranking_min_v"] < 10.8  # ATRV still worked
    assert crank["lost_contact_s"] >= 1 and crank["crank_s"] > 0
    assert doc["crank_contact_gaps"] and doc["crank_contact_gaps"][0]["to_s"] is not None
    assert any(m["text"].startswith("lost contact during the crank") for m in doc["markers"])
    assert first.reinits >= 1  # set up again after two misses
    assert "Lost contact during the crank" in (folder / "report.md").read_text(encoding="utf-8")


def test_adapter_reset_during_the_crank_is_ridden_through(tmp_path):
    lg, elm, first = _faulty_key_on(tmp_path, "reset", 2.0, run_s=9)
    folder = lg.record(elm, key_on=True)
    doc, meta = _crank_doc(folder)
    assert meta["engine_started"] and doc["cranking"] and first.reinits >= 1
    assert not first.echo  # settings restored


def test_usb_drop_during_the_crank_reopens_the_adapter(tmp_path):
    lg, elm, first = _faulty_key_on(tmp_path, "usb", 2.0, run_s=9)
    folder = lg.record(elm, key_on=True)
    doc, meta = _crank_doc(folder)
    assert meta["engine_started"] and meta["end_reason"] == "engine off"
    assert elm.transport is not first  # reopened, and the logger keeps using the same Elm327
    crank = doc["cranking"]
    assert crank["lost_contact_s"] > 0 and crank["resting_v"] > 12.3  # reopened at the first miss


def test_crank_that_never_gets_an_answer_back_is_kept_not_deleted(tmp_path):
    lg, elm, _ = _faulty_key_on(tmp_path, "can", 999, crank_ride_through_s=2)
    folder = lg.record(elm, key_on=True)
    assert folder is not None
    doc, meta = _crank_doc(folder)
    assert meta["end_reason"] == carlogger.CRANK_LOST and not meta["engine_started"]
    assert doc["cranking"]["cranking_min_v"] < 10.8  # the dip, from the adapter's own reading
    assert doc["crank_contact_gaps"][-1]["to_s"] is None


def test_key_off_without_a_dip_is_still_not_kept(tmp_path):
    vehicle = KeyOnVehicle(start_at=999)
    lg = _key_on_logger(tmp_path, vehicle, crank_ride_through_s=1)
    elm = lg._connect()
    quiet = CrankFaultTransport(vehicle, "can", 999)
    quiet.faulty = lambda: vehicle.elapsed() > 2.5  # the bus goes quiet at key off; no dip
    elm.transport = quiet
    assert lg.record(elm, key_on=True) is None
    assert list(lg.store.root.iterdir()) == []


def test_ready_light_is_blink_code_13(tmp_path):
    act = tmp_path / "leds" / "ACT"
    act.mkdir(parents=True)
    (act / "trigger").write_text("none [mmc0] timer heartbeat default-on")
    (act / "max_brightness").write_text("255")
    seen = []
    led = carlogger.Led(True, root=str(tmp_path / "leds"))
    assert sum(ms for _, ms in led.CODE_13) == 7000
    assert sum(ms for _, ms in led.CODE_13[2:]) - 2000 == 3000  # the three blinks take 3 s, then 2 s off
    assert [lit for lit, _ in led.CODE_13] == [True, False, True, False, True, False, True, False]
    stop = threading.Event()
    real = led._blink

    def record_writes(code, ev):
        fast = tuple((lit, 1) for lit, _ in code)
        orig = (act / "brightness")
        def spy():
            while not ev.is_set():
                if orig.exists():
                    seen.append(orig.read_text())
                time.sleep(0.0005)
        threading.Thread(target=spy, daemon=True).start()
        real(fast, ev)
    led._blink = record_writes
    led.show("ready")
    assert (act / "trigger").read_text() == "none"
    time.sleep(0.2)
    led.show("heartbeat")
    assert (act / "trigger").read_text() == "heartbeat" and led._blinker is None
    assert "255" in seen and "0" in seen
    led.show("off")
    assert (act / "trigger").read_text() == "mmc0"


def test_survey_is_off_by_default_and_runs_once_when_armed(tmp_path):
    lg, vehicle = logger_for(tmp_path, survey=carlogger.DEFAULTS["survey"])
    assert not carlogger.DEFAULTS["survey"] and not lg._survey_wanted()
    assert carlogger.main(["--config", "", "--data-dir", str(tmp_path / "pi"), "--arm-survey"]) == 0
    assert lg._survey_armed().exists() and lg._survey_wanted()
    vehicle._t0 -= 30  # the simulator is driving by now: the session must hand over at once
    elm = lg._connect()
    folder = lg.survey(elm)
    meta = json.loads((folder / "meta.json").read_text())
    assert meta["kind"] == "full data survey session" and "moved" in meta["end_reason"]
    assert not lg._survey_armed().exists() and not lg._survey_wanted()

    # Armed with the mapping already finished: nothing to do, the arming is dropped.
    state = survey.load_state(lg._survey_state())
    state["stage"] = "watch"
    lg._survey_state().write_text(json.dumps(state))
    lg._survey_armed().write_text("{}")
    assert not lg._survey_wanted() and not lg._survey_armed().exists()
