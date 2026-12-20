"""Carry an exported text companion only while the journal and the file agree."""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from beatneat.application import exact_files
from beatneat.application.companion_files import (
    CompanionFileError,
    path_present,
    same_stem_media,
    track_companion_moves,
)
from beatneat.application.metadata_mutation import MetadataMutationError, capture_file_identity
from beatneat.application.mutation_plan import CompanionMove, PathIdentity
from beatneat.application.sidecar_streams import require_safe_streams
from beatneat.db.engine import SessionFactory
from beatneat.db.lyric_exports import (
    ExportEvent,
    LyricExportStore,
    record_lyric_move,
    undone_for_rename,
)
from beatneat.domain.local_lyrics import LocalLyricsError


@dataclass(frozen=True, slots=True, kw_only=True)
class ExportMove(CompanionMove):
    export_id: str
    device: str
    inode: str

    def __post_init__(self) -> None:
        if (
            self.shared_folder
            or self.copy
            or self.source.path.suffix not in (".txt", ".lrc")
            or self.source.path.suffix != self.target_path.suffix
            or re.fullmatch("[a-f0-9]{32}", self.export_id) is None
            or re.fullmatch("[0-9]{1,40}", self.device) is None
            or re.fullmatch("[1-9][0-9]{0,39}", self.inode) is None
        ):
            raise ValueError("A lyrics file needs its original export and file identity.")

    def reverse(self) -> ExportMove:
        return replace(
            self, source=replace(self.source, path=self.target_path), target_path=self.source.path
        )

    def check(self, path: Path) -> os.stat_result:
        info = path.lstat()
        if (
            (str(info.st_dev), str(info.st_ino)) != (self.device, self.inode)
            or info.st_nlink != 1
            or info.st_mtime_ns != self.source.modified_time_ns
            or capture_file_identity(path) != replace(self.source, path=path)
        ):
            raise exact_files.Changed(f"Check {path}. The exported lyrics changed.")
        require_safe_streams(path)
        return info


def move_exported_lyrics(move: ExportMove) -> None:
    # Rename already made its own verified backup. Keep the file number across the
    # no-replace move, including rollback. Never claim an identical replacement.
    info = move.check(move.source.path)
    exact_files.move(
        move.source.path, move.target_path, move.source, approved=info, require_object=True
    )
    move.check(move.target_path)


def _owned(store: LyricExportStore, path: Path) -> ExportEvent | None:
    # Never open an arbitrary .txt file. First require a current receipt at this path.
    from beatneat.application.lyric_exports import _verify

    for event in store.named(path):
        try:
            _verify(event, path)
        except (OSError, MetadataMutationError, CompanionFileError, LocalLyricsError):
            continue
        return event
    return None


def export_lookup(factory: SessionFactory) -> Callable[[], LyricExportStore | None]:
    """Check once per plan, only when a possible export is present. Old exports still count."""

    @cache
    def lookup() -> LyricExportStore | None:
        store = LyricExportStore(factory)
        return store if store.any_active() else None

    return lookup


def rename_companions(
    lookup: Callable[[], LyricExportStore | None],
    source: Path,
    target: Path,
    source_siblings: Sequence[Path],
    target_siblings: Sequence[Path],
    *,
    library_root: Path,
    notes: list[str],
) -> tuple[CompanionMove, ...]:
    if os.path.normcase(str(source.with_suffix(""))) == os.path.normcase(
        str(target.with_suffix(""))
    ):
        return track_companion_moves(source, target, source_siblings, target_siblings)

    owned: list[CompanionMove] = []
    siblings = source_siblings
    for suffix in (".lrc", ".txt"):
        path = source.with_suffix(suffix)
        if path not in source_siblings:
            continue
        store = lookup()
        if store is None:
            break
        event = _owned(store, path)
        if event is None:
            if suffix == ".txt" and store.named(path):
                notes.append(f"{path} stays behind because the exported text changed.")
            # A foreign or edited .lrc follows the ordinary companion rules.
            continue
        if suffix == ".lrc":
            siblings = tuple(item for item in source_siblings if item != path)
        place = target.with_suffix(suffix)
        if library_root != Path(event.library_root) or not place.is_relative_to(library_root):
            notes.append(f"{path} stays behind because the music folder changed since the export.")
        elif same_stem_media(source_siblings, source) or same_stem_media(target_siblings, target):
            notes.append(f"{path} stays behind because another song uses the same name.")
        elif path_present(place):
            notes.append(f"{path} stays behind because another file already uses {place}.")
        else:
            owned.append(_bound(capture_file_identity(path), place, event))
    moves = track_companion_moves(source, target, siblings, target_siblings)
    return (*moves, *owned)


