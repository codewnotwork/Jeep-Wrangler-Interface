"""A drive's files built from its journal (``wrangler_obd.desk``), and the car data files."""

import csv
import io
import json
import types
import threading

import pytest
from test_carlogger import logger_for
from test_checks import KeyOnVehicle, _faulty_key_on, _key_on_logger
from test_logger_faults import GlitchTransport

from wrangler_obd import cars, extras, journal, pidsearch, pisetup, survey, vehicles
from wrangler_obd.cli import main as cli_main
from wrangler_obd.desk import build, compare, decode, replay
from wrangler_obd.desk import rows as rows_mod
from wrangler_obd.elm327 import Elm327
from wrangler_obd.transport import TransportError

JEEP = cars.load("jeep")


def ex(t, tx, rx, **more):
    return {"t": t, "tx": tx + "\r", "rx": rx + "\r\r>", "ms": 5, **more}


def facts(*lines, car=JEEP):
    return list(decode.Decoder(car).facts(lines))


# -- the car data files ---------------------------------------------------------------------------


@pytest.mark.parametrize("key", sorted(vehicles.VEHICLES))
def test_each_car_file_says_what_the_code_it_will_replace_says(key):
    """Until the old tables are deleted (stage 4), the two must not drift apart."""
    car, old = cars.load(key), vehicles.VEHICLES[key]
    for name in ("name", "description", "app_title", "data_folder", "drive_label", "pi_host", "engine",
                 "transmission", "tire_in", "verified", "can_protocol"):
        assert getattr(car, name) == getattr(old, name), name
    theirs = extras._BY_VEHICLE.get(key, [])
    assert [r.key for r in car.readings] == [e.key for e in theirs]
    samples = [[0, 0, 0, 0, 0, 0], [0x21, 0x62, 0x10, 0x20, 0x30, 0x40], [0xFF] * 6, [0x80, 0x01, 0x7F, 0xFE, 0x55, 0xAA], [0x19, 0x43]]
    for mine, e in zip(car.readings, theirs):
        assert (mine.module, mine.service, mine.item, mine.reply, mine.unit, mine.every, mine.name) == \
               (e.module, e.service, e.ident, e.reply, e.unit, e.every, e.name), e.key
        for data in samples:
            a, b = mine.decode(data), e.decode(data)
            assert (a is None) == (b is None) and (a is None or f"{a:.3f}" == f"{b:.3f}"), (e.key, data, a, b)
    assert car.scan_tool_modules == survey.RECHECK_BY_VEHICLE.get(key, {})


def test_a_reading_says_what_it_was_checked_against():
    by_key = {r.key: r for r in JEEP.readings}
    assert "Cold soak" in by_key["trans_temp_b010"].confirmed_by
    assert by_key["trans_temp_b010"].column == "x_trans_temp_b010" and by_key["trans_temp_b010"].request == "22B010"
    assert round(by_key["trans_temp_b010"].decode([0x21, 0x62]) * 9 / 5 + 32) == 134  # °F, as seen on the truck
    with pytest.raises(KeyError):
        cars.load("delorean")


