"""A Pi takes the PC's new version at an ordinary key off, second by second on the real timings.

On 12/30/2026 neither car's Pi took an update: the first look, 30 s after the start, was refused because
the last update had "only just started", the next look was 5 minutes later, and on its battery the Pi
shuts down after 3. Each part had its own test. These run them together.
"""

import subprocess
import threading
import time
import types

import pytest

from wrangler_obd import carlogger, piupdate

from test_carlogger import logger_for
from test_logger_storage import FakePc
from test_piupdate import SCRIPT, old_install


class Pc(FakePc):
    """The desktop: offers its build, and takes what it is sent."""

    def __init__(self, reachable=True, **kw):
        super().__init__(**kw)
        self.reachable, self.got = reachable, []

    def find(self):
        return "http://pc" if self.reachable else None

    def upload_drive(self, path, name, meta):
        self.got.append(name)
        return name

    def send_status(self, status):
        return {}


class Pi:
    """The real logger's power, upload and update code, with a clock that is moved on by hand."""

    def __init__(self, tmp_path, monkeypatch, pc, on_trial=True):
        self.pc, self.now = pc, 1000.0
        self.src, state = old_install(tmp_path, pi_files=1)
        monkeypatch.setattr(piupdate, "SRC", self.src)
        monkeypatch.setattr(piupdate, "import_check", lambda folder: None)
        monkeypatch.setattr(carlogger, "time", types.SimpleNamespace(
            **{**vars(time), "monotonic": lambda: self.now, "time": lambda: 1.8e9 + self.now}))
        self.lg, _ = logger_for(tmp_path, auto_update=True)
        shipped = carlogger.DEFAULTS
        self.lg.cfg.update({k: shipped[k] for k in ("power_off_confirm_s", "grace_s", "auto_shutdown_min",
                                                    "upload_every_s", "update_every_s")})
        self.lg.uploader = pc
        self.lg.sync_clock = lambda: None
        self.off_at = None
        self.lg.poweroff = lambda: setattr(self, "off_at", self.now)
        self.state = self.lg._state_dir()
        self.state.mkdir(parents=True, exist_ok=True)
        if on_trial:
            (self.state / piupdate.TRIAL).write_text('{"build": "000000000000", "from": "older"}')
        env = {"WRANGLER_STATE": str(self.state), "WRANGLER_ROOT": str(tmp_path / "opt" / "wrangler"), "PATH": "/usr/bin:/bin"}
        subprocess.run(["sh", str(SCRIPT)], env=env, check=True)  # systemd runs it before every start
        self.began = self.next_round = self.now
        self.next_round += shipped["upload_every_s"]

    def run(self, seconds, power):
        """``seconds`` of the power and upload loops, or until the Pi shuts down."""
        for _ in range(int(seconds)):
            self.now += 1
            if self.now - self.began == carlogger.GOOD_AFTER_S:
                self.lg._update_survived()
            self.lg.check_power(self.now, power)
            if self.off_at is not None:
                return
            if self.lg.kick.is_set() or self.now >= self.next_round:
                self.lg.kick.clear()
                self.lg.upload_round()
                self.next_round = self.now + self.lg.cfg["upload_every_s"]

    def drive(self, seconds):
        """A recording that works, as ``record`` leaves things."""
        self.lg.idle.clear()
        self.run(seconds, power=True)
        folder = self.lg.store.root / f"drive-{self.now:.0f}"
        folder.mkdir(parents=True)
        (folder / "log.csv").write_text("x")
        (folder / "meta.json").write_text('{"drive_id": "a"}')
        self.lg._update_works()
        self.lg.idle.set()
        self.lg.kick.set()

    @property
    def updated(self):
        return (self.src / "carlogger.py").read_text() == "new"


@pytest.mark.parametrize("on_trial", [True, False])
@pytest.mark.parametrize("key_on_s, drive_s", [(0, 0), (5, 0), (31, 0), (60, 0), (200, 0),
                                               (20, 60), (35, 60), (35, 200), (20, 1800)])
def test_every_key_off_takes_the_update_before_the_pi_shuts_down(tmp_path, monkeypatch, on_trial, key_on_s, drive_s):
    pi = Pi(tmp_path, monkeypatch, Pc(), on_trial)
    pi.run(key_on_s, power=True)
    drove = drive_s and not pi.updated  # updated before the drive: the Pi restarts first
    if drove:
        pi.drive(drive_s)
    off = pi.now
    pi.run(1200, power=False)
    assert pi.updated, pi.lg.update
    assert pi.off_at is not None and pi.off_at - off <= 200  # and it stays on no longer than before
    assert not drove or pi.pc.got   # the drive went first


def test_away_from_home_it_still_shuts_down(tmp_path, monkeypatch):
    pi = Pi(tmp_path, monkeypatch, Pc(reachable=False))
    pi.drive(600)
    off = pi.now
    pi.run(1200, power=False)
    assert pi.off_at - off <= 250 and not pi.updated


def test_the_shutdown_waits_for_an_update_under_way_but_not_for_ever(tmp_path, monkeypatch):
    pi = Pi(tmp_path, monkeypatch, Pc())
    pi.run(5, power=False)
    pi.lg._update_survived()
    began, go = threading.Event(), threading.Event()
    real = pi.pc.update_file
    pi.pc.update_file = lambda *a: (began.set(), go.wait(20), real(*a))[-1]
    pi.lg.power_lost_at = pi.lg.power_off_since = pi.now
    pi.lg.power_lost.set()
    pi.lg._off_since = pi.now
    t = threading.Thread(target=pi.lg.upload_round)
    t.start()
    assert began.wait(10)
    grace = pi.lg.cfg["grace_s"]
    assert not pi.lg.ready_to_power_off(pi.now + 5) and not pi.lg.ready_to_power_off(pi.now + grace - 1)
    assert pi.lg.ready_to_power_off(pi.now + grace)  # a download that hangs doesn't keep the Pi on
    go.set()
    t.join(10)
    assert pi.updated and pi.lg.ready_to_power_off(pi.now + 6)


def test_a_round_from_before_the_key_went_off_is_not_the_last_one(tmp_path, monkeypatch):
    pi = Pi(tmp_path, monkeypatch, Pc())
    pi.lg.upload_round()
    pi.lg.power_lost_at = pi.now + 1
    pi.lg.power_lost.set()
    assert not pi.lg.ready_to_power_off(pi.now + 2)
    pi.now += 100
    pi.lg.upload_round()
    assert pi.lg.ready_to_power_off(pi.now + 3)
