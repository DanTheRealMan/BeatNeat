"""The only credential store a test may use: entries in memory, gone when the test ends.

``tests/conftest.py`` installs one before each test and points every program a test starts at
keyring's null store, so nothing here can read or change the keys of the person at the computer.
"""

from __future__ import annotations

from collections.abc import Callable

from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError


class MemoryKeyring(KeyringBackend):
    """A credential store in memory that can also fail the way a real one does.

    ``refuse`` sees every call before it happens, as ``(action, service, name)`` with the actions
    ``get``, ``set`` and ``delete``; what it raises, the store raises. ``calls`` keeps the same
    three words of each call, never a value.
    """

    priority = 1  # type: ignore[assignment]

    def __init__(self, entries: dict[tuple[str, str], str] | None = None) -> None:
        super().__init__()
        self.entries = dict(entries or {})
        self.calls: list[tuple[str, str, str]] = []
        self.refuse: Callable[[str, str, str], None] | None = None

    def _call(self, action: str, service: str, username: str) -> None:
        self.calls.append((action, service, username))
        if self.refuse is not None:
            self.refuse(action, service, username)

    def get_password(self, service: str, username: str) -> str | None:
        self._call("get", service, username)
        return self.entries.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self._call("set", service, username)
        self.entries[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self._call("delete", service, username)
        if self.entries.pop((service, username), None) is None:
            raise PasswordDeleteError("not found")
