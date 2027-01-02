"""Publish an exact, reviewed playlist file: a saved rule's, and since 0.9.11 an arranged one or a
copy for another program (:data:`PlaylistFilePurpose`)."""

from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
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
    abandoned_playlist_stages,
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
NOT_OURS: Final = (
    "There already is a file with this name. BeatNeat did not write it for this playlist, or it "
    "changed since then, so BeatNeat never replaces it."
)
_UNOWNED = "This file is not the last verified output of this rule. Choose another file name."


class NotOurFile(CompanionFileError):
    """The file in the way of a playlist's copy isn't the one BeatNeat wrote for it."""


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
    # 0.9.12, for a copy: the person wants the lines of songs whose files are missing in it too.
    keep_missing: bool = False

    def __post_init__(self) -> None:
        if (
            self.purpose not in _PURPOSES
            or type(self.keep_missing) is not bool
            or (self.keep_missing and self.purpose != "copy")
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
        if self.keep_missing:  # an older document, without the word, stays the same text
            about["keep_missing"] = True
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
                keep_missing=fields.get("keep_missing", False),
            )
            if document != plan.serialize():
                raise ValueError("The plan differs from its canonical evidence.")
        except (AttributeError, KeyError, TypeError, ValueError, RecursionError) as exc:
            raise CompanionFileError("The stored playlist file evidence is invalid.") from exc
        return plan


def recovery_copy_facts(path: Path, size: int) -> tuple[Path, int, int, int, int] | None:
    """A quick check for display only. Undo must always read and verify the copy."""
    try:
        _assert_no_reparse_components(path)
        info = path.lstat()
    except _FILE_ERRORS:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_size != size or info.st_ino <= 0:
        return None
    return path, info.st_size, info.st_mtime_ns, info.st_dev, info.st_ino


def _discard_abandoned_stage(event: PlexNfoEvent, *, folder: Path | None = None) -> None:
    """Retry cleanup only with the recorded file ID, exact name and planned bytes."""
    try:
        plan = PlaylistFilePlan.deserialize(event.plan_document)
        operation = event.operation_id
        if (
            plan.purpose == "recipe"
            or (folder is not None and plan.target.parent != folder)
            or plan.target_key != event.target_key
            or not re.fullmatch(r"[0-9a-f]{32}", operation)
        ):
            return
        # Every start looks at every such entry. Within a recovery each drive is asked once.
        if not availability.accessible(
            [plan.target, platform_paths.managed_path(plan.backup_root)]
        ):
            return
        expected: tuple[int, str] | None
        if event.phase == "PREPARED":
            stage = _proof(event, "stage", _stage_path(plan, operation, "stage"))
            expected = plan.size_bytes, plan.sha256
        elif event.phase == "ABORTED" and "kept_stage" not in event.details:
            stage = _proof(event, "unfinished_stage", _stage_path(plan, operation, "stage"))
            # The exclusive writer proved the prefix against its payload before recording it.
            if not 0 <= stage.identity.size_bytes <= plan.size_bytes:
                return
            expected = (
                (plan.size_bytes, plan.sha256)
                if stage.identity.size_bytes == plan.size_bytes
                else None
            )
        elif event.phase == "UNDO_PREPARED" and plan.existing is not None:
            stage = _proof(event, "restore", _undo_stage_path(plan, event))
            original = plan.existing.identity
            expected = original.size_bytes, original.sha256_hex
        else:
            return
        if (
            expected is not None
            and (stage.identity.size_bytes, stage.identity.sha256_hex) != expected
        ):
            return
        info = stage.identity.path.lstat()
        if (
            info.st_nlink != 1
            or stage.inode <= 0
            or (info.st_dev, info.st_ino) != (stage.device, stage.inode)
            # A playlist that was there and is gone: this can be its last copy in the folder.
            # A stopped new playlist never was there.
            or (plan.existing is not None and not path_present(plan.target))
        ):
            return
        _require_original_backup(plan, operation)
        _discard_exact_stage(stage, operation)
    except _FILE_ERRORS:
        return  # Missing, unavailable or no longer ours. Never reopen a finished change.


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

    def _advance(
        self, event: PlexNfoEvent, phase: PlexNfoPhase, details: dict[str, object] | None = None
    ) -> PlexNfoEvent:
        closed = super()._advance(event, phase, details)
        if phase in {"ABORTED", "UNDO_ABORTED"} and event.phase in {"PREPARED", "UNDO_PREPARED"}:
            _discard_abandoned_stage(event)
        elif phase == "ABORTED" and "unfinished_stage" in closed.details:
            _discard_abandoned_stage(closed)
        return closed

    def clear_abandoned_stages(self, folder: Path) -> None:
        """Retry only closed changes in the folder of a confirmed export."""
        for event in abandoned_playlist_stages(self._factory):
            _discard_abandoned_stage(event, folder=folder)

    def recover_pending(self) -> int:
        """0.9.11: also ends what an earlier start had to leave open because another program had
        saved the file. Any other stopped change stays open."""

        # Retry work files that were busy or left by a stop after the closing record.
        for prepared in abandoned_playlist_stages(self._factory):
            _discard_abandoned_stage(prepared)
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
            _discard_abandoned_stage(stopped)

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
            if stage is not None and plan.purpose == "recipe":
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
        keep_missing: bool = False,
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
            keep_missing,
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
            and not self._is_ours(plan, plan.existing)
        ):
            if plan.purpose == "recipe":
                raise CompanionFileError(_UNOWNED)
            raise NotOurFile(NOT_OURS)

    def _is_ours(self, plan: PlaylistFilePlan, now: NfoFileSnapshot) -> bool:
        """Whether the file is what BeatNeat wrote for the same owner. A copy in a music folder
        also follows BeatNeat's own changes, such as a Rename of its songs: those are no other
        hand (0.9.12)."""

        from beatneat.db.newer_playlist_changes import saved_elsewhere

        last = self._last_written(plan)
        if last is None or last[0] == now:
            return last is not None
        written, at = last
        found = now.identity.sha256_hex
        return plan.purpose == "copy" and (
            saved_elsewhere(self._factory, plan.target, written.identity.sha256_hex, at, found)
            is None
        )

    def _last_written(self, plan: PlaylistFilePlan) -> tuple[NfoFileSnapshot, datetime] | None:
        """The file as the last change of the same owner left it, and when."""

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
        at = datetime.fromtimestamp(events[-1].occurred_at, UTC)
        if events[-1].phase in {"COMMITTED", "UNDO_ABORTED"}:
            return _published(events, previous), at
        if events[-1].phase == "UNDONE" and previous.existing is not None:
            restore = next(
                event.details.get("restore")
                for event in reversed(events)
                if event.phase == "UNDO_PREPARED"
            )
            return playlist_at(NfoFileSnapshot.from_document(restore), previous.target), at
        return None
