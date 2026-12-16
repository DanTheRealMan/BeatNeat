"""The sandbox's fake credential store (``PYTHON_KEYRING_BACKEND``; installer tests only).

It keeps entries in ``<sandbox>/keyring/sandbox-keyring.json``: the stand-in for the operating
system's credential store, so a test can see that a credential was stored through the app's own
keyring code. The secret-leak tests scan every other file of the sandbox.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError


class SandboxKeyring(KeyringBackend):
    priority = 1

    @staticmethod
    def _file() -> Path:
        root = os.environ.get("BEATNEAT_SANDBOX_ROOT") or os.environ.get(
            "MP3_CLEANER_SANDBOX_ROOT", ""
        )
        if not root:
            raise RuntimeError("sandbox keyring outside a sandbox")
        return Path(root) / "keyring" / "sandbox-keyring.json"

    def _load(self) -> dict[str, str]:
        path = self._file()
        if not path.is_file():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        return {str(key): str(value) for key, value in data.items()}

    def _save(self, entries: dict[str, str]) -> None:
        path = self._file()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(entries, sort_keys=True), encoding="utf-8")
        os.replace(temporary, path)

    def get_password(self, service: str, username: str) -> str | None:
        return self._load().get(f"{service}/{username}")

    def set_password(self, service: str, username: str, password: str) -> None:
        entries = self._load()
        entries[f"{service}/{username}"] = password
        self._save(entries)

    def delete_password(self, service: str, username: str) -> None:
        entries = self._load()
        if entries.pop(f"{service}/{username}", None) is None:
            raise PasswordDeleteError("not found")
        self._save(entries)
