"""The only saved keys a trial process sees: made-up ones for its made-up servers.

Like keyring's null store it never reaches Windows Credential Manager. A key entered in the trial
stays in this process's memory and is gone when the trial closes.
"""

from __future__ import annotations

import json

from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError

SERVICE = "beatneat"
USER = "trial"
PLEX = "trial-plex"
ACOUSTID = "trial-acoustid"
PLEX_TOKEN = "made-up-plex-token"
JELLYFIN_KEY = "made-up-jellyfin-key"
KODI_PASSWORD = "made-up-kodi-password"
JRIVER_PASSWORD = "made-up-jriver-password"
VALUES = {
    (SERVICE, PLEX): PLEX_TOKEN,
    # The two AcoustID keys lookups ask for; no request leaves the program (``answers.py``).
    (SERVICE, ACOUSTID): "made-up-application-key",
    (SERVICE, "acoustid-user"): "made-up-user-key",
}
# A media server's key is saved under its address, which the trial may have to change.
MEDIA_SERVERS = {
    "media-jellyfin-": JELLYFIN_KEY,
    "media-kodi-": KODI_PASSWORD,
    "media-jriver-": json.dumps([USER, JRIVER_PASSWORD]),
}


def reference(name: str) -> str:
    """How a setting names one of these keys."""

    return f"keyring:{SERVICE}/{name}"


class DemoKeyring(KeyringBackend):
    """Made-up keys in memory."""

    priority = 1  # type: ignore[assignment]

    def __init__(self) -> None:
        super().__init__()
        self._entries: dict[tuple[str, str], str | None] = dict(VALUES)

    def get_password(self, service: str, username: str) -> str | None:
        if (service, username) in self._entries:
            return self._entries[service, username]
        if service == SERVICE:
            for start, value in MEDIA_SERVERS.items():
                if username.startswith(start):
                    return value
        return None

    def set_password(self, service: str, username: str, password: str) -> None:
        self._entries[service, username] = password

    def delete_password(self, service: str, username: str) -> None:
        if self.get_password(service, username) is None:
            raise PasswordDeleteError("There is no such key.")
        self._entries[service, username] = None
