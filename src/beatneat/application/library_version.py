"""Explain a newer library even when no server can start to answer a local client.

The optional per-port notice can only change the words shown. It never establishes
server identity, authorizes an action or requires the icon to select a library.
"""

import json
import os
import time
from contextlib import suppress
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Final

from platformdirs import PlatformDirs

from beatneat.platform_paths import APP_AUTHOR

_FRESH_SECONDS = 15 * 60
NEWER_LIBRARY_MESSAGE: Final = (
    "This library was last used by a newer BeatNeat. Open it with that version, or go back "
    "with the backup from before the update."
)


class NewerLibraryError(RuntimeError):
    """A single readable revision beyond this program's schema. Never echo its name."""

    def __init__(self, stored: int, packaged: int) -> None:
        self.stored = stored
        self.packaged = packaged
        super().__init__(NEWER_LIBRARY_MESSAGE)


def refusal_path(port: int) -> Path:
    if not 0 < port <= 65535:
        raise ValueError("Invalid local server port.")
    # Do not create a second library folder for a user with the older data location.
    folder = PlatformDirs("BeatNeat status", APP_AUTHOR).user_cache_path
    path = folder / f"library-refusal-{port}.json"
    if any(part.is_symlink() or part.is_junction() for part in (path, *path.parents)):
        raise ValueError("The status cache is redirected.")
    return path


def _notice(stored: int, packaged: int) -> bytes:
    return json.dumps({"kind": "newer_library", "stored": stored, "packaged": packaged}).encode()


def record_refusal(port: int, refusal: NewerLibraryError | None) -> None:
    """Publish a complete notice or clear a previous one, even on another kind of failure."""
    with suppress(OSError, ValueError):
        path = refusal_path(port)
        if refusal is None:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        pending = None
        try:
            with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
                pending = Path(temporary.name)
                temporary.write(_notice(refusal.stored, refusal.packaged))
            os.replace(pending, refusal_path(port))
        finally:
            if pending is not None:
                pending.unlink(missing_ok=True)


def recent_refusal(port: int) -> NewerLibraryError | None:
    """A missing, stale, malformed or foreign notice gives no explanation."""
    from beatneat.installer.native_backup import packaged_revision
    from beatneat.installer.native_receipt import plain_file

    try:
        path = refusal_path(port)
        if not 0 <= time.time() - path.stat().st_mtime < _FRESH_SECONDS:
            return None
        raw = plain_file(path, 128)
        data = json.loads(raw)
        stored, packaged = data["stored"], data["packaged"]
        if (
            type(stored) is int
            and type(packaged) is int
            and packaged == int(packaged_revision()[:4])
            and packaged < stored <= 9999
            and raw == _notice(stored, packaged)
        ):
            return NewerLibraryError(stored, packaged)
    except (KeyError, OSError, TypeError, ValueError):
        pass
    return None
