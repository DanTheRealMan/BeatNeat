"""A local reservation survives the old writer's exit during restart."""

from __future__ import annotations

import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Final
from uuid import uuid4

UPDATE_PENDING_MESSAGE: Final = (
    "BeatNeat is being updated. Wait for the automation server to be ready, then reopen the app."
)
API_SERVER_KIND: Final = "automation API server"
MCP_SERVER_KIND: Final = "automation MCP server"

_NAME: Final = "server-restart-pending.json"
_SCHEMA: Final = "mp3-cleaner-server-restart-pending-v1"
_MAX_BYTES: Final = 1024
_IDENTIFIER = re.compile("[0-9a-f]{32}")


class UpdatePendingError(RuntimeError):
    def __init__(self) -> None:
        super().__init__(UPDATE_PENDING_MESSAGE)


@dataclass(frozen=True, slots=True)
class UpgradeReservation:
    identifier: str
    holder: str
    kind: str


class UpgradeReservationStore:
    """The server publishes before draining, and only exact owners clear it.

    The application data folder scopes the record. The caller still needs the
    ordinary writer lease before clearing an observed reservation.
    """

    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / _NAME

    def current(self) -> UpgradeReservation | None:
        """Read an exact reservation, when the complete record is available."""
        try:
            original = self.path.lstat()
        except OSError:
            return None
        if not stat.S_ISREG(original.st_mode) or original.st_size > _MAX_BYTES:
            return None
        try:
            with self.path.open("rb") as source:
                if not os.path.samestat(original, os.fstat(source.fileno())):
                    return None
                data = source.read(_MAX_BYTES + 1)
            if len(data) > _MAX_BYTES:
                return None
            document = json.loads(data)
        except (OSError, ValueError):
            return None
        if not isinstance(document, dict) or document.get("schema") != _SCHEMA:
            return None
        identifier = document.get("id")
        holder = document.get("holder")
        kind = document.get("kind")
        if (
            not isinstance(identifier, str)
            or _IDENTIFIER.fullmatch(identifier) is None
            or not isinstance(holder, str)
            or not holder
            or not isinstance(kind, str)
            or not kind
        ):
            return None
        return UpgradeReservation(identifier, holder, kind)

    def pending(self) -> bool:
        """True on a reservation, including a partial or unreadable publication."""
        try:
            self.path.lstat()
        except FileNotFoundError:
            return False
        except OSError:
            pass
        return True

    def publish(self, holder: str, *, kind: str) -> UpgradeReservation:
        reservation = UpgradeReservation(uuid4().hex, holder, kind)
        document = {"schema": _SCHEMA, "id": reservation.identifier, "holder": holder, "kind": kind}
        payload = json.dumps(document, ensure_ascii=False).encode("utf-8")
        if not holder or not kind or len(payload) > _MAX_BYTES:
            raise ValueError("The automation server could not identify its writer lease.")
        try:
            descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError as exc:
            raise UpdatePendingError() from exc
        with os.fdopen(descriptor, "wb") as output:
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
        return reservation

    def clear(self, expected: UpgradeReservation) -> bool:
        """Clear the exact record while holding the database writer lease."""
        if self.current() != expected:
            return False
        try:
            self.path.unlink()
        except OSError:
            return False
        return True


def desktop_update_pending(data_dir: Path) -> bool:
    return UpgradeReservationStore(data_dir).pending()
