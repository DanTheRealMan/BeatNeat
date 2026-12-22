"""Leave a single checked album where it is, without writing any of its files."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy.orm import Session

from beatneat.application.move_without_copy import MoveWithoutCopy
from beatneat.automation.writer_permit import WriterPermit
from beatneat.db import album_move_confirmations as confirmations
from beatneat.db.move_journal import MoveJournal

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_WRITER = "Only the current Library writer can leave these files where they are."
_STALE = "Preview this album move again before leaving the files where they are."
_CHECKED = "I checked these files and leave them where they are."
_KINDS = {"song": "Song", "companion": "Companion file", "folder_file": "Folder file"}
_WHERE = {
    "original": "is at its original name.",
    "destination": "is at its new name.",
    "intermediate": "is at a temporary name.",
    "both": "is at both names.",
    "neither": "was found at neither name.",
    "mismatch": "does not match the file BeatNeat moved.",
    "unreachable": "could not be checked.",
}


def _identifier(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{32}", value):
        raise ValueError("Choose one album move from Recovery attention and preview it again.")
    return value


def _inspect(
    service: AutomationService, mover: MoveWithoutCopy, operation: str
) -> tuple[int, list[dict[str, Any]], str]:
    move = MoveJournal(service.session_factory).load(operation)
    if move is None:
        raise ValueError("Unknown album move. Refresh Recovery attention.")
    if move.last.phase == "KEPT":
        raise ValueError("You already chose to leave these files where they are.")
    if move.last.phase != "RECOVERY_REQUIRED":
        raise ValueError(f"This album move does not need attention ({move.last.phase}).")
    locations = []
    for member in mover.locate(operation):
        if member.where not in _WHERE or member.kind not in _KINDS:
            raise ValueError("BeatNeat could not check every file in the album.")
        source = str(member.source)
        message = f"{_KINDS[member.kind]} {Path(source).name} {_WHERE[member.where]}"
        locations.append(
            dict(
                ordinal=member.ordinal,
                kind=member.kind,
                source=source,
                target=str(member.target),
                where=member.where,
                message=message,
            )
        )
    if not locations or sorted(row["ordinal"] for row in locations) != list(
        range(move.member_count)
    ):
        raise ValueError("BeatNeat could not check every file in the album.")
    facts = json.dumps([operation, move.plan_digest, move.last.sequence, locations], sort_keys=True)
    return move.last.sequence, locations, facts


def _permit(service: AutomationService) -> WriterPermit:
    permit = WriterPermit.admit(service)
    if permit is None or permit.holder is None:
        raise ValueError(_WRITER)
    return permit


def preview(service: AutomationService, values: dict[str, Any]) -> dict[str, Any]:
    if set(values) != {"operation_id"}:
        raise ValueError("Choose one album move from Recovery attention.")
    operation = _identifier(values["operation_id"])
    permit = _permit(service)
    sequence, locations, facts = _inspect(
        service, MoveWithoutCopy(service.session_factory), operation
    )
    with service.session_factory.begin() as session:
        if not permit.holds_in(session):
            raise ValueError(_WRITER)
        identifier = confirmations.issue(session, operation, sequence, facts, now=datetime.now(UTC))
    return dict(
        operation_id=operation,
        state="RECOVERY_REQUIRED",
        locations=locations,
        confirmation_id=identifier,
        media_changed=False,
    )


def keep(service: AutomationService, values: dict[str, Any]) -> dict[str, Any]:
    if set(values) not in (
        {"operation_id", "confirmation_id"},
        {"operation_id", "confirmation_id", "note"},
    ):
        raise ValueError(_STALE)
    operation = _identifier(values["operation_id"])
    identifier = _identifier(values["confirmation_id"])
    note = values.get("note", "")
    if not isinstance(note, str) or len(note) > 500 or "\x00" in note:
        raise ValueError("The optional note can contain up to 500 characters.")
    permit = _permit(service)
    with service.session_factory.begin() as session:
        if not permit.holds_in(session):
            raise ValueError(_WRITER)
        approval = confirmations.claim(session, operation, identifier)
    if approval is None or not approval.current(datetime.now(UTC)):
        raise ValueError(_STALE)
    mover = MoveWithoutCopy(service.session_factory)
    _, _, facts = _inspect(service, mover, operation)
    if not approval.matches(identifier, facts):
        raise ValueError("The file locations changed. Preview the album move again.")

    def guard(session: Session) -> None:
        if not permit.holds_in(session):
            raise ValueError(_WRITER)
        if not approval.current(datetime.now(UTC)):
            raise ValueError(_STALE)

    message = _CHECKED + ("\n" + note.strip() if note.strip() else "")
    result = mover.keep(operation, note=message, guard=guard)
    if result.outcome != "kept":
        raise ValueError(result.message or "The album move changed. Preview it again.")
    return dict(operation_id=operation, outcome="kept", media_changed=False)
