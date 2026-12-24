"""The 17 faults of the second bug check (12/23/2026), numbered as in its report.

Most come down to one mistake: a missing or damaged answer that passes for a real one."""

import json
import socket
import threading

import pytest

from wrangler_obd import battery, carlogger, decoder, drives, monitor as monitor_mod, piupdate, report, sync
from wrangler_obd.elm327 import DtcReport, Elm327, ElmError
from wrangler_obd.pids import PIDS
from wrangler_obd.simulator import SimulatedTransport
from wrangler_obd.transport import TransportError

from test_adapter_faults import ENGINE_STATUS, TRANS_STATUS, Scripted, elm_with
from test_carlogger import TOKEN, logger_for, make_drive, pc  # noqa: F401 - pc is a fixture
from test_checks import KeyOnVehicle, _crank_doc, _key_on_logger
from test_piupdate import old_install

ALWAYS = 10**6


class Faulty(SimulatedTransport):
    """``rule(command)`` returns a replacement reply, ``TransportError`` for silence, or None."""

    def __init__(self, vehicle, rule):
        super().__init__(vehicle)
        self.rule, self.silent, self.asked = rule, False, []

    def _handle(self, cmd):
        self.asked.append(cmd)
        reply = self.rule(cmd)
        if reply is TransportError:
            self.silent = True
            return ""
        return super()._handle(cmd) if reply is None else reply

    def read_until_prompt(self, timeout):
        if self.silent:
            self.silent = False
            raise TransportError("timed out waiting for adapter prompt")
        return super().read_until_prompt(timeout)


def _record(tmp_path, rule, seconds=6, **cfg):
    lg, vehicle = logger_for(tmp_path, engine_off_s=30, **cfg)
    transport = Faulty(vehicle, rule)
    lg.open_elm = lambda: Elm327(transport)
    elm = lg._connect()
    threading.Timer(seconds, lg.quit.set).start()
    folder = lg.record(elm)
    return folder, *_crank_doc(folder), transport


def _first(n, match, reply="NO DATA"):
    """The first ``n`` requests that start with ``match`` get ``reply``."""
    left = [n]

    def rule(cmd):
        if cmd.startswith(match) and left[0] > 0:
            left[0] -= 1
            return reply
        return None
    return rule


# -- 1: no answer is not "no codes" -----------------------------------------------------------------------------


def test_1_no_answer_to_a_code_request_is_not_an_empty_list():
    elm = elm_with(_03=["NO DATA"] * 9)
    assert elm.stored_dtcs() is None
    assert elm_with(_07=["NO DATA"]).pending_dtcs() == ["P0171"]  # once: asked again
    assert elm_with(_03=["4300"]).stored_dtcs() == []
    assert elm_with(_0101=["NO DATA"]).monitor_status()["mil_on"] is True


def test_1_a_list_the_truck_does_not_have_is_asked_for_once_from_then_on():
    elm = elm_with(_0A=["NO DATA"] * 99)
    elm.permanent_dtcs()
    elm.transport.asked.clear()
    assert elm.permanent_dtcs() is None and elm.transport.asked == ["0A"]


def test_1_codes_not_read_at_the_start_say_so_in_the_report(tmp_path):
    folder, doc, meta, _ = _record(tmp_path, _first(ALWAYS, "03"), seconds=4)
    assert doc["trouble_codes"]["stored"] is None and doc["trouble_codes"]["pending"][0]["code"] == "P0171"
    text = (folder / "report.md").read_text(encoding="utf-8")
    assert "- Stored: not read (no answer)" in text and "Stored: none" not in text


def test_1_codes_missed_at_the_start_are_read_during_the_drive(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor_mod, "CODE_CHECK_S", 0.5)
    monkeypatch.setattr(report, "read_vehicle", _no_end_read(report.read_vehicle))
    folder, doc, meta, _ = _record(tmp_path, _first(3, "03"), seconds=5)
    assert [c["code"] for c in doc["trouble_codes"]["stored"]] == ["P0456"]
    assert "codes read again at" in doc["vehicle_data_read_at"]


