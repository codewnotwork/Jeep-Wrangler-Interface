"""Six readings per request, and mpg from the PCM's own fuel mass."""

import json
import threading

import pytest

from wrangler_obd import drives, economy, extras, itemwatch, monitor as monitor_mod
from wrangler_obd.elm327 import Elm327, ElmError
from wrangler_obd.pids import PIDS
from wrangler_obd.simulator import SimulatedTransport
from wrangler_obd.transport import TransportError

from test_adapter_faults import elm_with
from test_bug_check_2 import Faulty
from test_carlogger import logger_for

SIX = ["rpm", "speed", "coolant_temp", "map", "module_voltage", "stft_b1"]
REQUEST = "010C0D050B4206"


# -- one request, several readings ------------------------------------------------------------


@pytest.mark.parametrize("reply", [
    "410C0BB80D320587\r",                                                   # not all of them
    "00F\r0:410C0BB80D32\r1:05870B20423700\r2:0680000000",                   # in order, padded
    "00F\r0:410680423700\r1:0B2005870D320C\r2:0BB8000000",                   # another order
])
def test_a_grouped_answer_is_taken_apart(reply):
    got = elm_with(**{f"_{REQUEST}": [reply.strip()]}).read_group(SIX)
    assert got["rpm"].value == 750 and got["speed"].value == 50 and got["coolant_temp"].value == 95
    if "42" in reply:
        assert got["module_voltage"].value == pytest.approx(14.08) and got["map"].value == 32 and got["stft_b1"].value == 0


@pytest.mark.parametrize("reply", [
    "410C0BB80D",                 # a number without its value
    "410C0BB81132",               # one that was not asked for
    "00F\r0:410C0BB80D32\r1:05870B20423700",  # the last frame missing
    "CAN ERROR", "410C0BB80D3205870<DATA ERROR",
    # Two computers' answers in between each other: which second line belongs to which first one?
    "00F\r0:410C0BB80D32\r00F\r0:410C0BB80D32\r1:05870B20423700\r1:05870B20423700\r2:0680000000\r2:0680000000",
])
def test_a_grouped_answer_that_does_not_add_up_gives_nothing(reply):
    with pytest.raises(ElmError):
        elm_with(**{f"_{REQUEST}": [reply] * 3}).read_group(SIX)


def test_grouped_and_single_readings_agree():
    elm = Elm327(SimulatedTransport())
    elm.connect()
    keys = list(PIDS)
    for i in range(0, len(keys), 6):
        group = elm.read_group(keys[i:i + 6])
        for k in keys[i:i + 6]:
            one = elm.read_pid(k)
            assert (one is None) == (group.get(k) is None), k
            if one is not None and PIDS[k].unit in ("km", "kPa", "count", "code"):
                assert group[k].value == pytest.approx(one.value, abs=1), k


def _drive(tmp_path, rule=lambda c: None, seconds=5, groups=True, **cfg):
    lg, vehicle = logger_for(tmp_path, engine_off_s=30, **cfg)
    transport = Faulty(vehicle, rule)
    transport.takes_groups = groups
    lg.open_elm = lambda: Elm327(transport)
    elm = lg._connect()
    threading.Timer(seconds, lg.quit.set).start()
    folder = lg.record(elm)
    return folder, json.loads((folder / "report.json").read_text()), transport


def test_a_truck_that_takes_groups_is_asked_that_way(tmp_path):
    folder, doc, transport = _drive(tmp_path)
    assert doc["sampling"]["readings_per_request"] == 6 and doc["sampling"]["rows_per_s"] > 1
    assert sum(c.startswith("01") and len(c) > 7 for c in transport.asked) > 20
    text = (folder / "report.md").read_text(encoding="utf-8")
    assert "asked for up to 6 per request" in text and "rows per second" in text
    first, *_, last = [v for _, v in drives.read_log(folder / "log.csv")]
    assert set(first) - {k for k in first if k.startswith("x_")} == {k for k in PIDS if k != "dist_since_clear"}
    assert "fuel_status" in last and "readings_failed" not in doc


