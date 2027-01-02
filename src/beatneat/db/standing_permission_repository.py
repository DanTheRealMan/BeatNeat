"""The permissions a person gave once: given, withdrawn, ended (migration 0210).

Rows are only ever added. The newest row of an owner says how it stands.

**A permission also has to be named in a small file beside the database.** The database alone can
go back in time: a restored backup would bring back a permission that was withdrawn since. The file
is not part of a backup, so whatever isn't named there counts as ended and the person is asked
again. The file never gives anything by itself: the row has to be there too.

The file also names itself, by the number that the file system gave it. A copy has another number
and names nothing, so a copied data folder brings no permission along: not to another computer and
not to a second library. A data folder that only gets another name keeps its permissions.

The file is changed before the database is saved. If the program stops in between, a new permission
has no row and a withdrawn one isn't named any more. Both mean: ask the person. Taking a permission
back works without the file too: the row alone ends it.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session

from beatneat.data_folders import permission_note
from beatneat.db import sqlite_library

type Action = Literal["given", "withdrawn", "ended"]

_permissions: Final = sa.table(
    "standing_permissions",
    sa.column("id", sa.Integer),
    sa.column("owner_kind", sa.Text),
    sa.column("owner_key", sa.Text),
    sa.column("action", sa.Text),
    sa.column("confirmation_id", sa.Text),
    sa.column("choices", sa.Text),
    sa.column("reason", sa.Text),
    sa.column("created", sa.Integer),
)
_SEAL_LOCK: Final = threading.Lock()
_SEAL_BYTES: Final = 262_144


@dataclass(frozen=True, slots=True)
class PermissionRow:
    id: int
    action: Action
    confirmation_id: str
    # The exact choices it was given for, as JSON. Empty for a row that ends one.
    choices: str
    reason: str
    created: datetime


class PermissionPlaceError(RuntimeError):
    """The note beside the database can't be saved, so no permission can be given."""


class StandingPermissionRepository:
    """Works inside the caller's transaction and never commits."""

    def __init__(self, session: Session, owner_kind: str, owner_key: str) -> None:
        self._session = session
        self._kind = owner_kind
        self._key = owner_key

    def newest(self) -> PermissionRow | None:
        return self._one(sa.true())

    def newest_given(self) -> PermissionRow | None:
        """The last permission that was given, whether or not it still counts."""

        return self._one(_permissions.c.action == "given")

    def counting(self) -> PermissionRow | None:
        """The permission that counts now: given, not taken back, and given in this library."""

        row = self.newest()
        if row is None or row.action != "given":
            return None
        return row if _sealed(self._session).get(str(row.id)) == row.confirmation_id else None

    def give(self, confirmation_id: str, choices: str) -> int:
        """Add a permission. Raises ``PermissionPlaceError`` when it can't be noted."""

        place = _seal_path(self._session)
        if place is None:
            raise PermissionPlaceError("This library isn't saved in a file.")
        number = self._add("given", confirmation_id=confirmation_id, choices=choices)
        _change_seal(place, name=(str(number), confirmation_id), forget=self._given_ids(number))
        return number

    def close(self, action: Literal["withdrawn", "ended"], reason: str) -> bool:
        """Take back what was given. False: there was nothing to take back."""

        place = _seal_path(self._session)
        if place is not None:
            # A full disk or a locked file must not keep a permission alive: the row ends it. The
            # note only counts when the database goes back in time. The next call cleans it.
            with suppress(PermissionPlaceError):
                _change_seal(place, name=None, forget=self._given_ids(0))
        row = self.newest()
        if row is None or row.action != "given":
            return False
        self._add(action, reason=reason)
        return True

    def _add(
        self, action: Action, *, confirmation_id: str = "", choices: str = "", reason: str = ""
    ) -> int:
        result = self._session.execute(
            sa.insert(_permissions)
            .values(
                owner_kind=self._kind,
                owner_key=self._key,
                action=action,
                confirmation_id=confirmation_id,
                choices=choices,
                reason=reason,
            )
            .returning(_permissions.c.id)
        )
        return int(result.scalar_one())

    def _given_ids(self, but: int) -> frozenset[str]:
        rows = self._session.scalars(
            sa.select(_permissions.c.id).where(
                self._mine(), _permissions.c.action == "given", _permissions.c.id != but
            )
        )
        return frozenset(str(number) for number in rows)

    def _mine(self) -> sa.ColumnElement[bool]:
        return sa.and_(
            _permissions.c.owner_kind == self._kind, _permissions.c.owner_key == self._key
        )

    def _one(self, which: sa.ColumnElement[bool]) -> PermissionRow | None:
        row = self._session.execute(
            sa.select(_permissions)
            .where(self._mine(), which)
            .order_by(_permissions.c.id.desc())
            .limit(1)
        ).first()
        if row is None:
            return None
        return PermissionRow(
            int(row.id),
            row.action,
            str(row.confirmation_id),
            str(row.choices),
            str(row.reason),
            datetime.fromtimestamp(int(row.created), UTC),
        )


def _seal_path(session: Session) -> Path | None:
    bind = session.get_bind()
    engine: Engine = bind.engine if isinstance(bind, Connection) else bind
    database = sqlite_library.file_of_database(engine.url.database)
    return None if database is None else permission_note(database)


def file_number(place: int | Path) -> list[int] | None:
    """What tells this file or folder from every other one, also from one of the same name.

    ``place``: an open file or a path. None: the drive doesn't tell, so nothing may rest on it.
    Raises ``OSError`` when it isn't there.
    """

    info = os.stat(place)
    if not info.st_ino:
        return None
    drive = info.st_dev
    if sys.platform != "win32":
        # Elsewhere the number of a device can change when the computer starts again.
        drive = os.statvfs(place).f_fsid or drive
    return [drive, info.st_ino]


def _sealed(session: Session) -> dict[str, str]:
    place = _seal_path(session)
    return {} if place is None else _read_seal(place)


def _read_seal(place: Path) -> dict[str, str]:
    """What the note names. Anything that can't be read, and any copy, names nothing."""

    try:
        with place.open("rb") as stream:
            number = file_number(stream.fileno())
            data = stream.read(_SEAL_BYTES + 1)
        document = json.loads(data) if len(data) <= _SEAL_BYTES else None
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(document, dict) or number is None or document.get("file") != number:
        return {}
    given = document.get("given")
    if not isinstance(given, dict):
        return {}
    return {
        key: value for key, value in given.items() if isinstance(key, str) and type(value) is str
    }


def _change_seal(place: Path, *, name: tuple[str, str] | None, forget: frozenset[str]) -> None:
    with _SEAL_LOCK:
        before = _read_seal(place)
        given = {key: value for key, value in before.items() if key not in forget}
        if name is not None:
            given[name[0]] = name[1]
        if given == before:
            return
        temporary = place.with_name(f".{place.name}.{uuid4().hex}.tmp")
        try:
            with temporary.open("xb") as stream:
                number = file_number(stream.fileno())
                if number is None:
                    raise OSError("This drive doesn't tell one file from another.")
                document = {"given": given, "file": number}
                stream.write(json.dumps(document, separators=(",", ":")).encode())
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, place)
        except OSError as exc:
            temporary.unlink(missing_ok=True)
            raise PermissionPlaceError(
                f"BeatNeat can't save the note about permissions in {place.parent}."
            ) from exc


__all__ = [
    "Action",
    "PermissionPlaceError",
    "PermissionRow",
    "StandingPermissionRepository",
    "file_number",
]
