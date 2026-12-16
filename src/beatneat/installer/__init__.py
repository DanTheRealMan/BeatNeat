"""The guided installer (0.8.36 part IN): install, update, repair, roll back and uninstall.

The guided installer runs with the standard library before BeatNeat's environment exists.
The bridge runs in an installed environment. Native backup and uninstall checks and the Qt
screens run in the packaged application. ``install.ps1`` (Windows) and ``install.sh`` (Linux, macOS)
find or offer ``uv``, get Python 3.12 through it and start :mod:`beatneat.installer.cli`.

Layout on disk (the install root, ``%LOCALAPPDATA%\\Programs\\beatneat-app`` on Windows)::

    current.txt          the pointer: line 1 the active version folder, line 2 the previous one
    install.json         the manifest: options, tool provenance, shortcuts, history
    versions/<id>/       one complete version: its source tree and its own .venv
    bin/                 small launchers that read current.txt (never a link or junction)
    logs/                one log per operation, with no secret in it
    backups/             database backups taken before an update
    journal/             the running operation's journal (a crash is rolled back from it)

User data (the database, settings and logs) stays in the platformdirs folder and is kept by
an uninstall unless its removal is chosen; music and the recovery folder are never touched.
"""

from __future__ import annotations

from typing import Final

# The manifest's schema; a newer installer reads an older manifest, never the other way round.
MANIFEST_SCHEMA: Final = 1
PRODUCT: Final = "mp3-cleaner"
DEFAULT_DOWNLOAD_RETENTION_DAYS: Final = 30
MAX_DOWNLOAD_RETENTION_DAYS: Final = 3650

__all__ = [
    "DEFAULT_DOWNLOAD_RETENTION_DAYS",
    "MANIFEST_SCHEMA",
    "MAX_DOWNLOAD_RETENTION_DAYS",
    "PRODUCT",
]
