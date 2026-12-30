"""Storage, upload, self-update, power board and settings faults on the Pi (12/23/2026 debug, bugs 8-10, 12, 16, 17, 20)."""

import hashlib
import json
import os
import shutil
import subprocess
import threading
import time

import pytest

from wrangler_obd import carlogger, durable, piupdate, receiver, survey, sync
from wrangler_obd.transport import TransportError

from test_carlogger import logger_for, pc  # noqa: F401 - pc is a fixture
from test_piupdate import SCRIPT, old_install

ROWS = "timestamp,elapsed_s,rpm (rpm)\n" + "".join(f"2026-12-23T18:00:{i:02d}+00:00,{i}.0,700\n" for i in range(50))


def _partial(store, name, log=ROWS, **files):
    folder = store.root / f"{name}.partial"
    folder.mkdir(parents=True)
    if log is not None:
        (folder / "log.csv").write_text(log)
    for file, text in files.items():
        (folder / file.replace("__", "-").replace("_json", ".json").replace("_csv", ".csv")).write_text(text)
    return folder


def _saved(store, name, text="hello"):
    folder = store.root / name
    folder.mkdir()
    (folder / "log.csv").write_text(text)
    (folder / "meta.json").write_text(json.dumps({"drive_id": name}))
    return folder


def _start_and_stop(lg):
    """``run()`` as systemd starts it, with nothing plugged in."""
    lg.open_elm = lambda: (_ for _ in ()).throw(TransportError("not plugged in"))
    threading.Timer(1, lg.quit.set).start()
    lg.run()


# -- 8: leftovers at the start ------------------------------------------------------------------------


def test_one_bad_leftover_does_not_stop_the_logger_or_the_others(tmp_path, monkeypatch):
    lg, _ = logger_for(tmp_path, live_in_drive=False)
    _partial(lg.store, "pi-1")
    _partial(lg.store, "pi-2")
    real = lg.store._recover_one
    monkeypatch.setattr(lg.store, "_recover_one", lambda p, *a: 1 / 0 if p.name.startswith("pi-1") else real(p, *a))
    _start_and_stop(lg)
    assert [p.name for p in lg.store.finished()] == ["pi-2"]
    assert lg.store.set_aside() == ["pi-1.damaged"] and lg.status()["recordings_set_aside"] == ["pi-1.damaged"]


def test_a_full_card_leaves_the_leftover_for_the_next_start(tmp_path, monkeypatch):
    lg, _ = logger_for(tmp_path, live_in_drive=False)
    _partial(lg.store, "pi-1")

    def full(*a, **k):
        raise OSError(28, "No space left on device")
    with monkeypatch.context() as m:
        m.setattr(carlogger, "_write_durable", full)
        _start_and_stop(lg)
        assert (lg.store.root / "pi-1.partial").is_dir() and lg.store.finished() == []
    assert [p.name for p in lg.store.recover()] == ["pi-1"]


def test_a_leftover_with_the_name_of_a_saved_drive_gets_its_own(tmp_path):
    lg, _ = logger_for(tmp_path)
    _saved(lg.store, "pi-1")
    _partial(lg.store, "pi-1")
    (done,) = lg.store.recover()
    assert done.name.startswith("pi-1-") and len(lg.store.finished()) == 2
    assert json.loads((done / "meta.json").read_text())["drive_id"] == done.name


def test_two_drives_at_the_same_clock_time_are_two_drives(tmp_path, pc):  # noqa: F811
    data, port = pc
    lg, _ = logger_for(tmp_path, port)
    for text in ("one", "two"):
        _, partial = lg.store.new(1_766_500_000)
        (partial / "log.csv").write_text(text)
        lg.store.finish(partial, {"start_epoch": 1_766_500_000})
    assert lg.upload_round()["sent"] == 2
    assert sorted(p.read_text() for p in data.glob("*jeep drive*/log.csv")) == ["one", "two"]


