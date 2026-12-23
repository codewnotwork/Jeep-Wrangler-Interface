"""Keep the app up to date from GitHub.

The launcher calls ``check_and_update`` before it loads the rest of the app,
so a new version takes effect on the same start. It asks GitHub for the
newest commit on ``main``, and when that differs from the one installed
(recorded in ``version.json`` next to the launcher), downloads that commit's
ZIP and copies its files over the app folder. Recordings and settings live
in ``Documents/jeep-data`` and are never touched.

It needs the repository to be public (no password or token is stored on the
computer) and an internet connection. Offline, in the truck, the check gives
up after a few seconds and the installed version starts as usual.

The drive receiver does the same once a day in the background (``autoupdate.py``),
using the pieces here: ``tests_passed``, ``download``, ``apply`` with a backup, and
``restore``. A version that had to be undone is not installed again by either.

This module uses only the standard library and imports nothing else from the
package, so the launcher can load it on its own before the update.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path

REPO = "codewnotwork/Jeep-Wrangler-Interface"
BRANCH = "main"
TIMEOUT_S = 4.0
MAX_ZIP_BYTES = 20 * 1024 * 1024
#: Files that must be in a download for it to count as this app.
REQUIRED = ("Wrangler Diagnostics.pyw", "src/wrangler_obd/app.py", "src/wrangler_obd/updater.py")
VERSION_FILE = "version.json"
BAD_FILE = "update-undone.json"     #: the last version that was undone, beside the launcher
BACKUP_DIR = "previous-version"     #: what a background update replaced, to put back if it won't run
LOCK_FILE = "update.lock"
LOCK_STALE_S = 300.0                #: a lock this old was left by something that died
LOCK_WAIT_S = 30.0
USER_AGENT = "wrangler-diagnostics-updater"


class UpdateError(Exception):
    pass


def installed(app_dir: Path) -> dict:
    """The installed version: ``{"commit", "date", "message"}``, or ``{}`` if unknown."""
    try:
        return json.loads((Path(app_dir) / VERSION_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _get(url: str, accept: str = "application/vnd.github+json") -> bytes:
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        data = resp.read(MAX_ZIP_BYTES + 1)
    if len(data) > MAX_ZIP_BYTES:
        raise UpdateError("the download is larger than expected")
    return data


def latest() -> dict:
    """The newest commit on ``main``: ``{"commit", "date", "message"}``."""
    try:
        data = json.loads(_get(f"https://api.github.com/repos/{REPO}/commits/{BRANCH}"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise UpdateError("private") from exc
        raise
    return {
        "commit": data["sha"],
        "date": data["commit"]["committer"]["date"],
        "message": data["commit"]["message"].splitlines()[0][:200],
    }


def tests_passed(commit: str) -> bool | None:
    """Whether GitHub's tests passed on ``commit``: None while they are still running (or not begun)."""
    runs = json.loads(_get(f"https://api.github.com/repos/{REPO}/commits/{commit}/check-runs?per_page=100"))["check_runs"]
    if any(r.get("status") == "completed" and r.get("conclusion") not in ("success", "neutral", "skipped") for r in runs):
        return False
    if not runs or any(r.get("status") != "completed" for r in runs):
        return None
    return True


def undone(app_dir: Path) -> str:
    """The commit of the last version that was installed and had to be undone, or ""."""
    try:
        return str(json.loads((Path(app_dir) / BAD_FILE).read_text(encoding="utf-8")).get("commit") or "")
    except (OSError, ValueError, AttributeError):
        return ""


@contextlib.contextmanager
def locked(app_dir: Path):
    """One update of the folder at a time: the launcher and the receiver may both be at it."""
    path = Path(app_dir) / LOCK_FILE
    deadline = time.monotonic() + LOCK_WAIT_S
    while True:
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except FileExistsError:
            with contextlib.suppress(OSError):
                if time.time() - path.stat().st_mtime > LOCK_STALE_S:
                    path.unlink()
                    continue
            if time.monotonic() > deadline:
                raise UpdateError("another update is still running") from None
            time.sleep(0.2)
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            path.unlink()


