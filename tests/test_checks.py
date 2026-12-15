import json
import threading
import time

from wrangler_obd import battery, carlogger, checks, drives, extras, survey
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
    assert "leak pattern" in t["reading"] and "Bank 1" in t["reading"] and "Bank 2" in t["reading"]
    md = "\n".join(checks.trims_markdown(t))
    assert "| Warm idle |" in md and "+13.5" in md

    everywhere = checks.fuel_trims([_idle(t, 12, 12) for t in range(60)] + [_cruise(60 + t, 11, 11) for t in range(60)])
    assert "fuel delivery" in everywhere["reading"]
    no_cruise = checks.fuel_trims([_idle(t, 3, 3) for t in range(60)])
    assert no_cruise["reading"].startswith("Not enough steady cruise")
    normal = checks.fuel_trims([_idle(t, 3, 2) for t in range(60)] + [_cruise(60 + t, 1, 1) for t in range(60)])
    assert normal["reading"].endswith("normal.")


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
    assert "faster in the second half" in c["reading"]
    first = c["stretches"][0]
    assert first["from_mph"] <= 46 and first["to_mph"] >= 24 and first["mph_per_s"] == 0.8
    assert "| mph per second |" in "\n".join(checks.coast_markdown(c))

    steady = checks.coast_down(sum((_drive_bit(i * 100) + _coast(i * 100 + 30, 0.9) for i in range(4)), []))
    assert "No build-up" in steady["reading"] and steady["median_mph_s"] == 0.9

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
    assert r["cold_soak"]["checked"] and r["cold_soak"]["scale_fits"]
    assert "fits: the scale looks right" in "\n".join(checks.trans_markdown(r))
    off = checks.trans_temp([(0, {"coolant_temp": c(40), "intake_temp": c(38)}), (2, {"x_trans_temp_b010": c(90)})])
    assert off["cold_soak"]["checked"] and not off["cold_soak"]["scale_fits"]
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
    assert trans["first_at_s"] < 2 and trans["cold_soak"]["checked"] and trans["cold_soak"]["scale_fits"]
    md = (folder / "report.md").read_text(encoding="utf-8")
    assert "while cranking" in md and "Fuel correction: idle versus cruise" in md and "Cold-soak check" in md


def test_key_on_without_a_start_is_not_kept(tmp_path):
    vehicle = KeyOnVehicle(start_at=999)
    lg = _key_on_logger(tmp_path, vehicle, crank_wait_s=2)
    elm = lg._connect()
    assert lg.record(elm, key_on=True) is None
    assert list(lg.store.root.iterdir()) == []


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
