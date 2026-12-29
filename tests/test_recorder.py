"""The recorder (``wrangler_obd.recorder``): one list of questions, one loop, one gate."""

import dataclasses
import threading
import time

import pytest
from test_carlogger import StoppableVehicle
from test_checks import CrankFaultTransport, KeyOnVehicle

from wrangler_obd import cars, journal, live, recorder
from wrangler_obd.desk import build
from wrangler_obd.elm327 import Elm327, ElmError
from wrangler_obd.simulator import SimulatedTransport
from wrangler_obd.transport import TransportError

JEEP = cars.load("jeep")


def recording(tmp_path, vehicle, seconds, transport=None, after=(), prepare=None, car=JEEP, **settings):
    """Record ``vehicle`` for at most ``seconds``. ``after``: (seconds, what to do) pairs.
    Returns (why it ended, the recorder, the journal's lines, the folder)."""
    elm = Elm327(transport or SimulatedTransport(vehicle))
    notes = journal.Journal()
    notes.source = "simulator"
    elm.journal = notes
    tmp_path.mkdir(parents=True, exist_ok=True)
    notes.open(tmp_path / journal.FILE, drive_id="test", kind="key on", vehicle=car.key, recorder=recorder.VERSION)
    elm.connect()
    rec = recorder.Recorder(elm, car, **settings)
    if prepare:
        prepare(rec)
    stop = threading.Event()
    timers = [threading.Timer(seconds, stop.set)] + [threading.Timer(t, do) for t, do in after]
    for t in timers:
        t.start()
    try:
        reason = rec.run(stop)
    finally:
        for t in timers:
            t.cancel()
        notes.close()
    return reason, rec, list(journal.read(tmp_path / journal.FILE)), tmp_path


def sent(lines):
    return [ln["tx"].strip() for ln in lines if "tx" in ln]


def events(lines, what):
    return [ln for ln in lines if ln.get("ev") == "recorder" and ln.get("what") == what]


def test_a_key_on_start_is_recorded_and_the_pc_makes_the_drive_of_it(tmp_path):
    vehicle = KeyOnVehicle(start_at=2.0)
    reason, rec, lines, folder = recording(tmp_path, vehicle, 7)
    assert reason == recorder.STOPPED and rec.engine_ran and rec.ready
    asked = sent(lines)
    # Everything that went out is something that only reads.
    for cmd in asked:
        live.check(cmd)
    assert {"03", "07", "0A", "0101", "0902"} <= set(asked) and any(a.startswith("06") for a in asked)
    assert any(a.startswith("3E01") for a in asked)
    assert events(lines, "begun")[0]["version"] == recorder.VERSION and events(lines, "ready") and events(lines, "planned")
    # With the engine off, the engine speed and the voltage are asked for many times a second.
    began = events(lines, "begun")[0]["t"]
    watching = [ln for ln in lines if "tx" in ln and began + 1.0 <= ln["t"] < began + 2.0]
    assert sum(ln["tx"].startswith("ATRV") for ln in watching) >= 5
    assert sum(ln["tx"].startswith("010C") for ln in watching) >= 5

    drive = build.from_folder(folder)
    doc = drive.report
    assert doc["data_source"] == "simulator" and doc["vehicle"]["vin"] == "1J4AA2D10AL000000"
    assert doc["trouble_codes"]["stored"][0]["code"] == "P0456" and doc["trouble_codes"]["pending"][0]["code"] == "P0171"
    assert doc["onboard_tests"] and doc["readiness"] and doc["freeze_frame"]
    assert doc["cranking"]["cranking_min_v"] < 10.8 and doc["cranking"]["resting_v"] > 12.3
    assert "before the end of the recording" in doc["vehicle_data_read_at"]
    assert any(x["key"] == "trans_temp_b010" for x in doc["manufacturer_readings"])
    # A running row has every fast reading in it, as the logger's rows have.
    running = [v for _, v in drive.rows.samples if v.get("rpm", 0) > 400]
    assert len(running) > 10
    whole = [v for v in running if {"rpm", "speed", "coolant_temp", "map", "ltft_b1", "throttle"} <= set(v)]
    assert len(whole) >= 0.8 * len(running)
    assert any("x_trans_temp_b010" in v for _, v in drive.rows.samples)