@pytest.mark.parametrize("tail", [b"\0" * 200_000, b"9" * 200_000 + b"\n", b"\xff\xfe\0junk"])
def test_a_log_with_a_damaged_end_is_finished_from_what_is_whole(tmp_path, tail):
    lg, _ = logger_for(tmp_path)
    folder = _partial(lg.store, "pi-1")
    with open(folder / "log.csv", "ab") as fh:
        fh.write(tail)
    (done,) = lg.store.recover()
    assert json.loads((done / "meta.json").read_text())["samples"] == 50
    assert json.loads((done / "report.json").read_text())["recovered_after_power_loss"]


# -- 9: a file that can't be read ---------------------------------------------------------------------------


def test_one_unreadable_file_does_not_hold_up_the_rest(tmp_path, pc, monkeypatch):  # noqa: F811
    data, port = pc
    lg, _ = logger_for(tmp_path, port)
    for n in (1, 2, 3):
        _saved(lg.store, f"pi-{n}", text=str(n))
    real = sync.sha256_file

    def broken(path):
        if "pi-1" in str(path) and path.name == "log.csv" and "pc" not in path.parts:
            raise OSError(5, "Input/output error")
        return real(path)
    updates = []
    monkeypatch.setattr(sync, "sha256_file", broken)
    monkeypatch.setattr(lg, "maybe_update", lambda: updates.append(1))
    result = lg.upload_round()
    assert result["sent"] == 2 and result["error"] is None and updates == [1]
    assert [p.name for p in lg.store.pending()] == ["pi-1"] and lg.waiting() == []
    assert "Input/output" in json.loads((data / receiver.STATUS_FILE).read_text())["drives_not_sendable"]["pi-1"]
    lg.power_lost_at = 0.0  # key off: nothing left worth staying on for
    lg.power_lost.set()
    lg.upload_round()  # the round every key off starts
    assert lg.ready_to_power_off(5.0)
    monkeypatch.setattr(sync, "sha256_file", real)  # readable after all: it goes the next time
    assert lg.upload_round()["sent"] == 1 and lg.store.pending() == [] and not lg.unsendable


def test_a_drive_the_pc_refuses_does_not_hold_up_the_rest(tmp_path, pc):  # noqa: F811
    _, port = pc
    lg, _ = logger_for(tmp_path, port)
    _saved(lg.store, "pi~1")  # a name the PC won't take
    _saved(lg.store, "pi-2")
    assert lg.upload_round()["sent"] == 1 and list(lg.unsendable) == ["pi~1"]


def test_the_pc_is_not_woken_for_a_drive_that_can_not_be_sent(tmp_path, monkeypatch):
    lg, _ = logger_for(tmp_path, wake_mac="aa:bb:cc:dd:ee:ff", wake_every_s=0)
    _saved(lg.store, "pi-1")
    woken = []
    monkeypatch.setattr(sync, "wake", lambda mac: woken.append(mac) or True)
    lg._skipped_before = {"pi-1": "unreadable"}
    lg.upload_round()
    assert woken == []
    _saved(lg.store, "pi-2")
    lg.upload_round()
    assert len(woken) == 1


# -- 10: the Pi's own update -------------------------------------------------------------------------------------


class FakePc:
    def __init__(self, build="B", text=b"new"):
        self.build, self.text = build, text

    def update_manifest(self):
        return {"build": self.build, "pi_files": 1, "files": {"carlogger.py": "x"}}

    def update_file(self, name, sha):
        return self.text


class PowerCut(BaseException):
    pass


def _update(src, state, **kw):
    return piupdate.check(FakePc(**kw), state, src=src, check_import=lambda folder: None)


