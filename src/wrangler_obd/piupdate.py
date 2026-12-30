"""The Pi updates its own logger from the PC, so Install on Pi is only needed for setup changes.

The PC's receiver offers its copy of the logger (``/update/manifest`` lists every
Python file with its SHA-256 and the build fingerprint, ``/update/file/<name>``
serves one). The logger checks when it is home with the PC found, no drive is
being recorded and every drive has been sent, and once more after every key off,
before the Pi shuts down (``carlogger.ready_to_power_off`` waits for it). When the PC's build differs from the one installed here:

1. Every file is downloaded into a staging folder and checked against its
   SHA-256, and the staged copy must import cleanly in a separate Python.
2. The installed folder is copied to ``/opt/wrangler/prev``, a trial marker is
   written, and the staged folder takes its place in one step, so a power cut
   never leaves the Pi without a logger.
3. The new version runs at the next start: straight away when the Pi is on
   outside power, otherwise at the next boot (never a restart on the board's
   battery during the key-off shutdown).
4. Once the new version has recorded and saved something, it clears the trial marker.
   Two recordings in a row that its own code breaks off put the previous version back.
   Until then ``pi/wrangler-update-check.sh`` (run by systemd before every start
   of the logger) counts the starts that did not last a minute, puts the
   previous version back after 3 in a row, and that build is not tried again.
   A newer build on the PC can replace one that is still on trial.

A change to the setup files (``pi/``: the install script and services) is not
applied here: the Pi reports that Install on Pi is needed. The settings file
(``/etc/wrangler-logger.json``) is never touched.
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import durable

log = logging.getLogger(__name__)

SRC = Path(__file__).resolve().parent          #: /opt/wrangler/src/wrangler_obd on the Pi
BUILD_FILE = "build.json"
TRIAL = "update-trial.json"                     #: present while a new version proves itself
TRIAL_COUNT = "update-trial.count"              #: starts in a row that didn't last a minute (kept by wrangler-update-check.sh)
ROLLED_BACK = "update-rolled-back.json"         #: written by wrangler-update-check.sh after a rollback
TRIAL_FAILED = "update-trial.failed"            #: recordings in a row that the new version's own code broke off
FAILED_RECORDINGS = 2                           #: after this many the previous version comes back
STARTS_ALLOWED = 3                              #: the same number as in wrangler-update-check.sh
GOOD_AFTER_S = 60.0
JUST_STARTED = "the last update has only just started"


def installed(src: Path | None = None) -> dict:
    try:
        return json.loads(((src or SRC) / BUILD_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _bad_builds(state_dir: Path) -> set[str]:
    """Builds that were rolled back: never tried again (a newer build on the PC is)."""
    try:
        doc = json.loads((state_dir / ROLLED_BACK).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {str(doc.get("build") or "")} - {""}


def import_check(folder: Path) -> str | None:
    """Import the staged logger in a separate Python. None when it imports, else the error."""
    env = {**os.environ, "PYTHONPATH": str(folder.parent)}
    try:
        out = subprocess.run([sys.executable, "-c", "import wrangler_obd.carlogger, wrangler_obd.live"],
                             capture_output=True, text=True, timeout=120, env=env, cwd=str(folder.parent))
    except (OSError, subprocess.SubprocessError) as exc:
        return repr(exc)
    return None if out.returncode == 0 else (out.stderr.strip().splitlines() or ["failed"])[-1][:300]


def check(uploader, state_dir: Path, src: Path | None = None, check_import=None) -> dict:
    """Update from the PC if its build differs. Returns what happened:
    ``{"state": "up to date" | "updated" | "needs Install on Pi" | "skipped" | "failed", ...}``."""
    src = src or SRC
    check_import = check_import or import_check
    have = installed(src)
    want = uploader.update_manifest()
    build = str(want.get("build") or "")
    files = want.get("files") or {}
    if not build or not files:
        return {"state": "failed", "error": "the PC sent no manifest"}
    if build == have.get("build"):
        return {"state": "up to date", "build": build}
    if build in _bad_builds(state_dir):
        return {"state": "skipped", "build": build, "why": "this build was rolled back before"}
    if (state_dir / TRIAL).exists() and (state_dir / TRIAL_COUNT).exists():
        return {"state": "skipped", "build": build, "why": JUST_STARTED}
    if want.get("pi_files") != have.get("pi_files"):
        return {"state": "needs Install on Pi", "build": build,
                "why": "the setup files changed, so the update has to go through Install on Pi"}

    root = src.parent.parent                    # /opt/wrangler
    stage = root / "stage" / src.name
    shutil.rmtree(stage.parent, ignore_errors=True)
    stage.mkdir(parents=True)
    try:
        for name, sha in sorted(files.items()):
            if "/" in name or "\\" in name or not name.endswith(".py"):
                raise ValueError(f"unexpected file name {name!r}")
            (stage / name).write_bytes(uploader.update_file(name, sha))
        info = {k: v for k, v in want.items() if k != "files"}
        (stage / BUILD_FILE).write_text(json.dumps({**info, "updated_by": "pi"}), encoding="utf-8")
        problem = check_import(stage)
        if problem:
            raise ValueError(f"the new version did not import: {problem}")
    except Exception as exc:
        shutil.rmtree(stage.parent, ignore_errors=True)
        return {"state": "failed", "build": build, "error": str(exc)}

    # From here on a power cut at any moment leaves a whole logger in place: the old one is copied to
    # ``prev`` first, the trial marker is there before the new one is, and the two folders trade
    # places in one step. (With no such step on this file system there is an instant without one.)
    prev = root / "prev"
    trial = _read_json(state_dir / TRIAL)
    before = have.get("build")
    if trial and (prev / src.name).is_dir():
        before = trial.get("from")  # the version running now never proved itself: keep the one before it
    else:
        shutil.rmtree(prev, ignore_errors=True)
        shutil.copytree(src, prev / src.name, ignore=shutil.ignore_patterns("__pycache__"))
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / TRIAL_COUNT).unlink(missing_ok=True)
    (state_dir / TRIAL_FAILED).unlink(missing_ok=True)
    durable.write_text(state_dir / TRIAL, json.dumps({"build": build, "from": before}))
    _sync_disk()
    if not _exchange(stage, src):
        old = stage.parent / "old"
        os.replace(src, old)
        os.replace(stage, src)
    _sync_disk()
    shutil.rmtree(stage.parent, ignore_errors=True)
    log.info("updated the logger from %s to %s (runs at the next start)", have.get("build"), build)
    return {"state": "updated", "build": build, "from": have.get("build")}


def _exchange(a: Path, b: Path) -> bool:
    """Swap two folders in one step (Linux ``renameat2``). False when this system can't."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        at_cwd, exchange = -100, 2
        return libc.renameat2(at_cwd, os.fsencode(a), at_cwd, os.fsencode(b), exchange) == 0
    except (AttributeError, OSError, TypeError):
        return False