def test_nothing_that_writes_gets_past_the_gate(tmp_path):
    vehicle = StoppableVehicle()
    elm = Elm327(SimulatedTransport(vehicle))
    elm.connect()
    rec = recorder.Recorder(elm, JEEP)
    for cmd in ("04", "2E010203", "3101", "1003", "ATCAF0", "ATMA", "14FFFF"):
        with pytest.raises(live.Refused):
            elm.command(cmd)
    sent_to_car = []
    real = elm.transport.write
    elm.transport.write = lambda data: (sent_to_car.append(data), real(data))[1]
    rec.questions.insert(0, recorder.Question("clear", lambda r: elm.command("04"), recorder.pace(0, 0, 0)))
    for _ in range(5):
        rec.step()
    assert rec.questions[0].done and not any(d.startswith(b"04") for d in sent_to_car) and sent_to_car


def test_it_ends_when_the_car_goes_quiet(tmp_path):
    vehicle = StoppableVehicle()
    transport = SimulatedTransport(vehicle)
    real = transport._handle
    quiet = threading.Event()
    transport._handle = lambda cmd: "NO DATA" if quiet.is_set() and not cmd.startswith("AT") else real(cmd)
    reason, rec, lines, _ = recording(tmp_path, vehicle, 20, transport=transport, after=[(2.0, quiet.set)], key_off_s=1.5)
    assert reason == recorder.CAR_QUIET and rec.engine_ran
    ended = events(lines, "ended")[0]
    assert ended["reason"] == recorder.CAR_QUIET and 3.0 <= ended["t"] - events(lines, "begun")[0]["t"] <= 6.0


def test_a_crank_that_costs_the_cars_answers_is_ridden_through(tmp_path):
    vehicle = KeyOnVehicle(start_at=1.5)
    reason, rec, lines, folder = recording(tmp_path, vehicle, 7, transport=CrankFaultTransport(vehicle, "can", 1.5),
                                           key_off_s=5)
    assert reason == recorder.STOPPED and rec.engine_ran
    doc = build.from_folder(folder).report
    assert doc["cranking"]["cranking_min_v"] < 10.8  # the adapter's own voltage reading kept working
    assert doc["crank_contact_gaps"] and doc["crank_contact_gaps"][0]["to_s"] is not None


def test_an_adapter_that_drops_off_is_set_up_again_or_given_up_on(tmp_path):
    vehicle = StoppableVehicle()
    transport = SimulatedTransport(vehicle)
    real, gone, recovered = transport.write, threading.Event(), []

    def write(data):
        if gone.is_set():
            raise TransportError("device disconnected")
        real(data)

    transport.write = write

    def recover(elm):
        recovered.append(1)
        if len(recovered) >= 3:
            gone.clear()
        elm.reinit()

    reason, rec, lines, _ = recording(tmp_path, vehicle, 5, transport=transport, after=[(1.5, gone.set)],
                                      recover=recover, key_off_s=30)
    assert reason == recorder.STOPPED and len(recovered) >= 3 and events(lines, "adapter lost")
    last = [ln for ln in lines if "rx" in ln][-1]
    assert last["t"] > events(lines, "adapter lost")[0]["t"] + 0.4  # and it carried on afterwards

    gone.clear()
    recovered.clear()
    reason, _, lines, _ = recording(tmp_path / "2", vehicle, 20, transport=transport, after=[(1.0, gone.set)],
                                    recover=lambda elm: elm.reinit(), key_off_s=30, adapter_gone_s=1.5)
    assert reason == recorder.ADAPTER_GONE


def test_a_question_that_keeps_failing_rests_and_the_rest_is_asked(tmp_path):
    vehicle = StoppableVehicle()
    transport = SimulatedTransport(vehicle)
    real = transport._handle
    transport._handle = lambda cmd: "BUFFER FULL" if cmd.startswith("06") else real(cmd)

    def often(rec):
        next(q for q in rec.questions if q.key == "self_tests").pace = recorder.pace(0.2, 0.2, 0.2)

    reason, rec, lines, _ = recording(tmp_path, vehicle, 3, transport=transport, prepare=often)
    (resting,) = events(lines, "resting")
    assert resting["question"] == "self_tests" and resting["seconds"] > 20
    assert sum(a.startswith("06") for a in sent(lines)) <= 3 * 2  # each try may ask twice
    assert sum(a.startswith("010C") for a in sent(lines)) > 20 and rec.ready