def _no_end_read(real):
    """``read_vehicle`` at the start only: at key off the truck is quiet."""
    def read(elm, manufacturer=None, ask=None):
        if ask is None:
            raise TransportError("gone")
        return real(elm, manufacturer, ask)
    return read


def test_1_one_missed_code_request_makes_no_false_change(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor_mod, "CODE_CHECK_S", 0.4)
    n = [0]

    def rule(cmd):
        n[0] += cmd == "07"
        return "NO DATA" if cmd == "07" and 3 <= n[0] <= 7 else None
    folder, doc, meta, _ = _record(tmp_path, rule, seconds=5)
    assert doc["code_checks"]["checks"] >= 4 and doc["code_checks"]["changes"] == []
    assert "not read" in (folder / "codes.csv").read_text()


def test_1_an_end_read_without_codes_keeps_those_of_the_start():
    start = {"dtcs": DtcReport(["P0456"], [], None, True), "not_read": ["permanent"]}
    end = {"dtcs": DtcReport(None, ["P0171"], None, True), "not_read": ["stored", "permanent"], "vin": None}
    out = monitor_mod._filled_in(end, start)
    assert out["dtcs"] == DtcReport(["P0456"], ["P0171"], None, True) and out["not_read"] == ["permanent"]


# -- 2: one bad request does not end a drive -----------------------------------------------------------------------


@pytest.mark.parametrize("match, reply, key", [
    ("012F", "CAN ERROR", "fuel_level"), ("22022A", "CAN ERROR", "x_oil_pressure"),
    ("012F", TransportError, "fuel_level"), ("22022A", TransportError, "x_oil_pressure"),
])
def test_2_a_reading_that_keeps_failing_is_left_alone(tmp_path, monkeypatch, match, reply, key):
    monkeypatch.setattr(monitor_mod, "SLOW_EVERY", 2)
    monkeypatch.setattr(carlogger.itemwatch.ItemWatch, "for_logger", lambda cfg: None)
    broken = []
    extras_every(monkeypatch, 2)

    def rule(cmd):  # asked for on its own or six at a time
        grouped = cmd.startswith("01") and match[2:] in [cmd[i:i + 2] for i in range(2, len(cmd) - 1, 2)]
        return reply if broken and (cmd.startswith(match) or match.startswith("01") and grouped) else None
    threading.Timer(3, lambda: broken.append(1)).start()
    folder, doc, meta, transport = _record(tmp_path, rule, seconds=9, drive_ride_through_s=1)
    assert meta["end_reason"] == "logger stopped" and meta["duration_s"] > 6
    failed = {f["key"]: f for f in doc["readings_failed"]}
    assert failed[key]["failures"] == 3  # then it rests
    last = drives.read_log(folder / "log.csv")[-4:]
    assert all("rpm" in v and "coolant_temp" in v for _, v in last if len(v) > 5)
    assert f"| {failed[key]['name']} |" in (folder / "report.md").read_text(encoding="utf-8")


def extras_every(monkeypatch, n):
    from dataclasses import replace

    from wrangler_obd import extras
    monkeypatch.setattr(extras, "active", lambda real=extras.active: [replace(e, every=n) for e in real()])


@pytest.mark.parametrize("match", ["2204FE", "0902", "0621", "0140"])
def test_2_a_start_up_request_that_never_gets_a_reply_does_not_stop_the_recording(tmp_path, match):
    folder, doc, meta, _ = _record(tmp_path, _first(ALWAYS, match, TransportError), seconds=8, drive_ride_through_s=3)
    assert meta["samples"] > 5 and meta["end_reason"] == "logger stopped"
    others = {m["request"] for m in doc["manufacturer_readings"]}
    assert any(r.startswith("7E1") for r in others) and any(r.startswith("7E0") for r in others)


def test_2_random_errors_cost_single_readings_not_passes(tmp_path):
    n = [0]

    def rule(cmd):
        n[0] += not cmd.startswith("AT")
        return "CAN ERROR" if not cmd.startswith("AT") and n[0] % 23 == 0 else None
    folder, doc, meta, _ = _record(tmp_path, rule, seconds=8, drive_ride_through_s=2)
    assert meta["end_reason"] == "logger stopped" and meta["samples"] > 40