def survived(state_dir: Path) -> None:
    """Called by the running logger after a minute. A version on trial that got this far has not
    failed this start, so it isn't counted; it is kept only once it has recorded (``mark_good``)."""
    if (state_dir / TRIAL).exists():
        (state_dir / TRIAL_COUNT).unlink(missing_ok=True)


def mark_good(state_dir: Path) -> bool:
    """Called by the logger once this version has recorded and saved something: it works. True if it
    was on trial.

    Running alone proves little: at home the logger only waits. A version that fails when a drive
    begins would otherwise be kept, and every drive lost."""
    trial = state_dir / TRIAL
    if not trial.exists():
        return False
    trial.unlink(missing_ok=True)
    (state_dir / TRIAL_COUNT).unlink(missing_ok=True)
    (state_dir / TRIAL_FAILED).unlink(missing_ok=True)
    log.info("the updated logger has recorded: keeping it")
    return True


def recording_failed(state_dir: Path, src: Path | None = None) -> bool:
    """Called by the logger when its own code (not the truck) broke off a recording.

    True when a version on trial has now done that twice in a row and the one before it is still
    here: the logger should quit, and ``wrangler-update-check.sh`` puts that one back at the start."""
    if not (state_dir / TRIAL).exists() or not ((src or SRC).parent.parent / "prev" / SRC.name).is_dir():
        return False
    count = state_dir / TRIAL_FAILED
    try:
        failed = int(count.read_text(encoding="utf-8")) + 1
    except (OSError, ValueError):
        failed = 1
    if failed < FAILED_RECORDINGS:
        durable.write_text(count, str(failed))
        return False
    count.unlink(missing_ok=True)
    durable.write_text(state_dir / TRIAL_COUNT, str(STARTS_ALLOWED))  # the next start is one too many
    log.warning("the updated logger can't record: going back to the version before it")
    return True


def _read_json(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def last_rollback(state_dir: Path) -> dict:
    try:
        return json.loads((state_dir / ROLLED_BACK).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _sync_disk() -> None:
    try:
        os.sync()
    except (AttributeError, OSError):
        pass
