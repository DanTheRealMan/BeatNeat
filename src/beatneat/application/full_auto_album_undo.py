"""Journal and validate the exact completed moves in one confirmed Full Auto album."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from beatneat.application.companion_files import path_present
from beatneat.application.filename_rename import (
    FilenameRenameError,
    FilenameRenameService,
    _matches,
)
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
    receipt_from_event,
)
from beatneat.db.engine import SessionFactory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.filename_rename_repository import FilenameRenameEventStore


@dataclass(frozen=True, slots=True)
class AlbumMove:
    operation_id: str
    kind: Literal["metadata", "filename"]
    source: str
    target: str


class FullAutoAlbumMoveStore:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._factory = session_factory
        self._metadata = FileTransactionEventStore(session_factory)
        self._filename = FilenameRenameService(session_factory)
        self._filename_events = FilenameRenameEventStore(session_factory)

    def record_completed_groups(
        self,
        run_id: str,
        confirmation_id: str,
        plans: Sequence[Sequence[Mapping[str, Any]]],
        items: Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        """Publish only complete groups whose actual audio moves match the confirmed paths."""
        if not plans:
            return []
        by_source = {item["path"]: item for item in items}
        groups: list[dict[str, Any]] = []
        for plan in plans:
            moves = self._completed_moves(plan, by_source)
            if moves:
                groups.append(
                    {
                        "group_id": uuid4().hex,
                        "run_id": run_id,
                        "moves": [asdict(move) for move in moves],
                    }
                )
        if groups:
            with self._factory.begin() as session:
                session.execute(
                    text(
                        "INSERT INTO full_auto_album_moves "
                        "(group_id, run_id, confirmation_id, moves) "
                        "VALUES (:group_id, :run_id, :confirmation_id, :moves)"
                    ),
                    [
                        {
                            "group_id": group["group_id"],
                            "run_id": run_id,
                            "confirmation_id": confirmation_id,
                            "moves": json.dumps(group["moves"], separators=(",", ":")),
                        }
                        for group in groups
                    ],
                )
        return groups

    def _completed_moves(
        self, plan: Sequence[Mapping[str, Any]], by_source: Mapping[str, Mapping[str, Any]]
    ) -> list[AlbumMove]:
        moves: list[AlbumMove] = []
        kinds: tuple[Literal["filename", "metadata"], ...] = ("filename", "metadata")
        for entry in plan:
            source = str(entry["source"]["path"])
            target = str(entry["target_path"])
            item = by_source.get(source)
            if item is None or item.get("target_path") != target or "error" in item:
                return []
            for kind in kinds:
                operation_id = item.get(f"{kind}_operation_id")
                if isinstance(operation_id, str):
                    move = AlbumMove(operation_id, kind, source, target)
                    try:
                        self.move_details(move, check_files=False)
                    except (ValueError, FilenameRenameError, MetadataMutationError):
                        continue
                    moves.append(move)
                    break
            else:
                return []
        return moves

    def load(
        self, group_id: str, operation_run_id: str | None = None
    ) -> tuple[str, str, tuple[AlbumMove, ...], bool]:
        with self._factory() as session:
            record = session.execute(
                text(
                    "SELECT moves.run_id, moves.confirmation_id, moves.moves, "
                    "claims.group_id, claims.operation_run_id "
                    "FROM full_auto_album_moves AS moves "
                    "LEFT JOIN full_auto_album_undo_claims AS claims USING (group_id) "
                    "WHERE moves.group_id = :group_id"
                ),
                {"group_id": group_id},
            ).one_or_none()
        if record is None or (
            record[3] is not None and (operation_run_id is None or record[4] != operation_run_id)
        ):
            raise ValueError("Album Undo requires an unclaimed Full Auto album move.")
        run_id, confirmation_id, payload, claimed, _owner = record
        moves = tuple(AlbumMove(**value) for value in json.loads(payload))
        self._require_one_album(moves)
        return run_id, confirmation_id, moves, claimed is not None

    @staticmethod
    def _require_one_album(moves: Sequence[AlbumMove]) -> None:
        sources = [Path(move.source) for move in moves]
        targets = [Path(move.target) for move in moves]
        if (
            len(moves) < 2
            or len(set(sources)) != len(moves)
            or len(set(targets)) != len(moves)
            or len({source.parent for source in sources}) != 1
            or len({target.parent for target in targets}) != 1
            or sources[0].parent == targets[0].parent
        ):
            raise ValueError("Album Undo requires the exact complete move to one destination.")

    def claim(self, group_id: str, operation_run_id: str | None) -> None:
        """Consume the group confirmation before the first journaled file Undo."""
        try:
            with self._factory.begin() as session:
                session.execute(
                    text(
                        "INSERT INTO full_auto_album_undo_claims (group_id, operation_run_id) "
                        "VALUES (:group_id, :operation_run_id)"
                    ),
                    {"group_id": group_id, "operation_run_id": operation_run_id},
                )
        except IntegrityError as exc:
            raise ValueError("This Full Auto album Undo was already claimed.") from exc

    def is_restored(self, move: AlbumMove) -> bool:
        """Whether the corresponding file journal has a committed Undo for the move."""
        query = (
            "SELECT 1 FROM file_transaction_events WHERE parent_operation_id = :operation_id "
            "AND transaction_kind = 'file_undo' "
            "AND event_type IN ('COMMITTED','RECOVERED_COMMITTED') LIMIT 1"
            if move.kind == "metadata"
            else "SELECT 1 FROM filename_rename_events WHERE parent_operation_id = :operation_id "
            "AND transaction_kind = 'filename_undo' AND event_type = 'COMMITTED' LIMIT 1"
        )
        with self._factory() as session:
            return session.scalar(text(query), {"operation_id": move.operation_id}) is not None

    def move_details(
        self, move: AlbumMove, *, check_files: bool = True, restored: bool = False
    ) -> dict[str, Any]:
        """Bind a receipt to the recorded paths and reuse the original transaction checks."""
        if move.kind == "metadata":
            events = self._metadata.load_transaction(move.operation_id)
            if (
                not events
                or events[-1].transaction_kind != "file_apply"
                or events[-1].event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}
            ):
                raise ValueError("An album member no longer has a committed Apply receipt.")
            receipt = receipt_from_event(events[-1], verify_current_files=False)
            source, target = receipt.source_path, receipt.target_path
            identity = receipt.before
            companions = receipt.manifest.companions
            if check_files and not restored:
                MetadataMutationExecutor.require_undo_layout(
                    receipt, shared_lines=self._metadata.shared_playlist_lines
                )
        elif move.kind == "filename":
            rename_events = self._filename_events.load_transaction(move.operation_id)
            if not rename_events or rename_events[-1].transaction_kind != "filename_apply":
                raise ValueError("An album member no longer has a committed Rename receipt.")
            renamed = self._filename.committed_receipt(move.operation_id)
            if len(renamed.plan.members) != 1:
                raise ValueError("Album Undo needs one exact audio move per track.")
            member = renamed.plan.members[0]
            source, target = member.source.path, member.target_path
            identity = member.source
            companions = renamed.plan.companion_moves
            if check_files and not restored:
                self._filename.require_undo_layout(renamed)
        else:
            raise ValueError("An album member has an unknown move type.")
        if str(source) != move.source or str(target) != move.target:
            raise ValueError("An exact album move receipt changed.")
        if restored and (
            path_present(target)
            or not _matches(source, identity)
            or any(
                path_present(item.target_path) or not _matches(item.source.path, item.source)
                for item in companions
            )
        ):
            raise ValueError("An album member already restored by Undo has changed.")
        return {
            "operation_id": move.operation_id,
            "kind": move.kind,
            "source": move.target,
            "target": move.source,
            "companions": [
                {"source": str(item.target_path), "target": str(item.source.path)}
                for item in reversed(companions)
            ],
        }
