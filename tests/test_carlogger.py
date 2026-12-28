import json
import socket
import subprocess
import threading
import time

import pytest

from wrangler_obd import carlogger, pisetup, receiver, sync
from wrangler_obd.elm327 import Elm327
from wrangler_obd.simulator import SimulatedTransport, SimulatedVehicle

TOKEN = "test-token"


class StoppableVehicle(SimulatedVehicle):
    """The simulator, with an ignition: after ``engine_off`` is set the engine reads 0 rpm."""

    def __init__(self):
        super().__init__(seed=1)
        self.engine_off = False

    def values(self):
        v = super().values()
        if self.engine_off:
            v.update(rpm=0.0, speed=0.0)
        return v


@pytest.fixture
def pc(tmp_path):
    """A receiver on this machine, as the PC would run it."""
    data = tmp_path / "pc"
    data.mkdir()
    (data / receiver.PAIRING_FILE).write_text(json.dumps({"token": TOKEN}))
    server, _ = receiver.serve(data, host="127.0.0.1", port=0, discovery_port=None)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield data, server.server_address[1]
    server.shutdown()
    server.server_close()


def make_drive(root, name="pi-20261120-081500", text="hello"):
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "log.csv").write_text("timestamp,elapsed_s,rpm (rpm)\n")
    (folder / "report.md").write_text(text)
    (folder / ".sent-not-a-real-file").write_text("skipped: hidden")
    return folder


def test_upload_files_a_drive_once(tmp_path, pc):
    data, port = pc
    up = sync.Uploader(TOKEN, ["127.0.0.1"], port=port)
    assert up.find() == f"http://127.0.0.1:{port}"
    folder = make_drive(tmp_path / "pi")
    start = time.mktime((2026, 11, 20, 8, 15, 0, 0, 0, -1))
    name = up.upload_drive(folder, folder.name, {"start_epoch": start, "end_reason": "engine off"})
    assert name == "2026-11-20 0815 jeep drive"
    got = data / name
    assert (got / "report.md").read_text() == "hello" and (got / "log.csv").exists()
    assert not (got / ".sent-not-a-real-file").exists()
    assert json.loads((got / "pi-drive.json").read_text())["end_reason"] == "engine off"
    # Sending the same drive again (the Pi never heard the answer) does not make a copy.
    assert up.upload_drive(folder, folder.name, {"start_epoch": start}) == name
    assert len(list(data.glob("* jeep drive*"))) == 1
    up.send_status({"drives_waiting": 0})
    assert json.loads((data / receiver.STATUS_FILE).read_text())["drives_waiting"] == 0


def test_receiver_refuses_wrong_code_and_damaged_files(tmp_path, pc):
    data, port = pc
    assert sync.Uploader("wrong", ["127.0.0.1"], port=port).find() is None
    rec = receiver.Receiver(data, TOKEN)
    with pytest.raises(ValueError):
        rec.put_file("drive-1", "log.csv", b"abc", "0" * 64)
    with pytest.raises(ValueError):
        rec.put_file("../escape", "log.csv", b"abc", None)
    with pytest.raises(ValueError):
        rec.finish("drive-1", {"files": {"log.csv": "0" * 64}})


def test_receiver_answers_discovery(tmp_path):
    data = tmp_path / "pc"
    udp_port = _free_udp_port()
    server, udp = receiver.serve(data, host="127.0.0.1", port=0, discovery_port=udp_port)
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(2)
        s.sendto(json.dumps(sync.DISCOVER).encode(), ("127.0.0.1", udp_port))
        reply = json.loads(s.recvfrom(2048)[0])
        assert reply["wrangler"] == "receiver" and reply["port"] == server.server_address[1]
        s.close()
    finally:
        server.server_close()
        udp.close()


