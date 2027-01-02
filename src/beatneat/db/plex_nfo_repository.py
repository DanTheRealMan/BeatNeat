"""Persist single-use previews and evidence for reviewed NFO files and pictures."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from time import time
from typing import Final, Literal, cast
from uuid import uuid4

from sqlalchemy import ColumnElement, column, func, select, table
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import (
    AlbumCoverFileEventModel,
    ArtistImageEventModel,
    PendingFileRecoveryModel,
    PlaylistFileEventModel,
    PlexNfoEventModel,
    _ReviewedSidecarEventColumns,
)
from beatneat.domain.playlist_files import PLAYLIST_SUFFIXES

type _SidecarModel = (
    type[PlexNfoEventModel]
    | type[ArtistImageEventModel]
    | type[AlbumCoverFileEventModel]
    | type[PlaylistFileEventModel]
)

type PlexNfoPhase = Literal[
    "PREVIEWED",
    "INTENT_RECORDED",
    "PREPARED",
    "COMMITTED",
    "ABORTED",
    "UNDO_INTENT",
    "UNDO_PREPARED",
    "UNDO_ABORTED",
    "UNDONE",
    "RECOVERY_REQUIRED",
]

PREVIEW_SECONDS: Final = 1200
_ALLOWED: Final[dict[PlexNfoPhase, frozenset[PlexNfoPhase]]] = {
    "PREVIEWED": frozenset({"INTENT_RECORDED"}),
    "INTENT_RECORDED": frozenset({"PREPARED", "ABORTED", "RECOVERY_REQUIRED"}),
    "PREPARED": frozenset({"COMMITTED", "ABORTED", "RECOVERY_REQUIRED"}),
    "COMMITTED": frozenset({"UNDO_INTENT"}),
    "UNDO_INTENT": frozenset({"UNDO_PREPARED", "UNDO_ABORTED", "RECOVERY_REQUIRED"}),
    "UNDO_PREPARED": frozenset({"UNDONE", "UNDO_ABORTED", "RECOVERY_REQUIRED"}),
    "UNDO_ABORTED": frozenset({"UNDO_INTENT"}),
}
_PENDING: Final = ("INTENT_RECORDED", "PREPARED", "UNDO_INTENT", "UNDO_PREPARED")
# 0.9.11: how a stopped change of a playlist file ends when another program saved the file. The
# database wants the closing event to say so (``OTHER_VERSION``; migration 0204).
_OTHER_VERSION_ENDS: Final[frozenset[PlexNfoPhase]] = frozenset({"ABORTED", "UNDO_ABORTED"})
OTHER_VERSION: Final = "other_version"


def playlist_target_key(path: Path) -> str:
    return "playlist:" + normalize_path(path)


def pending_playlist_target(factory: SessionFactory, paths: Iterable[Path]) -> Path | None:
    """Check the playlist file journal by target. It predates the shared pending file index."""
    targets = {
        playlist_target_key(path): path
        for path in paths
        if path.suffix.casefold() in PLAYLIST_SUFFIXES
    }
    if not targets:
        return None
    event = PlaylistFileEventModel
    later = aliased(event)
    with factory() as session:
        key = session.scalar(
            select(event.target_key)
            .where(
                event.target_key.in_(tuple(targets)),
                event.phase.in_(_PENDING),
                ~select(later.sequence)
                .where(
                    later.operation_id == event.operation_id,
                    later.event_index > event.event_index,
                )
                .exists(),
            )
            .limit(1)
        )
    return targets[key] if key is not None else None


def abandoned_playlist_stages(factory: SessionFactory) -> tuple[PlexNfoEvent, ...]:
    """Only recorded stages whose change ended without publication.

    A successful publication moved the staged file onto the destination. Its old
    name can no longer be assumed to belong to BeatNeat.
    """
    prepared = PlaylistFileEventModel
    end = aliased(prepared)
    query = (
        select(prepared)
        .join(
            end,
            (end.operation_id == prepared.operation_id)
            & (end.event_index == prepared.event_index + 1),
        )
        .where(
            end.phase.in_(("ABORTED", "UNDO_ABORTED")),
            prepared.phase.in_(("PREPARED", "UNDO_PREPARED")),
            func.json_type(prepared.plan_document, "$.purpose") == "text",
            func.json_type(end.details_document, "$.kept_stage").is_(None),
        )
    )
    # A failed write can close directly from intent. Its receipt binds the exclusive
    # writer's file number and the exact bytes it verified, including a short write.
    unfinished = (
        select(end)
        .join(
            prepared,
            (end.operation_id == prepared.operation_id)
            & (end.event_index == prepared.event_index + 1),
        )
        .where(
            prepared.phase == "INTENT_RECORDED",
            end.phase == "ABORTED",
            func.json_type(end.details_document, "$.unfinished_stage") == "object",
            func.json_type(end.details_document, "$.kept_stage").is_(None),
        )
    )
    with factory() as session:
        return tuple(
            _event(row) for statement in (query, unfinished) for row in session.scalars(statement)
        )


def playlist_file_heads(
    factory: SessionFactory,
    *,
    limit: int | None = None,
    target: Path | None = None,
    rules: bool = True,
) -> tuple[PlexNfoEvent, ...]:
    """0.9.11: the last event of each playlist file change, the newest first. Without ``limit``
    only those that stopped before they were finished: the database lets no other change of that
    file begin. ``rules`` False: without the files of saved rules. A preview alone is no change."""

    event = PlaylistFileEventModel
    later = aliased(event)
    query = select(event).where(
        event.phase != "PREVIEWED",
        ~select(later.sequence)
        .where(later.operation_id == event.operation_id, later.event_index > event.event_index)
        .exists(),
    )
    newest = select(func.max(later.sequence)).where(later.phase != "PREVIEWED")
    if target is not None:
        query = query.where(event.target_key == playlist_target_key(target))
        newest = newest.where(later.target_key == playlist_target_key(target))
    if limit is None:
        # So it is the newest event of its file, which the index finds without the documents.
        query = query.where(
            event.sequence.in_(newest.group_by(later.target_key)),
            event.phase.in_((*_PENDING, "RECOVERY_REQUIRED")),
        )
    if not rules:
        query = query.where(func.json_type(event.plan_document, "$.purpose") == "text")
    with factory() as session:
        return tuple(
            _event(cast(_ReviewedSidecarEventColumns, row))
            for row in session.scalars(query.order_by(event.sequence.desc()).limit(limit))
        )


def written_playlist_copies(factory: SessionFactory) -> tuple[PlexNfoEvent, ...]:
    """0.9.12: for each file that is a playlist's copy for another program, the last time that a
    copy was written there or taken back, the newest first."""

    event = PlaylistFileEventModel
    newest = (
        select(func.max(event.sequence))
        .where(
            event.phase.in_(("COMMITTED", "UNDONE")),
            func.json_extract(event.plan_document, "$.purpose") == "copy",
        )
        .group_by(event.target_key)
    )
    with factory() as session:
        return tuple(
            _event(cast(_ReviewedSidecarEventColumns, row))
            for row in session.scalars(
                select(event).where(event.sequence.in_(newest)).order_by(event.sequence.desc())
            )
        )


@dataclass(frozen=True, slots=True)
class PlexNfoEvent:
    sequence: int
    operation_id: str
    target_key: str
    event_index: int
    phase: PlexNfoPhase
    plan_document: str
    details: dict[str, object]
    occurred_at: int


class PlexNfoEventStore:
    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        model: _SidecarModel = PlexNfoEventModel,
        label: str = "NFO",
    ) -> None:
        self._sessions = session_factory
        self._model = model
        self._label = label

    @property
    def session_factory(self) -> SessionFactory:
        return self._sessions

    @property
    def recovery_family(self) -> str | None:
        if self._model is PlaylistFileEventModel:
            return None
        if self._model is ArtistImageEventModel:
            return "artist_image"
        if self._model is AlbumCoverFileEventModel:
            return "album_cover"
        return "plex_nfo"

    def preview(
        self,
        target_key: str,
        plan_document: str,
        *,
        operation_id: str | None = None,
        claim: Callable[[Session], None] | None = None,
    ) -> PlexNfoEvent:
        """0.9.11: ``operation_id``: the ID a change was promised before. ``claim`` uses up its
        confirmation in the same transaction."""

        identifier = uuid4().hex if operation_id is None else operation_id
        return self._insert(
            identifier, target_key, 1, "PREVIEWED", plan_document, {}, int(time()), claim
        )

    def advance(
        self, event: PlexNfoEvent, phase: PlexNfoPhase, details: dict[str, object] | None = None
    ) -> PlexNfoEvent:
        allowed = _ALLOWED.get(event.phase, frozenset())
        if self._model is PlaylistFileEventModel and event.phase == "RECOVERY_REQUIRED":
            allowed = _OTHER_VERSION_ENDS
        if phase not in allowed:
            raise ValueError(f"The {self._label} event must follow its immutable plan and phase.")
        now = int(time())
        # Only a sealed album group has a rolling clock. Its trigger checks the
        # claim or preceding result against SQLite time inside this insert.
        grouped = (
            self._model is AlbumCoverFileEventModel
            and isinstance(event.details.get("group_id"), str)
            and details is not None
            and details.get("confirmation_id") == event.details["group_id"]
        )
        if (
            phase == "INTENT_RECORDED"
            and not grouped
            and not 0 <= now - event.occurred_at < PREVIEW_SECONDS
        ):
            raise ValueError(f"Preview this {self._label} again to get a current confirmation.")
        return self._insert(
            event.operation_id,
            event.target_key,
            event.event_index + 1,
            phase,
            event.plan_document,
            details or {},
            max(now, event.occurred_at),
        )

    def transaction(self, operation_id: str) -> tuple[PlexNfoEvent, ...]:
        if re.fullmatch(r"[0-9a-f]{32}", operation_id) is None:
            raise ValueError(f"The {self._label} confirmation or receipt ID is invalid.")
        model = self._model
        with self._sessions() as session:
            return tuple(
                _event(cast(_ReviewedSidecarEventColumns, row))
                for row in session.scalars(
                    select(model)
                    .where(model.operation_id == operation_id)
                    .order_by(model.event_index)
                )
            )

    def pending(self) -> tuple[PlexNfoEvent, ...]:
        """Find open local writes only. Recovery checks the journal head again before acting."""
        model = self._model
        family = self.recovery_family
        if family is None:
            # The playlist journal predates the sidecar projection. Its own
            # heads still decide recovery, never the NFO sequence numbers.
            latest = select(func.max(model.sequence)).group_by(model.operation_id)
        else:
            latest = select(PendingFileRecoveryModel.event_sequence).where(
                PendingFileRecoveryModel.family == family,
                PendingFileRecoveryModel.volume == "",
            )
        with self._sessions() as session:
            return tuple(
                _event(cast(_ReviewedSidecarEventColumns, row))
                for row in session.scalars(
                    select(model)
                    .where(model.sequence.in_(latest), model.phase.in_(_PENDING))
                    .order_by(model.sequence)
                )
            )

    def recent_receipts(
        self,
        *,
        limit: int,
        include_interrupted: bool = False,
        separate_album_groups: bool = False,
        without_additions: bool = False,
    ) -> tuple[PlexNfoEvent, ...]:
        if not 1 <= limit <= 1000:
            raise ValueError(f"Retrieve between 1 and 1,000 {self._label} receipts.")
        model = self._model
        later = aliased(model)
        phases: tuple[str, ...] = ("COMMITTED", "UNDO_ABORTED", "UNDONE", "RECOVERY_REQUIRED")
        if include_interrupted:
            phases = (*phases, *_PENDING, "ABORTED")
        visible: list[ColumnElement[bool]] = []
        if separate_album_groups:
            from beatneat.db.models import AlbumCoverGroupMemberModel as Member

            # Keep a conflict's individual settlement and any occupied stage reachable.
            visible.append(
                (model.phase == "RECOVERY_REQUIRED")
                | (func.json_type(model.details_document, "$.kept_stage") == "text")
                | ~select(Member.position).where(Member.operation_id == model.operation_id).exists()
            )
        if without_additions:
            # 0.9.13: the file of songs added to a playlist, which have a journal of their own.
            added = table("playlist_additions", column("operation_id"))
            visible.append(
                ~select(added.c.operation_id)
                .where(added.c.operation_id == model.operation_id)
                .exists()
            )
        with self._sessions() as session:
            rows = session.scalars(
                select(model)
                .where(
                    model.phase.in_(phases)
                    | (
                        (model.phase == "ABORTED")
                        & (func.json_type(model.details_document, "$.kept_stage") == "text")
                    ),
                    ~select(later.sequence)
                    .where(
                        later.operation_id == model.operation_id,
                        later.event_index > model.event_index,
                    )
                    .exists(),
                    *visible,
                )
                .order_by(model.sequence.desc())
                .limit(limit)
            )
            return tuple(_event(cast(_ReviewedSidecarEventColumns, row)) for row in rows)

    def recent(self, *, limit: int) -> tuple[PlexNfoEvent, ...]:
        if not 1 <= limit <= 1000:
            raise ValueError(f"Retrieve between 1 and 1,000 {self._label} events.")
        model = self._model
        with self._sessions() as session:
            return tuple(
                _event(cast(_ReviewedSidecarEventColumns, row))
                for row in session.scalars(
                    select(model)
                    .where(model.phase != "PREVIEWED")
                    .order_by(model.sequence.desc())
                    .limit(limit)
                )
            )

    def _insert(
        self,
        operation_id: str,
        target_key: str,
        index: int,
        phase: PlexNfoPhase,
        plan_document: str,
        details: dict[str, object],
        occurred_at: int,
        claim: Callable[[Session], None] | None = None,
    ) -> PlexNfoEvent:
        plan = json.loads(plan_document)
        if not isinstance(plan, dict) or plan.get("target_key") != target_key:
            raise ValueError(f"The exact {self._label} preview target is invalid.")
        _validate_proof(phase, plan, details, label=self._label)
        document = json.dumps(details, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        try:
            with self._sessions.begin() as session:
                if claim is not None:
                    claim(session)
                row = self._model(
                    operation_id=operation_id,
                    target_key=target_key,
                    event_index=index,
                    phase=phase,
                    plan_document=plan_document,
                    details_document=document,
                    occurred_at=occurred_at,
                )
                session.add(row)
                session.flush()
                return _event(cast(_ReviewedSidecarEventColumns, row))
        except IntegrityError as exc:
            reason = str(exc.orig)
            if "most recent preview" in reason:
                raise ValueError(
                    f"Preview this {self._label} again to get a current confirmation."
                ) from exc
            if "already in progress" in reason:
                raise ValueError("Another operation is active for this sidecar.") from exc
            raise ValueError(
                f"The {self._label} confirmation is no longer valid for this action."
            ) from exc


def _validate_proof(
    phase: PlexNfoPhase, plan: dict[str, object], details: dict[str, object], *, label: str
) -> None:
    new_bytes = (plan.get("size_bytes"), plan.get("sha256"))
    if phase == "PREPARED" and not _exact(details.get("stage"), new_bytes):
        raise ValueError(f"{label} publication requires exact staged evidence.")
    if plan.get("kind") == "plex":
        _validate_plex_poster_proof(phase, plan, details)
    if phase != "UNDO_PREPARED":
        return
    old = plan.get("existing")
    old_identity = old.get("identity") if isinstance(old, dict) else None
    restore = details.get("restore")
    restore_valid = restore is None and "restore" in details
    if isinstance(old_identity, dict):
        restore_valid = _exact(
            restore, (old_identity.get("size_bytes"), old_identity.get("sha256_hex"))
        )
    if not _exact(details.get("safety"), new_bytes) or not restore_valid:
        raise ValueError(f"{label} Undo requires exact saved and restore evidence.")


def _validate_plex_poster_proof(
    phase: PlexNfoPhase, plan: dict[str, object], details: dict[str, object]
) -> None:
    previous = plan.get("existing")
    old = previous.get("identity") if isinstance(previous, dict) else None
    if not isinstance(old, dict):
        raise ValueError("Plex artist image publication requires the original poster.")
    original = (old.get("size_bytes"), old.get("sha256_hex"))
    if phase == "PREPARED" and not _exact(details.get("original"), original):
        raise ValueError("Plex artist image publication requires the original backup.")
    if phase not in {"COMMITTED", "UNDONE"}:
        return
    poster = details.get("poster")
    current = poster.get("identity") if isinstance(poster, dict) else None
    if not isinstance(poster, dict) or not isinstance(current, dict):
        raise ValueError("Plex artist image publication needs exact read-back evidence.")
    digest = current.get("sha256_hex")
    if phase == "COMMITTED" and (
        poster.get("pixel_sha256") != plan.get("pixel_sha256")
        or poster.get("selection_sha256")
        == cast(dict[str, object], previous).get("selection_sha256")
        or not isinstance(digest, str)
        or re.fullmatch(r"[a-f0-9]{64}", digest) is None
    ):
        raise ValueError("Plex artist image publication needs exact read-back evidence.")
    if phase == "UNDONE" and (current.get("size_bytes"), digest) != original:
        raise ValueError("Plex artist image Undo needs exact read-back evidence.")


def _exact(proof: object, size_and_digest: tuple[object, object]) -> bool:
    if (
        not isinstance(proof, dict)
        or type(proof.get("device")) is not int
        or type(proof.get("inode")) is not int
    ):
        return False
    identity = proof.get("identity")
    return (
        isinstance(identity, dict)
        and type(identity.get("modified_time_ns")) is int
        and (identity.get("size_bytes"), identity.get("sha256_hex")) == size_and_digest
    )


def _event(row: _ReviewedSidecarEventColumns) -> PlexNfoEvent:
    return PlexNfoEvent(
        row.sequence,
        row.operation_id,
        row.target_key,
        row.event_index,
        cast(PlexNfoPhase, row.phase),
        row.plan_document,
        cast(dict[str, object], json.loads(row.details_document)),
        row.occurred_at,
    )
