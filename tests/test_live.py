import json
import os
import socket
import tempfile
import threading
import time

import pytest

from wrangler_obd import live, pisetup
from wrangler_obd.elm327 import Elm327
from wrangler_obd.simulator import SimulatedTransport


@pytest.mark.parametrize("cmd", ["0100", "010C1", "22B010", "22 F1 90", "2101", "1A87", "3E00", "1001", "1081",
                                 "1902FF", "03", "0A", "0902", "0600", "ATSH7E0", "atcra7e8", "ATRV", "STP53",
                                 "STPBR125000", "STDI", "ATSP7", "ATCP18", "ATSHDA10F1"])
def test_read_only_requests_are_allowed(cmd):
    assert live.check(cmd) == cmd.replace(" ", "").upper()


@pytest.mark.parametrize("cmd", ["04", "1003", "1002", "1085", "2701", "2EF19001", "3101FF00", "1101", "14FFFFFF",
                                 "2F01", "3B9001", "2803", "8502", "3400", "23", "08", "ATPP0CSV23", "ATMA",
                                 "ATBRD23", "STPX H:7E0,D:0101", "STSAVE", "XYZ", "", "7"])
def test_anything_that_could_change_the_truck_is_refused(cmd):
    with pytest.raises(live.Refused):
        live.check(cmd)


def connected():
    elm = Elm327(SimulatedTransport())
    elm.connect()
    return elm


def test_console_answers_logs_and_refuses(tmp_path):
    con = live.Console(connected(), tmp_path / "live" / "s.jsonl")
    out = con.handle({"cmds": ["010C", "04", "monitor 0.2", "ATRV"]})
    assert out[0]["cmd"] == "010C" and out[0]["reply"].replace(" ", "").startswith("410C")
    assert "refused" in out[1]
    assert "frames" in out[2]
    assert "reply" in out[3]
    logged = [json.loads(x) for x in (tmp_path / "live" / "s.jsonl").read_text().splitlines()]
    assert [e["cmd"] for e in logged] == ["010C", "04", "monitor 0.2", "ATRV"]


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="Unix sockets only")
def test_serve_and_ask_over_the_socket_then_idle_out(tmp_path):
    path = os.path.join(tempfile.mkdtemp(), "live.sock")  # short path: Unix socket names are limited
    con = live.Console(connected(), tmp_path / "s.jsonl")
    ready = threading.Event()
    result = {}
    t = threading.Thread(target=lambda: result.setdefault("why", live.serve(con, path, idle_s=1.5, ready=ready.set)))
    t.start()
    assert ready.wait(5)
    got = live.ask(["0100", "2701"], path=path)
    assert "reply" in got[0] and "refused" in got[1]
    t.join(10)
    assert result["why"] == "idle" and not os.path.exists(path)


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="Unix sockets only")
def test_stop_request_ends_the_session(tmp_path):
    path = os.path.join(tempfile.mkdtemp(), "live.sock")
    con = live.Console(connected(), tmp_path / "s.jsonl")
    ready = threading.Event()
    result = {}
    t = threading.Thread(target=lambda: result.setdefault("why", live.serve(con, path, idle_s=30, ready=ready.set)))
    t.start()
    assert ready.wait(5)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.connect(path)
    s.sendall(b'{"stop": true}\n')
    assert b"stopping" in s.recv(100)
    s.close()
    t.join(10)
    assert result["why"] == "asked to stop"


def test_installer_ships_the_live_service_and_adds_the_pc_key(tmp_path):
    from test_carlogger import FakeRemote

    pisetup.install("10.0.0.29", "bryan", "pw", "none", tmp_path, {}, 1.0, echo=lambda _: None,
                    connect=FakeRemote, pc_key=lambda: "ssh-ed25519 AAAAC3Nz wrangler-pc")
    r = FakeRemote.last
    assert f"{pisetup.REMOTE_TMP}/pi/wrangler-live.service" in r.files
    assert r.files[f"{pisetup.REMOTE_TMP}/pc-key.pub"] == b"ssh-ed25519 AAAAC3Nz wrangler-pc\n"
    assert any("authorized_keys" in c for c, _ in r.commands)
    assert "pw" not in " ".join(c for c, _ in r.commands)


def test_existing_pc_key_is_reused(tmp_path, monkeypatch):
    monkeypatch.undo()  # the real function, pointed at a scratch home folder
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh" / "id_ed25519.pub").write_text("ssh-ed25519 AAAA me\n")
    assert pisetup.pc_public_key(home=tmp_path) == "ssh-ed25519 AAAA me"


class Recording:
    """Wraps an Elm327 to record the commands sent, in order."""

    def __init__(self, elm):
        self.elm, self.sent = elm, []

    def command(self, cmd, timeout=None):
        self.sent.append(cmd)
        time.sleep(0.005)  # a real adapter takes a few ms per request
        return self.elm.command(cmd, timeout=timeout)


def _sock_path():
    return os.path.join(tempfile.mkdtemp(), "live.sock")


def test_questions_during_a_drive_are_answered_between_passes_and_the_adapter_put_back(tmp_path):
    path = _sock_path()
    box = live.Mailbox(tmp_path / "live", path=path, wait_s=10)
    box.start()
    elm = Recording(connected())
    got = {}
    asker = threading.Thread(target=lambda: got.setdefault("out", live.ask(
        ["ATSH7E0", "22B010", "ATSP6", "04", "0100"], path=path)))
    asker.start()
    deadline = time.time() + 5
    while not box.queue and time.time() < deadline:
        time.sleep(0.02)
    passes = 0
    while box.queue and passes < 500:  # the logger's passes: a tiny budget makes the request span several
        box.answer_some(elm, budget_s=0.002)
        passes += 1
    asker.join(5)
    out = got["out"]
    assert [o["cmd"] for o in out] == ["ATSH7E0", "22B010", "ATSP6", "04", "0100"]
    assert "reply" in out[1] and "refused" in out[2] and "refused" in out[3] and "reply" in out[4]
    assert passes > 1 and elm.sent[-1] == "ATSH7DF"  # broadcast again for the logger's own requests
    i = elm.sent.index("22B010")
    assert "ATSH7E0" in elm.sent[:i] and elm.sent[i - 1] == "ATSH7E0"  # module re-chosen at each new pass
    assert (tmp_path / "live").exists() and box.answered == 5
    box.close()


def test_a_question_with_no_drive_running_gets_told_why(tmp_path):
    path = _sock_path()
    box = live.Mailbox(tmp_path / "live", path=path, wait_s=0.3)
    box.start()
    out = live.ask(["0100"], path=path)
    assert "no drive is being recorded" in out[-1]["error"] and not box.queue
    box.close()


def test_the_monitor_answers_live_questions_while_it_records(tmp_path):
    from wrangler_obd.monitor import Monitor

    path = _sock_path()
    box = live.Mailbox(tmp_path / "live", path=path, wait_s=10)
    box.start()
    m = Monitor(connected(), tmp_path / "run", live=box)
    m.start()
    out = live.ask(["ATSH7E0", "22B010"], path=path)
    time.sleep(0.3)
    m.stop()
    m.join(20)
    box.close()
    assert m.error is None and "reply" in out[1] and m.count > 2