def _free_udp_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def logger_for(tmp_path, port=1, **cfg):
    vehicle = StoppableVehicle()
    config = {**carlogger.DEFAULTS, "data_dir": str(tmp_path / "pi"), "token": TOKEN, "pc_hosts": ["127.0.0.1"],
              "receiver_port": port, "led": False, "engine_off_s": 2, "min_drive_s": 1, "survey": False,
              "recorder": "old",  # these are the tests of the logger; the recorder's are in test_recorder.py
              **cfg}
    lg = carlogger.CarLogger(config, open_elm=lambda: Elm327(SimulatedTransport(vehicle)),
                             power=carlogger.NoPowerBoard(), poweroff=lambda: None)
    lg.uploader.discover = lambda wait_s=2.0: []  # no broadcasting from tests
    return lg, vehicle


def test_records_a_drive_until_the_engine_stops_then_sends_it(tmp_path, pc):
    data, port = pc
    lg, vehicle = logger_for(tmp_path, port)
    elm = lg._connect()
    assert elm is not None and lg._engine_running(elm)
    threading.Timer(4, lambda: setattr(vehicle, "engine_off", True)).start()
    folder = lg.record(elm)
    assert folder is not None and not folder.name.endswith(".partial")
    meta = json.loads((folder / "meta.json").read_text())
    assert meta["end_reason"] == "engine off" and meta["samples"] > 5 and not meta["recovered"]
    assert {"log.csv", "report.md", "report.json"} <= {p.name for p in folder.iterdir()}
    assert lg.store.pending() == [folder]
    result = lg.upload_round()
    assert result["found"] and result["sent"] == 1 and lg.store.pending() == []
    received = list(data.glob("* jeep drive"))
    assert len(received) == 1 and (received[0] / "report.json").exists()
    assert json.loads((data / receiver.STATUS_FILE).read_text())["drives_waiting"] == 0


def test_transmission_hunt_runs_once_and_is_sent(tmp_path, pc):
    data, port = pc
    lg, vehicle = logger_for(tmp_path, port, trans_hunt=True,
                             trans_hunt_ranges=[["trans", "21", "2E", "32"], ["trans", "22", "04FC", "04FF"]])
    assert lg._hunt_wanted()
    elm = lg._connect()
    threading.Timer(3, lambda: setattr(vehicle, "engine_off", True)).start()
    folder = lg.hunt(elm)
    assert folder is not None and not lg._hunt_wanted()
    names = {p.name for p in folder.iterdir()}
    assert {"hunt-pass-01.json", "hunt-summary.json", "report.md", "meta.json"} <= names
    first = json.loads((folder / "hunt-pass-01.json").read_text())
    items = first["scans"]["trans-21-2E-32"]["items"]
    assert "21:30" in items and "21:31" in items
    meta = json.loads((folder / "meta.json").read_text())
    assert meta["kind"] == "transmission temperature hunt" and meta["passes"] >= 1
    assert lg.upload_round()["sent"] == 1
    got = list(data.glob("* jeep drive"))
    assert len(got) == 1 and (got[0] / "hunt-summary.json").exists()


def test_hunt_summary_ranks_steady_risers_first():
    def p(n, t30, t31):
        return {"pass": n, "started_s": n * 60.0,
                "scans": {"trans-21-0-FF": {"engine_readings_at_start": {"coolant_temp": 20 + n},
                                            "items": {"21:30": t30, "21:31": t31}}}}
    s = carlogger.hunt_summary([p(1, "0A50", "07"), p(2, "0A60", "03"), p(3, "0A78", "05")])
    top = s["changed_bytes"][0]
    assert top["item"] == "21:30" and top["byte"] == 1 and top["steady_rise"] and top["rise"] == 0x28
    assert not any(r["item"] == "21:30" and r["byte"] == 0 for r in s["changed_bytes"])
    assert "Transmission temperature hunt" in carlogger.hunt_markdown(s, "engine off")


def test_short_drive_is_not_kept(tmp_path):
    lg, vehicle = logger_for(tmp_path, min_drive_s=600)
    elm = lg._connect()
    threading.Timer(1, lambda: setattr(vehicle, "engine_off", True)).start()
    assert lg.record(elm) is None
    assert list(lg.store.root.iterdir()) == []