@pytest.mark.parametrize("rule, why", [
    (lambda c: "NO DATA", "left out"), (lambda c: "7F0112", "left out"),
    (lambda c: "410C0BB8", "left out"),                   # answers only the first
    (lambda c: "410C0BB80D", "told apart"), (lambda c: "?", "cut off"),
])
def test_a_truck_that_does_not_is_asked_one_by_one(tmp_path, rule, why):
    folder, doc, transport = _drive(tmp_path, lambda c: rule(c) if c.startswith("01") and len(c) > 5 else None, seconds=4)
    assert doc["sampling"]["readings_per_request"] == 1 and why in doc["sampling"]["why"]
    assert sum(c.startswith("01") and len(c) > 5 for c in transport.asked) == 2  # tried, with and without the count
    assert all("coolant_temp" in v for _, v in drives.read_log(folder / "log.csv"))


def test_one_damaged_answer_does_not_cost_the_whole_drive_its_speed(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor_mod, "GROUP_RETRY_S", 1.0)
    first = []

    def rule(cmd):
        if cmd.startswith("01") and len(cmd) > 7 and len(first) < 2:
            first.append(cmd)
            return "410C0B"
        return None
    _, doc, _ = _drive(tmp_path, rule)
    assert doc["sampling"]["readings_per_request"] == 6 and len(first) == 2


@pytest.mark.parametrize("answer, tries", [("NO DATA", 3), (TransportError, 1)])
def test_a_truck_that_never_takes_groups_is_asked_only_a_few_times(tmp_path, monkeypatch, answer, tries):
    monkeypatch.setattr(monitor_mod, "GROUP_RETRY_S", 0.5)
    folder, doc, transport = _drive(tmp_path, lambda c: answer if c.startswith("01") and len(c) > 7 else None, 6)
    assert sum(c.startswith("01") and len(c) > 7 for c in transport.asked) == (2 * tries if tries > 1 else 1)
    assert doc["sampling"]["why"] and drives.read_log(folder / "log.csv")[-1][0] > 5


def test_a_group_that_fails_during_the_drive_loses_no_reading(tmp_path):
    bad = []
    threading.Timer(2.5, lambda: bad.append(1)).start()
    folder, doc, _ = _drive(tmp_path, lambda c: "CAN ERROR" if bad and c.startswith("010C") and len(c) > 7 else None, 6)
    assert doc["sampling"]["group_failures"] == 3  # then these six rest
    rows = drives.read_log(folder / "log.csv")
    assert rows[-1][0] > 5 and all({"rpm", "speed", "coolant_temp", "map"} <= set(v) for _, v in rows)
    assert "contact_gaps" not in doc and "readings_failed" not in doc


def test_a_group_that_silences_the_adapter_does_not_end_the_drive(tmp_path):
    bad = []
    threading.Timer(2.5, lambda: bad.append(1)).start()
    folder, doc, _ = _drive(tmp_path, lambda c: TransportError if bad and c.startswith("010C") and len(c) > 7 else None,
                            6, drive_ride_through_s=1)
    assert doc["sampling"]["group_failures"] == 1 and drives.read_log(folder / "log.csv")[-1][0] > 5


def test_a_reading_the_truck_lists_but_never_gives_does_not_stop_the_groups(tmp_path):
    lg, vehicle = logger_for(tmp_path, engine_off_s=30)
    real = vehicle.values
    vehicle.values = lambda: {k: v for k, v in real().items() if k not in ("egr_err", "pedal_e")}
    elm = lg._connect()
    threading.Timer(5, lg.quit.set).start()
    doc = json.loads((lg.record(elm) / "report.json").read_text())
    assert doc["sampling"]["readings_per_request"] == 6 and doc["sampling"]["group_failures"] == 0


# -- hidden items -------------------------------------------------------------------------------------


def test_fewer_hidden_items_once_all_have_been_looked_at(tmp_path):
    watch = itemwatch.ItemWatch(tmp_path, per_pass=10)
    watch.keys = [f"7E0 22:{i:04X}" for i in range(40)]
    watch.state["items"] = {k: {**itemwatch._entry(), "s": "moving", "n": 5} for k in watch.keys}
    watch.passes = 1
    assert len(watch.pick()) == 3
    watch.state["items"][watch.keys[0]]["s"] = "unsure"
    assert len(watch.pick()) == 10


# -- mpg ---------------------------------------------------------------------------------------------------


CRUISE = {"rpm": 2000.0, "map": 55.0, "intake_temp": 25.0, "speed": 96.56, "x_fuel_mass_cyl1": 24.0}


def _trip(values, seconds=601, step=1.0, **changes):
    return [(i * step, {**values, **changes}) for i in range(int(seconds / step))]