def test_a_reading_the_car_lists_but_never_gives_leaves_its_group(tmp_path, monkeypatch):
    monkeypatch.setattr(recorder, "SETTLE_S", 1.0)  # the engine has to have run a while first

    def forgetful(rec):
        real = rec.elm.read_group

        def read_group(keys, suffix=None):
            got = real(keys, suffix)
            got.pop("speed", None)  # listed as supported, never in the answer
            return got

        rec.elm.read_group = read_group

    reason, rec, lines, _ = recording(tmp_path, StoppableVehicle(), 4, prepare=forgetful)
    regrouped = events(lines, "regrouped")
    assert [e["left_out"] for e in regrouped] == [["speed"]] and "speed" not in regrouped[0]["group"]
    assert regrouped[0]["t"] - lines[0]["t"] >= 1.0
    keys = [q.key for q in rec.questions if not q.done]
    assert "speed" in keys and not any("+speed" in k or "speed+" in k for k in keys)
    # The rest of its group is still asked as often as before.
    assert sum(a.startswith("01" + "".join(f"{recorder.PIDS[k].pid:02X}" for k in regrouped[0]["group"])) for a in sent(lines)) > 10


def test_readings_the_car_gives_only_while_the_engine_runs_stay_in_their_groups(tmp_path):
    # The simulated PCM, like some real ones, leaves readings such as the oxygen sensors out of its
    # answers while the engine is off. That must not cost them for the rest of the drive.
    reason, rec, lines, folder = recording(tmp_path, KeyOnVehicle(start_at=2.0), 6, crank_watch_s=1.0)
    assert not events(lines, "regrouped") and rec.engine_ran
    noted = events(lines, "left out with the engine off")
    assert noted and any("o2_b1s1" in e["left_out"] for e in noted)
    # Each such gap was checked once by asking again at once, not on every pass after that.
    assert len(noted) == len({e["question"] for e in noted})
    drive = build.build(lines)
    rows = drive.rows.elapsed()
    off = [v for t, v in rows if v.get("rpm") == 0 and "coolant_temp" in v]
    running = [v for t, v in rows if v.get("rpm", 0) > 400]
    # Engine off: what the car did give of those answers is in the rows (throttle came with the sensors left out).
    assert off and any("throttle" in v and "o2_b1s1" not in v for v in off)
    # Engine running: every row has the lot, the oxygen sensors too.
    assert len(running) > 20 and sum("o2_b1s1" in v and "timing_advance" in v for v in running) >= len(running) - 2


def test_what_is_asked_next():
    now = [100.0]
    elm = Elm327(SimulatedTransport(StoppableVehicle()))
    rec = recorder.Recorder(elm, JEEP, clock=lambda: now[0])
    order = []

    def q(key, watch, off, run):
        return recorder.Question(key, lambda r: order.append(key), recorder.pace(watch, off, run))

    rec.questions = [q("pulse", 0, None, 0), q("slow", 1.0, None, 1.0), q("codes", 30.0, None, 30.0), q("off only", None, 5.0, None)]
    for _ in range(16):
        if not rec.step():
            now[0] += recorder.MIN_GAP_S
    # At the start everything is asked once, in the order of the list, with the pulse in between;
    # after that the pulse, as often as it may be.
    assert order[:6] == ["pulse", "slow", "pulse", "codes", "pulse", "off only"] and set(order[6:]) == {"pulse"} and rec.ready
    order.clear()
    now[0] += 1.0
    for _ in range(8):
        if not rec.step():
            now[0] += recorder.MIN_GAP_S
    assert order.count("slow") == 1 and order.count("pulse") >= 3 and "off only" not in order and "codes" not in order
    assert rec.state == recorder.WATCH
    now[0] += 500.0
    assert rec.state == recorder.OFF
    rec._heard_rpm(700.0)
    assert rec.state == recorder.RUN and rec.engine_ran
    rec._heard_rpm(0.0)
    assert rec.state == recorder.WATCH  # it stopped: a start is watched for again


# -- in the in-Jeep program -------------------------------------------------------------------------------

import json  # noqa: E402

from test_carlogger import logger_for, pc  # noqa: E402, F401

from wrangler_obd import carlogger, receiver, sync  # noqa: E402


def key_on_logger(tmp_path, vehicle, port=1, **cfg):
    lg, _ = logger_for(tmp_path, port, recorder="new", key_off_quiet_s=1.5, no_start_min_s=1, **cfg)
    transport = SimulatedTransport(vehicle)
    real, off = transport._handle, threading.Event()
    transport._handle = lambda cmd: "CAN ERROR" if off.is_set() and not cmd.startswith("AT") else real(cmd)
    lg.open_elm = lambda: Elm327(transport)
    return lg, off