def test_2_the_truck_going_quiet_still_ends_the_drive(tmp_path):
    quiet = []
    threading.Timer(3, lambda: quiet.append(1)).start()
    folder, doc, meta, _ = _record(tmp_path, lambda c: "CAN ERROR" if quiet and not c.startswith("AT") else None,
                                   seconds=20, drive_ride_through_s=1, key_off_probe_s=0.5)
    assert "went quiet" in meta["end_reason"] and doc["contact_lost_at_s"] > 0
    assert "readings_failed" not in doc


def test_faults_rest_longer_each_time():
    f = monitor_mod.Faults()
    for t in (0, 1, 2):
        assert not f.resting("x", t)
        f.failed("x", t, ElmError("CANERROR"))
    assert f.resting("x", 61) and not f.resting("x", 62)
    f.failed("x", 62, ElmError("CANERROR"))
    assert f.resting("x", 181) and not f.resting("x", 182)
    f.ok("x")
    f.failed("x", 200, ElmError("CANERROR"))
    assert not f.resting("x", 201)


# -- 3: the start after a stall ---------------------------------------------------------------------------------------


class Stalling(KeyOnVehicle):
    """Cranked at 2.5 s, stalls at 6 s, cranked again from 9 s to 10.5 s."""

    def engine_state(self):
        t = self.elapsed()
        for until, state in ((2.5, "off"), (3.7, "cranking"), (6, "running"), (9, "off"), (10.5, "cranking")):
            if t < until:
                return state
        return "running"


def test_3_the_start_after_a_stall_is_measured(tmp_path):
    vehicle = Stalling(2.5)
    lg = _key_on_logger(tmp_path, vehicle, engine_off_s=20)
    elm = lg._connect()
    threading.Timer(14, lg.quit.set).start()
    folder = lg.record(elm, key_on=True)
    doc, meta = _crank_doc(folder)
    first, second = doc["cranking"]["attempts"]
    assert "after_running" not in first and second["after_running"] and second["started"]
    assert second["cranking_min_v"] < 10.8 and 1.0 <= second["crank_s"] <= 2.1
    assert doc["cranking"]["crank_s"] == first["crank_s"]  # the headline stays the first start
    last = drives.read_log(folder / "log.csv")[-3:]
    assert any(len(v) > 5 for _, v in last)  # and everything is logged again
    assert "(again)" in (folder / "report.md").read_text(encoding="utf-8")
    # A recording cut off by the power gives the same from its trace.
    trace = battery.read_trace(folder / "voltage.csv")
    assert [a.get("after_running") for a in battery.crank_from_trace(trace)["attempts"]] == [None, True]


def test_3_an_engine_that_just_stops_adds_no_attempt():
    w = battery.CrankWatch()
    w.feed(0, 700.0, 14.2)
    w.again(10)
    for i in range(100):
        w.feed(10 + i * 0.2, 0.0, max(12.4, 14.2 - i * 0.1))
    w.finish(40)
    assert w.result is None


# -- 4: an update that cannot record --------------------------------------------------------------------------------------


def test_4_an_update_that_breaks_every_recording_is_undone(tmp_path, monkeypatch):
    src, _ = old_install(tmp_path)
    prev = tmp_path / "opt" / "wrangler" / "prev" / "wrangler_obd"
    prev.mkdir(parents=True)
    monkeypatch.setattr(piupdate, "SRC", src)
    monkeypatch.setattr(monitor_mod.Monitor, "_setup", lambda self: 1 / 0)
    lg, vehicle = logger_for(tmp_path)
    state = tmp_path / "pi"
    (state / piupdate.TRIAL).write_text("{}")
    elm = lg._connect()
    lg.record(elm)
    assert not lg.quit.is_set()
    lg.record(elm)
    assert lg.quit.is_set() and lg.restart_requested
    assert (state / piupdate.TRIAL).exists() and (state / piupdate.TRIAL_COUNT).read_text() == "3"
    # What systemd runs before the next start:
    import os
    import subprocess

    from test_piupdate import SCRIPT
    (prev / "carlogger.py").write_text("PREV = True\n")
    env = {**os.environ, "WRANGLER_STATE": str(state), "WRANGLER_ROOT": str(tmp_path / "opt" / "wrangler")}
    subprocess.run(["sh", str(SCRIPT)], env=env, check=True)
    assert (src / "carlogger.py").read_text() == "PREV = True\n"
    assert (state / piupdate.ROLLED_BACK).exists() and not (state / piupdate.TRIAL).exists()


