import json
import subprocess
import threading
from pathlib import Path

import pytest

from wrangler_obd import piupdate, pisetup, receiver, sync

TOKEN = "test-token"
SCRIPT = Path(pisetup.PACKAGE_DIR) / "pi" / "wrangler-update-check.sh"


@pytest.fixture
def pc(tmp_path):
    data = tmp_path / "pc"
    data.mkdir()
    (data / receiver.PAIRING_FILE).write_text(json.dumps({"token": TOKEN}))
    server, _ = receiver.serve(data, host="127.0.0.1", port=0, discovery_port=None)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    up = sync.Uploader(TOKEN, ["127.0.0.1"], port=server.server_address[1])
    assert up.find()
    yield up
    server.shutdown()
    server.server_close()


def old_install(tmp_path, pi_files=None):
    """A Pi with an older logger: /opt/wrangler/src/wrangler_obd and /var/lib/wrangler, under tmp_path."""
    src = tmp_path / "opt" / "wrangler" / "src" / "wrangler_obd"
    src.mkdir(parents=True)
    (src / "carlogger.py").write_text("OLD = True\n")
    if pi_files is None:
        pi_files = pisetup.build_info()["pi_files"]
    (src / "build.json").write_text(json.dumps({"build": "000000000000", "pi_files": pi_files}))
    return src, tmp_path / "var" / "lib" / "wrangler"


def test_the_pi_updates_itself_from_the_pc_and_keeps_the_old_version(tmp_path, pc):
    src, state = old_install(tmp_path)
    out = piupdate.check(pc, state, src=src)  # the real import check, in a separate Python
    want = pisetup.build_info()["build"]
    assert out == {"state": "updated", "build": want, "from": "000000000000"}
    assert "OLD" not in (src / "carlogger.py").read_text() and (src / "live.py").exists()
    assert (src / "carlogger.py").read_bytes() == (Path(pisetup.PACKAGE_DIR) / "carlogger.py").read_bytes()
    assert json.loads((src / "build.json").read_text())["build"] == want
    prev = tmp_path / "opt" / "wrangler" / "prev" / "wrangler_obd"
    assert (prev / "carlogger.py").read_text() == "OLD = True\n"
    assert (state / piupdate.TRIAL).exists() and not (tmp_path / "opt" / "wrangler" / "stage").exists()
    # Same build now: nothing to do. And after a minute of running it is kept.
    assert piupdate.check(pc, state, src=src)["state"] == "up to date"
    assert piupdate.mark_good(state) and not (state / piupdate.TRIAL).exists()


def test_setup_file_changes_and_damaged_downloads_are_not_applied(tmp_path, pc):
    src, state = old_install(tmp_path, pi_files={"pi/install.sh": "different"})
    assert piupdate.check(pc, state, src=src)["state"] == "needs Install on Pi"
    assert (src / "carlogger.py").read_text() == "OLD = True\n"

    src2, state2 = old_install(tmp_path / "b")
    real = pc.update_file
    pc.update_file = lambda name, sha: real(name, "0" * 64)  # every file fails its checksum
    out = piupdate.check(pc, state2, src=src2)
    assert out["state"] == "failed" and "damaged" in out["error"]
    assert (src2 / "carlogger.py").read_text() == "OLD = True\n" and not (state2 / piupdate.TRIAL).exists()

    src3, state3 = old_install(tmp_path / "c")
    pc.update_file = real
    out = piupdate.check(pc, state3, src=src3, check_import=lambda folder: "SyntaxError: nope")
    assert out["state"] == "failed" and "did not import" in out["error"]
    assert (src3 / "carlogger.py").read_text() == "OLD = True\n"


def test_a_new_version_that_keeps_failing_is_rolled_back_and_not_tried_again(tmp_path, pc):
    src, state = old_install(tmp_path)
    assert piupdate.check(pc, state, src=src)["state"] == "updated"
    env = {"WRANGLER_STATE": str(state), "WRANGLER_ROOT": str(tmp_path / "opt" / "wrangler"), "PATH": "/usr/bin:/bin"}
    for _ in range(3):  # three starts that never reach a minute of running
        subprocess.run(["sh", str(SCRIPT)], env=env, check=True)
        assert (state / piupdate.TRIAL).exists()
    subprocess.run(["sh", str(SCRIPT)], env=env, check=True)  # the fourth start puts the old one back
    assert (src / "carlogger.py").read_text() == "OLD = True\n" and not (state / piupdate.TRIAL).exists()
    assert piupdate.last_rollback(state)["build"] == pisetup.build_info()["build"]
    out = piupdate.check(pc, state, src=src)
    assert out["state"] == "skipped" and "rolled back" in out["why"]
    subprocess.run(["sh", str(SCRIPT)], env=env, check=True)  # no trial: nothing happens
    assert (src / "carlogger.py").read_text() == "OLD = True\n"


def test_the_logger_updates_only_when_idle_and_everything_is_sent(tmp_path, monkeypatch, pc):
    from wrangler_obd import carlogger
    from test_carlogger import logger_for

    src, state = old_install(tmp_path)
    calls = []
    monkeypatch.setattr(piupdate, "check", lambda up, sd, **kw: calls.append(sd) or {"state": "updated", "build": "x"})
    lg, _ = logger_for(tmp_path, port=int(pc.base.rsplit(":", 1)[1]))
    lg.idle.clear()  # recording a drive
    assert lg.maybe_update(now=0) is None and calls == []
    lg.idle.set()
    assert lg.maybe_update(now=0)["state"] == "updated" and lg.restart_pending
    assert lg.maybe_update(now=1) is None  # one update waits for its restart
    lg.power_lost.set()  # key off, on the board's battery: no restart, it runs at the next boot
    lg._restart_if_updated()
    assert not lg.quit.is_set()
    lg.power_lost.clear()
    lg._restart_if_updated()
    assert lg.quit.is_set() and lg.restart_requested
    assert carlogger.DEFAULTS["auto_update"] is True