def test_a_power_cut_at_any_moment_of_the_update_leaves_a_logger(tmp_path, monkeypatch):
    """Cut before each step that changes a folder in turn; the logger that starts next must be whole."""
    seen = set()
    for step in range(1, 12):
        root = tmp_path / str(step)
        src, state = old_install(root, pi_files=1)
        left = [step]

        def cut(real):
            def call(*a, **k):
                left[0] -= 1
                if left[0] == 0:
                    raise PowerCut
                return real(*a, **k)
            return call
        with monkeypatch.context() as m:
            m.setattr(piupdate, "_exchange", cut(piupdate._exchange))
            m.setattr(piupdate.durable, "write_text", cut(durable.write_text))
            for name in ("rmtree", "copytree"):
                m.setattr(piupdate.shutil, name, cut(getattr(shutil, name)))
            m.setattr(piupdate.os, "replace", cut(os.replace))
            try:
                done = _update(src, state)["state"]
            except PowerCut:
                done = "cut"
        seen.add(done)
        env = {**os.environ, "WRANGLER_STATE": str(state), "WRANGLER_ROOT": str(root / "opt" / "wrangler")}
        subprocess.run(["sh", str(SCRIPT)], env=env, check=True)
        text = (src / "carlogger.py").read_text()
        assert text in ("OLD = True\n", "new"), step
        if text == "new":  # and if the new one fails, the old one can come back
            assert (state / piupdate.TRIAL).exists()
            for _ in range(3):
                subprocess.run(["sh", str(SCRIPT)], env=env, check=True)
            assert (src / "carlogger.py").read_text() == "OLD = True\n"
    assert seen == {"cut", "updated"}


def test_an_update_that_fails_when_a_drive_begins_is_rolled_back(tmp_path):
    src, state = old_install(tmp_path, pi_files=1)
    assert _update(src, state)["state"] == "updated"
    env = {**os.environ, "WRANGLER_STATE": str(state), "WRANGLER_ROOT": str(tmp_path / "opt" / "wrangler")}
    subprocess.run(["sh", str(SCRIPT)], env=env, check=True)
    piupdate.survived(state)  # waited at home for a minute: fine, but it proves nothing
    assert (state / piupdate.TRIAL).exists()
    for _ in range(4):  # the key goes on, and it fails at once every time
        subprocess.run(["sh", str(SCRIPT)], env=env, check=True)
    assert (src / "carlogger.py").read_text() == "OLD = True\n" and piupdate.last_rollback(state)["build"] == "B"


def test_waiting_at_home_never_counts_against_an_update(tmp_path):
    src, state = old_install(tmp_path, pi_files=1)
    _update(src, state)
    env = {**os.environ, "WRANGLER_STATE": str(state), "WRANGLER_ROOT": str(tmp_path / "opt" / "wrangler")}
    for _ in range(8):
        subprocess.run(["sh", str(SCRIPT)], env=env, check=True)
        piupdate.survived(state)
    assert (src / "carlogger.py").read_text() == "new"
    # A newer build may replace one still on trial, and the version to go back to stays the proven one.
    assert _update(src, state, build="C", text=b"newer")["state"] == "updated"
    assert (src / "carlogger.py").read_text() == "newer"
    assert (tmp_path / "opt/wrangler/prev/wrangler_obd/carlogger.py").read_text() == "OLD = True\n"
    assert json.loads((state / piupdate.TRIAL).read_text()) == {"build": "C", "from": "000000000000"}


def test_an_update_is_kept_once_it_has_recorded(tmp_path, monkeypatch):
    monkeypatch.setattr(carlogger, "GOOD_AFTER_S", 0.3)
    lg, vehicle = logger_for(tmp_path, live_in_drive=False)
    trial = tmp_path / "pi" / piupdate.TRIAL
    trial.write_text("{}")
    (tmp_path / "pi" / piupdate.TRIAL_COUNT).write_text("1")
    _start_and_stop(lg)
    assert trial.exists() and not (tmp_path / "pi" / piupdate.TRIAL_COUNT).exists()
    lg, vehicle = logger_for(tmp_path, live_in_drive=False)
    threading.Timer(3, lambda: setattr(vehicle, "engine_off", True)).start()
    lg.record(lg._connect())
    assert not trial.exists()