def test_4_a_report_that_cannot_be_written_counts_too(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor_mod.report, "to_markdown", lambda doc: 1 / 0)
    asked = []
    monkeypatch.setattr(piupdate, "recording_failed", lambda *a, **k: asked.append(1) or False)
    monkeypatch.setattr(piupdate, "mark_good", lambda *a: pytest.fail("it does not work"))
    lg, vehicle = logger_for(tmp_path)
    threading.Timer(3, lambda: setattr(vehicle, "engine_off", True)).start()
    lg.record(lg._connect())
    assert asked == [1]


def test_4_a_version_that_is_not_on_trial_just_carries_on(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor_mod.Monitor, "_setup", lambda self: 1 / 0)
    lg, _ = logger_for(tmp_path)
    for _ in range(4):
        lg.record(lg._connect())
    assert not lg.quit.is_set()


# -- 5: files cut off by a power loss ---------------------------------------------------------------------------------------


def test_5_a_line_cut_anywhere_does_not_move_the_start(tmp_path):
    whole = ("timestamp,elapsed_s,rpm (rpm),speed (km/h)\r\n2026-12-23T18:00:00.000+00:00,0.000,700.000,10.000\r\n"
             "2026-12-23T18:24:58.000+00:00,1498.000,701.000,20.000\r\n")
    last = "2026-12-23T18:25:58.500+00:00,1558.500,702.000,30.000\r\n"
    path = tmp_path / "log.csv"
    right = None
    for cut in range(len(last)):
        path.write_text(whole + last[:cut], newline="")
        start = carlogger._start_epoch(path)
        right = right or start
        assert start == pytest.approx(right, abs=0.001), last[:cut]
        for read in (carlogger.read_log, drives.read_log):
            assert [t for t, _ in read(path)] in ([0.0, 1498.0], [0.0, 1498.0, 1558.5]), last[:cut]


def test_5_a_voltage_cut_short_is_not_a_dip(tmp_path):
    (tmp_path / "voltage.csv").write_text("elapsed_s,rpm,volts_at_port\r\n1.000,0,12.60\r\n1.200,0,1")
    assert battery.read_trace(tmp_path / "voltage.csv") == [(1.0, 0.0, 12.6)]
    (tmp_path / "items.csv").write_text("elapsed_s,module,item,raw\r\n1.000,7E0,22:0133,1122\r\n1.200,7E0,22:0133,11")
    assert [r for _, _, r in decoder.read_items(tmp_path)] == ["1122"]


# -- 6, 8, 15: the list of supported readings -----------------------------------------------------------------------------


def test_6_a_part_of_the_list_that_does_not_come_is_worked_out_reading_by_reading():
    whole = elm_with().supported_pids()
    got = elm_with(_0140=["NO DATA"] * 6).supported_pids()
    known = {p.pid for p in PIDS.values()}
    assert got & known == whole & known and PIDS["module_voltage"].pid in got


def test_8_a_part_that_never_answers_is_not_asked_for_again():
    elm = elm_with(_0120=["NO DATA"] * 500)
    elm.supported_pids()
    elm.transport.asked.clear()
    elm.read_pids(["rpm"])
    assert elm.transport.asked == ["010C"]


def test_15_the_transmission_list_alone_is_not_taken_for_the_cars():
    trans_only = "410080000001"
    elm = elm_with(_0100=[trans_only])
    assert PIDS["rpm"].pid in elm.supported_pids()
    elm = elm_with(_0100=[trans_only] * 3)
    assert PIDS["rpm"].pid not in elm.supported_pids()
    assert PIDS["rpm"].pid in elm.supported_pids()  # asked again, not remembered


