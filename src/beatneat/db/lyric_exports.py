"""The offline lyrics journal records identity, never the lyrics themselves."""

from __future__ import annotations

import os
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from sqlalchemy import column, select, table, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from beatneat import platform_paths
from beatneat.db.engine import SessionFactory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.inventory_path_history import inventory_path_history
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import ReviewDecisionModel
from beatneat.domain.local_lyrics import LocalLyricsError

_ACTIVE = ("COMMITTED", "MOVED", "UNDO_ABORTED")
_ALLOWED = {
    "INTENT_RECORDED": ("STAGING", "ABORTED", "RECOVERY_REQUIRED"),
    "STAGING": ("PREPARED", "ABORTED", "RECOVERY_REQUIRED"),
    "PREPARED": ("COMMITTED", "ABORTED", "RECOVERY_REQUIRED"),
    "RECOVERY_REQUIRED": ("KEPT",),
    **{name: ("MOVED", "UNDO_INTENT") for name in _ACTIVE},
    "UNDO_INTENT": ("UNDO_PREPARED", "UNDO_ABORTED", "RECOVERY_REQUIRED"),
    "UNDO_PREPARED": ("UNDONE", "UNDO_ABORTED", "RECOVERY_REQUIRED"),
}


@dataclass(frozen=True, slots=True)
class ExportEvent:
    operation_id: str
    event_index: int
    phase: str
    owner_path: str
    owner_size: int
    owner_time: int
    owner_hash: str
    library_root: str
    backup_root: str
    target_path: str
    byte_count: int
    digest: str
    stage_path: str
    device: str | None = None
    inode: str | None = None
    modified_ns: int | None = None
    rename_id: str | None = None

    @property
    def target(self) -> Path:
        return Path(self.target_path)

    @property
    def backup(self) -> Path:
        return platform_paths.managed_path(
            Path(self.backup_root) / "exported-lyrics" / self.operation_id / "original"
        )

    @property
    def active(self) -> bool:
        return self.phase in _ACTIVE

    @property
    def content(self) -> tuple[int, str]:
        return self.byte_count, self.digest

    def matches(self, info: os.stat_result) -> bool:
        return (self.device, self.inode, self.modified_ns) == (
            str(info.st_dev),
            str(info.st_ino),
            info.st_mtime_ns,
        )


def _event(row: Any) -> ExportEvent:
    return ExportEvent(**{key: row[key] for key in ExportEvent.__dataclass_fields__})


_INSERT = text("""
    INSERT INTO lyric_export_events (
        operation_id,event_index,phase,occurred_at,owner_path,owner_size,owner_time,owner_hash,
        library_root,backup_root,target_path,byte_count,digest,stage_path,device,inode,modified_ns,rename_id
    ) VALUES (
        :operation_id,:event_index,:phase,:occurred_at,:owner_path,:owner_size,:owner_time,
        :owner_hash,:library_root,:backup_root,:target_path,:byte_count,:digest,:stage_path,:device,:inode,
        :modified_ns,:rename_id
    )
""")

_LATEST = text("""
    SELECT * FROM lyric_export_events WHERE operation_id=:op ORDER BY event_index DESC LIMIT 1
""")
_NAMED = text("""
    SELECT * FROM lyric_export_events e WHERE target_path=:target
      AND NOT EXISTS (SELECT 1 FROM lyric_export_events n WHERE
        n.operation_id=e.operation_id AND n.event_index>e.event_index)
      AND phase IN ('COMMITTED','MOVED','UNDO_ABORTED')
    ORDER BY sequence DESC
""")
_PENDING = text("""
    SELECT * FROM lyric_export_events e
    WHERE phase IN ('INTENT_RECORDED','STAGING','PREPARED','UNDO_INTENT','UNDO_PREPARED')
      AND NOT EXISTS (SELECT 1 FROM lyric_export_events n WHERE
        n.operation_id=e.operation_id AND n.event_index>e.event_index)
    ORDER BY sequence
""")


