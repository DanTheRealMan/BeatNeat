"""Single-use selections over exact, append-only album picture events."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from time import time
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from beatneat.db.engine import SessionFactory
from beatneat.db.models import AlbumCoverFileEventModel as File
from beatneat.db.models import AlbumCoverGroupEventModel as Event
from beatneat.db.models import AlbumCoverGroupMemberModel as Member
from beatneat.db.plex_nfo_repository import PREVIEW_SECONDS, PlexNfoEvent, _event

_AGAIN = "Review the album picture selection again. It changed, expired or was already used."


@dataclass(frozen=True, slots=True)
class Selection:
    group_id: str
    confirmation_id: str
    occurred_at: int
    files: tuple[PlexNfoEvent, ...]

    @property
    def undo(self) -> bool:
        return self.group_id != self.confirmation_id

    def require_current(self) -> None:
        if not 0 <= int(time()) - self.occurred_at < PREVIEW_SECONDS:
            raise ValueError(_AGAIN)


def _append(session: Session, selection: Selection, phase: str) -> int:
    stamp = selection.occurred_at if phase == "PREVIEWED" else int(time())
    session.add(
        Event(
            confirmation_id=selection.confirmation_id,
            group_id=selection.group_id,
            phase=phase,
            total=len(selection.files),
            occurred_at=stamp,
        )
    )
    session.flush()
    return stamp


def _reserve(session: Session, selection: Selection) -> None:
    # A sequence foreign key binds the full immutable plan and proof, including the
    # exact event index of an earlier failed Undo. No second copy of those bytes.
    if not selection.files or len({f.target_key for f in selection.files}) != len(selection.files):
        raise ValueError("Choose distinct album folders.")
    for position, file in enumerate(selection.files, 1):
        session.add(
            Member(
                confirmation_id=selection.confirmation_id,
                position=position,
                operation_id=file.operation_id,
                target_key=file.target_key,
                head_sequence=file.sequence,
            )
        )
    session.flush()
    _append(session, selection, "PREVIEWED")


def _id(value: str) -> None:
    if re.fullmatch(r"[0-9a-f]{32}", value) is None:
        raise ValueError(_AGAIN)


def _members(session: Session, confirmation: str, *, latest: bool) -> tuple[PlexNfoEvent, ...]:
    head = aliased(File)
    sequence = (
        select(head.sequence)
        .where(head.operation_id == Member.operation_id)
        .order_by(head.event_index.desc())
        .limit(1)
        .correlate(Member)
        .scalar_subquery()
        if latest
        else Member.head_sequence
    )
    rows = session.scalars(
        select(File)
        .select_from(Member)
        .join(File, File.sequence == sequence)
        .where(
            Member.confirmation_id == confirmation,
            File.operation_id == Member.operation_id,
            File.target_key == Member.target_key,
        )
        .order_by(Member.position)
    )
    return tuple(_event(row) for row in rows)


class AlbumCoverGroups:
    def __init__(self, factory: SessionFactory) -> None:
        self._factory = factory

    def recent(self, limit: int) -> dict[str, list[PlexNfoEvent]]:
        """Page by claimed selections, then load every child head in a single read."""
        groups = (
            select(Event.group_id)
            .join(Member, Member.confirmation_id == Event.group_id)
            .join(File, File.operation_id == Member.operation_id)
            .where(Event.confirmation_id == Event.group_id, Event.phase == "CLAIMED")
            .group_by(Event.group_id)
            .order_by(func.max(File.sequence).desc())
            .limit(limit)
        )
        head = aliased(File)
        heads = (
            select(Member.confirmation_id, File)
            .join(File, File.operation_id == Member.operation_id)
            .where(
                Member.confirmation_id.in_(groups),
                ~select(head.sequence)
                .where(head.operation_id == File.operation_id, head.event_index > File.event_index)
                .exists(),
            )
            .order_by(Member.confirmation_id, Member.position)
        )
        result: dict[str, list[PlexNfoEvent]] = {}
        with self._factory() as session:
            for group, row in session.execute(heads):
                result.setdefault(group, []).append(_event(row))
        return result

    def history(self, group: str) -> list[PlexNfoEvent]:
        _id(group)
        with self._factory() as session:
            return [
                _event(row)
                for row in session.scalars(
                    select(File)
                    .join(Member, File.operation_id == Member.operation_id)
                    .where(Member.confirmation_id == group)
                    .order_by(Member.position, File.event_index)
                )
            ]

    def preview(self, plans: list[tuple[str, str]]) -> Selection:
        """Save every child and the sealed membership in one transaction or none."""
        group = uuid4().hex
        now = int(time())
        children = [
            File(
                operation_id=uuid4().hex,
                target_key=key,
                event_index=1,
                phase="PREVIEWED",
                plan_document=document,
                details_document=json.dumps(
                    {"group_id": group, "position": position, "total": len(plans)}
                ),
                occurred_at=now,
            )
            for position, (key, document) in enumerate(plans, 1)
        ]
        try:
            with self._factory.begin() as session:
                session.add_all(children)
                session.flush()
                selection = Selection(group, group, now, tuple(_event(file) for file in children))
                _reserve(session, selection)
                return selection
        except IntegrityError as error:
            raise ValueError(_AGAIN) from error

    def preview_undo(self, group: str, files: list[PlexNfoEvent]) -> Selection:
        _id(group)
        selection = Selection(group, uuid4().hex, int(time()), tuple(files))
        try:
            with self._factory.begin() as session:
                _reserve(session, selection)
        except IntegrityError as error:
            raise ValueError(_AGAIN) from error
        return selection

    def heads(self, group: str) -> tuple[PlexNfoEvent, ...]:
        """Read all members even when the selection exceeds one Activity page."""
        _id(group)
        with self._factory() as session:
            count = session.scalar(
                select(Event.total).where(
                    Event.confirmation_id == group,
                    Event.group_id == group,
                    Event.phase == "CLAIMED",
                )
            )
            files = _members(session, group, latest=True)
            if count is None or len(files) != count:
                raise ValueError("Select a saved picture group in Activity.")
            return files

    def claim(self, confirmation: str, *, undo: bool) -> Selection:
        _id(confirmation)
        try:
            with self._factory.begin() as session:
                preview = session.scalar(
                    select(Event)
                    .where(Event.confirmation_id == confirmation)
                    .order_by(Event.sequence.desc())
                    .limit(1)
                )
                if preview is None or preview.phase != "PREVIEWED":
                    raise ValueError(_AGAIN)
                selection = Selection(
                    preview.group_id,
                    confirmation,
                    preview.occurred_at,
                    _members(session, confirmation, latest=False),
                )
                if selection.undo != undo or len(selection.files) != preview.total:
                    raise ValueError(_AGAIN)
                selection.require_current()
                claimed = _append(session, selection, "CLAIMED")
                return replace(selection, occurred_at=claimed)
        except IntegrityError as error:
            raise ValueError(_AGAIN) from error

    def finish(self, selection: Selection, *, complete: bool) -> None:
        with self._factory.begin() as session:
            _append(session, selection, "FINISHED" if complete else "STOPPED")

    def require_latest_write(self, file: PlexNfoEvent) -> None:
        with self._factory() as session:
            later = session.scalar(
                select(File.sequence)
                .where(
                    File.target_key == file.target_key,
                    File.sequence > file.sequence,
                    File.phase.in_(("INTENT_RECORDED", "UNDO_INTENT")),
                )
                .limit(1)
            )
            if later is not None:
                raise ValueError("Another write or Undo has started in this album folder.")