def _bound(identity: PathIdentity, target: Path, event: ExportEvent) -> ExportMove:
    move = ExportMove(
        identity,
        target,
        export_id=event.operation_id,
        device=str(event.device),
        inode=str(event.inode),
    )
    if (
        not event.matches(move.check(identity.path))
        or (identity.size_bytes, identity.sha256_hex) != event.content
        or not target.is_relative_to(Path(event.library_root))
    ):
        raise CompanionFileError(f"Check the exported lyrics at {identity.path}.")
    return move


def restored_companion(source: PathIdentity, data: dict[str, Any]) -> CompanionMove:
    target = Path(data["target_path"])
    shared = data.get("shared_folder", False)
    copy = data.get("copy", False)
    if "lyrics_export" not in data:
        return CompanionMove(source, target, shared_folder=shared, copy=copy)
    return ExportMove(
        source,
        target,
        shared_folder=shared,
        copy=copy,
        export_id=data["lyrics_export"],
        device=data["device"],
        inode=data["inode"],
    )


def retired_exports(
    session: Session, moves: Sequence[CompanionMove], parent_id: str | None
) -> frozenset[str]:
    if not parent_id:
        return frozenset()
    gone = set()
    for move in moves:
        if isinstance(move, ExportMove) and undone_for_rename(
            session, move.export_id, parent_id, move.target_path
        ):
            for path in (move.source.path, move.target_path):
                if path_present(path):
                    raise CompanionFileError(f"Undo would affect another file at {path}.")
            gone.add(move.export_id)
    return frozenset(gone)


def changed_exports(
    factory: SessionFactory, moves: Sequence[CompanionMove], parent_id: str
) -> dict[str, str]:
    """Only a receipt for this exact export can let a song return on its own."""
    left: dict[str, str] = {}
    with factory() as session:
        undone = retired_exports(session, moves, parent_id)
    for item in moves:
        if not isinstance(item, ExportMove) or item.export_id in undone:
            continue
        event = LyricExportStore(factory).latest(item.export_id)
        disputed = event.phase in {"RECOVERY_REQUIRED", "KEPT"}
        if (
            (not event.active and not disputed)
            or event.target != item.target_path
            or (event.device, event.inode) != (item.device, item.inode)
            or event.content != (item.source.size_bytes, item.source.sha256_hex)
        ):
            raise CompanionFileError(f"Check the lyrics entry for {item.target_path}.")
        path = item.target_path
        if disputed:
            # Undo of the copy lost its proof. Even a later Keep cannot authorize
            # a move. Record the same leave-behind decision as for an edited file.
            left[item.export_id] = (
                f"Undo of the lyrics copy was interrupted. The song can return without it. {path}"
            )
        elif not path_present(path):
            left[item.export_id] = (
                f"The lyrics file is missing. The song can return without it. {path}"
            )
        elif _owned(LyricExportStore(factory), path) != event:
            left[item.export_id] = f"The lyrics file changed and will stay where it is. {path}"
    return left


def left_exports(preflight: Sequence[dict[str, object]]) -> frozenset[str]:
    """The durable preflight, never a second look after moving the songs, decides what stayed."""
    return frozenset(value for row in preflight if isinstance(value := row.get("left_export"), str))


def record_transfers(
    session: Session,
    moves: Sequence[CompanionMove],
    operation_id: str,
    *,
    parent_id: str | None,
    preflight: Sequence[dict[str, object]] = (),
) -> None:
    gone = retired_exports(session, moves, parent_id)
    if parent_id:
        gone |= left_exports(preflight)
    for item in moves:
        if isinstance(item, ExportMove):
            if item.export_id in gone:
                continue
            move = item.reverse() if parent_id else item
            info = move.check(move.target_path)
            record_lyric_move(
                session, move.export_id, move.source.path, move.target_path, info, operation_id
            )