def test_drive_cut_off_by_power_loss_is_recovered(tmp_path):
    store = carlogger.DriveStore(tmp_path / "drives")
    _, partial = store.new()
    rows = ["timestamp,elapsed_s,rpm (rpm),coolant_temp (°C)"]
    for i in range(30):
        rows.append(f"2026-11-20T13:15:{i:02d}.000+00:00,{i}.000,{700 + i},90.0")
    rows.append("2026-11-20T13:15:30.000+00:00,30.0")  # the line being written when power went
    (partial / "log.csv").write_text("\n".join(rows), encoding="utf-8")
    _, empty = store.new(time.time() + 5)
    (done,) = store.recover()
    assert not empty.exists()
    meta = store.meta(done)
    assert meta["recovered"] and meta["samples"] == 30 and meta["duration_s"] == 29
    doc = json.loads((done / "report.json").read_text())
    assert doc["recovered_after_power_loss"] and doc["log"]["overall"]["rpm"]
    assert (done / "report.md").exists()


def test_key_off_shutdown_waits_for_upload_then_powers_off(tmp_path):
    off = []
    lg, _ = logger_for(tmp_path, grace_s=100, power_off_confirm_s=3)
    lg.poweroff = lambda: off.append(True)
    make_drive(lg.store.root, "pi-20261120-081500")
    (lg.store.root / "pi-20261120-081500" / "meta.json").write_text("{}")
    lg.check_power(0, False)
    lg.check_power(2, False)
    assert not lg.power_lost.is_set()
    lg.check_power(3.5, False)
    assert lg.power_lost.is_set() and not off
    lg.last_upload = {"at": 1, "found": True, "sent": 0}
    lg.check_power(20, False)
    assert not off  # PC found, drive still going across
    lg.check_power(30, True)  # key back on before the end: carry on
    assert not lg.power_lost.is_set()
    lg.check_power(40, False)
    lg.check_power(44, False)
    lg.last_upload = {"at": 45, "found": False}
    lg.check_power(60, False)
    assert not off  # no PC yet: keep trying for 30 s
    lg.check_power(75, False)
    assert off == [True] and not lg.quit.is_set()  # systemd stops the logger, not the logger itself


class _BoardWithoutPower(carlogger.NoPowerBoard):
    name = "board"

    def external(self):
        return False


def test_the_logger_runs_until_the_shutdown_request_has_gone_out(tmp_path):
    """On the Trax and the Jeep (12/28) the logger ended in the moment it asked: systemd then ended the
    request with it and started the logger again, until the board's 15 minutes were over."""
    lg, _ = logger_for(tmp_path, power_off_confirm_s=0, grace_s=0)
    lg.power, lg._connect = _BoardWithoutPower(), lambda: None  # home: the adapter is not plugged in
    program = threading.Thread(target=lg.run, daemon=True)
    asked, running = threading.Event(), []

    def poweroff():
        program.join(1.0)  # as long as a slow ``systemctl`` could take
        running.append(program.is_alive())
        asked.set()

    lg.poweroff = poweroff
    program.start()
    try:
        assert asked.wait(30) and running == [True]
    finally:
        lg.quit.set()  # what systemd's stop does (``main``)
        lg.kick.set()
    program.join(30)
    assert not program.is_alive()


def test_a_shutdown_request_that_fails_is_repeated_and_forgotten_when_the_power_is_back(tmp_path):
    asked = []
    lg, _ = logger_for(tmp_path, grace_s=0, power_off_confirm_s=3)

    def poweroff():
        asked.append(True)
        raise subprocess.CalledProcessError(1, ["systemctl", "poweroff"], stderr="no")

    lg.poweroff = poweroff
    lg.check_power(0, False)
    lg.check_power(3, False)
    lg.check_power(4, False)
    assert len(asked) == 1  # not every second
    lg.check_power(3 + carlogger.POWER_OFF_AGAIN_S, False)
    assert len(asked) == 2
    lg.check_power(70, True)
    assert not lg.power_lost.is_set() and not lg.quit.is_set()  # the key is back on: it records again
    lg.check_power(71, False)
    lg.check_power(74, False)
    assert len(asked) == 3


