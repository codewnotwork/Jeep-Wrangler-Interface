"""Files that survive the power going away right after they are written (the in-car Pi).

Closing a file only hands it to the system, which may write it seconds later. A power cut in
between leaves an empty or half-written file."""

from __future__ import annotations

import os
from pathlib import Path


def sync_dir(path: Path) -> None:
    """Force a folder's own list of files onto the disk. Does nothing where that isn't possible (Windows)."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def sync_files(folder: Path) -> None:
    """Force every file in ``folder`` onto the disk."""
    for path in Path(folder).iterdir():
        if path.is_file():
            try:
                with open(path, "rb+") as fh:
                    os.fsync(fh.fileno())
            except OSError:
                pass  # one that can't be opened doesn't stop the others
    sync_dir(folder)


def write_text(path: Path, text: str, mode: int | None = None) -> None:
    """Write ``path`` so that after a power cut it holds either all of ``text`` or what it held before."""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        if mode is not None:
            os.chmod(tmp, mode)
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    sync_dir(path.parent)