_UNRESOLVED = text("""
    SELECT * FROM lyric_export_events e WHERE phase='RECOVERY_REQUIRED'
      AND NOT EXISTS (SELECT 1 FROM lyric_export_events n WHERE
        n.operation_id=e.operation_id AND n.event_index>e.event_index)
    ORDER BY sequence LIMIT :limit
""")
_HAS_ACTIVE = text("""
    SELECT 1 FROM lyric_export_events e
    WHERE phase IN ('COMMITTED','MOVED','UNDO_ABORTED')
      AND NOT EXISTS (SELECT 1 FROM lyric_export_events n WHERE
        n.operation_id=e.operation_id AND n.event_index>e.event_index)
    LIMIT 1
""")


def active_export_targets(session: Session, songs: Sequence[Path] | None = None) -> set[str]:
    """Read the current names that named() tracks, even if the files are gone.

    Read once for the whole Library. At confirmation the target index covers both names
    of each song in the album. A MOVED event changes the target but keeps the old owner path.
    """
    events = table(
        "lyric_export_events",
        column("target_path"),
        column("operation_id"),
        column("event_index"),
        column("phase"),
    )
    later = events.alias("later")
    query = (
        select(events.c.target_path)
        .distinct()
        .where(
            events.c.phase.in_(_ACTIVE),
            ~select(later.c.event_index)
            .where(
                later.c.operation_id == events.c.operation_id,
                later.c.event_index > events.c.event_index,
            )
            .exists(),
        )
    )
    if songs is not None:
        targets = [str(song.with_suffix(ext)) for song in songs for ext in (".txt", ".lrc")]
        query = query.where(events.c.target_path.in_(targets))
    return set(session.scalars(query))


def undone_for_rename(session: Session, export_id: str, rename_id: str, path: Path) -> bool:
    """A missing file counts only after its own Undo and this exact recorded move."""
    row = session.execute(_LATEST, {"op": export_id}).mappings().first()
    if row is None or row["phase"] != "UNDONE":
        return False
    return (
        session.scalar(
            text("""
        SELECT 1 FROM lyric_export_events
        WHERE operation_id=:op AND phase='MOVED' AND rename_id=:rename AND target_path=:place
    """),
            {"op": export_id, "rename": rename_id, "place": str(path)},
        )
        is not None
    )


def record_lyric_move(
    session: Session,
    export_id: str,
    source: Path,
    target: Path,
    info: os.stat_result,
    rename_id: str,
) -> None:
    """Advance the export and the Rename receipt in the same SQLite transaction."""
    row = session.execute(_LATEST, {"op": export_id}).mappings().first()
    if row is None:
        raise LocalLyricsError("No matching lyrics export was found.")
    prior = _event(row)
    if (
        not prior.active
        or prior.target_path != str(source)
        or not prior.matches(info)
        or not target.is_relative_to(Path(prior.library_root))
    ):
        raise LocalLyricsError(f"Check the exported lyrics at {target}.")
    current = replace(
        prior,
        event_index=prior.event_index + 1,
        phase="MOVED",
        target_path=str(target),
        rename_id=rename_id,
    )
    session.execute(_INSERT, {**asdict(current), "occurred_at": time.time_ns()})