# -- 7: cut-off and damaged replies -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("damaged", [
    "43020171", "430201710", "1:0171030000", "43020171030<DATA ERROR", "43020171<RX ERROR", "STOPPED", "?", "00A\n0:4304",
])
def test_7_a_damaged_code_list_is_asked_again_and_never_passes_for_a_short_one(damaged):
    whole = "430201710300"
    assert elm_with(_03=[damaged, whole]).stored_dtcs() == ["P0171", "P0300"]
    with pytest.raises(ElmError, match="cut off"):
        elm_with(_03=[damaged] * 9).stored_dtcs()


def test_7_a_hidden_item_cut_short_is_not_a_new_value():
    whole, cut = "00B\r0:62013311223344\r1:55667788", "00B\r0:62013311223344"
    want = [0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88]
    assert elm_with(_220133=[whole]).read_data(0x22, 0x0133) == want
    assert elm_with(_220133=[cut, whole]).read_data(0x22, 0x0133) == want
    assert elm_with(_220133=[cut, cut]).read_data(0x22, 0x0133) is None


# -- 9: codes read again after a failure -----------------------------------------------------------------------------------------


def test_9_codes_that_failed_when_one_set_are_read_at_a_later_check(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor_mod, "CODE_CHECK_S", 0.5)
    lg, vehicle = logger_for(tmp_path, engine_off_s=30)
    fail = [0]

    def rule(cmd):
        if cmd == "03" and fail[0] > 0:
            fail[0] -= 1
            return "CAN ERROR"
        return None
    lg.open_elm = lambda: Elm327(Faulty(vehicle, rule))
    elm = lg._connect()

    def set_code():
        fail[0] = 1
        vehicle.stored_dtcs = ["P0456", "P0562"]
    threading.Timer(3, set_code).start()
    threading.Timer(7, lg.quit.set).start()
    doc, _ = _crank_doc(lg.record(elm))
    (event,) = doc["code_checks"]["changes"]
    assert event["codes"]["stored"] == ["P0456", "P0562"] and "read_error" not in event
    assert event["codes_read_at_s"] > event["t"]


# -- 10: how long the crank took ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("load_v, load_s", [(0.9, 10.0), (0.9, 5.0), (1.5, 30.0), (0.5, 10.0)])
def test_10_a_load_switched_on_before_the_crank_is_not_part_of_it(load_v, load_s):
    w, t = battery.CrankWatch(), 0.0
    for _ in range(30):
        w.feed(t, 0.0, 12.6)
        t += 0.1
    until = t + load_s
    while t < until:
        w.feed(t, 0.0, 12.6 - load_v)
        t += 0.1
    until = t + 2.0
    while t < until:
        w.feed(t, 0.0 if t < until - 1.7 else 190.0, 9.4)
        t += 0.1
    w.feed(t, 750.0, 13.5)
    assert w.result["crank_s"] == pytest.approx(2.0, abs=0.15) and w.result["cranking_min_v"] == 9.4


def test_10_a_crank_nobody_saw_has_no_measured_length():
    w = battery.CrankWatch()
    for i in range(10):
        w.feed(i * 0.1, 0.0, 12.6)
    w.lost(1.0, 4.6)  # the adapter was silent; the engine runs when it is back
    w.feed(5.6, 700.0, 13.0)
    assert w.result["crank_s"] is None and w.result["crank_s_at_most"] == pytest.approx(4.6)
    text = "\n".join(report._drive_markdown({}, w.result))
    assert "at most 4.6 s" in text and "None" not in text


# -- 11: a key off is not a gap ----------------------------------------------------------------------------------------------------------


def test_11_the_end_of_the_drive_is_not_listed_as_a_gap(tmp_path):
    lost = {"trouble_codes": {}, "contact_lost_at_s": 24.8}
    text = "\n".join(report._contact_markdown(lost))
    assert "24.8 s on" in text and "carried on after" not in text


# -- 12, 13: the PC ------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("answer", [b"SSH-2.0-OpenSSH_9.6\r\n", b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n[]",
                                    b"HTTP/1.1 404 x\r\nContent-Length: 2\r\n\r\n[]", b""])
