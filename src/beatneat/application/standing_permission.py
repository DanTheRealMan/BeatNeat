"""A permission that the person gives once and that counts until it is taken back (0.9.13).

Every write needs a preview, one confirmation, a verified backup and Undo. A standing permission
only stands in for the confirmation: it names one owner (an Inbox folder) and the exact choices it
was given for. It is given by a click in the window and nowhere else: no operation, HTTP, MCP or
command line call, no profile, import or old backup can give one. Everybody may take it back.

Whoever writes asks inside the transaction whether it still counts. A run never relies on what it
read at its start.

This is the half that every owner shares. What an Inbox folder may do, and what "allows more" means
for it, is in ``application/inbox_rules``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import Any, Final, Literal, Protocol

from sqlalchemy.orm import Session

from beatneat.db.standing_permission_repository import (
    PermissionPlaceError,
    PermissionRow,
    StandingPermissionRepository,
)
from beatneat.domain.inbox import PermissionState, Wider

# The database allows these kinds only. A new kind needs a migration and its own rules.
type OwnerKind = Literal["inbox folder"]

CHANGED: Final = (
    "Something changed since you looked at this permission. Nothing was allowed. Look at it again."
)
NO_PLACE: Final = (
    "BeatNeat can't save the permission beside its database. Check that the data folder can be "
    "written, then try again."
)


@dataclass(frozen=True, slots=True)
class Owner:
    """Who holds a permission."""

    kind: OwnerKind
    key: str


class Grant(Protocol):
    """What a run holds: the number of the permission it rests on."""

    @property
    def id(self) -> int: ...


@dataclass(frozen=True, slots=True)
class PermissionLine:
    """One line of the dialog. ``key`` names it for a translation, ``text`` says it in English."""

    key: str
    text: str
    values: Mapping[str, object] = field(default_factory=lambda: MappingProxyType({}))


@dataclass(frozen=True, slots=True)
class PermissionPreview:
    """Exactly what the person allows with the click, and what never happens.

    ``confirmation_id`` works once, and only while everything it was made for is the same.
    ``new``: what the last permission didn't allow; empty for a first one. ``problem``: why no
    permission can be given now, or None.
    """

    confirmation_id: str
    may: tuple[PermissionLine, ...]
    asks: tuple[PermissionLine, ...]
    never: tuple[PermissionLine, ...]
    new: tuple[Wider, ...] = ()
    problem: str | None = None


class PermissionRefusedError(ValueError):
    """The permission can't be given, or it doesn't count any more. The text says why."""


@dataclass(frozen=True, slots=True)
class Given:
    """A permission that was given: its number and the exact choices, as they were saved."""

    id: int
    choices: Mapping[str, Any] | None
    at: datetime


def _given(row: PermissionRow | None) -> Given | None:
    if row is None:
        return None
    try:
        choices = json.loads(row.choices)
    except (ValueError, RecursionError):
        choices = None
    return Given(row.id, choices if isinstance(choices, dict) else None, row.created)


def counting(session: Session, owner: Owner) -> Given | None:
    """The permission of this owner that wasn't taken back, or None."""

    return _given(StandingPermissionRepository(session, owner.kind, owner.key).counting())


def last_given(session: Session, owner: Owner) -> Given | None:
    """The last permission the person gave, whether or not it still counts."""

    return _given(StandingPermissionRepository(session, owner.kind, owner.key).newest_given())


def state(session: Session, owner: Owner) -> PermissionState:
    """none, given, withdrawn or ended. Whether something asks is for the owner's own rules."""

    rows = StandingPermissionRepository(session, owner.kind, owner.key)
    newest = rows.newest()
    if newest is None:
        return "none"
    if newest.action != "given":
        return newest.action
    return "ended" if rows.counting() is None else "given"


def confirmation_id(
    session: Session, owner: Owner, choices: Mapping[str, Any], shown: Sequence[str] = ()
) -> str:
    """The id of one preview. It names the owner, the exact choices, every sentence the person
    read (``shown``) and how the permission stood.

    So it can't be used a second time, after a change, or for another owner.
    """

    newest = StandingPermissionRepository(session, owner.kind, owner.key).newest()
    told = [owner.kind, owner.key, 0 if newest is None else newest.id, choices, list(shown)]
    return hashlib.sha256(_text(told).encode()).hexdigest()


def give(
    session: Session,
    owner: Owner,
    choices: Mapping[str, Any],
    shown_id: str,
    shown: Sequence[str] = (),
) -> int:
    """Save the permission the person clicked. ``shown_id`` is the id of the preview they saw.

    Call it for a click in the window only, inside the write transaction that read ``choices``.
    """

    now = confirmation_id(session, owner, choices, shown)
    if not isinstance(shown_id, str) or not hmac.compare_digest(shown_id.encode(), now.encode()):
        raise PermissionRefusedError(CHANGED)
    try:
        return StandingPermissionRepository(session, owner.kind, owner.key).give(
            now, _text(choices)
        )
    except PermissionPlaceError as exc:
        raise PermissionRefusedError(NO_PLACE) from exc


def withdraw(session: Session, owner: Owner, reason: str = "") -> bool:
    """Take it back. Everybody may, and it counts for the next write."""

    return StandingPermissionRepository(session, owner.kind, owner.key).close("withdrawn", reason)


def holds(grant: Grant, owner: Owner, session: Session) -> bool:
    """Whether this very permission still counts: not taken back, and not given anew since."""

    row = StandingPermissionRepository(session, owner.kind, owner.key).counting()
    return row is not None and row.id == grant.id


def _text(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


_RUNNING: Final[ContextVar[Grant | None]] = ContextVar("beatneat_standing_permission", default=None)


@contextmanager
def running(grant: Grant) -> Iterator[None]:
    """Let the work inside act under this permission. It doesn't pass on to other threads."""

    token = _RUNNING.set(grant)
    try:
        yield
    finally:
        _RUNNING.reset(token)


def running_grant() -> Grant | None:
    """The permission that the present work acts under, if any."""

    return _RUNNING.get()


__all__ = [
    "CHANGED",
    "NO_PLACE",
    "Given",
    "Grant",
    "Owner",
    "OwnerKind",
    "PermissionLine",
    "PermissionPreview",
    "PermissionRefusedError",
    "confirmation_id",
    "counting",
    "give",
    "holds",
    "last_given",
    "running",
    "running_grant",
    "state",
    "withdraw",
]
