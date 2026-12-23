"""The Jeep's Pi and the Trax's Pi sending to one receiver on the PC."""

import json
import threading
import time
from pathlib import Path

import pytest

from wrangler_obd import pisetup, receiver, survey, sync, vehicles
from wrangler_obd import app as app_mod
from wrangler_obd.app import App

JEEP, TRAX = "jeep-code-1234567890", "trax-code-1234567890"
START = time.mktime((2026, 12, 22, 8, 15, 0, 0, 0, -1))


@pytest.fixture(autouse=True)
def back_to_the_jeep():
    yield
    vehicles.use(None)


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A PC where the Jeep's Pi was set up long ago and the Trax's never was."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(receiver, "RELOAD_GAP_S", 0.0)
    jeep = tmp_path / "Documents" / "jeep-data"
    jeep.mkdir(parents=True)
    (jeep / receiver.PAIRING_FILE).write_text(json.dumps({"token": JEEP}))
    return tmp_path / "Documents"


@pytest.fixture
def port(home):
    """The receiver as Windows starts it: no arguments, so every car."""
    server, _ = receiver.serve(host="127.0.0.1", port=0, discovery_port=None)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def pair_trax(home):
    (home / "trax-data").mkdir(exist_ok=True)
    (home / "trax-data" / receiver.PAIRING_FILE).write_text(json.dumps({"token": TRAX}))


def send(port, token, root, text):
    folder = root / "pi-20261222-081500"  # both Pis can use the same drive name
    folder.mkdir(parents=True)
    (folder / "report.md").write_text(text)
    up = sync.Uploader(token, ["127.0.0.1"], port=port)
    assert up.find()
    return up.upload_drive(folder, folder.name, {"start_epoch": START})


def test_each_drive_lands_in_its_own_cars_folder(home, port, tmp_path):
    pair_trax(home)
    assert send(port, JEEP, tmp_path / "a", "from the jeep") == "2026-12-22 0815 jeep drive"
    assert send(port, TRAX, tmp_path / "b", "from the trax") == "2026-12-22 0815 trax drive"
    assert (home / "jeep-data" / "2026-12-22 0815 jeep drive" / "report.md").read_text() == "from the jeep"
    assert (home / "trax-data" / "2026-12-22 0815 trax drive" / "report.md").read_text() == "from the trax"
    assert [d["folder"] for d in receiver.received_drives(home / "jeep-data")] == ["2026-12-22 0815 jeep drive"]
    assert [d["folder"] for d in receiver.received_drives(home / "trax-data")] == ["2026-12-22 0815 trax drive"]


def test_a_key_on_without_a_start_is_named_so_and_listed(home, port, tmp_path):
    folder = tmp_path / "pi-20261222-081459"
    folder.mkdir()
    (folder / "report.json").write_text(json.dumps({"key_on_no_start": {"lowest_v": 8.4}}))
    up = sync.Uploader(JEEP, ["127.0.0.1"], port=port)
    assert up.find()
    name = up.upload_drive(folder, folder.name, {"start_epoch": START, "kind": sync.NO_START})
    assert name == "2026-12-22 0815 jeep no start"
    assert send(port, JEEP, tmp_path / "a", "a drive the same minute") == "2026-12-22 0815 jeep drive"
    listed = {d["folder"]: d for d in receiver.received_drives(home / "jeep-data")}
    assert listed[name]["no_start"] and listed[name]["lowest_v"] == 8.4
    assert not listed["2026-12-22 0815 jeep drive"]["no_start"]


def test_check_ins_and_requests_stay_with_their_car(home, port):
    pair_trax(home)
    receiver.request_survey(home / "trax-data", arm=True)
    jeep, trax = (sync.Uploader(t, ["127.0.0.1"], port=port) for t in (JEEP, TRAX))
    assert jeep.find() and trax.find()
    assert not jeep.send_status({"drives_waiting": 1})
    assert trax.send_status({"drives_waiting": 2}) == {"survey": "arm"}
    assert receiver.status(home / "jeep-data")["drives_waiting"] == 1
    assert receiver.status(home / "trax-data")["drives_waiting"] == 2


def test_a_car_set_up_later_is_picked_up_without_a_restart(home, port):
    trax = sync.Uploader(TRAX, ["127.0.0.1"], port=port)
    assert trax.find() is None and not receiver.is_running(home / "trax-data", port=port)
    assert not (home / "trax-data").exists()  # nothing is made for a car nobody set up
    pair_trax(home)
    assert receiver.is_running(home / "trax-data", port=port) and trax.find()
    assert receiver.is_running(home / "jeep-data", port=port)
    assert sync.Uploader("some other code", ["127.0.0.1"], port=port).find() is None


def test_the_jeeps_code_and_folder_are_untouched(home, port):
    assert json.loads((home / "jeep-data" / receiver.PAIRING_FILE).read_text()) == {"token": JEEP}
    assert [p.name for p in (home / "jeep-data").iterdir()] == [receiver.PAIRING_FILE]


def test_install_tells_each_pi_which_car_it_is_in(home):
    jeep = pisetup.logger_config(home / "jeep-data", "none", {}, 1.0)
    vehicles.use("trax")
    trax = pisetup.logger_config(home / "trax-data", "none", {}, 1.0)
    assert (jeep["vehicle"], jeep["token"]) == ("jeep", JEEP)
    assert trax["vehicle"] == "trax" and trax["token"] not in ("", JEEP)
    assert json.loads((home / "trax-data" / receiver.PAIRING_FILE).read_text())["token"] == trax["token"]


def test_setup_form_is_kept_per_car_without_the_password(home, monkeypatch):
    monkeypatch.setattr(pisetup, "install", lambda *a, **k: None)
    monkeypatch.setattr(app_mod, "launch_receiver", lambda: None)
    vehicles.use("trax")
    trax = App()
    trax.start_pi_install({"host": "trax-pi.local", "user": "me", "password": "secret-pw", "power": "none"})
    while trax.job.finished is None:  # it works in the background: let it end before the stand-ins go
        time.sleep(0.01)
    assert trax.pi_form() == {"host": "trax-pi.local", "user": "me", "power": "none", "wake_mac": ""}
    assert "secret-pw" not in (home / "trax-data" / "pi-setup.json").read_text()
    vehicles.use("jeep")
    assert App().pi_form() == {}


def test_both_apps_open_at_once(home):
    servers = []
    try:
        for key in ("jeep", "trax"):
            vehicles.use(key)
            servers.append(app_mod.serve(App(), port=18765))
        assert servers[0].server_address[1] != servers[1].server_address[1]
    finally:
        for s in servers:
            s.server_close()


def test_only_the_jeep_has_scan_tool_addresses_to_ask_again():
    assert len(survey.recheck_left({})) == 13
    vehicles.use("trax")
    assert survey.recheck_left({}) == []
