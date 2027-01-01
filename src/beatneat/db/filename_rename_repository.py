"""Append-only persistence for filename-only Apply and Undo transactions."""

from __future__ import annotations

import json
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final, Literal, cast

from sqlalchemy import case, exists, func, select
from sqlalchemy.orm import Session, aliased, sessionmaker

from beatneat.db.filename_evidence import (
    UnreadableEvidenceError,
    plan_fits,
    stored,
    unpacked,
    unpacked_plan,
)
from beatneat.db.home_overview_repository import HomeOverviewRepository
from beatneat.db.models import (
    FilenamePlaylistCheckpointModel,
    FilenameRecoveryEventModel,
    FilenameRenameEventModel,
    PendingFileRecoveryModel,
)
from beatneat.db.recovery_resolution_fields import (
    MARKED_RESOLVED,
    PLAYLIST_SAVED_ELSEWHERE,
    SUPERSEDED,
)
from beatneat.domain.playlist_files import PlaylistEntryChange

if TYPE_CHECKING:
    from beatneat.application.playlist_file_transactions import WithJournal
    from beatneat.application.playlist_file_updates import PlaylistEdit
    from beatneat.application.playlists_left import PlaylistLeft

FilenameRenameKind = Literal["filename_apply", "filename_undo"]
FilenameRenameEventType = Literal[
    "INTENT_RECORDED",
    "MEMBER_COMMITTED",
    "MEMBER_RESTORED",
    "COMMITTED",
    "ROLLED_BACK",
    "RECOVERY_REQUIRED",
]
type PlaylistCheckpoint = Literal["PREPARED", "READY"]
# What one checkpoint holds at most (migration 0131). The preview looks at it first.
CHECKPOINT_LIMIT: Final = 262_144
# 0.8.67: the Applies a rename finished, in its receipt (automation/move_after_tags).
FOLLOWS_APPLY: Final = "follows_apply"
# What a recovery, or a finished Undo (0.9.10), has to say about one Rename.
REPORT: Final = -2
# From here down: what was decided about a Rename that stopped for good (0181).
FIRST_DECISION: Final = -4
# These need no person any more.
_CLOSED: Final = frozenset({SUPERSEDED, PLAYLIST_SAVED_ELSEWHERE})


@dataclass(frozen=True, slots=True)
class FilenameRenameEvent:
    sequence: int
    operation_id: str
    event_index: int
    parent_operation_id: str | None
    transaction_kind: FilenameRenameKind
    event_type: FilenameRenameEventType
    payload: dict[str, object]
    occurred_at: datetime


@dataclass(frozen=True, slots=True)
class StoppedRename:
    """A Rename no recovery can finish: its report and whether a person marked it resolved.

    ``last_step`` is its last event before the stop. The stop itself can be recorded much later:
    the first start of 0.8.67 does it for a Rename that an older version left open.
    """

    event: FilenameRenameEvent
    report: tuple[dict[str, object], ...]
    marked_resolved: bool
    last_step: int
    last_step_at: datetime


