"""Publish an exact, reviewed playlist file: a saved rule's, and since 0.9.11 an arranged one or a
copy for another program (:data:`PlaylistFilePurpose`)."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, get_args

from sqlalchemy import select

from beatneat import platform_paths
from beatneat.application import recovery_availability as availability
from beatneat.application.companion_files import CompanionFileError, path_present
from beatneat.application.media_server_settings import absolute_media_server_path
from beatneat.application.metadata_mutation import _assert_no_reparse_components
from beatneat.application.mutation_plan import _require_int, _require_text
from beatneat.application.playlist_export import PLAYLIST_FORMATS
from beatneat.application.playlist_file_transactions import (
    check_fence,
    current_playlist,
    playlist_at,
)
from beatneat.application.plex_nfo_planning import NfoFileSnapshot, stream_sidecar
from beatneat.application.plex_nfo_transactions import (
    _FILE_ERRORS,
    ReviewedSidecarTransactions,
    _discard_exact_stage,
    _proof,
    _published,
    _release_unrecorded_stage,
    _require_original_backup,
    _require_undo_safety,
    _stage_path,
    _undo_stage_path,
    active_backup_path,
)
from beatneat.application.streamed_payload import StreamedPayload, payload_identity
from beatneat.db.engine import SessionFactory
from beatneat.db.models import PlaylistFileEventModel
from beatneat.db.plex_nfo_repository import (
    OTHER_VERSION,
    PlexNfoEvent,
    PlexNfoEventStore,
    PlexNfoPhase,
    playlist_file_heads,
    playlist_target_key,
)
from beatneat.domain.playlist_files import (
    PLAYLIST_SUFFIXES,
    PlaylistFormatError,
    names_a_song,
    require_playlist_songs,
)

# ``recipe``: a saved rule writes the file. ``arrange``: a playlist file in a new order. ``new``: an
# ordinary copy beside it. ``copy``: a playlist's copy for Kodi or Navidrome.
type PlaylistFilePurpose = Literal["recipe", "arrange", "new", "copy", "export"]
_PURPOSES: Final[tuple[PlaylistFilePurpose, ...]] = get_args(PlaylistFilePurpose.__value__)
# The database takes no larger file.
MAX_PLAYLIST_FILE_BYTES = 8 * 1024 * 1024
# What the journal takes: the length of "#EXTM3U" with its line ending.
SHORTEST_PLAYLIST_FILE = 8
_PREVIEW_AGAIN = "Preview this playlist file again to review the current order and destination."
_NOT_OURS = (
    "There already is a file with this name. BeatNeat did not write it for this playlist, or it "
    "changed since then, so BeatNeat never replaces it. Choose another name."
)
_UNOWNED = "This file is not the last verified output of this rule. Choose another file name."


def playlist_file_bytes(target: Path, library_root: Path, tracks: Sequence[Path]) -> bytes:
    """Render playable, source-root-contained paths relative to the M3U file itself."""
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
        lines.append(relative if names_a_song(relative) else f"./{relative}")
    data = ("\n".join(lines) + "\n").encode("utf-8")
    try:
        require_playlist_songs(target, data, lines[1:])
    except PlaylistFormatError as error:
        raise CompanionFileError(str(error)) from error
    if len(data) > MAX_PLAYLIST_FILE_BYTES:
        raise CompanionFileError("The playlist file exceeds the allowed size.")
    return data


def _suffixes(purpose: PlaylistFilePurpose) -> frozenset[str]:
    if purpose == "export":
        return frozenset("." + kind for kind in PLAYLIST_FORMATS)
    return frozenset({".m3u"}) if purpose == "recipe" else PLAYLIST_SUFFIXES


def _require_destination(target: Path, root: Path, purpose: PlaylistFilePurpose = "recipe") -> None:
    if (
        not root.is_absolute()
        or not target.is_absolute()
        or ".." in root.parts
        or ".." in target.parts
        or target.suffix.lower() not in _suffixes(purpose)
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
    purpose: PlaylistFilePurpose = "recipe"
    # 0.9.11, for all but a saved rule: the playlist it was made from, as the Playlists page names
    # it, and its name; the name of a new playlist; and the program or device a copy is for.
    playlist: str = ""
    name: str = ""
    copy_name: str | None = None
    place: str = ""

    def __post_init__(self) -> None:
        if (
            self.purpose not in _PURPOSES
            or (self.purpose == "recipe") != (not self.playlist)
            or (self.purpose in {"new", "copy", "export"}) != (self.copy_name is not None)
            or (self.purpose in {"arrange", "export"} and self.existing is None)
            or (self.purpose == "new" and self.existing is not None)
        ):
            raise CompanionFileError("The playlist file plan does not say what it is for.")
        if (
            not re.fullmatch(r"[0-9a-f]{32}", self.recipe_id)
            or not re.fullmatch(r"[0-9a-f]{64}", self.recipe_sha256)
            or not re.fullmatch(r"[0-9a-f]{64}", self.sha256)
            or not SHORTEST_PLAYLIST_FILE <= self.size_bytes <= MAX_PLAYLIST_FILE_BYTES
            or any(
                not path.is_absolute() or absolute_media_server_path(str(path)) is None
                for path in (self.target, self.library_root, self.backup_root)
            )
            or self.target.suffix.lower() not in _suffixes(self.purpose)
            or not self.target.parent.is_relative_to(self.library_root)
            or self.target.is_relative_to(self.backup_root)
            or self.backup_root.is_relative_to(self.target)
            or (self.purpose != "export" and self.backup_root.is_relative_to(self.library_root))
            or (
                self.existing is not None
                and (
                    self.existing.identity.path != self.target
                    or (
                        self.purpose != "export"
                        and self.existing.identity.size_bytes > MAX_PLAYLIST_FILE_BYTES
                    )
                )
            )
        ):
            raise CompanionFileError("The playlist file plan does not match its exact destination.")

    @property
    def target_key(self) -> str:
        return playlist_target_key(self.target)

    @property
    def stage_prefix(self) -> str:
        return "recipe-m3u" if self.purpose == "recipe" else "playlist-file"

    def backup_path(self, operation_id: str, name: str) -> Path:
        folder = "playlist-recipe-files" if self.purpose == "recipe" else "playlist-files"
        suffix = self.target.suffix.lower()
        return self.backup_root / folder / operation_id / f"{name}{suffix}"

    def current_target(self) -> NfoFileSnapshot | None:
        _require_destination(self.target, self.library_root, self.purpose)
        if self.purpose == "export":
            return stream_sidecar(self.target) if path_present(self.target) else None
        return current_playlist(self.target)

    def document(self) -> dict[str, object]:
        about: dict[str, object] = {}
        if self.purpose != "recipe":
            about = {
                "purpose": self.purpose,
                "playlist": self.playlist,
                "name": self.name,
                "copy_name": self.copy_name,
                "place": self.place,
            }
        return {
            **about,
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
                purpose=fields.get("purpose", "recipe"),
                playlist=fields.get("playlist", ""),
                name=fields.get("name", ""),
                copy_name=fields.get("copy_name"),
                place=fields.get("place", ""),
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

    def recover_pending(self) -> int:
        """0.9.11: also ends what an earlier start had to leave open because another program had
        saved the file. Any other stopped change stays open."""

        recovered = super().recover_pending()
        for head in playlist_file_heads(self._factory):
            if head.phase == "RECOVERY_REQUIRED":
                self._end_stopped(head)
        return recovered

    def _end_stopped(self, head: PlexNfoEvent) -> None:
        past = self.store.transaction(head.operation_id)
        try:
            plan = PlaylistFilePlan.deserialize(head.plan_document)
            stopped = past[-2]
            details: dict[str, object] = {}
            folders = [plan.target.parent, platform_paths.managed_path(plan.backup_root)]
            if past[-1] != head or not availability.accessible([plan.target], folders=folders):
                return
            with availability.checking_files():
                phase = self._other_version(stopped, plan, past[:-1], details)
        except (CompanionFileError, IndexError, availability.RecoveryUnavailable):
            return  # nothing proves why it stopped
        if phase is not None:
            self._advance(head, phase, details)

    def _other_version(
        self,
        event: PlexNfoEvent,
        plan: PlaylistFilePlan,
        past: tuple[PlexNfoEvent, ...],
        details: dict[str, object],
    ) -> PlexNfoPhase | None:
        """0.9.11: when the file is neither the old one nor BeatNeat's, another program saved it,
        and its version stays. The change ends without it once the old version is proven to be in
        the recovery folder. A file that is gone, that can't be read, or whose old version is not
        proven needs a person."""

        undoing = event.phase in {"UNDO_INTENT", "UNDO_PREPARED"}
        try:
            current = plan.current_target()
            stage: NfoFileSnapshot | None = None
            ours = [plan.existing]
            if undoing:
                published = _published(past, plan)
                ours.append(published)
                if event.phase == "UNDO_PREPARED":
                    _require_undo_safety(event, plan, published)
                    if plan.existing is not None:
                        stage = _proof(event, "restore", _undo_stage_path(plan, event))
            elif event.phase == "PREPARED":
                stage = _proof(event, "stage", _stage_path(plan, event.operation_id, "stage"))
            if stage is not None:
                ours.append(playlist_at(stage, plan.target))
            if current is None or current in ours:
                return None
            if event.phase == "INTENT_RECORDED":
                _release_unrecorded_stage(plan, event.operation_id, details)
            old = active_backup_path(plan, plan.backup_path(event.operation_id, "original"))
            if plan.existing is None or (
                event.phase == "INTENT_RECORDED" and not path_present(old)
            ):
                old_version = None  # there was none, or the change ended before it copied it
            else:
                _require_original_backup(plan, event.operation_id)
                old_version = str(old)
            if stage is not None:
                _discard_exact_stage(stage, event.operation_id)
        except _FILE_ERRORS as error:
            availability.check_read(error)
            return None
        details |= {OTHER_VERSION: True, "old_version": old_version}
        return "UNDO_ABORTED" if undoing else "ABORTED"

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
        data: bytes | StreamedPayload,
        *,
        purpose: PlaylistFilePurpose = "recipe",
        playlist: str = "",
        name: str = "",
        copy_name: str | None = None,
        place: str = "",
    ) -> PlaylistFilePlan:
        _require_destination(target, root, purpose)
        plan = PlaylistFilePlan(
            recipe_id,
            recipe_sha256,
            target,
            root,
            backup,
            *payload_identity(data),
            stream_sidecar(target) if purpose == "export" else current_playlist(target),
            purpose,
            playlist,
            name,
            copy_name,
            place,
        )
        self._require_current(plan)
        return plan

    def _require_current(self, plan: PlaylistFilePlan) -> None:
        check_fence()
        if plan.current_target() != plan.existing:
            raise CompanionFileError(_PREVIEW_AGAIN)
        # Arrange and explicit export replacement bind the exact existing file in the preview.
        if (
            plan.purpose not in {"arrange", "export"}
            and plan.existing is not None
            and self._last_written(plan) != plan.existing
        ):
            raise CompanionFileError(_UNOWNED if plan.purpose == "recipe" else _NOT_OURS)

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