def test_mpg_is_worked_out_from_the_pcms_fuel_mass():
    # 24 mg x 6 cylinders x 2000 / 120 = 2.4 g/s, 10 minutes = 1440 g = 1.933 L = 0.5106 gal; 10 miles.
    e = economy.summarize(_trip(CRUISE))
    assert e["source"] == "pcm" and not e["is_estimate"]
    assert e["fuel_gallons"] == pytest.approx(0.5106, abs=0.001) and e["mpg"] == pytest.approx(19.6, abs=0.1)
    assert e["air_flow_estimate_gallons"] > 0
    text = "\n".join(economy.to_markdown(e))
    assert "(estimate)" not in text and "22 0255" in text and "no fuel correction" in text


def test_fuel_cut_off_while_coasting_burns_nothing():
    coast = {**CRUISE, "x_fuel_mass_cyl1": 0.0}
    samples = _trip(CRUISE, 301) + [(301 + t, v) for t, v in _trip(coast, 300)]
    e = economy.summarize(samples)
    assert e["fuel_cut_s"] == pytest.approx(299, abs=1) and e["mpg"] == pytest.approx(39.3, abs=0.5)


def test_one_drive_never_mixes_the_two_ways():
    # Now and then the reading fails: the one before counts for a moment.
    holes = [(t, {k: v for k, v in s.items() if t % 5 or k != "x_fuel_mass_cyl1"}) for t, s in _trip(CRUISE)]
    whole = economy.summarize(_trip(CRUISE))
    assert economy.summarize(holes)["fuel_gallons"] == pytest.approx(whole["fuel_gallons"], rel=0.01)
    # Mostly missing: all of it is estimated.
    half = [(t, {k: v for k, v in s.items() if t < 300 or k != "x_fuel_mass_cyl1"}) for t, s in _trip(CRUISE)]
    none = [(t, {k: v for k, v in s.items() if k != "x_fuel_mass_cyl1"}) for t, s in _trip(CRUISE)]
    assert economy.summarize(half)["source"] == "estimate"
    assert economy.summarize(half)["fuel_gallons"] == economy.summarize(none)["fuel_gallons"]
    # A gap in the reading of a "pcm" drive is left out of the miles too.
    gap = [(t, {k: v for k, v in s.items() if not 100 < t < 131 or k != "x_fuel_mass_cyl1"}) for t, s in _trip(CRUISE)]
    e = economy.summarize(gap)
    assert e["source"] == "pcm" and e["mpg"] == whole["mpg"] and e["seconds"] < whole["seconds"]


def test_an_engine_that_is_off_uses_nothing_and_a_missing_speed_is_not_guessed():
    off = {"rpm": 0.0}
    samples = _trip(CRUISE, 301) + [(301 + t, v) for t, v in _trip(off, 60)]
    assert economy.summarize(samples)["fuel_gallons"] == pytest.approx(0.2557, abs=0.002)
    blind = [(t, {k: v for k, v in s.items() if t < 100 or k != "speed"}) for t, s in _trip(CRUISE)]
    assert economy.summarize(blind)["seconds"] == pytest.approx(103, abs=1.1)


def test_a_drive_carries_the_pcms_mpg_and_says_where_it_came_from(tmp_path):
    folder, doc, _ = _drive(tmp_path)
    assert doc["fuel_economy"]["source"] == "pcm" and doc["drive"]["mpg_from"] == "pcm"
    assert drives.drive_summary(_trip({k: v for k, v in CRUISE.items() if k[0] != "x"}))["mpg_from"] == "estimate"
    rows = [v for _, v in drives.read_log(folder / "log.csv")]
    assert sum("x_fuel_mass_cyl1" in v for v in rows) >= len(rows) - 2


def test_the_key_used_for_mpg_is_a_reading_of_the_jeep_only():
    assert economy.MASS_KEY in {f"x_{e.key}" for e in extras.EXTRAS}
    assert economy.MASS_KEY not in {f"x_{e.key}" for e in extras.TRAX}


def test_tester_present_is_not_sent_on_every_pass(tmp_path):
    folder, doc, transport = _drive(tmp_path)
    passes = sum(c.startswith("220255") for c in transport.asked)
    assert passes > 20 and transport.asked.count("3E01") < passes / 2
    assert monitor_mod.extras.WAKE_EVERY_S == itemwatch.WAKE_EVERY_S == 2.0
