"""Publish an exact, reviewed M3U file for a saved playlist rule."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select

from beatneat.application.companion_files import CompanionFileError
from beatneat.application.media_server_settings import absolute_media_server_path
from beatneat.application.metadata_mutation import _assert_no_reparse_components
from beatneat.application.mutation_plan import _require_int, _require_text
from beatneat.application.playlist_file_transactions import (
    check_fence,
    current_playlist,
    playlist_at,
)
from beatneat.application.plex_nfo_planning import NfoFileSnapshot
from beatneat.application.plex_nfo_transactions import ReviewedSidecarTransactions, _published
from beatneat.application.static_plex_playlist import MAX_STATIC_PLAYLIST_ITEMS
from beatneat.db.engine import SessionFactory
from beatneat.db.models import PlaylistFileEventModel
from beatneat.db.plex_nfo_repository import PlexNfoEventStore, playlist_target_key

_MAX_BYTES = 2_100_000
_PREVIEW_AGAIN = "Preview this playlist file again to review the current order and destination."
_UNOWNED = "This file is not the last verified output of this rule. Choose another file name."


def playlist_file_bytes(target: Path, library_root: Path, tracks: Sequence[Path]) -> bytes:
    """Render playable, source-root-contained paths relative to the M3U file itself."""
    if len(tracks) > MAX_STATIC_PLAYLIST_ITEMS:
        raise CompanionFileError("A playlist file can have at most 500 tracks.")
    _require_destination(target, library_root)
    lines = ["#EXTM3U"]
    paths: set[str] = set()
    for track in tracks:
        if (
            absolute_media_server_path(str(track)) is None
            or not track.is_absolute()
            or not track.is_relative_to(library_root)
        ):
            raise CompanionFileError("Every playlist track must be inside the same mapped library.")
        relative = Path(os.path.relpath(track, target.parent)).as_posix()
        if not relative.isprintable() or relative == "." or relative in paths:
            raise CompanionFileError("The playlist contains a repeated or invalid track path.")
        _assert_no_reparse_components(track)
        if not track.is_file():
            raise CompanionFileError("A playlist track is missing or unreachable.")
        paths.add(relative)
        lines.append(f"./{relative}" if relative.startswith("#") else relative)
    data = ("\n".join(lines) + "\n").encode("utf-8")
    if len(data) > _MAX_BYTES:
        raise CompanionFileError("The playlist file exceeds the allowed size.")
    return data


def _require_destination(target: Path, root: Path) -> None:
    if (
        not root.is_absolute()
        or not target.is_absolute()
        or ".." in root.parts
        or ".." in target.parts
        or target.suffix.lower() != ".m3u"
        or absolute_media_server_path(str(target)) is None
        or absolute_media_server_path(str(root)) is None
        or not target.parent.is_relative_to(root)
    ):
        raise CompanionFileError("Choose an M3U file inside the mapped library folder.")
    _assert_no_reparse_components(target.parent)
    if not target.parent.is_dir():
        raise CompanionFileError("The playlist folder is missing or unreachable.")


@dataclass(frozen=True, slots=True)
class PlaylistFilePlan:
    recipe_id: str
    recipe_sha256: str
    target: Path
    library_root: Path
    backup_root: Path
    size_bytes: int
    sha256: str
    existing: NfoFileSnapshot | None

    def __post_init__(self) -> None:
        if (
            not re.fullmatch(r"[0-9a-f]{32}", self.recipe_id)
            or not re.fullmatch(r"[0-9a-f]{64}", self.recipe_sha256)
            or not re.fullmatch(r"[0-9a-f]{64}", self.sha256)
            or not 8 <= self.size_bytes <= _MAX_BYTES
            or any(
                not path.is_absolute() or absolute_media_server_path(str(path)) is None
                for path in (self.target, self.library_root, self.backup_root)
            )
            or self.target.suffix.lower() != ".m3u"
            or not self.target.parent.is_relative_to(self.library_root)
            or self.backup_root.is_relative_to(self.library_root)
            or self.library_root.is_relative_to(self.backup_root)
            or (
                self.existing is not None
                and (
                    self.existing.identity.path != self.target
                    or not 8 <= self.existing.identity.size_bytes <= _MAX_BYTES
                )
            )
        ):
            raise CompanionFileError("The playlist file plan does not match its exact destination.")

    @property
    def target_key(self) -> str:
        return playlist_target_key(self.target)

    @property
    def stage_prefix(self) -> str:
        return "recipe-m3u"

    def backup_path(self, operation_id: str, name: str) -> Path:
        return self.backup_root / "playlist-recipe-files" / operation_id / f"{name}.m3u"

    def current_target(self) -> NfoFileSnapshot | None:
        _require_destination(self.target, self.library_root)
        return current_playlist(self.target)

    def document(self) -> dict[str, object]:
        return {
            "version": 1,
            "recipe_id": self.recipe_id,
            "recipe_sha256": self.recipe_sha256,
            "target": str(self.target),
            "target_key": self.target_key,
            "library_root": str(self.library_root),
            "backup_root": str(self.backup_root),
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "existing": self.existing.document() if self.existing is not None else None,
        }

    def serialize(self) -> str:
        return json.dumps(
            self.document(), ensure_ascii=False, separators=(",", ":"), sort_keys=True
        )

    @classmethod
    def deserialize(cls, document: str) -> PlaylistFilePlan:
        try:
            fields = json.loads(document)
            existing = fields["existing"]
            plan = cls(
                recipe_id=_require_text(fields["recipe_id"]),
                recipe_sha256=_require_text(fields["recipe_sha256"]),
                target=Path(_require_text(fields["target"])),
                library_root=Path(_require_text(fields["library_root"])),
                backup_root=Path(_require_text(fields["backup_root"])),
                size_bytes=_require_int(fields["size_bytes"]),
                sha256=_require_text(fields["sha256"]),
                existing=None if existing is None else NfoFileSnapshot.from_document(existing),
            )
            if document != plan.serialize():
                raise ValueError("The plan differs from its canonical evidence.")
        except (AttributeError, KeyError, TypeError, ValueError, RecursionError) as exc:
            raise CompanionFileError("The stored playlist file evidence is invalid.") from exc
        return plan


class PlaylistFileTransactions(ReviewedSidecarTransactions[PlaylistFilePlan]):
    def __init__(self, factory: SessionFactory) -> None:
        super().__init__(
            PlexNfoEventStore(factory, model=PlaylistFileEventModel, label="playlist file"),
            deserialize=PlaylistFilePlan.deserialize,
            require_current=self._require_current,
            preview_again=_PREVIEW_AGAIN,
            label="playlist file",
            before_target_change=check_fence,
        )
        self._factory = factory

    def _guard(self, plan: PlaylistFilePlan) -> None:
        from beatneat.application.kodi_playlist_recovery import guard_playlist_paths

        super()._guard(plan)
        try:
            guard_playlist_paths(self._factory, (plan.target,))
        except ValueError as exc:
            raise CompanionFileError(str(exc)) from exc

    def plan(
        self,
        recipe_id: str,
        recipe_sha256: str,
        target: Path,
        root: Path,
        backup: Path,
        data: bytes,
    ) -> PlaylistFilePlan:
        _require_destination(target, root)
        plan = PlaylistFilePlan(
            recipe_id,
            recipe_sha256,
            target,
            root,
            backup,
            len(data),
            hashlib.sha256(data).hexdigest(),
            current_playlist(target),
        )
        self._require_current(plan)
        return plan

    def _require_current(self, plan: PlaylistFilePlan) -> None:
        check_fence()
        if plan.current_target() != plan.existing:
            raise CompanionFileError(_PREVIEW_AGAIN)
        if plan.existing is not None and self._last_written(plan) != plan.existing:
            raise CompanionFileError(_UNOWNED)

    def _last_written(self, plan: PlaylistFilePlan) -> NfoFileSnapshot | None:
        model = PlaylistFileEventModel
        with self._factory() as session:
            operation = session.scalar(
                select(model.operation_id)
                .where(
                    model.target_key == plan.target_key,
                    model.phase.in_(("COMMITTED", "UNDONE", "RECOVERY_REQUIRED")),
                )
                .order_by(model.sequence.desc())
                .limit(1)
            )
        if operation is None:
            return None
        events = self.store.transaction(operation)
        previous = PlaylistFilePlan.deserialize(events[0].plan_document)
        if previous.recipe_id != plan.recipe_id or previous.target != plan.target:
            return None
        if events[-1].phase in {"COMMITTED", "UNDO_ABORTED"}:
            return _published(events, previous)
        if events[-1].phase == "UNDONE" and previous.existing is not None:
            restore = next(
                event.details.get("restore")
                for event in reversed(events)
                if event.phase == "UNDO_PREPARED"
            )
            return playlist_at(NfoFileSnapshot.from_document(restore), previous.target)
        return None