# -- 12: the power board doesn't answer now and then --------------------------------------------------------------


class Board(carlogger.NoPowerBoard):
    name = "board"
    answer: bool | None = True

    def external(self):
        return self.answer


def test_a_failed_power_reading_does_not_restart_the_key_off_timer(tmp_path):
    lg, _ = logger_for(tmp_path)
    offs = []
    lg.poweroff = lambda: offs.append(1)
    for s in range(400):
        lg.check_power(float(s), None if s % 50 == 49 else False)
        if lg.power_lost.is_set():
            break
    assert s == 180
    lg.last_upload = {"at": 1, "found": True}
    lg.check_power(181.0, None)  # and a failed reading doesn't put off the shutdown either
    assert offs == [1]


def test_power_back_is_still_seen_and_long_silence_starts_over(tmp_path):
    lg, _ = logger_for(tmp_path)
    for s in range(100):
        lg.check_power(float(s), False)
    lg.check_power(100.0, True)
    lg.check_power(101.0, False)
    lg.check_power(200.0, None)  # no answer for 99 s: the power may have been back
    lg.check_power(290.0, False)
    assert not lg.power_lost.is_set()
    for s in range(291, 472):
        lg.check_power(float(s), False)
    assert lg.power_lost.is_set()
    lg.check_power(500.0, True)
    assert not lg.power_lost.is_set()


def test_no_restart_for_an_update_unless_the_board_says_there_is_power(tmp_path):
    lg, _ = logger_for(tmp_path)
    lg.power, lg.restart_pending = Board(), True
    for answer in (None, False):
        lg.power.answer = answer
        lg._restart_if_updated()
        assert not lg.quit.is_set()
    lg.power.answer = True
    lg._restart_if_updated()
    assert lg.quit.is_set()


# -- 16: reports on the card -----------------------------------------------------------------------------------------


def test_everything_in_a_saved_drive_is_forced_onto_the_card(tmp_path, monkeypatch):
    synced = set()
    real = os.fsync

    def note(fd):
        synced.add(os.path.basename(os.readlink(f"/proc/self/fd/{fd}")).removesuffix(".tmp"))
        real(fd)
    if not os.path.isdir("/proc/self/fd"):
        pytest.skip("needs /proc")
    monkeypatch.setattr(os, "fsync", note)
    lg, vehicle = logger_for(tmp_path)
    threading.Timer(2, lambda: setattr(vehicle, "engine_off", True)).start()
    folder = lg.record(lg._connect())
    assert {p.name for p in folder.iterdir()} <= synced and "log.csv" in synced


@pytest.mark.parametrize("report_json", ["", "{\"schema\": \"wr", "[]"])
def test_an_empty_or_cut_off_report_is_made_again(tmp_path, report_json):
    lg, _ = logger_for(tmp_path)
    _partial(lg.store, "pi-1", report_json=report_json)
    (done,) = lg.store.recover()
    assert json.loads((done / "report.json").read_text())["recovered_after_power_loss"]
    assert "# Diagnostic report" in (done / "report.md").read_text(encoding="utf-8")


def test_a_whole_report_is_kept_and_a_missing_page_is_made_from_it(tmp_path):
    lg, vehicle = logger_for(tmp_path)
    threading.Timer(2, lambda: setattr(vehicle, "engine_off", True)).start()
    folder = lg.record(lg._connect())
    whole = (folder / "report.json").read_text(encoding="utf-8")
    partial = folder.with_name(folder.name + ".partial")
    folder.rename(partial)
    (partial / "report.md").write_text("")
    (partial / "report.md.tmp").write_text("# Diag")
    (done,) = lg.store.recover()
    assert (done / "report.json").read_text(encoding="utf-8") == whole
    assert "P0456" in (done / "report.md").read_text(encoding="utf-8") and not list(done.glob("*.tmp"))


# -- 17: a survey or a hunt cut off by a power loss ----------------------------------------------------------------------