def test_the_pi_keeps_only_the_journal_and_the_pc_makes_the_drive(tmp_path, pc):  # noqa: F811
    data, port = pc
    vehicle = KeyOnVehicle(start_at=2.0)
    lg, key_off = key_on_logger(tmp_path, vehicle, port)
    elm = lg._connect()
    assert lg._recorder_wanted()
    shown = []
    lg.led.show = shown.append
    threading.Timer(6, key_off.set).start()
    folder = lg.record_journal(elm)
    assert {p.name for p in folder.iterdir()} == {journal.PACKED, "meta.json", "pi-health.jsonl"}
    meta = json.loads((folder / "meta.json").read_text())
    assert meta["recorder"] == recorder.VERSION and meta["engine_started"] and "kind" not in meta
    assert meta["end_reason"] == carlogger.KEY_OFF_QUIET and 6 <= meta["duration_s"] <= 10
    assert meta["journal"]["error"] is None and meta["journal"]["lines"] > 100
    assert shown[0] == "solid" and "ready" in shown and shown.index("ready") < shown.index("heartbeat")
    assert elm.gate is None  # the gate is the recorder's: taken off again for the survey and the live console
    header = next(journal.read(folder / journal.PACKED))
    assert header["kind"] == "key on" and header["recorder"] == recorder.VERSION and header["source"] == "simulator"

    assert lg.upload_round()["sent"] == 1
    received = next(data.glob("* jeep drive"))
    for _ in range(100):  # the files are made beside the answer to the Pi
        if (received / "report.md").exists():
            break
        threading.Event().wait(0.1)
    names = {p.name for p in received.iterdir()}
    assert {"log.csv", "report.json", "report.md", "voltage.csv", "pi-drive.json", journal.PACKED} <= names
    doc = json.loads((received / "report.json").read_text(encoding="utf-8"))
    assert doc["data_source"] == "simulator" and doc["cranking"]["cranking_min_v"] < 10.8
    assert doc["trouble_codes"]["stored"][0]["code"] == "P0456" and doc["log"]["samples"] > 20
    assert receiver.received_drives(data)[0]["check_engine_light_on"] is True
    assert receiver.build_from_journal(received) == []  # nothing is made twice or written over


def test_a_key_on_without_a_start_is_filed_as_one(tmp_path, pc):  # noqa: F811
    data, port = pc
    lg, key_off = key_on_logger(tmp_path, KeyOnVehicle(start_at=999), port)
    elm = lg._connect()
    threading.Timer(3, key_off.set).start()
    folder = lg.record_journal(elm)
    meta = json.loads((folder / "meta.json").read_text())
    assert meta["kind"] == sync.NO_START and not meta["engine_started"]
    assert lg.upload_round()["sent"] == 1
    assert len(list(data.glob("* jeep no start"))) == 1


def _wait_and_record_until(lg, elm, key_off, seconds=None, in_part=None):
    """Run the logger's own loop. The key goes off after ``seconds``, or 0.7 s into recording number
    ``in_part``. Returns the folders it saved."""
    saved, finish, new = [], lg.store.finish, lg.store.new
    begun, timers = [], []

    def off():
        key_off.set()
        timers.append(threading.Timer(4, lg.quit.set))
        timers[-1].start()

    def finished(folder, meta):
        saved.append(finish(folder, meta))
        return saved[-1]

    def started():
        begun.append(1)
        if len(begun) == in_part:
            timers.append(threading.Timer(0.7, off))
            timers[-1].start()
        return new()

    lg.store.finish, lg.store.new = finished, started
    if seconds is not None:
        timers.append(threading.Timer(seconds, off))
        timers[-1].start()
    try:
        while not lg.quit.is_set():  # as the logger's own loop does: a car that stops answering is waited for
            try:
                lg._wait_and_record(elm)
            except (ElmError, TransportError, OSError):
                lg.quit.wait(0.2)
    finally:
        for t in timers:
            t.cancel()
    return saved