class LyricExportStore:
    def __init__(self, factory: SessionFactory) -> None:
        self.factory = factory

    def latest(self, operation_id: str) -> ExportEvent:
        with self.factory() as session:
            row = session.execute(_LATEST, {"op": operation_id}).mappings().first()
            if row is None:
                raise LocalLyricsError("No lyrics export was found for this operation.")
            return _event(row)

    def any_active(self) -> bool:
        with self.factory() as session:
            return session.scalar(_HAS_ACTIVE) is not None

    def unresolved(self, *, limit: int = 100) -> tuple[ExportEvent, ...]:
        with self.factory() as session:
            rows = session.execute(_UNRESOLVED, {"limit": limit}).mappings()
            return tuple(_event(row) for row in rows)

    def named(self, path: Path) -> tuple[ExportEvent, ...]:
        with self.factory() as session:
            return tuple(
                _event(row) for row in session.execute(_NAMED, {"target": str(path)}).mappings()
            )

    def before_apply(self, inventory_id: int, song: Path) -> tuple[tuple[ExportEvent, Path], ...]:
        """Active texts for the exact song a committed Apply moved to another name."""

        decision = ReviewDecisionModel
        history = inventory_path_history.c
        writes = FileTransactionEventStore(self.factory)
        found: list[tuple[ExportEvent, Path]] = []
        with self.factory() as session:
            if not session.scalar(_HAS_ACTIVE):
                return ()
            # Start with this record's decisions. The history index is by path, not song.
            previous = session.execute(
                select(decision.id, decision.path)
                .where(
                    decision.inventory_record_id == inventory_id,
                    decision.decision == "approved",
                    decision.path != str(song),
                )
                .order_by(decision.sequence.desc())
                .limit(20)
            )
            for decision_id, source in previous:
                target = Path(source).with_suffix(".txt")
                row = session.execute(_NAMED, {"target": str(target)}).mappings().first()
                if row is None or not session.scalar(
                    select(history.sequence)
                    .where(
                        history.normalized_path == normalize_path(source),
                        history.inventory_record_id == inventory_id,
                        history.reason == "apply",
                    )
                    .limit(1)
                ):
                    continue
                write = writes.latest_blocking_apply_for_decision(decision_id)
                if not write or write.event_type != "COMMITTED":
                    continue
                export = _event(row)
                before = {
                    "path": source,
                    "size_bytes": export.owner_size,
                    "modified_time_ns": export.owner_time,
                    "sha256_hex": export.owner_hash,
                }
                moved = write.payload.get("target")
                if (
                    isinstance(moved, str)
                    and moved != source
                    and write.payload.get("before") == before
                    and row["occurred_at"] <= write.occurred_at.timestamp() * 1e9
                    and (export.owner_path == source or export.phase == "MOVED")
                ):
                    found.append((export, Path(moved)))
        return tuple(found)

    def pending(self) -> tuple[ExportEvent, ...]:
        with self.factory() as session:
            return tuple(_event(row) for row in session.execute(_PENDING).mappings())

    def begin(self, event: ExportEvent) -> ExportEvent:
        if event.event_index != 1 or event.phase != "INTENT_RECORDED":
            raise LocalLyricsError("Start with a reviewed lyrics export.")
        return self._append(event)

    def advance(
        self,
        previous: ExportEvent,
        phase: str,
        *,
        proof: os.stat_result | None = None,
        target: Path | None = None,
        rename_id: str | None = None,
    ) -> ExportEvent:
        if (
            phase not in _ALLOWED.get(previous.phase, ())
            or (phase in ("STAGING", "PREPARED", "MOVED")) != (proof is not None)
            or (
                phase == "PREPARED"
                and proof is not None
                and (str(proof.st_dev), str(proof.st_ino)) != (previous.device, previous.inode)
            )
            or (phase == "MOVED") != (target is not None)
            or (phase == "MOVED") != (rename_id is not None)
            or self.latest(previous.operation_id) != previous
        ):
            raise LocalLyricsError("The lyrics export changed. Check the file again.")
        event = replace(
            previous,
            phase=phase,
            event_index=previous.event_index + 1,
            target_path=previous.target_path if target is None else str(target),
            rename_id=rename_id,
        )
        if proof is not None:
            event = replace(
                event,
                device=str(proof.st_dev),
                inode=str(proof.st_ino),
                modified_ns=proof.st_mtime_ns,
            )
        return self._append(event)

    def _append(self, event: ExportEvent) -> ExportEvent:
        try:
            with self.factory.begin() as session:
                session.execute(_INSERT, {**asdict(event), "occurred_at": time.time_ns()})
        except IntegrityError as error:
            raise LocalLyricsError("The lyrics export no longer matches its review.") from error
        return event