def test_12_another_device_at_the_pcs_address_does_not_stop_the_search(answer):
    server = socket.create_server(("127.0.0.1", 0))

    def serve():
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            conn.recv(4096)
            conn.sendall(answer)
            conn.close()
    threading.Thread(target=serve, daemon=True).start()
    up = sync.Uploader(TOKEN, ["127.0.0.1"], port=server.getsockname()[1])
    searched = []
    up.discover = lambda wait_s=2.0: searched.append(1) or []
    assert up.find() is None and searched == [1]
    server.close()


def test_13_a_drive_sent_twice_leaves_no_copy_behind(tmp_path, pc):
    data, port = pc
    up = sync.Uploader(TOKEN, ["127.0.0.1"], port=port)
    up.find()
    folder = make_drive(tmp_path / "pi")
    first = up.upload_drive(folder, folder.name, {"start_epoch": 1766500000})
    assert up.upload_drive(folder, folder.name, {"start_epoch": 1766500000}) == first
    assert list((data / ".incoming").iterdir()) == [] and (data / first / "log.csv").is_file()


# -- 14: the protocol number -----------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("reply", ["?", "410C0BB8", "12.4V", ""])
def test_14_a_garbled_protocol_number_is_asked_again(reply):
    elm = Elm327(Scripted({"ATDPN": [reply]}))
    elm.connect()
    assert elm.protocol_code == "6"
    elm = Elm327(Scripted({"ATDPN": [reply] * 9}))
    elm.connect()
    elm.transport.asked.clear()
    elm.reinit()
    assert "ATSP6" in elm.transport.asked


# -- 16, 17: two computers in one car -------------------------------------------------------------------------------------------------------------


def test_16_the_light_is_not_read_as_off_when_the_engine_computer_is_missed():
    both = f"{ENGINE_STATUS}\r{TRANS_STATUS}"
    elm = elm_with(_0101=[both] + [TRANS_STATUS] * 2 + [both])
    assert elm.monitor_status()["mil_on"] and elm.monitor_status()["mil_on"]
    elm = elm_with(_0101=[both] + [TRANS_STATUS] * 99)
    assert elm.monitor_status()["mil_on"]
    assert elm.monitor_status() is None and elm.monitor_status() is None  # not read
    assert elm.monitor_status()["mil_on"] is False  # gone for good: the other one still counts


def test_16_the_engine_computer_missing_from_the_first_read_is_noticed():
    lists = "4100BE3FA813\r410080000001"
    elm = elm_with(_0100=[lists] * 2, _0101=[TRANS_STATUS, f"{TRANS_STATUS}\r{ENGINE_STATUS}"])
    elm.supported_pids()
    assert elm.monitor_status()["mil_on"] is True


def test_17_codes_of_a_computer_missing_from_the_second_answer_are_not_dropped():
    mixed = "00A\r0:430401710300\r00A\r0:430407000720\r1:0420045500\r1:0740075000"
    engine = "7E8100A430401710300\r7E8210420045500"
    trans = "7E9100A430407000720\r7E9210740075000"
    all_eight = {"P0171", "P0300", "P0420", "P0455", "P0700", "P0720", "P0740", "P0750"}

    class Headed(Scripted):
        def _handle(self, cmd):
            if cmd == "03":
                self.asked.append(cmd)
                return self.headed.pop(0) if self.headers else mixed
            return super()._handle(cmd)

    elm = Elm327(Headed())
    elm.connect()
    elm.transport.headed = [engine, f"{engine}\r{trans}"]
    assert set(elm.stored_dtcs()) == all_eight
    elm.transport.headed = [engine] * 20
    with pytest.raises(ElmError):
        elm.stored_dtcs()


def test_the_adapter_is_set_up_again_when_it_stays_on_one_computer():
    elm = elm_with(ATSH7DF=["?", "?"])
    with pytest.raises(TransportError, match="usual address"):
        with elm.ecu(0x7E0):
            pass
    elm = elm_with(ATSH7DF=["?"])
    with elm.ecu(0x7E0):
        pass
    assert elm.read_pid("rpm") is not None
