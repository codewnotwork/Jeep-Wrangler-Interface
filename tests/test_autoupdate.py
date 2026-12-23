"""The desktop's daily background update: when it checks, when it installs, and how it backs out."""

import json
import time
from pathlib import Path

import pytest

from wrangler_obd import autoupdate, receiver, updater

from test_updater import GOOD, SHA, make_zip

OLD = {"commit": "0" * 40, "date": "2026-12-01T00:00:00Z", "message": "Old"}
PASSED = [{"status": "completed", "conclusion": "success"}] * 2


class FakeServer:
    """Stands in for the receiver's web server."""

    def __init__(self):
        self.garage = receiver.Garage({})
        self.RequestHandlerClass = type("H", (), {"garage": self.garage})
        self.closed = False

    def serve_forever(self):
        pass

    def shutdown(self):
        pass

    def server_close(self):
        self.closed = True


class Child:
    def __init__(self, returncode=None):
        self.returncode, self.killed = returncode, False

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        return 0


@pytest.fixture
def pc(tmp_path, monkeypatch):
    """An installed app with an older version, and a GitHub with a newer one."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    (tmp_path / "Documents" / "jeep-data").mkdir(parents=True)
    app_dir = tmp_path / "app"
    (app_dir / "src" / "wrangler_obd").mkdir(parents=True)
    (app_dir / "src" / "wrangler_obd" / "app.py").write_text("app v1")
    (app_dir / "version.json").write_text(json.dumps(OLD))
    github = {"runs": PASSED, "asked": 0}

    def get(url, accept=""):
        if url.endswith("/commits/main"):
            github["asked"] += 1
            return json.dumps({"sha": SHA, "commit": {"committer": {"date": "2026-12-23T00:00:00Z"}, "message": "New"}}).encode()
        if "/check-runs" in url:
            assert SHA in url
            return json.dumps({"check_runs": github["runs"]}).encode()
        return make_zip({**GOOD, "Jeep-Wrangler-Interface-aaaa/src/wrangler_obd/brand_new.py": "x = 1"})

    monkeypatch.setattr(updater, "_get", get)
    monkeypatch.setattr(autoupdate, "import_check", lambda src: None)
    monkeypatch.setattr(autoupdate, "NEW_ONE_ANSWERS_S", 0.3)
    started = []

    def launch(name):
        started.append(name)
        return Child()

    host = autoupdate.Host(FakeServer(), None, app_dir=app_dir, launch=launch, serve=lambda: (FakeServer(), None))
    monkeypatch.setattr(receiver, "answering", lambda token: {"ok": True, "launch": started[-1]})
    host.github, host.started = github, started
    return host


def app_file(host):
    return (host.app_dir / "src" / "wrangler_obd" / "app.py").read_text()


def test_installs_hands_over_and_checks_once_a_day(pc):
    pc.look()
    assert app_file(pc) == "app v2" and updater.installed(pc.app_dir)["commit"] == SHA
    assert pc.stop.is_set() and pc.server is None and len(pc.started) == 1  # the new receiver took over
    state = autoupdate.load_state()
    assert state["status"] == "updated" and state["previous"] == OLD
    assert 23.9 * 3600 < state["next_check"] - time.time() <= 24 * 3600
    assert not (pc.app_dir / updater.LOCK_FILE).exists()
    pc.running = SHA
    pc.look()
    assert pc.github["asked"] == 1  # not again until tomorrow


def test_a_new_version_that_wont_run_is_undone_and_not_tried_again(pc, monkeypatch):
    monkeypatch.setattr(receiver, "answering", lambda token: {})
    pc.look()
    assert app_file(pc) == "app v1" and updater.installed(pc.app_dir) == OLD
    assert not (pc.app_dir / "src" / "wrangler_obd" / "brand_new.py").exists()
    assert not pc.stop.is_set() and pc.server is not None and not pc.server.closed  # this one carries on
    assert autoupdate.load_state()["status"] == "undone"
    pc.check(OLD)
    assert len(pc.started) == 1 and autoupdate.load_state()["status"] == "undone"
    assert updater.check_and_update(pc.app_dir)["status"] == "undone"  # nor by the launcher
    assert app_file(pc) == "app v1"


@pytest.mark.parametrize("runs, status, hours", [
    ([], "tests running", 1), ([{"status": "in_progress", "conclusion": None}], "tests running", 1),
    ([*PASSED, {"status": "completed", "conclusion": "failure"}], "tests failed", 24)])
def test_only_versions_that_passed_githubs_tests(pc, runs, status, hours):
    pc.github["runs"] = runs
    pc.look()
    state = autoupdate.load_state()
    assert app_file(pc) == "app v1" and state["status"] == status and not pc.started
    assert state["next_check"] - state["checked_at"] == pytest.approx(hours * 3600)


def test_a_download_that_does_not_import_is_left_alone(pc, monkeypatch):
    monkeypatch.setattr(autoupdate, "import_check", lambda src: "SyntaxError: nope")
    pc.look()
    assert app_file(pc) == "app v1" and "SyntaxError" in autoupdate.load_state()["error"] and not pc.started


def test_waits_for_drives_and_open_apps_and_respects_the_checkbox(pc, tmp_path):
    documents = tmp_path / "Documents"
    pc.server.garage.touch()  # a drive is arriving
    pc.look()
    pc.server.garage.busy_at = None
    (documents / "trax-data").mkdir()
    (documents / "trax-data" / autoupdate.APP_OPEN_FILE).touch()
    pc.look()
    (documents / "trax-data" / autoupdate.APP_OPEN_FILE).unlink()
    (documents / "jeep-data" / "settings.json").write_text(json.dumps({"auto_update": False}))
    pc.look()
    assert pc.github["asked"] == 0
    (documents / "jeep-data" / "settings.json").write_text(json.dumps({"auto_update": True}))
    pc.look()
    assert pc.github["asked"] == 1 and app_file(pc) == "app v2"


def test_restarts_when_an_app_updated_the_files(pc, tmp_path):
    (tmp_path / "Documents" / "jeep-data" / autoupdate.APP_OPEN_FILE).touch()  # it is still open: no matter
    (pc.app_dir / "version.json").write_text(json.dumps({"commit": SHA}))
    pc.look()
    assert pc.stop.is_set() and len(pc.started) == 1 and pc.github["asked"] == 0


def test_a_developers_checkout_is_left_alone(pc):
    (pc.app_dir / ".git").mkdir()
    pc.look()
    assert pc.github["asked"] == 0


def test_the_launcher_waits_for_the_receivers_update(pc, monkeypatch):
    monkeypatch.setattr(updater, "LOCK_WAIT_S", 0.1)
    with updater.locked(pc.app_dir):
        assert "another update" in updater.check_and_update(pc.app_dir)["error"]
    monkeypatch.setattr(updater, "LOCK_STALE_S", -1.0)  # left behind by something that died
    (pc.app_dir / updater.LOCK_FILE).touch()
    assert updater.check_and_update(pc.app_dir)["status"] == "updated"


def test_import_check_runs_the_real_thing(tmp_path):
    root = Path(autoupdate.__file__).resolve().parents[2]
    assert autoupdate.import_check(root) is None
    (tmp_path / "src" / "wrangler_obd").mkdir(parents=True)
    (tmp_path / "src" / "wrangler_obd" / "__init__.py").write_text("raise RuntimeError('broken')")
    assert "broken" in autoupdate.import_check(tmp_path)