def test_shutdown_after_everything_sent_or_grace(tmp_path):
    lg, _ = logger_for(tmp_path, grace_s=100, power_off_confirm_s=3)
    lg.check_power(0, False)
    lg.check_power(5, False)
    assert not lg.ready_to_power_off(6)  # not tried yet
    lg.last_upload = {"at": 6, "found": True}
    assert lg.ready_to_power_off(7)  # nothing waiting
    lg.idle.clear()
    # Saving: up to the board backstop, 15 min less 30 s, counted from when the power went (0).
    assert not lg.ready_to_power_off(860) and lg.ready_to_power_off(870)


def test_default_power_timing_fits_inside_the_board_backstop(tmp_path):
    d = carlogger.DEFAULTS
    assert d["power_off_confirm_s"] == 180 and d["grace_s"] == 300 and d["auto_shutdown_min"] == 15
    assert d["power_off_confirm_s"] + d["grace_s"] + 60 < d["auto_shutdown_min"] * 60 - 30
    lg, _ = logger_for(tmp_path)
    lg.check_power(0, False)
    lg.check_power(179, False)
    assert not lg.power_lost.is_set()  # a quick stop: still running
    lg.check_power(181, False)
    assert lg.power_lost.is_set()
    lg.last_upload = {"at": 200, "found": True, "sent": 0}
    make_drive(lg.store.root, "pi-20261120-081500")
    (lg.store.root / "pi-20261120-081500" / "meta.json").write_text("{}")
    assert not lg.ready_to_power_off(400)  # drive still waiting, inside the 300 s window
    assert lg.ready_to_power_off(481)


def test_lifepo4wered_reads_input_voltage(monkeypatch):
    calls = []

    def fake(cmd, timeout=5.0):
        calls.append(cmd)
        return {"vin": "5012\n", "vbat": "3301\n"}.get(cmd[-1], "")

    monkeypatch.setattr(carlogger, "_run", fake)
    board = carlogger.LiFePO4wered()
    assert board.external() is True
    board.setup({"auto_shutdown_min": 5})
    assert ["lifepo4wered-cli", "set", "auto_boot", "3"] in calls
    monkeypatch.setattr(carlogger, "_run", lambda cmd, timeout=5.0: "120\n")
    assert board.external() is False
    monkeypatch.setattr(carlogger, "_run", lambda cmd, timeout=5.0: None)
    assert board.external() is None


class FakeRemote:
    def __init__(self, host, user, password, echo):
        self.files, self.commands = {}, []
        FakeRemote.last = self

    def put(self, data, path):
        self.files[path] = data

    def run(self, command, stdin="", echo=print):
        self.commands.append((command, stdin))
        return 0

    def close(self):
        pass


def test_installer_copies_the_logger_and_pairs_it(tmp_path):
    lines = []
    pisetup.install("wrangler-pi.local", "bryan", "s3cret pass", "lifepo4wered", tmp_path,
                    {"tire_in": 33.0, "pcm_tire_in": 32.1}, 1.028, echo=lines.append, connect=FakeRemote)
    r = FakeRemote.last
    assert f"{pisetup.REMOTE_TMP}/wrangler_obd/carlogger.py" in r.files
    assert f"{pisetup.REMOTE_TMP}/pi/install.sh" in r.files
    cfg = json.loads(r.files[f"{pisetup.REMOTE_TMP}/wrangler-logger.json"])
    assert cfg["token"] == receiver.pairing_token(tmp_path) and cfg["power"] == "lifepo4wered"
    assert cfg["speed_factor"] == 1.028
    command, stdin = r.commands[-1]
    assert "install.sh --power lifepo4wered" in command and "s3cret" not in command
    assert stdin == "s3cret pass\n"
    with pytest.raises(pisetup.SetupError):
        pisetup.install("pi", "bryan", "", "none", tmp_path, {}, 1.0, connect=FakeRemote)


