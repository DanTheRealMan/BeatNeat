"""The saved settings document, read without the settings model or the ORM (0.8.64).

``application/update_schedule.saved_settings_document`` (the terminal's ``update-check``, which
opens no writer and runs no migration) reads through it, and ``db/settings_repository`` names the
settings key from here. The start-up window does not read the database (T1015c): it follows the
copy of its choices beside it until the database is open.
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from typing import Any

from beatneat.db import sqlite_library
from beatneat.db.sqlite_uri import sqlite_file_uri

USER_SETTINGS_KEY = "user-settings-v1"


def read_saved_settings_document(database_path: Path) -> dict[str, Any] | None:
    """Lightweight read for screen hints, before loading the settings model."""
    raw = saved_settings_text(database_path)
    if raw is None:
        return None
    try:
        document = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    return document if isinstance(document, dict) else None


def saved_settings_text(database_path: Path) -> str | None:
    """The saved settings document, read through a read-only SQLite connection (no writer, no
    migration); None when the database or the settings are absent or unreadable."""

    if not database_path.is_file():
        return None
    uri = sqlite_file_uri(database_path.absolute(), mode="ro")
    try:
        with contextlib.closing(sqlite_library.connect(uri, uri=True, timeout=2.0)) as connection:
            connection.execute("PRAGMA query_only=ON")
            row = connection.execute(
                "SELECT value FROM app_settings WHERE key = ?", (USER_SETTINGS_KEY,)
            ).fetchone()
    except sqlite_library.error_types():
        return None
    if row is None or not isinstance(row[0], str):
        return None
    return row[0]