def download(version: dict, tmp: Path) -> Path:
    """Fetch ``version``'s files into ``tmp`` and return the folder holding them."""
    blob = _get(f"https://codeload.github.com/{REPO}/zip/{version['commit']}", accept="application/zip")
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        names = zf.namelist()
        top = names[0].split("/")[0] + "/" if names else ""
        for name in names:
            # Refuse anything that would land outside the folder.
            if not name.startswith(top) or ".." in Path(name).parts or name.startswith("/"):
                raise UpdateError(f"unexpected file in the download: {name}")
        for need in REQUIRED:
            if top + need not in names:
                raise UpdateError(f"the download is missing {need}")
        zf.extractall(tmp)
    return Path(tmp) / top.rstrip("/")


def _files(src: Path) -> list[Path]:
    rels = (p.relative_to(src) for p in sorted(src.rglob("*")) if p.is_file())
    return [r for r in rels if r.parts[0] not in (".git", ".github")]


def apply(src: Path, app_dir: Path, version: dict, backup: bool = False) -> None:
    """Copy a downloaded version over ``app_dir``. With ``backup``, what it replaces is kept for ``restore``."""
    app_dir, rels = Path(app_dir), _files(src)
    if backup:
        keep = app_dir / BACKUP_DIR
        shutil.rmtree(keep, ignore_errors=True)
        had = [r for r in [*rels, Path(VERSION_FILE)] if (app_dir / r).is_file()]
        for rel in had:
            (keep / "files" / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(app_dir / rel, keep / "files" / rel)
        added = [r.as_posix() for r in [*rels, Path(VERSION_FILE)] if r not in had]
        (keep / "backup.json").write_text(json.dumps({"added": added, "replaced_by": version}), encoding="utf-8")
    for rel in rels:
        (app_dir / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src / rel, app_dir / rel)
    (app_dir / VERSION_FILE).write_text(json.dumps(version, indent=2), encoding="utf-8")


def restore(app_dir: Path, why: str = "") -> None:
    """Put back what the last ``apply(backup=True)`` replaced, and remember not to install that version again."""
    app_dir = Path(app_dir)
    keep = app_dir / BACKUP_DIR
    info = json.loads((keep / "backup.json").read_text(encoding="utf-8"))
    for rel in _files(keep / "files"):
        shutil.copyfile(keep / "files" / rel, app_dir / rel)
    for name in info["added"]:
        (app_dir / name).unlink(missing_ok=True)
    (app_dir / BAD_FILE).write_text(json.dumps({**info["replaced_by"], "why": why}, indent=2), encoding="utf-8")


def install(app_dir: Path, version: dict) -> None:
    """Download ``version``'s files and copy them over ``app_dir``."""
    with tempfile.TemporaryDirectory() as tmp:
        apply(download(version, Path(tmp)), app_dir, version)


def check_and_update(app_dir: Path, status_file: Path | None = None) -> dict:
    """Update if a newer version is out. Never raises: returns what happened.

    ``status`` is one of ``updated``, ``current``, ``offline``, ``private``,
    ``developer`` (a git checkout, left alone), ``undone`` (the newest version was
    installed before and would not run) or ``error``.
    """
    app_dir = Path(app_dir)
    have = installed(app_dir)
    result: dict = {"checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "installed": have}
    try:
        if (app_dir / ".git").exists():
            result["status"] = "developer"
        else:
            new = latest()
            result["latest"] = new
            if new["commit"] == have.get("commit"):
                result["status"] = "current"
            elif new["commit"] == undone(app_dir):
                result["status"] = "undone"
            else:
                with locked(app_dir):
                    have = result["installed"] = installed(app_dir)  # the receiver may have just done it
                    if new["commit"] == have.get("commit"):
                        result["status"] = "current"
                    else:
                        install(app_dir, new)
                        result.update(status="updated", installed=new, previous=have)
    except UpdateError as exc:
        result.update(status="private" if str(exc) == "private" else "error", error=str(exc))
    except urllib.error.HTTPError as exc:
        result.update(status="error", error=f"GitHub answered {exc.code}")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        result.update(status="offline", error=str(exc))
    except Exception as exc:  # an update problem must never stop the app from starting
        result.update(status="error", error=repr(exc))
    if status_file is not None:
        try:
            Path(status_file).parent.mkdir(parents=True, exist_ok=True)
            Path(status_file).write_text(json.dumps(result, indent=2), encoding="utf-8")
        except OSError:
            pass
    return result