class FilenameRenameEventStore:
    """Persist a strictly ordered, immutable filename transaction journal."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def append(
        self,
        *,
        operation_id: str,
        transaction_kind: FilenameRenameKind,
        event_type: FilenameRenameEventType,
        payload: dict[str, object],
        parent_operation_id: str | None = None,
    ) -> FilenameRenameEvent:
        with self._session_factory.begin() as session:
            return self.append_in_session(
                session,
                operation_id=operation_id,
                transaction_kind=transaction_kind,
                event_type=event_type,
                payload=payload,
                parent_operation_id=parent_operation_id,
            )

    def append_in_session(
        self,
        session: Session,
        *,
        operation_id: str,
        transaction_kind: FilenameRenameKind,
        event_type: FilenameRenameEventType,
        payload: dict[str, object],
        parent_operation_id: str | None = None,
    ) -> FilenameRenameEvent:
        """Append a filename checkpoint in the caller's inventory transaction."""
        _validate_operation_id(operation_id)
        if parent_operation_id is not None:
            _validate_operation_id(parent_operation_id)
        document = stored(payload)
        previous = session.scalar(
            select(FilenameRenameEventModel)
            .where(FilenameRenameEventModel.operation_id == operation_id)
            .order_by(FilenameRenameEventModel.event_index.desc())
            .limit(1)
        )
        if previous is not None:
            if (
                previous.transaction_kind != transaction_kind
                or previous.parent_operation_id != parent_operation_id
                or previous.event_type in {"COMMITTED", "ROLLED_BACK", "RECOVERY_REQUIRED"}
            ):
                raise ValueError("Filename transaction identity or lifecycle is invalid.")
        elif event_type != "INTENT_RECORDED":
            raise ValueError("Filename transactions must begin with durable intent.")
        else:
            self._validate_parent(
                session,
                transaction_kind=transaction_kind,
                parent_operation_id=parent_operation_id,
            )
        model = FilenameRenameEventModel(
            operation_id=operation_id,
            event_index=1 if previous is None else previous.event_index + 1,
            parent_operation_id=parent_operation_id,
            transaction_kind=transaction_kind,
            event_type=event_type,
            payload_document=document,
            occurred_at=datetime.now(UTC),
        )
        if model.event_index == 1:
            from beatneat.db.full_auto_runs import link_intent

            link_intent(session, operation_id, transaction_kind, model.occurred_at)
        if event_type == "COMMITTED":
            from beatneat.db.full_auto_runs import project_move

            project_move(
                session, parent_operation_id or operation_id, undo=parent_operation_id is not None
            )
        session.add(model)
        session.flush()
        return _event(model)

    def _validate_parent(
        self,
        session: Session,
        *,
        transaction_kind: FilenameRenameKind,
        parent_operation_id: str | None,
    ) -> None:
        if transaction_kind == "filename_apply":
            if parent_operation_id is not None:
                raise ValueError("Filename Apply cannot have a parent transaction.")
            return
        if parent_operation_id is None:
            raise ValueError("Filename Undo requires a committed Apply parent.")
        parent = session.scalar(
            select(FilenameRenameEventModel)
            .where(FilenameRenameEventModel.operation_id == parent_operation_id)
            .order_by(FilenameRenameEventModel.event_index.desc())
            .limit(1)
        )
        if (
            parent is None
            or parent.transaction_kind != "filename_apply"
            or parent.event_type != "COMMITTED"
        ):
            raise ValueError("Filename Undo requires a committed Apply parent.")
        prior_undo = session.scalar(
            select(FilenameRenameEventModel).where(
                FilenameRenameEventModel.parent_operation_id == parent_operation_id,
                FilenameRenameEventModel.transaction_kind == "filename_undo",
                FilenameRenameEventModel.event_type == "COMMITTED",
            )
        )
        if prior_undo is not None:
            raise ValueError("Filename Apply has already been undone.")

    def load_transaction(self, operation_id: str) -> tuple[FilenameRenameEvent, ...]:
        _validate_operation_id(operation_id)
        with self._session_factory() as session:
            models = tuple(
                session.scalars(
                    select(FilenameRenameEventModel)
                    .where(FilenameRenameEventModel.operation_id == operation_id)
                    .order_by(FilenameRenameEventModel.event_index.asc())
                )
            )
        return tuple(_event(model) for model in models)

    def undo_heads(self, operation_id: str) -> list[str]:
        """0.9.2: the last event of every Undo of one Rename."""

        event = FilenameRenameEventModel
        with self._session_factory() as session:
            rows = session.execute(
                select(event.operation_id, event.event_type)
                .where(event.parent_operation_id == operation_id)
                .order_by(event.sequence.asc())
            )
            return list(dict(row.tuple() for row in rows).values())

    def that_followed(self, applies: Collection[str], since: datetime) -> tuple[str, ...]:
        """Committed renames, not undone, that moved files for these Applies; newest first."""

        event, undo = FilenameRenameEventModel, aliased(FilenameRenameEventModel)
        committed = aliased(FilenameRenameEventModel)
        with self._session_factory() as session:
            rows = session.execute(
                select(event.operation_id, event.payload_document)
                .where(
                    event.event_type == "INTENT_RECORDED",
                    event.transaction_kind == "filename_apply",
                    event.occurred_at >= since,
                    func.instr(event.payload_document, f'"{FOLLOWS_APPLY}":') > 0,
                    exists().where(
                        committed.operation_id == event.operation_id,
                        committed.event_type == "COMMITTED",
                    ),
                    ~exists().where(
                        undo.parent_operation_id == event.operation_id,
                        undo.event_type == "COMMITTED",
                    ),
                )
                .order_by(event.sequence.desc())
            ).all()
        wanted = set(applies)
        return tuple(
            operation
            for operation, document in rows
            if wanted.intersection(json.loads(document)[FOLLOWS_APPLY])
        )

    def shared_playlist_lines(
        self,
        operation_id: str,
        edit: PlaylistEdit,
        *,
        newest: bool = False,
        keep: WithJournal | None = None,
    ) -> tuple[PlaylistEntryChange, ...]:
        """0.9.8: the lines the other albums of the same whole-library Rename (the same sealed
        preview) have in a playlist ``operation_id`` shares with them: the entries of each
        other finished album whose edit names the same playlist as the same preview read it
        (``edit.shared_base``). 0.9.10: ``newest`` only raises, while the playlist is as a newer
        change of BeatNeat left it."""

        from beatneat.application.playlist_file_updates import PlaylistEdit
        from beatneat.db.inventory_scope import normalize_path
        from beatneat.db.newer_playlist_changes import require_newest_playlist_change

        if (newest or keep) and (events := self.load_transaction(operation_id)):
            if keep is not None:
                keep(self._session_factory, events[-1].occurred_at)
                return ()
            require_newest_playlist_change(self._session_factory, edit, events[-1].occurred_at)
        if newest or edit.shared_base is None:
            return ()
        _validate_operation_id(operation_id)
        size, sha256 = edit.shared_base
        key = normalize_path(edit.path)
        lines: list[PlaylistEntryChange] = []
        with self._session_factory() as session:
            rows = session.connection().exec_driver_sql(
                "SELECT e.payload_document FROM rename_batch_receipts mine "
                "JOIN rename_batch_receipts other ON other.preview_id=mine.preview_id "
                "AND other.operation_id IS NOT NULL AND other.operation_id<>mine.operation_id "
                "JOIN filename_rename_events e ON e.operation_id=other.operation_id "
                "AND e.transaction_kind='filename_apply' AND e.event_type='COMMITTED' "
                "WHERE mine.operation_id=?",
                (operation_id,),
            )
            for (document,) in rows:
                try:
                    plan = json.loads(unpacked_plan(json.loads(document)["plan_document"]))
                except UnreadableEvidenceError:
                    continue
                for item in plan.get("playlist_edits", ()):
                    if item.get("shared") != {"size": size, "sha256": sha256}:
                        continue
                    other = PlaylistEdit.from_document(item)
                    if normalize_path(other.path) == key:
                        lines.extend(other.entries)
        return tuple(lines)

    def append_playlist_checkpoint(
        self, event: FilenameRenameEvent, phase: PlaylistCheckpoint, evidence: dict[str, object]
    ) -> None:
        document = json.dumps(evidence, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        validate_filename_playlist_evidence(
            event.operation_id,
            event.transaction_kind,
            phase,
            event.payload.get("plan_document"),
            document,
        )
        with self._session_factory.begin() as session:
            session.add(
                FilenamePlaylistCheckpointModel(
                    operation_id=event.operation_id,
                    phase=phase,
                    filename_event_sequence=event.sequence,
                    evidence_document=document,
                )
            )

    def playlist_checkpoint(
        self, operation_id: str, phase: PlaylistCheckpoint
    ) -> dict[str, object] | None:
        _validate_operation_id(operation_id)
        with self._session_factory() as session:
            model = session.get(FilenamePlaylistCheckpointModel, (operation_id, phase))
            return None if model is None else _checkpoint_document(model.evidence_document)

    def list_incomplete(self, *, deferred_only: bool = False) -> tuple[FilenameRenameEvent, ...]:
        event = FilenameRenameEventModel
        opened = PendingFileRecoveryModel
        heads = select(opened.event_sequence).where(
            opened.family == "rename",
            opened.volume != "" if deferred_only else opened.volume == "",
        )
        with self._session_factory() as session:
            rows = session.scalars(
                select(event).where(event.sequence.in_(heads)).order_by(event.sequence)
            )
            return tuple(_event(row) for row in rows)

    def put_back_with_copies(self, *, limit: int) -> tuple[tuple[FilenameRenameEvent, str], ...]:
        """The Renames a recovery put back and whose extra copies it kept, newest first.

        Only those are read: a Rename's plan can hold 128 KB, and most rollbacks kept nothing.
        """
        event, evidence = FilenameRenameEventModel, FilenameRecoveryEventModel
        statement = (
            select(event, evidence.evidence_document)
            .join(evidence, evidence.operation_id == event.operation_id)
            .where(evidence.position == -2, event.event_type == "ROLLED_BACK")
            .order_by(event.sequence.desc())
            .limit(limit)
        )
        with self._session_factory() as session:
            return tuple((_event(row), report) for row, report in session.execute(statement))

    def stopped(self, *, limit: int) -> tuple[StoppedRename, ...]:
        """The Renames that need a person, and those a person marked as resolved, newest first.

        A Rename that a later finished change made obsolete is left out, and so is one that was
        closed because another program had saved its playlist. No path is read.
        """
        event, report = FilenameRenameEventModel, FilenameRecoveryEventModel
        decision, rows = aliased(FilenameRecoveryEventModel), aliased(FilenameRecoveryEventModel)
        last = aliased(FilenameRenameEventModel)
        newest = (
            select(func.min(rows.position))
            .where(rows.operation_id == event.operation_id, rows.position <= FIRST_DECISION)
            .correlate(event)
            .scalar_subquery()
        )
        resolution = case(
            (
                decision.phase == "RESOLVED",
                func.json_extract(decision.evidence_document, "$.items[0].resolution"),
            )
        )
        statement = (
            select(event, report.evidence_document, resolution, last)
            .join(
                last,
                (last.operation_id == event.operation_id)
                & (last.event_index == event.event_index - 1),
            )
            .outerjoin(
                report, (report.operation_id == event.operation_id) & (report.position == -2)
            )
            .outerjoin(
                decision,
                (decision.operation_id == event.operation_id) & (decision.position == newest),
            )
            .where(
                event.event_type == "RECOVERY_REQUIRED",
                func.coalesce(resolution, "").not_in(_CLOSED),
            )
            .order_by(event.sequence.desc())
            .limit(limit)
        )
        with self._session_factory() as session:
            return tuple(
                StoppedRename(
                    _event(row),
                    tuple(json.loads(document)["items"]) if document else (),
                    resolved == MARKED_RESOLVED,
                    step.sequence,
                    _utc(step.occurred_at),
                )
                for row, document, resolved, step in session.execute(statement)
            )

    def stopped_one(self, operation_id: str) -> StoppedRename | None:
        """One Rename as ``stopped`` returns it, or None when it needs no person."""
        rows = self.load_transaction(operation_id)
        if len(rows) < 2 or rows[-1].event_type != "RECOVERY_REQUIRED":
            return None
        evidence = self.recovery_evidence(operation_id)
        newest = min(evidence) if evidence else 0
        resolution = None
        if newest <= FIRST_DECISION and newest % 2 == 0:
            resolution = evidence[newest][0].get("resolution")
        if resolution in _CLOSED:
            return None
        return StoppedRename(
            rows[-1],
            tuple(evidence.get(-2, ())),
            resolution == MARKED_RESOLVED,
            rows[-2].sequence,
            rows[-2].occurred_at,
        )

    def decide(
        self,
        event: FilenameRenameEvent,
        decision: dict[str, object] | None,
        *,
        session: Session | None = None,
    ) -> None:
        """Record why a stopped Rename needs nobody any more, or (None) that it does again."""
        if session is None:
            with self._session_factory.begin() as writer:
                self.decide(event, decision, session=writer)
            return
        row = FilenameRecoveryEventModel
        newest = session.scalar(
            select(func.min(row.position)).where(
                row.operation_id == event.operation_id, row.position <= FIRST_DECISION
            )
        )
        position = FIRST_DECISION if newest is None else newest - 1
        if (position % 2 == 0) != (decision is not None):
            raise ValueError("The Rename's entry changed. Check it again.")
        items = [{**(decision or {}), "decided_at": datetime.now(UTC).isoformat()}]
        self.record_recovery(event, position, items, session=session)

    def finished_after(
        self, sequence: int, *, limit: int
    ) -> Iterator[tuple[int, str, list[dict[str, Any]]]]:
        """Each later finished Rename or Undo: its position, id and planned files, newest first."""
        event = FilenameRenameEventModel
        statement = (
            select(event.sequence, event.operation_id, event.payload_document)
            .where(event.event_type == "COMMITTED", event.sequence > sequence)
            .order_by(event.sequence.desc())
            .limit(limit)
        )
        with self._session_factory() as session:
            for position, operation_id, document in session.execute(statement).yield_per(50):
                try:
                    plan = json.loads(unpacked_plan(json.loads(document)["plan_document"]))
                except UnreadableEvidenceError:
                    continue  # It proves nothing about any file.
                yield position, operation_id, plan["members"]

    def record_recovery(
        self,
        event: FilenameRenameEvent,
        position: int,
        items: list[dict[str, object]],
        *,
        session: Session | None = None,
    ) -> None:
        """Bind a preflight, report, rollback or single step to the current journal head."""
        phase = {-3: "DEFERRED", -2: "REPORT", -1: "PREFLIGHT", 0: "ROLLBACK"}.get(position, "STEP")
        if position <= FIRST_DECISION:
            phase = "REOPENED" if position % 2 else "RESOLVED"
        if not -1000 <= position <= 4096 or (position > 0 and len(items) != 1):
            raise ValueError("Invalid filename recovery position.")
        document = json.dumps(
            {"plan_id": event.payload["plan_id"], "items": items},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
        if len(document) > 1_048_576:
            raise ValueError("Rename recovery evidence exceeds the supported size.")
        row = FilenameRecoveryEventModel(
            operation_id=event.operation_id,
            filename_event_sequence=event.sequence,
            position=position,
            phase=phase,
            evidence_document=document,
        )
        if session is None:
            with self._session_factory.begin() as writer:
                writer.add(row)
        else:
            session.add(row)
            session.flush()

    def record_playlists_left(
        self, event: FilenameRenameEvent, left: Iterable[PlaylistLeft], *, session: Session
    ) -> None:
        """0.9.10: the playlists that the Undo ``event`` leaves as they are, with its end."""

        self.record_recovery(event, REPORT, [{**each.record()} for each in left], session=session)

    def playlists_left(self, operation_id: str) -> tuple[PlaylistLeft, ...]:
        """0.9.10: those of one finished Undo."""

        from beatneat.application.playlists_left import playlists_left_from

        report = self.recovery_evidence(operation_id).get(REPORT, [])
        return playlists_left_from([each for each in report if set(each) == {"path", "code"}])

    def recovery_evidence(self, operation_id: str) -> dict[int, list[dict[str, object]]]:
        _validate_operation_id(operation_id)
        model = FilenameRecoveryEventModel
        with self._session_factory() as session:
            rows = session.execute(
                select(model.position, model.evidence_document)
                .where(model.operation_id == operation_id)
                .order_by(model.position)
            )
            return {index: json.loads(document)["items"] for index, document in rows}

    def list_incomplete_playlists(self) -> tuple[FilenameRenameEvent, ...]:
        return tuple(
            event
            for event in self.list_incomplete()
            if json.loads(str(event.payload["plan_document"])).get("playlist_edits")
        )

    def list_recent(self, *, limit: int = 100) -> tuple[FilenameRenameEvent, ...]:
        if not 1 <= limit <= 1000:
            raise ValueError("Filename transaction limit must be between 1 and 1000.")
        with self._session_factory() as session:
            models = tuple(
                session.scalars(
                    select(FilenameRenameEventModel)
                    .order_by(FilenameRenameEventModel.sequence.desc())
                    .limit(limit)
                )
            )
        return tuple(_event(model) for model in models)

    def latest_undoable_apply(self) -> FilenameRenameEvent | None:
        """The newest committed rename whose Undo has not committed.

        0.8.33: read from the newest event back, stopping at the answer
        (``undo_eligibility.newest_undoable_sequence``), instead of every event loaded whole.
        """

        with self._session_factory() as session:
            sequence = HomeOverviewRepository(session).undoable_sequence("filename")
            if sequence is None:
                return None
            chosen = session.get(FilenameRenameEventModel, sequence)
            return None if chosen is None else _event(chosen)


def _validate_operation_id(value: str) -> None:
    if len(value) != 32 or any(character not in "0123456789abcdef" for character in value):
        raise ValueError("Filename transaction ID must be 32 lowercase hexadecimal characters.")


def validate_filename_playlist_evidence(
    operation_id: object, kind: object, phase: object, plan_document: object, document: object
) -> None:
    from beatneat.application.filename_rename import FilenameRenameError, _deserialize_plan
    from beatneat.application.lyric_export_rename import ExportMove
    from beatneat.application.mutation_plan import CompanionMove
    from beatneat.application.playlist_file_transactions import playlist_swaps_from_evidence
    from beatneat.application.plex_nfo_planning import NfoFileSnapshot

    if not isinstance(operation_id, str) or not isinstance(plan_document, str):
        raise ValueError("Filename playlist evidence needs a bounded transaction and plan.")
    _validate_operation_id(operation_id)
    if kind not in ("filename_apply", "filename_undo"):
        raise ValueError("Filename playlist evidence needs an exact transaction kind.")
    try:
        if not plan_fits(plan_document):
            raise ValueError("Filename playlist evidence needs a bounded plan.")
        plan = _deserialize_plan(unpacked_plan(plan_document))
    except FilenameRenameError as exc:
        raise ValueError("Filename playlist evidence needs a canonical plan.") from exc
    evidence = _checkpoint_document(document)
    if not plan.playlist_edits:
        raise ValueError("The filename plan does not bind local playlist edits.")
    undo = kind == "filename_undo"
    if phase == "PREPARED":
        playlist_swaps_from_evidence(
            plan.playlist_edits, evidence, undo=undo, operation_id=operation_id, own_lines=True
        )
        return
    destinations = evidence.get("destinations")
    if (
        phase != "READY"
        or set(evidence) != {"destinations"}
        or not isinstance(destinations, list)
        or len(destinations) != len(plan.moves)
    ):
        raise ValueError("Exact filename playlist publication destinations are required.")
    for move, proof in zip(plan.moves, destinations, strict=True):
        if undo and isinstance(move, ExportMove) and proof == {"left_export": move.export_id}:
            continue
        if undo and isinstance(move, CompanionMove) and move.copy:
            if proof is not None:
                raise ValueError("A copied album image must be retired by filename Undo.")
            continue
        snapshot = NfoFileSnapshot.from_document(proof)
        identity = snapshot.identity
        path = move.source.path if undo else move.target_path
        if (
            str(identity.path) != str(path)
            or identity.size_bytes != move.source.size_bytes
            or identity.sha256_hex != move.source.sha256_hex
            or snapshot.device < 0
            or snapshot.inode <= 0
        ):
            raise ValueError("Playlist destination evidence differs from the exact filename move.")


def _checkpoint_document(document: object) -> dict[str, object]:
    if not isinstance(document, str) or not 2 <= len(document) <= CHECKPOINT_LIMIT:
        raise ValueError("Playlist checkpoint evidence must be bounded.")
    value = json.loads(document)
    if not isinstance(value, dict):
        raise ValueError("Playlist checkpoint evidence must be a JSON object.")
    return cast(dict[str, object], value)


def _event(model: FilenameRenameEventModel) -> FilenameRenameEvent:
    return FilenameRenameEvent(
        sequence=model.sequence,
        operation_id=model.operation_id,
        event_index=model.event_index,
        parent_operation_id=model.parent_operation_id,
        transaction_kind=cast(FilenameRenameKind, model.transaction_kind),
        event_type=cast(FilenameRenameEventType, model.event_type),
        payload=unpacked(cast(dict[str, object], json.loads(model.payload_document))),
        occurred_at=_utc(model.occurred_at),
    )


def _utc(value: datetime) -> datetime:
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(UTC)