def test_a_drive_longer_than_one_journal_holds_carries_on_in_the_next_recording(tmp_path, monkeypatch):
    monkeypatch.setattr(journal, "SYNC_S", 0.2)  # the size is looked at when the file is forced onto the card
    lg, key_off = key_on_logger(tmp_path, StoppableVehicle(), journal_max_mb=0.06, min_drive_s=1)
    elm = lg._connect()
    saved = _wait_and_record_until(lg, elm, key_off, in_part=3)  # the key goes off early in the third part
    metas = [json.loads((f / "meta.json").read_text()) for f in saved]
    assert len(saved) == 3 and all(m["recorder"] == recorder.VERSION and m["engine_started"] for m in metas)
    assert all(m["end_reason"] == carlogger.CARRIED_ON for m in metas[:-1])
    assert all(m["journal"]["error"] == journal.AT_ITS_LIMIT for m in metas[:-1])
    assert metas[-1]["end_reason"] == carlogger.KEY_OFF_QUIET and metas[-1]["journal"]["error"] is None
    # Each part says which one it carries on from, and the last part is kept however short it is.
    assert "continues" not in metas[0] and metas[-1]["duration_s"] < 5
    assert [m["continues"] for m in metas[1:]] == [m["drive_id"] for m in metas[:-1]]
    # Nothing between the parts is lost: the engine speed is read without a break of more than a second
    # from the first part's first reading to the last part's last, and every part builds on the PC.
    times = []
    for folder in saved:
        lines = list(journal.read(folder / journal.PACKED))
        times += [ln["t"] for ln in lines if ln.get("tx", "").startswith("010C") and "410C" in (ln.get("rx") or "")]
        drive = build.from_folder(folder)
        assert len(drive.rows.samples) > 3
        if folder != saved[-1]:  # (the key went off 0.7 s into the last part: too soon for the codes)
            assert drive.report["vehicle"]["vin"] and drive.report["trouble_codes"]["stored"]
    times = sorted(set(times))
    assert max(b - a for a, b in zip(times, times[1:])) < 1.0, max(b - a for a, b in zip(times, times[1:]))


def test_a_journal_that_stops_for_any_other_reason_hands_the_rest_of_the_drive_to_the_old_logger(tmp_path):
    lg, key_off = key_on_logger(tmp_path, StoppableVehicle(), min_drive_s=1)
    elm = lg._connect()
    broke = []

    def break_it():  # the card stops taking writes in the middle of the drive
        lg.journal._fail(OSError(28, "No space left on device"))
        broke.append(True)
    stop = threading.Timer(3, break_it)
    stop.start()
    real_open = lg.journal.open
    lg.journal.open = lambda *a, **k: False if broke else real_open(*a, **k)
    saved = _wait_and_record_until(lg, elm, key_off, seconds=8)
    metas = [json.loads((f / "meta.json").read_text()) for f in saved]
    assert len(saved) == 2
    assert metas[0]["recorder"] == recorder.VERSION and "No space left" in metas[0]["end_reason"]
    assert "recorder" not in metas[1] and metas[1]["samples"] > 5  # the logger as it always was: rows of its own
    assert (saved[1] / "log.csv").exists() and (saved[1] / "report.json").exists()
    lg._wait_and_record(elm)  # the next wait for the key begins (the test has stopped the logger: it returns at once)
    assert lg._recorder_wanted()  # and the next key on is the recorder's again


def test_the_old_logger_takes_over_when_the_recorder_itself_fails_twice(tmp_path, monkeypatch):
    vehicle = KeyOnVehicle(start_at=999)
    lg, key_off = key_on_logger(tmp_path, vehicle)

    def broken(self, stop):
        raise RuntimeError("a mistake in the recorder")

    monkeypatch.setattr(recorder.Recorder, "run", broken)
    for n in (1, 2):
        assert lg._recorder_wanted()
        folder = lg.record_journal(lg._connect())
        meta = json.loads((folder / "meta.json").read_text())
        assert "a mistake in the recorder" in meta["error"] and meta["journal"]["lines"] > 5  # what it kept is sent
    assert not lg._recorder_wanted()
    faults = json.loads((tmp_path / "pi" / lg.RECORDER_FAULTS).read_text())
    assert faults["faults"] == 2
    # A new build of the logger gets a fresh try.
    monkeypatch.setattr(carlogger, "installed_build", lambda: {"build": "a newer one"})
    assert lg._recorder_wanted()
    # Switched off in the settings, or with no journal to write, it is the old logger from the start.
    lg.cfg["recorder"] = "old"
    assert not lg._recorder_wanted()


def test_a_recording_cut_off_by_a_power_loss_is_sent_at_the_next_start(tmp_path, pc):  # noqa: F811
    data, port = pc
    vehicle = KeyOnVehicle(start_at=1.0)
    lg, key_off = key_on_logger(tmp_path, vehicle, port)
    elm = lg._connect()
    drive_id, partial = lg.store.new()
    lg._journal_begin(partial, drive_id, "key on", recorder=recorder.VERSION)
    rec = recorder.Recorder(elm, JEEP, notes=lg.journal)
    stop = threading.Event()
    threading.Timer(4, stop.set).start()
    rec.run(stop)
    lg.journal.close()  # and then the power went: nothing was finished
    assert partial.name.endswith(".partial") and (partial / journal.FILE).exists()
    (recovered,) = lg.store.recover()
    meta = json.loads((recovered / "meta.json").read_text())
    assert meta["recovered"] and meta["recorder"] == recorder.VERSION and meta["engine_started"]
    assert meta["journal"]["file"] == journal.PACKED and 3 <= meta["duration_s"] <= 6
    assert lg.upload_round()["sent"] == 1
    received = next(data.glob("* jeep drive"))
    for _ in range(100):
        if (received / "report.md").exists():
            break
        threading.Event().wait(0.1)
    assert json.loads((received / "report.json").read_text(encoding="utf-8"))["log"]["samples"] > 10


