"""The Pi updates its own logger from the PC, so Install on Pi is only needed for setup changes.

The PC's receiver offers its copy of the logger (``/update/manifest`` lists every
Python file with its SHA-256 and the build fingerprint, ``/update/file/<name>``
serves one). The logger checks when it is home with the PC found, no drive is
being recorded and every drive has been sent (normally the minutes after the
key goes off). When the PC's build differs from the one installed here:

1. Every file is downloaded into a staging folder and checked against its
   SHA-256, and the staged copy must import cleanly in a separate Python.
2. The installed folder moves to ``/opt/wrangler/prev`` and the staged one
   takes its place, with a new ``build.json``. A trial marker is left behind.
3. The new version runs at the next start: straight away when the Pi is on
   outside power, otherwise at the next boot (never a restart on the board's
   battery during the key-off shutdown).
4. After a minute of running, the new version clears the trial marker. If it
   never gets that far, ``pi/wrangler-update-check.sh`` (run by systemd before
   every start of the logger) puts the previous version back after 3 starts,
   and that build is not tried again.

A change to the setup files (``pi/``: the install script and services) is not
applied here: the Pi reports that Install on Pi is needed. The settings file
(``/etc/wrangler-logger.json``) is never touched.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

log = logging.getLogger(__name__)

SRC = Path(__file__).resolve().parent          #: /opt/wrangler/src/wrangler_obd on the Pi
BUILD_FILE = "build.json"
TRIAL = "update-trial.json"                     #: present while a new version proves itself
TRIAL_COUNT = "update-trial.count"              #: starts so far (kept by wrangler-update-check.sh)
ROLLED_BACK = "update-rolled-back.json"         #: written by wrangler-update-check.sh after a rollback
GOOD_AFTER_S = 60.0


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
    if (state_dir / TRIAL).exists():
        return {"state": "skipped", "build": build, "why": "the last update is still on trial"}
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

    prev = root / "prev"
    shutil.rmtree(prev, ignore_errors=True)
    prev.mkdir(parents=True)
    os.replace(src, prev / src.name)
    os.replace(stage, src)
    shutil.rmtree(stage.parent, ignore_errors=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / TRIAL_COUNT).unlink(missing_ok=True)
    (state_dir / TRIAL).write_text(json.dumps({"build": build, "from": have.get("build")}), encoding="utf-8")
    _sync_disk()
    log.info("updated the logger from %s to %s (runs at the next start)", have.get("build"), build)
    return {"state": "updated", "build": build, "from": have.get("build")}


def mark_good(state_dir: Path) -> bool:
    """Called by the running logger after a minute: this version works. True if it was on trial."""
    trial = state_dir / TRIAL
    if not trial.exists():
        return False
    trial.unlink(missing_ok=True)
    (state_dir / TRIAL_COUNT).unlink(missing_ok=True)
    log.info("the updated logger has run for a minute: keeping it")
    return True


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