# -- Wake-on-LAN: the Pi wakes a sleeping PC when it has drives to send --------------------

def test_magic_packet_and_mac_parsing():
    mac = sync.parse_mac("a1-B2-c3-D4-e5-F6")
    assert mac == bytes.fromhex("a1b2c3d4e5f6")
    assert sync.parse_mac("a1:b2:c3:d4:e5:f6") == mac
    assert sync.parse_mac("not a mac") is None and sync.parse_mac("") is None
    packet = sync.magic_packet(mac)
    assert len(packet) == 102 and packet[:6] == b"\xff" * 6 and packet[6:12] == mac and packet[-6:] == mac


def test_wake_sends_a_magic_packet(monkeypatch):
    sent = []

    class FakeSocket:
        def __init__(self, *a): pass
        def setsockopt(self, *a): pass
        def sendto(self, data, addr): sent.append((data, addr))
        def close(self): pass

    monkeypatch.setattr(sync.socket, "socket", FakeSocket)
    assert sync.wake("A1-B2-C3-D4-E5-F6")
    assert sent and all(d == sync.magic_packet(bytes.fromhex("a1b2c3d4e5f6")) for d, _ in sent)
    assert {a[1] for _, a in sent} == {9, 7}
    assert not sync.wake("nonsense")


def test_pi_wakes_the_pc_when_drives_wait_and_nobody_answers(tmp_path, monkeypatch):
    woken = []
    monkeypatch.setattr(sync, "wake", lambda mac, port=9: woken.append(mac) or True)
    lg, _ = logger_for(tmp_path, wake_mac="A1-B2-C3-D4-E5-F6", wake_wait_s=90, wake_every_s=300)
    lg.uploader.find = lambda: None
    assert not lg.upload_round().get("woke") and not woken  # nothing to send: let the PC sleep
    make_drive(lg.store.root)
    (lg.store.root / "pi-20261120-081500" / "meta.json").write_text("{}")
    assert lg.upload_round()["woke"] and woken == ["A1-B2-C3-D4-E5-F6"]
    assert lg.waiting_for_wake()
    assert not lg.upload_round().get("woke") and len(woken) == 1  # once per wake_every_s


def test_key_off_waits_for_a_woken_pc(tmp_path):
    off = []
    lg, _ = logger_for(tmp_path, grace_s=150, wake_mac="A1-B2-C3-D4-E5-F6", wake_wait_s=90,
                         power_off_confirm_s=3)
    lg.poweroff = lambda: off.append(True)
    make_drive(lg.store.root)
    (lg.store.root / "pi-20261120-081500" / "meta.json").write_text("{}")
    lg.check_power(1000, False)
    lg.check_power(1004, False)
    lg.last_upload = {"at": 1, "found": False}
    lg._woke_at = 1005
    lg.check_power(1040, False)
    assert not off  # 36 s without an answer, but the PC was just woken: keep waiting
    lg.check_power(1096, False)
    assert off == [True]  # wake window over and still nobody: give up


def test_receiver_keeps_windows_awake_after_a_drive(tmp_path):
    calls = []
    awake = receiver.KeepAwake(seconds=0.2, setter=calls.append)
    rcv = receiver.Receiver(tmp_path, TOKEN, awake=awake)
    data = b"x"
    rcv.put_file("pi-1", "log.csv", data, None)
    time.sleep(0.05)
    assert calls == [awake.ES_CONTINUOUS | awake.ES_SYSTEM_REQUIRED]
    time.sleep(0.4)
    assert calls[-1] == awake.ES_CONTINUOUS  # let go afterwards
    receiver.KeepAwake(setter=None).poke()  # not Windows: nothing happens