def test_hidden_items_are_read_on_a_drive_and_the_pc_pairs_them_with_the_rows_it_makes(tmp_path, monkeypatch):
    monkeypatch.setattr(recorder, "PASS_S", 0.02)  # a drive of seconds has to do for one of many minutes
    from test_itemwatch import SIM_ITEMS, FastTruck, write_survey

    from wrangler_obd import decoder

    class Truck(FastTruck):
        """Its engine speed and road speed go up and down a step at every second row, by the logger's
        progress and not by the clock, so a slow computer sees the same drive (``answer`` below)."""

        step = 0

        def values(self):
            v = super().values()
            if not self.engine_off:
                up, fast = self.step % 22, int(self.step * 0.6) % 18
                v["rpm"] = 700.0 + 150 * (up if up <= 11 else 22 - up)
                v["speed"] = 8.0 * (fast if fast <= 9 else 18 - fast)
            return v

    data_dir = tmp_path / "pi"
    write_survey(data_dir, {"7E0": ("7E8", SIM_ITEMS)})
    vehicle = Truck()
    lg, _ = logger_for(tmp_path, 1, recorder="new", key_off_quiet_s=1.5, item_watch_per_pass=len(SIM_ITEMS))
    transport = SimulatedTransport(vehicle)
    real, off = transport._handle, threading.Event()
    asked = []
    rows = []  # when each question for the engine speed, where a row begins, was answered

    def answer(cmd):
        if off.is_set() and not cmd.startswith("AT"):
            return "CAN ERROR"
        asked.append(cmd)
        if sum(c.startswith("22B012") for c in asked) == 40:
            off.set()  # enough to work the item out from; the key goes off
        if cmd.startswith("01") and "0C" in [cmd[i:i + 2] for i in range(2, len(cmd) - 1, 2)]:
            if rows and len(rows) % 2 == 0:
                # An item belongs to the row nearest in time. This wait puts everything asked so far
                # nearer to the row before, and only then the step comes.
                time.sleep(time.monotonic() - rows[-1] + 0.01)
                vehicle.step += 1
            rows.append(time.monotonic())
        return real(cmd)

    transport._handle = answer
    lg.open_elm = lambda: Elm327(transport)
    elm = lg._connect()
    give_up = threading.Timer(60, off.set)  # only if the item never comes
    give_up.start()
    try:
        folder = lg.record_journal(elm)
    finally:
        give_up.cancel()
    meta = json.loads((folder / "meta.json").read_text())
    watch = meta["item_watch"]
    assert "error" not in watch, watch
    assert watch["reads"] > 40 and watch["items"] == len(SIM_ITEMS) and watch["errors"] <= 1
    assert watch["moving"] >= 3 and watch["dropped"] == 0 and "error" not in watch
    assert not (folder / "items.csv").exists() and (data_dir / "itemwatch" / "state.json").exists()

    assert {"log.csv", "items.csv"} <= set(receiver.build_from_journal(folder))  # what the PC does on arrival
    doc = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    assert doc["item_watch"]["reads"] == watch["reads"] and doc["not_built_from_the_journal_yet"] == []
    found = decoder.analyse(folder.parent)
    seen = {r["item"]: r for r in found["items"]}
    # Every hidden item, and the car's own readings beside them (the journal doesn't say who asked).
    assert found["reads_without_a_log_row"] == 0 and {f"7E0 {i}" for i in SIM_ITEMS} <= set(seen)
    rpm = seen["7E0 22:B012"]
    assert rpm["class"] == "match" and rpm["best"]["signal"] == "rpm" and rpm["best"]["formula"] == "AB / 4"


