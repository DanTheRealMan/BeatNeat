"""Settings > Integrations (Plex): retry Plex reads while Plex is busy."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QFormLayout, QSpinBox

from beatneat.config import UserSettings


class PlexReadRetrySettingsGroup:
    """Build, load and read the Plex read-retry rows of the Plex settings form."""

    def __init__(self, settings: UserSettings) -> None:
        self.attempts = QSpinBox()
        self.attempts.setObjectName("plexReadRetryAttemptsSpinBox")
        self.attempts.setAccessibleName("Attempts per Plex read while Plex is busy")
        self.attempts.setRange(1, 10)
        self.attempts.setToolTip(
            "How many times in all BeatNeat sends a Plex read (tracks, albums, artists, "
            "playlists) that Plex did not answer: a timeout, a refused or reset connection, or "
            "HTTP 429/502/503/504. Plex is often briefly busy right after a batch write, while "
            "it rescans the changed files. The waits double from 2 s up to 15 s. 1 sends each "
            "read once. Changes to Plex (edits, artwork, merges, scans) are never sent twice. "
            "Default 4."
        )
        self.window = QSpinBox()
        self.window.setObjectName("plexReadRetrySecondsSpinBox")
        self.window.setAccessibleName("Plex read retry window in seconds")
        self.window.setRange(0, 900)
        self.window.setSuffix(" s")
        self.window.setToolTip(
            "The longest one operation (a sync, an audit, a batch's check) keeps retrying, from "
            "its first unanswered read; after it, every unanswered read of that operation fails "
            "at once, so a Plex that is down costs this once rather than per request. 0 never "
            "retries. Default 120 s."
        )
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow("Busy-server attempts", self.attempts)
        form.addRow("Busy-server retry window", self.window)

    def set_values(self, settings: UserSettings) -> None:
        self.attempts.setValue(settings.plex_read_retry_attempts)
        self.window.setValue(settings.plex_read_retry_seconds)

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "plex_read_retry_attempts": self.attempts.value(),
            "plex_read_retry_seconds": self.window.value(),
        }