IPCONFIG = """
Windows IP Configuration

Ethernet adapter Ethernet:

   Description . . . . . . . . . . . : Realtek PCIe GbE Family Controller
   Physical Address. . . . . . . . . : 1C-69-7A-00-11-22
   IPv4 Address. . . . . . . . . . . : 10.0.0.210(Preferred)

Wireless LAN adapter Wi-Fi:

   Physical Address. . . . . . . . . : 3C-22-FB-33-44-55
   IPv4 Address. . . . . . . . . . . : 10.0.0.202(Preferred)
"""


def test_finds_this_pcs_network_card_address():
    assert pisetup.mac_for_address(IPCONFIG, "10.0.0.210") == "1C-69-7A-00-11-22"
    assert pisetup.mac_for_address(IPCONFIG.replace("\n", "\r\n"), "10.0.0.202") == "3C-22-FB-33-44-55"
    assert pisetup.mac_for_address(IPCONFIG, "10.0.0.2") == ""


def test_installer_passes_the_wake_address(tmp_path):
    pisetup.install("10.0.0.29", "bryan", "pw", "lifepo4wered", tmp_path, {}, 1.0,
                    echo=lambda _: None, connect=FakeRemote, wake_mac="1c-69-7a-00-11-22")
    cfg = json.loads(FakeRemote.last.files[f"{pisetup.REMOTE_TMP}/wrangler-logger.json"])
    assert cfg["wake_mac"] == "1c-69-7a-00-11-22"
    with pytest.raises(pisetup.SetupError):
        pisetup.install("10.0.0.29", "bryan", "pw", "none", tmp_path, {}, 1.0,
                        echo=lambda _: None, connect=FakeRemote, wake_mac="garbage")


def test_survey_button_reaches_the_pi_through_its_check_in(tmp_path, pc):
    data, port = pc
    lg, _ = logger_for(tmp_path, port)
    assert lg.upload_round()["found"] and not lg._survey_armed().exists()

    receiver.request_survey(data, arm=True)  # the app's button
    assert receiver.requests(data) == {"survey": "arm", "survey_asked_at": receiver.requests(data)["survey_asked_at"]}
    lg.upload_round()
    assert lg._survey_armed().exists()
    status = receiver.status(data)
    assert status["survey_session_armed"] and not status["survey_mapping_done"]
    assert receiver.requests(data) == {}  # done: the request is dropped

    receiver.request_survey(data, arm=False)  # cancel
    lg.upload_round()
    assert not lg._survey_armed().exists() and receiver.requests(data) == {}

    # Mapping already finished: nothing to arm, and the request is still settled.
    from wrangler_obd import survey

    state = survey.load_state(lg._survey_state())
    state["stage"] = "watch"
    lg._survey_state().parent.mkdir(parents=True, exist_ok=True)
    lg._survey_state().write_text(json.dumps(state))
    receiver.request_survey(data, arm=True)
    lg.upload_round()
    assert not lg._survey_armed().exists() and receiver.requests(data) == {}
    assert receiver.status(data)["survey_mapping_done"]


IPCONFIG_WIRED = IPCONFIG + """
Ethernet adapter vEthernet (Default Switch):

   Description . . . . . . . . . . . : Hyper-V Virtual Ethernet Adapter
   Physical Address. . . . . . . . . : 00-15-5D-AA-BB-CC
   IPv4 Address. . . . . . . . . . . : 172.20.0.1(Preferred)
"""


def test_wake_address_prefers_a_connected_wired_card():
    assert pisetup.wired_mac(IPCONFIG_WIRED) == "1C-69-7A-00-11-22"
    unplugged = IPCONFIG.replace("   IPv4 Address. . . . . . . . . . . : 10.0.0.210(Preferred)\n",
                                 "   Media State . . . . . . . . . . . : Media disconnected\n")
    assert pisetup.wired_mac(unplugged) == ""  # then the WiFi card holding the address is used


