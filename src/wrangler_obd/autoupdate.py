"""The desktop keeps itself up to date in the background, once a day.

The drive receiver runs all day, so it does the checking (the launcher still
checks whenever an app is opened). Once a day it asks GitHub for the newest
version. When there is one:

1. GitHub's own tests must have passed on it.
2. It is downloaded next to the installed one and must import cleanly in a
   separate Python.
3. It waits until no drive is arriving and neither app is open.
4. The receiver stops listening, the files are swapped (the old ones are kept in
   ``previous-version``), and the new receiver is started. This one goes away
   only once the new one answers.
5. If it doesn't answer, the old files go back, this receiver carries on, and
   that version is not tried again.

The Pis take the new logger from this PC at their next chance, as always
(``piupdate.py``). A receiver also restarts itself when an app has updated the
files under it, so the PC never needs a restart for that.

"Update automatically" off in either app turns this off. The result of the last
check is in ``auto-update.json`` in the default car's folder, for the apps to show.
"""

from __future__ import annotations

import os
import platform
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
from pathlib import Path

# app is imported here, not when needed: by then its file may be the new version's.
from . import app, receiver, updater, vehicles

APP_DIR = Path(__file__).resolve().parents[2]   #: the folder holding the launchers

CHECK_EVERY_S = 24 * 3600.0
RETRY_S = 3600.0          #: offline, or GitHub's tests still running: ask again after this long
FIRST_LOOK_S = 120.0      #: leave the PC alone this long after the receiver starts
LOOK_EVERY_S = 30.0
QUIET_S = 120.0           #: no file from a Pi for this long: no drive is arriving
NEW_ONE_ANSWERS_S = 60.0
DOWNLOAD_TIMEOUT_S = 30.0

STATE_FILE = "auto-update.json"
APP_OPEN_FILE = "app-open"      #: touched by an open app every few seconds, in its car's folder
APP_OPEN_S = 60.0


def state_path() -> Path:
    return vehicles.data_dir(vehicles.DEFAULT) / STATE_FILE


def load_state() -> dict:
    """What the last background check did, or {}."""
    doc = receiver._read_json(state_path(), {})
    return doc if isinstance(doc, dict) else {}


def enabled() -> bool:
    """Off when "Update automatically" is off in any car's app."""
    return not any(receiver._read_json(vehicles.data_dir(key) / "settings.json", {}).get("auto_update") is False
                   for key in vehicles.VEHICLES)


def app_open() -> bool:
    for key in vehicles.VEHICLES:
        try:
            if time.time() - (vehicles.data_dir(key) / APP_OPEN_FILE).stat().st_mtime < APP_OPEN_S:
                return True
        except OSError:
            continue
    return False


def import_check(src: Path) -> str | None:
    """Import a downloaded version in a separate Python. None when it works, else the error."""
    kwargs: dict = {"creationflags": 0x08000000} if platform.system() == "Windows" else {}  # no console window
    try:
        out = subprocess.run([sys.executable, "-c", "import wrangler_obd.app, wrangler_obd.receiver"],
                             capture_output=True, text=True, timeout=120, cwd=str(src), stdin=subprocess.DEVNULL,
                             env={**os.environ, "PYTHONPATH": str(src / "src")}, **kwargs)
    except (OSError, subprocess.SubprocessError) as exc:
        return repr(exc)
    return None if out.returncode == 0 else (out.stderr.strip().splitlines() or ["failed"])[-1][:300]