def test_the_pid_search_goes_on_in_the_recorder_and_its_result_reaches_the_report(tmp_path, monkeypatch):
    import csv

    from wrangler_obd import pidsearch, vehicles

    monkeypatch.setattr(pidsearch, "STILL_S", 0.0)
    vehicles.use("trax")
    try:
        lg, key_off = key_on_logger(tmp_path, KeyOnVehicle(start_at=0.5))
        elm = lg._connect()
        threading.Timer(7, key_off.set).start()
        folder = lg.record_journal(elm)
    finally:
        vehicles.use("jeep")
    meta = json.loads((folder / "meta.json").read_text())
    found = meta["pid_search"]
    assert found["requests"] > 20 and found["answers"] > 0 and "error" not in found, found
    with open(folder / pidsearch.ANSWERS, encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == found["requests"] and (folder / pidsearch.TABLE).exists() and (folder / pidsearch.RESULTS).exists()
    asked = {(r["module"], r["request"], r["result"]) for r in rows}
    assert {("7E0", "0101", "answer"), ("7E2", "0142", "answer")} <= asked
    lines = list(journal.read(folder / journal.PACKED))
    for ln in lines:
        if "tx" in ln:
            live.check(ln["tx"].strip())

    assert "log.csv" in receiver.build_from_journal(folder)
    doc = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    assert doc["pid_search"] == found and "pid_search" not in doc["not_built_from_the_journal_yet"]


def test_silence_at_key_off_does_not_count_against_a_pid(tmp_path, monkeypatch):
    from wrangler_obd import pidsearch, vehicles

    counted = []
    monkeypatch.setattr(pidsearch.PidSearch, "read_some", lambda self, elm, t, speed=None: counted.append((t, speed)))
    vehicles.use("trax")
    try:
        # As after ten minutes of driving: no start is watched for any more, so the search has its turn
        # also with no word from the engine.
        lg, key_off = key_on_logger(tmp_path, StoppableVehicle(), crank_wait_s=0.1)
        lg.cfg["key_off_quiet_s"] = 5
        elm = lg._connect()
        threading.Timer(4, key_off.set).start()
        folder = lg.record_journal(elm)
    finally:
        vehicles.use("jeep")
    lines = list(journal.read(folder / journal.PACKED))
    began = next(ln["t"] for ln in lines if ln.get("what") == "begun")
    last = max(ln["t"] for ln in lines if ln.get("tx", "").startswith("010C") and "410C" in (ln.get("rx") or ""))
    assert counted and all(speed is not None for _, speed in counted[1:])
    # The recorder goes on asking for a while after the car went silent; the search has at most one more turn.
    assert sum(began + t > last + 0.1 for t, _ in counted) <= 1


def test_questions_from_the_pc_are_answered_during_a_recording_and_cannot_write(tmp_path):
    import os
    import tempfile

    from wrangler_obd import live

    path = os.path.join(tempfile.mkdtemp(), "live.sock")
    lg, key_off = key_on_logger(tmp_path, KeyOnVehicle(start_at=0.5))
    lg.mailbox = live.Mailbox(tmp_path / "live", path=path, wait_s=10)
    lg.mailbox.start()
    elm = lg._connect()
    done = {}
    drive = threading.Thread(target=lambda: done.setdefault("folder", lg.record_journal(elm)))
    drive.start()
    try:
        threading.Event().wait(2.5)
        out = live.ask(["ATSH7E0", "22B010", "04", "0100"], path=path)
        threading.Event().wait(0.5)
    finally:
        key_off.set()
        drive.join(30)
        lg.mailbox.close()
    assert "reply" in out[1] and "refused" in out[2] and "reply" in out[3]
    lines = list(journal.read(done["folder"] / journal.PACKED))
    sent = [(x["t"], x["tx"].strip()) for x in lines if "tx" in x]
    assert any(tx == "22B010" for _, tx in sent) and not any(tx == "04" for _, tx in sent)
    # The readings went on around the question, and the adapter was put back for them.
    asked_at = next(t for t, tx in sent if tx == "22B010")
    after = [x for x in lines if x.get("tx", "").startswith("010C") and x["t"] > asked_at]
    assert len(after) > 3 and all("41" in (x.get("rx") or "") for x in after[:3])


def test_both_cars_are_recorded_by_the_recorder_and_a_car_whose_file_says_no_keeps_the_old_logger(tmp_path, monkeypatch):
    from wrangler_obd import vehicles

    assert cars.load("jeep").recorder and cars.load("trax").recorder
    lg, _ = key_on_logger(tmp_path, KeyOnVehicle(start_at=999))
    assert lg._recorder_wanted()
    vehicles.use("trax")  # (put back after every test)
    assert lg._recorder_wanted()
    real = cars.load
    monkeypatch.setattr(cars, "load", lambda key: dataclasses.replace(real(key), recorder=False))
    assert not lg._recorder_wanted()


def test_a_trax_is_recorded_with_its_own_questions_and_the_pc_makes_its_drive(tmp_path):
    from wrangler_obd import vehicles

    vehicles.use("trax")  # the simulator answers as a Trax; put back after every test
    reason, rec, lines, folder = recording(tmp_path, KeyOnVehicle(start_at=2.0), 8, car=cars.load("trax"))
    assert reason == recorder.STOPPED and rec.engine_ran and rec.ready
    asked = sent(lines)
    for cmd in asked:
        live.check(cmd)  # read-only, as on the Jeep
    # Its transmission computer and its tire module, not the Jeep's addresses.
    assert {"ATSH7E2", "ATSH241"} <= set(asked) and "ATSH7E1" not in asked and not any(a.startswith("22B010") for a in asked)
    assert events(lines, "begun")[0]["car"] == "trax"

    vehicles.use(None)  # the PC builds by the journal's own car, whichever app is open
    drive = build.from_folder(folder)
    doc = drive.report
    assert "Trax" in doc["vehicle"]["description"] and doc["data_source"] == "simulator"
    assert {"trans_temp", "tire_fl"} <= {m["key"] for m in doc["manufacturer_readings"]}
    assert doc["cranking"]["cranking_min_v"] < 10.8 and doc["trouble_codes"]["stored"][0]["code"] == "P0456"
    header = drive.files["log.csv"].splitlines()[0]
    assert "x_trans_temp" in header and "x_tire_fl" in header and doc["log"]["samples"] > 20


def test_a_journal_the_pc_cannot_build_from_is_kept_and_says_so(tmp_path, pc, monkeypatch):  # noqa: F811
    from wrangler_obd import logbook
    from wrangler_obd.desk import build

    data, port = pc
    lg, key_off = key_on_logger(tmp_path, KeyOnVehicle(start_at=1.0), port)
    elm = lg._connect()
    threading.Timer(4, key_off.set).start()
    assert lg.record_journal(elm) is not None

    def broken(folder):
        raise ValueError("a mistake in the PC's code")

    monkeypatch.setattr(build, "from_folder", broken)
    assert lg.upload_round()["sent"] == 1
    received = next(data.glob("* jeep drive"))
    for _ in range(100):
        if (received / receiver.NOT_BUILT_FILE).exists():
            break
        threading.Event().wait(0.1)
    note = (received / receiver.NOT_BUILT_FILE).read_text(encoding="utf-8")
    assert "a mistake in the PC's code" in note and "from-journal" in note
    assert (received / journal.PACKED).exists() and not (received / "report.json").exists()
    logbook.update_all_drives(data)  # the drive table and the list of drives do without the report
    assert receiver.received_drives(data)[0]["folder"] == received.name
    # Once the mistake is mended, the receiver makes the files when it next starts, and the note goes.
    monkeypatch.undo()
    assert receiver.build_waiting(data) == 1 and receiver.build_waiting(data) == 0
    assert (received / "report.md").exists() and not (received / receiver.NOT_BUILT_FILE).exists()
    assert "jeep drive" in (data / "all-drives.csv").read_text(encoding="utf-8")


def test_an_adapter_that_says_it_reset_is_set_up_again_before_the_next_question(tmp_path):
    transport = SimulatedTransport(KeyOnVehicle(start_at=0.2))
    real, seen = transport._handle, {"requests": 0, "set_up": 0}

    def handle(cmd):
        if cmd == "ATZ":
            seen["set_up"] += 1
        elif not cmd.startswith("AT"):
            seen["requests"] += 1
            if seen["requests"] == 60:  # once, and the next request is answered as if nothing had happened
                transport.echo = transport.spaces = True
                return "LV RESET"
        return real(cmd)

    transport._handle = handle
    elm = Elm327(transport)
    elm.connect()
    before = seen["set_up"]
    notes = journal.Journal()
    notes.source = "simulator"
    (tmp_path / "d").mkdir()
    notes.open(tmp_path / "d" / journal.FILE)
    elm.journal = notes
    rec = recorder.Recorder(elm, JEEP, notes=notes)
    stop = threading.Event()
    threading.Timer(2.5, stop.set).start()
    assert rec.run(stop) == recorder.STOPPED and seen["requests"] > 100
    notes.close()
    assert seen["set_up"] == before + 1 and not transport.echo and not transport.spaces and not elm.lost_settings
    events = [x.get("what") for x in journal.read(tmp_path / "d" / journal.FILE) if x.get("ev") == "recorder"]
    assert events.count("adapter reset itself") == 1