def test_a_survey_cut_off_by_a_power_loss_is_kept(tmp_path):
    lg, _ = logger_for(tmp_path)
    folder = _partial(lg.store, "pi-1", log=None)
    (folder / survey.CONTEXT_FILE).write_text("elapsed_s,stage,rpm\n0.5,map,700\n61.5,map,700\n62.")
    (folder / "watch-pass-01.json").write_text("{}")
    old = time.time() - 5000
    for p in folder.iterdir():
        os.utime(p, (old, old))
    (done,) = lg.store.recover()
    meta = json.loads((done / "meta.json").read_text())
    assert meta["kind"] == "full data survey" and meta["recovered"] and meta["duration_s"] >= 61
    assert abs(meta["end_epoch"] - old) < 5  # when it was cut off, not when it was finished
    assert (done / "watch-pass-01.json").exists() and "power was cut" in (done / "report.md").read_text()
    # One that had barely begun is nothing.
    empty = _partial(lg.store, "pi-2", log=None)
    (empty / survey.CONTEXT_FILE).write_text("elapsed_s,stage,rpm\n")
    assert lg.store.recover() == [] and not empty.exists()


def test_a_hunt_cut_off_by_a_power_loss_is_kept(tmp_path):
    lg, _ = logger_for(tmp_path)
    folder = _partial(lg.store, "pi-1", log=None)
    for n, value in ((1, "28"), (2, "50")):
        scan = {"items": {"30": value}, "engine_readings_at_start": {"coolant_temp": 20.0}}
        (folder / f"hunt-pass-{n:02d}.json").write_text(json.dumps(
            {"pass": n, "started_s": 60.0 * n - 60, "ended_s": 60.0 * n, "scans": {"trans-21-00-FF": scan}}))
    (folder / "hunt-pass-03.json").write_text("")
    (done,) = lg.store.recover()
    meta = json.loads((done / "meta.json").read_text())
    assert meta["kind"] == "transmission temperature hunt" and meta["passes"] == 2 and meta["duration_s"] == 120
    assert json.loads((done / "hunt-summary.json").read_text())["changed_bytes"]
    assert (done / "report.md").read_text(encoding="utf-8").startswith("# Transmission temperature hunt")


# -- 20: the settings file --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("damage", ["", "{\"token\": \"ab", "null", "[1]"])
def test_a_damaged_settings_file_falls_back_to_the_last_good_one(tmp_path, damage):
    path = tmp_path / "wrangler-logger.json"
    path.write_text(json.dumps({"token": "secret", "vehicle": "trax"}))
    cfg = carlogger.load_config(path, copy_dir=tmp_path)
    assert cfg["vehicle"] == "trax" and "settings_problem" not in cfg
    assert (tmp_path / carlogger.CONFIG_COPY).stat().st_mode & 0o077 == 0  # the pairing code stays private
    path.write_text(damage)
    cfg = carlogger.load_config(path, copy_dir=tmp_path)
    assert cfg["token"] == "secret" and cfg["vehicle"] == "trax" and "last good" in cfg["settings_problem"]
    (tmp_path / carlogger.CONFIG_COPY).unlink()
    cfg = carlogger.load_config(path, copy_dir=tmp_path)  # nothing to fall back to: it still records
    assert cfg["vehicle"] == "jeep" and "Install on Pi" in cfg["settings_problem"]


def test_new_settings_replace_the_copy(tmp_path):
    path = tmp_path / "wrangler-logger.json"
    for token in ("one", "two"):
        path.write_text(json.dumps({"token": token}))
        carlogger.load_config(path, copy_dir=tmp_path)
    assert json.loads((tmp_path / carlogger.CONFIG_COPY).read_text())["token"] == "two"


def test_checksum_helper_is_unchanged(tmp_path):
    (tmp_path / "f").write_bytes(b"abc")
    assert sync.sha256_file(tmp_path / "f") == hashlib.sha256(b"abc").hexdigest()