class Host:
    """Runs the receiver's web server and, beside it, the daily check."""

    def __init__(self, server, udp, app_dir: Path | None = None, launch=None, serve=None) -> None:
        self.server, self.udp = server, udp
        self.app_dir = Path(app_dir or APP_DIR)
        self.launch = launch or app.launch_receiver
        self.serve = serve or receiver.serve
        self.running = updater.installed(self.app_dir).get("commit")   #: the version this process is
        self.gave_up_on: str | None = None   #: a version whose receiver did not start
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None

    # -- the server ---------------------------------------------------------------

    def run(self) -> int:
        """Serve until stopped, or until a newer receiver has taken over."""
        looker = threading.Thread(target=self._look_loop, daemon=True)
        self._listen()
        looker.start()
        try:
            while not self.stop.wait(1):
                pass
        except KeyboardInterrupt:
            pass
        self.stop.set()
        self._hang_up()
        return 0

    def _listen(self) -> None:
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def _hang_up(self) -> None:
        if self.server is None:
            return
        self.server.shutdown()
        self.server.server_close()
        if self.udp:
            try:  # wakes the thread waiting on it, which would otherwise hold the port (Linux)
                self.udp.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.udp.close()
        self.server = self.udp = None

    # -- the daily check ------------------------------------------------------------

    def _look_loop(self) -> None:
        if self.stop.wait(FIRST_LOOK_S):
            return
        updater.TIMEOUT_S = DOWNLOAD_TIMEOUT_S  # nobody is waiting for this one
        while not self.stop.is_set():
            try:
                self.look()
            except Exception as exc:  # the receiver matters more than its updates
                self._save(status="error", error=repr(exc), retry=False)
            self.stop.wait(LOOK_EVERY_S)

    def quiet(self) -> bool:
        return self.server is not None and self.server.RequestHandlerClass.garage.quiet_for(QUIET_S)

    def look(self) -> None:
        """One look: restart onto files an app has updated, or do the daily check when it is due."""
        if (self.app_dir / ".git").exists():
            return  # a developer's checkout is left alone
        have = updater.installed(self.app_dir)
        if have.get("commit") != self.running and have.get("commit") != self.gave_up_on:
            if self.quiet() and not self._locked():
                self._hand_over(have)
            return
        if not enabled() or time.time() < float(load_state().get("next_check") or 0):
            return
        if not self.quiet() or app_open():
            return
        self.check(have)

    def _locked(self) -> bool:
        return (self.app_dir / updater.LOCK_FILE).exists()

    def check(self, have: dict) -> None:
        try:
            new = updater.latest()
            if new["commit"] == have.get("commit"):
                return self._save(status="current", installed=have)
            if new["commit"] == updater.undone(self.app_dir):
                return self._save(status="undone", installed=have, latest=new)
            passed = updater.tests_passed(new["commit"])
            if not passed:
                return self._save(status="tests failed" if passed is False else "tests running",
                                  installed=have, latest=new, retry=passed is None)
            with tempfile.TemporaryDirectory() as tmp:
                src = updater.download(new, Path(tmp))
                problem = import_check(src)
                if problem:
                    return self._save(status="error", installed=have, latest=new,
                                      error=f"the new version did not load: {problem}")
                if not self.quiet() or app_open():
                    return None  # a drive began to arrive meanwhile: at the next quiet moment
                self._install(src, new, have)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            self._save(status="offline", installed=have, error=str(exc), retry=True)
        except updater.UpdateError as exc:
            self._save(status="error", installed=have, error=str(exc))

    def _install(self, src: Path, new: dict, have: dict) -> None:
        with updater.locked(self.app_dir):
            # Not listening while the files change, so a Pi can't be handed a mix of two versions.
            self._hang_up()
            try:
                updater.apply(src, self.app_dir, new, backup=True)
                problem = self._start_new()
            except Exception as exc:
                problem = repr(exc)
            if problem:
                updater.restore(self.app_dir, problem)
        if problem:
            self._save(status="undone", installed=have, latest=new, error=problem)
            self._resume()
        else:
            self._save(status="updated", installed=new, previous=have)
            self.stop.set()

    def _hand_over(self, have: dict) -> None:
        """An app updated the files: let a new receiver run them."""
        self._hang_up()
        problem = self._start_new()
        if problem:
            self.gave_up_on = have.get("commit")
            self._resume()
        else:
            self.stop.set()

    def _start_new(self) -> str | None:
        """Start a receiver on the installed files. None once it answers, else what went wrong."""
        name = secrets.token_hex(8)
        child = self.launch(name)
        token = receiver.pairing_token(receiver.default_data_dir())
        deadline = time.monotonic() + NEW_ONE_ANSWERS_S
        while time.monotonic() < deadline:
            there = receiver.answering(token)
            if there and there.get("launch") == name:
                return None
            if child.poll() is not None:
                if child.returncode == 0 and there:
                    return None  # an app started one on the same new files a moment earlier
                return f"the new receiver stopped at once (code {child.returncode})"
            time.sleep(0.5)
        child.kill()
        child.wait(10)
        return "the new receiver did not answer"

    def _resume(self) -> None:
        """Listen again with the version in memory, after a new one would not run."""
        for _ in range(20):
            try:
                self.server, self.udp = self.serve()
                return self._listen()
            except OSError:
                time.sleep(0.5)
        self.stop.set()  # something else has the port: another receiver, started by an app

    def _save(self, retry: bool = False, **what) -> None:
        now = time.time()
        receiver._write_json(state_path(), {**what, "checked_at": now,
                                            "next_check": now + (RETRY_S if retry else CHECK_EVERY_S)})