def test_the_pi_gets_the_car_files_as_one_module_and_none_of_the_desk_code(tmp_path):
    import importlib.util
    import sys

    files = pisetup.package_files()
    assert not any("desk" in name for name in files) and all(n.count("/") == 1 for n in files)
    # The Pi's own update takes single .py files only, so the car files travel inside cars.py.
    (tmp_path / "cars_on_the_pi.py").write_bytes(files["wrangler_obd/cars.py"])
    spec = importlib.util.spec_from_file_location("cars_on_the_pi", tmp_path / "cars_on_the_pi.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["cars_on_the_pi"] = module
    try:
        spec.loader.exec_module(module)
        assert module.keys() == cars.keys()
        for key in cars.keys():
            assert repr(module.load(key)).replace("cars_on_the_pi.", "") == repr(cars.load(key)).replace(
                "wrangler_obd.cars.", "")
    finally:
        del sys.modules["cars_on_the_pi"]


# -- what each exchange says ----------------------------------------------------------------------


def test_one_reading_and_six_in_one_answer():
    one, six = facts(ex(1.0, "010C1", "410C0ABF"),
                     ex(1.1, "010C04030506071", "00F\r0:410C0AAC0438\r1:030100053C067F\r2:0788"))
    assert one["kind"] == "reading" and one["values"] == {"rpm": 687.75} and one["t"] == 1.0
    assert six["asked_together"] == 6 and six["values"]["rpm"] == 683.0 and set(six["values"]) == {
        "rpm", "engine_load", "fuel_status", "coolant_temp", "stft_b1", "ltft_b1"}


def test_an_answer_with_a_reading_missing_counts_for_nothing():
    (cut,) = facts(ex(1.0, "010C0405", "410C0AAC0438"))
    assert cut["kind"] == "cut" and cut["left_out"] == ["coolant_temp"]


def test_no_answer_a_refusal_an_error_and_a_silent_adapter():
    got = facts(ex(1, "010C", "NO DATA"), ex(2, "22B010", "7F2231"), ex(3, "010C", "CAN ERROR"),
                {"t": 4, "tx": "010C\r", "err": "the adapter did not answer", "ms": 5000})
    assert [f["kind"] for f in got] == ["no_data", "refused", "error", "silent"] and got[1]["code"] == 0x31


def test_the_adapters_name_after_a_reset_is_not_an_error():
    reset, volts = facts(ex(1, "ATZ", "ATZ\r\r\rELM327 v1.5"), ex(2, "ATRV", "12.4V"))
    assert reset == {"t": 1, "tx": "ATZ", "ms": 5, "kind": "setting", "ok": True, "reply": "ELM327 v1.5"}
    assert volts["kind"] == "volts" and volts["value"] == 12.4


def test_a_manufacturer_item_is_read_by_which_module_was_asked():
    asked_all, asked_engine, back = facts(
        ex(1, "22B010", "62B0102162"), ex(2, "ATSH7E0", "OK"), ex(3, "22B0101", "62B0102162"))[0:3]
    assert asked_all["values"] == {}  # nothing of this car's is at the broadcast address
    assert back["values"] == {"x_trans_temp_b010": pytest.approx(56.406, abs=0.001)} and back["items"] == {"22B010": "2162"}
    assert back["module"] == 0x7E0 and asked_engine["kind"] == "setting"


def test_status_and_codes():
    status, stored, none = facts(ex(1, "0101", "410181076500"), ex(2, "03", "43010456"), ex(3, "07", "4700"))
    assert status["kind"] == "status" and status["mil_on"] is True and status["dtc_count"] == 1
    assert stored == {"t": 2, "tx": "03", "ms": 5, "kind": "codes", "list": "stored", "codes": ["P0456"], "computers": 1}
    assert none["codes"] == [] and none["list"] == "pending"


# -- rows -----------------------------------------------------------------------------------------


def test_a_row_begins_at_each_engine_speed_reading():
    got = rows_mod.build(facts(
        ex(9.5, "0105", "41055A"),                       # before any engine speed: the first row begins here
        ex(10.0, "010C", "410C0AAC"), ex(10.1, "0105", "41055B"), ex(10.2, "ATRV", "14.1V"),
        ex(10.5, "010C", "410C0BB8"), ex(10.6, "010D", "NO DATA"),
        {"t": 11.0, "ev": "clock", "wall": 1798422351.0}), zero=10.0)
    assert got.elapsed() == [(-0.5, {"coolant_temp": 50.0}), (0.0, {"rpm": 683.0, "coolant_temp": 51.0}), (0.5, {"rpm": 750.0})]
    assert got.voltage == [(10.2, 683.0, 14.1)]
    text = got.log_csv(JEEP).splitlines()
    assert text[0] == "timestamp,elapsed_s,coolant_temp (°C),rpm (rpm)"
    assert text[2] == "2026-12-28T01:45:50.000+00:00,0.000,51.000,683.000" and text[3].endswith(",0.500,,750.000")


# -- the adapter that answers from a journal ------------------------------------------------------------


def test_recorded_answers_are_found_by_request_module_and_time():
    rec = replay.Recorded([
        {"journal": 1, "t": 0.0, "vehicle": "jeep"},
        ex(1, "ATZ", "ELM327 v1.5"), ex(1.1, "ATDPN", "A6"),
        ex(2, "0101", "410181076500"), ex(3, "22B010", "7F2231"),
        ex(4, "ATSH7E0", "OK"), ex(5, "22B0101", "62B0102162"), ex(6, "ATSH7DF", "OK"),
        ex(30, "0101", "410182076500"), {"t": 40, "tx": "0101\r", "err": "silent"},
    ], JEEP)
    first, newest = rec.adapter(0.0), rec.adapter(35.0, newest=True)
    assert first.protocol_code == "6" and first.version == "ELM327 v1.5"
    assert first.monitor_status()["dtc_count"] == 1 and newest.monitor_status()["dtc_count"] == 2
    assert first.monitor_status()["dtc_count"] == 2          # asked again: the next answer in the journal
    assert first.read_data(0x22, 0xB010) is None             # asked of everyone, it was refused
    with first.ecu(0x7E0):
        assert first.read_data(0x22, 0xB010) == [0x21, 0x62]   # asked of the engine computer
    assert first.stored_dtcs() is None and first.vin() is None   # never asked: not read, not "none"
    with pytest.raises(TransportError):
        rec.adapter(36.0).monitor_status()                   # the adapter itself was silent then


def test_what_the_car_has_is_found_when_it_was_asked_before_the_recording_began():
    # In the car the logger asks which readings there are while it waits for the engine, and never again.
    rec = replay.Recorded([
        {"journal": 1, "t": 0.0, "vehicle": "jeep"},
        ex(1.0, "0100", "4100BFBEB992"), ex(1.2, "010C", "410C0AAC"),
        {"t": 2.0, "ev": "logger", "what": "recording", "elapsed": 0.0},
        ex(3.0, "0105", "41055A"),
    ], JEEP)
    after = rec.adapter(2.0)
    assert {0x0C, 0x05} <= after.supported_pids()
    assert after.read_pid("coolant_temp").value == 50
    assert after.read_pid("rpm") is None  # a reading from before is not a reading: only the lists stand


# -- whole drives, against what the logger in the car wrote ---------------------------------------------


def checked(folder):
    result = compare.compare(folder)
    assert result["rows"]["values"] > 50 and result["rows"]["not_found"] == 0, result["rows"]["examples_not_found"]
    assert result["report"]["different"] == [], [result["report"]["parts"][k] for k in result["report"]["different"]]
    return result, build.from_folder(folder)


def _elapsed(log_csv: str) -> list[float]:
    return [float(row["elapsed_s"]) for row in csv.DictReader(io.StringIO(log_csv))]


def test_a_drive_built_from_its_journal_says_what_the_logger_said(tmp_path):
    lg, vehicle = logger_for(tmp_path)
    elm = lg._connect()
    threading.Timer(4, lambda: setattr(vehicle, "engine_off", True)).start()
    folder = lg.record(elm)
    result, drive = checked(folder)
    parts, same = result["report"]["parts"], set(result["report"]["same"])
    wanted = {"vehicle", "trouble_codes", "check_engine_light_on", "readiness", "freeze_frame", "onboard_tests",
              "manufacturer_readings", "not_reported", "vehicle_data_read_at"}
    assert wanted <= same, {k: parts.get(k) for k in wanted - same}
    # The parts made from the rows. The journal's rows begin a few thousandths of a second before the logger's
    # and end with the end-of-drive read, about 0.05 s after the logger's last row (longer when the machine
    # stalls just then). So these parts are the same or moved by that much time, and by no more.
    from_rows = {"snapshot", "fuel_economy", "drive", "charging", "fuel_trims"}
    assert from_rows <= same | set(result["report"]["moved"]), {k: parts.get(k) for k in from_rows}
    theirs, ours = _elapsed((folder / "log.csv").read_text(encoding="utf-8")), _elapsed(drive.files["log.csv"])
    longer_s = (theirs[0] - ours[0]) + (ours[-1] - theirs[-1])
    logged_s = json.loads((folder / "report.json").read_text(encoding="utf-8"))["fuel_economy"]["seconds"]
    assert 0 <= longer_s and abs(drive.report["fuel_economy"]["seconds"] - logged_s) <= longer_s + 0.1001
    # ("generated_at" is the same only when both reports were made within the same second: an expected difference.)
    assert drive.report["data_source"] == "simulator" and drive.report["built_from"]["drive_id"] == folder.name
    assert set(result["report"]["expected"]) <= set(compare.EXPECTED)
    # The rows of the logger are all there; the start-up and end-of-drive reads are rows too.
    assert 0 < len(drive.rows.samples) - result["rows"]["rows"] <= 8
    # The same journal always gives the same files.
    assert build.from_folder(folder).files == drive.files
    # The command writes beside the logger's files, never over them.
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    assert cli_main(["from-journal", str(folder), "--write"]) == 0
    assert {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()} == before
    assert {"log.csv", "report.json", "report.md"} <= {p.name for p in (folder / "from-journal").iterdir()}
    assert json.loads((folder / "from-journal" / "report.json").read_text(encoding="utf-8")) == drive.report


def test_a_drive_as_it_goes_in_the_car_is_built_the_same(tmp_path):
    """The lists asked before the recording begins, and a car that is silent from key off on: the
    report is then made from the read at the start, here as on the Pi."""
    lg, vehicle = logger_for(tmp_path, drive_ride_through_s=1, key_off_probe_s=0.5)
    transport = GlitchTransport(vehicle)
    lg.open_elm = lambda: Elm327(transport)
    elm = lg._connect()
    elm.supported_pids()
    threading.Timer(4, lambda: transport.bad.extend(["CAN ERROR"] * 9999)).start()
    folder = lg.record(elm)
    lines = list(journal.read(journal.find(folder)))
    began = next(ln["t"] for ln in lines if ln.get("ev") == "logger" and ln.get("what") == "recording")
    assert not [ln for ln in lines if ln.get("tx", "").startswith("0100") and ln["t"] > began]
    result, drive = checked(folder)
    assert {"snapshot", "fuel_system_status", "not_reported", "vehicle_data_read_at"} <= set(result["report"]["same"])
    assert drive.report["snapshot"] and "snapshot_source" not in drive.report
    assert "the truck stopped answering before the end" in drive.report["vehicle_data_read_at"]


def test_the_pid_search_does_not_change_what_is_built(tmp_path, monkeypatch):
    # It asks single computers for standard readings too: those are not the log's own.
    monkeypatch.setattr(pidsearch, "STILL_S", 0.0)
    vehicles.use("trax")
    try:
        lg, vehicle = logger_for(tmp_path)
        elm = lg._connect()
        threading.Timer(4, lambda: setattr(vehicle, "engine_off", True)).start()
        folder = lg.record(elm)
        rows = list(csv.DictReader(open(folder / pidsearch.ANSWERS, encoding="utf-8")))
        assert {("7E0", "0101", "answer"), ("7E2", "0142", "answer")} <= {(r["module"], r["request"], r["result"]) for r in rows}
        result, drive = checked(folder)
        assert "pid_search" in result["report"]["expected"]
        assert 0 < len(drive.rows.samples) - result["rows"]["rows"] <= 8
    finally:
        vehicles.use("jeep")


def test_a_key_on_start_gives_the_same_crank(tmp_path):
    vehicle = KeyOnVehicle(start_at=2.5)
    lg = _key_on_logger(tmp_path, vehicle)
    elm = lg._connect()
    threading.Timer(7, lambda: setattr(vehicle, "engine_off", True)).start()
    folder = lg.record(elm, key_on=True)
    result, drive = checked(folder)
    assert "cranking" in result["report"]["same"] and drive.report["cranking"]["cranking_min_v"] < 10.8
    assert "voltage.csv" in drive.files and "key_on_no_start" not in drive.report


def test_a_key_on_without_a_start(tmp_path):
    lg = _key_on_logger(tmp_path, KeyOnVehicle(start_at=999), crank_wait_s=2, no_start_min_s=1)
    folder = lg.record(lg._connect(), key_on=True)
    theirs = json.loads((folder / "report.json").read_text(encoding="utf-8"))["key_on_no_start"]
    mine = build.from_folder(folder).report["key_on_no_start"]
    assert mine["end_reason"] == theirs["end_reason"] and mine["highest_rpm"] == 0
    assert mine["median_v"] == theirs["median_v"] and mine["dips"] == theirs["dips"]


def test_a_code_that_sets_during_the_drive(tmp_path, monkeypatch):
    monkeypatch.setattr("wrangler_obd.monitor.CODE_CHECK_S", 1.0)
    lg, vehicle = logger_for(tmp_path)
    elm = lg._connect()

    def sets():
        vehicle.pending_dtcs, vehicle.stored_dtcs = ["P0171", "P0300"], ["P0456", "P0300"]

    threading.Timer(2.5, sets).start()
    threading.Timer(6, lambda: setattr(vehicle, "engine_off", True)).start()
    folder = lg.record(elm)
    _, drive = checked(folder)
    theirs = json.loads((folder / "report.json").read_text(encoding="utf-8"))["code_checks"]["changes"]
    ours = drive.report["code_checks"]["changes"]
    assert len(theirs) == 1 == len(ours)
    # The logger stamps a change with the time its pass began, the journal with the time the light was asked:
    # the same moment to a tenth of a second, unless the machine stalled between the two.
    assert 0 <= ours[0]["t"] - theirs[0]["t"] <= 2.0
    assert {**ours[0], "t": None} == {**theirs[0], "t": None}
    assert theirs[0]["codes"]["pending"] == ["P0171", "P0300"]
    assert drive.files["codes.csv"].splitlines()[0] == "elapsed_s,mil_on,dtc_count,pending,changed"


def test_a_crank_that_cost_the_cars_answers_gives_the_same_gaps(tmp_path):
    lg, elm, _ = _faulty_key_on(tmp_path, "can", 2.0, run_s=8)
    folder = lg.record(elm, key_on=True)
    result, drive = checked(folder)
    theirs = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    mine = drive.report
    assert mine["cranking"] == theirs["cranking"] and mine["cranking"]["lost_contact_s"] >= 1
    assert len(mine["crank_contact_gaps"]) == len(theirs["crank_contact_gaps"]) == 1
    for name in ("from_s", "to_s"):
        assert mine["crank_contact_gaps"][0][name] == pytest.approx(theirs["crank_contact_gaps"][0][name], abs=0.3)
    assert "contact_gaps" not in mine and "contact_lost_at_s" not in mine


def test_a_crank_that_never_gets_an_answer_back(tmp_path):
    lg, elm, _ = _faulty_key_on(tmp_path, "can", 999, crank_ride_through_s=2)
    folder = lg.record(elm, key_on=True)
    theirs = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    mine = build.from_folder(folder).report
    assert mine["crank_contact_gaps"][-1]["to_s"] is None and theirs["crank_contact_gaps"][-1]["to_s"] is None
    assert mine["cranking"]["cranking_min_v"] == theirs["cranking"]["cranking_min_v"] < 10.8


def test_a_request_that_always_fails_is_named_and_the_rest_is_read(tmp_path):
    vehicle = KeyOnVehicle(start_at=2.5)
    lg = _key_on_logger(tmp_path, vehicle)
    elm = lg._connect()
    real = elm.transport._handle
    elm.transport._handle = lambda cmd: "BUFFER FULL" if cmd.startswith("06") else real(cmd)
    threading.Timer(6, lambda: setattr(vehicle, "engine_off", True)).start()
    folder = lg.record(elm, key_on=True)
    result, drive = checked(folder)
    (failed,) = drive.report["readings_failed"]
    assert failed["key"] == "0600" and failed["failures"] >= 2 and "BUFFER" in failed["error"].upper()
    assert not drive.report["onboard_tests"] and drive.report["trouble_codes"]["stored"]
    assert "contact_gaps" not in drive.report


def test_the_self_tests_read_again_during_a_drive(tmp_path, monkeypatch):
    monkeypatch.setattr("wrangler_obd.monitor.SELF_TEST_S", 2.0)
    monkeypatch.setattr("wrangler_obd.desk.build.SELF_TEST_S", 2.0)
    lg, vehicle = logger_for(tmp_path)
    elm = lg._connect()
    threading.Timer(7, lambda: setattr(vehicle, "engine_off", True)).start()
    folder = lg.record(elm)
    result, drive = checked(folder)
    assert "self_tests" in result["report"]["same"] and "onboard_tests" in result["report"]["same"]
    tests = drive.report["self_tests"]
    assert len(tests["readings"]) >= 2 and tests["read_at"][0] == "start" and tests["read_at"][-1] == "end"
    assert any(row["mid"] == "A3" for row in tests["changed"])  # the misfire count went up during the drive


def test_gaps_and_failed_requests_are_told_apart():
    def rpm(t, text="410C0AAC"):
        return ex(t, "010C1", text)

    found = build._contact(facts(
        rpm(10.0), ex(10.1, "0105", "CAN ERROR"), rpm(10.15),            # one request failed, the car was there
        rpm(20.0, "CAN ERROR"), ex(20.5, "ATRV", "10.4V"), rpm(21.0, "NO DATA"), rpm(22.0),   # a gap of 2 s
        rpm(30.0), {"t": 31.0, "tx": "010C1\r", "err": "the adapter did not answer", "ms": 5000},
    ), zero=10.0, key_on=False)
    assert found["gaps"] == [{"from_s": 10.0, "to_s": 12.0}] and found["crank_gaps"] == []
    assert found["lost_at"] == 21.0
    assert list(found["failed"]) == ["coolant_temp"] and found["failed"]["coolant_temp"]["failures"] == 1


def test_a_journal_cut_off_by_a_power_loss_still_gives_a_report(tmp_path):
    lg, vehicle = logger_for(tmp_path)
    elm = lg._connect()
    threading.Timer(3, lambda: setattr(vehicle, "engine_off", True)).start()
    folder = lg.record(elm)
    lines = list(journal.read(journal.find(folder)))
    cut = [ln for ln in lines if ln.get("ev") != "logger" or ln.get("what") != "ended"][: len(lines) * 2 // 3]
    plain = tmp_path / "cut" / journal.FILE
    plain.parent.mkdir()
    plain.write_text("\n".join(json.dumps(ln) for ln in cut) + '\n{"t": 99, "tx": "010C\\r", "r', encoding="utf-8")
    drive = build.from_folder(plain.parent)
    assert len(drive.rows.samples) > 20 and drive.report["trouble_codes"]["stored"][0]["code"] == "P0456"
    assert drive.report["vehicle_data_read_at"].endswith("(start of recording (the truck stopped answering before the end))")
    assert drive.report["onboard_tests"] and drive.report["drive"]


def test_a_folder_without_a_journal_says_so(tmp_path, capsys):
    assert cli_main(["from-journal", str(tmp_path)]) == 2
    assert "no journal" in capsys.readouterr().out


def test_a_value_only_one_report_has_is_different_and_not_moved(tmp_path):
    """Jeep, 2026-12-29: the logger's report had no transmission temperature, the journal did."""
    theirs = {"drive": {"miles": 13.84, "trans_max_f": None}, "charging": {"running_s": 3133}, "trans_temp_b010": None}
    ours = {"drive": {"miles": 13.84, "trans_max_f": 143}, "charging": {"running_s": 3134}, "trans_temp_b010": {"max_f": 143}}
    (tmp_path / "report.json").write_text(json.dumps(theirs), encoding="utf-8")
    result = compare.report(tmp_path, types.SimpleNamespace(report=ours))
    assert result["different"] == ["drive", "trans_temp_b010"] and result["moved"] == ["charging"]