def test_build_fingerprint_follows_the_code_and_reaches_the_pi(tmp_path):
    files = pisetup.package_files()
    info = json.loads(files[f"wrangler_obd/{pisetup.BUILD_FILE}"])
    without = {k: v for k, v in files.items() if not k.endswith(pisetup.BUILD_FILE)}
    assert info["build"] == pisetup.build_id(without) == pisetup.build_info()["build"] and len(info["build"]) == 12
    changed = {**without, "wrangler_obd/carlogger.py": without["wrangler_obd/carlogger.py"] + b"\n"}
    assert pisetup.build_id(changed) != info["build"]
    pisetup.install("10.0.0.29", "bryan", "pw", "none", tmp_path, {}, 1.0, echo=lambda _: None, connect=FakeRemote)
    assert f"{pisetup.REMOTE_TMP}/wrangler_obd/{pisetup.BUILD_FILE}" in FakeRemote.last.files


class Board(carlogger.NoPowerBoard):
    def __init__(self, rtc):
        self.rtc, self.set_to = rtc, None

    def rtc_time(self):
        return self.rtc

    def set_rtc_time(self, epoch):
        self.set_to = epoch
        return True


def test_clock_comes_from_the_power_board_when_there_is_no_internet(tmp_path):
    lg, _ = logger_for(tmp_path)
    now = 1_781_000_000.0
    set_calls = []
    lg.power = Board(rtc=int(now) + 3600)  # the Pi's clock is an hour behind (carried on from its last shutdown)
    assert lg.sync_clock(now, synced=False, set_system=lambda t: set_calls.append(t) or True)
    assert set_calls == [int(now) + 3600]
    lg.power = Board(rtc=int(now) + 10)  # close enough: left alone
    assert lg.sync_clock(now, synced=False, set_system=set_calls.append) is None and len(set_calls) == 1
    lg.power = Board(rtc=int(now) - 500)  # at home with internet time: the board is corrected
    assert lg.sync_clock(now, synced=True) and lg.power.set_to == int(now)
    lg.power = Board(rtc=None)  # a board version without a clock
    assert lg.sync_clock(now, synced=False) is None


class SilentChannel:
    def __init__(self, chunks):
        self.chunks, self.closed = list(chunks), False

    def set_combine_stderr(self, _): pass
    def exec_command(self, _): pass
    def sendall(self, _): pass
    def shutdown_write(self): pass
    def settimeout(self, _): pass
    def close(self): self.closed = True
    def recv_exit_status(self): return 0

    def recv(self, n):
        if not self.chunks:
            raise socket.timeout()
        c = self.chunks.pop(0)
        if c == "wait":
            raise socket.timeout()
        return c


def _remote_with(chan):
    r = pisetup.SshRemote.__new__(pisetup.SshRemote)
    r.cancel = threading.Event()
    r.client = type("C", (), {"get_transport": lambda self: type("T", (), {"open_session": lambda self: chan})()})()
    return r


def test_install_stops_with_a_message_when_the_pi_goes_silent(monkeypatch):
    monkeypatch.setattr(pisetup, "SILENT_LIMIT_S", 0.05)
    chan = SilentChannel([b"== Installing\n", "wait", "wait", "wait"])
    lines = []
    with pytest.raises(pisetup.SetupError, match="sent nothing"):
        _remote_with(chan).run("bash install.sh", echo=lines.append)
    assert lines == ["== Installing"] and chan.closed

    done = SilentChannel([b"a\nb", b"c\n", b""])
    assert _remote_with(done).run("x", echo=lines.append) == 0 and lines[-2:] == ["a", "bc"]

    stopped = _remote_with(SilentChannel(["wait"] * 100))
    stopped.cancel.set()
    with pytest.raises(pisetup.SetupError, match="stopped from the app"):
        stopped.run("x", echo=lines.append)
