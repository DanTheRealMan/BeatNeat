"""Previewed, byte-preserving filename/path updates with verified backup and Undo."""

from __future__ import annotations

import hashlib
import json
import os
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from functools import cache, partial
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final, Literal
from uuid import uuid4

from beatneat import platform_paths
from beatneat.application import exact_files, filesystem_safety, navidrome_moves
from beatneat.application.album_handover import folder_cover
from beatneat.application.album_name_parts import (
    AlbumYear,
    KeptAlbumFolder,
    NamedSong,
    WholeAlbumRename,
    album_names_plan,
    audio_in_album_folder,
    full_auto_rendered,
)
from beatneat.application.companion_files import (
    TRACK_COMPANION_SUFFIXES,
    CompanionFileError,
    ImageConflict,
    album_companion_moves,
    album_copy_moves,
    album_image_roles,
    folder_paths,
    intake_cover_only,
    is_album_companion,
    is_audio_name,
    is_copyable_album_image,
    path_present,
    require_album_copy_destination,
    require_album_destination_roles,
    require_matching_pictures,
    require_published_album_identity,
    same_stem_media,
)
from beatneat.application.filesystem_safety import own_visibility, visibility_at
from beatneat.application.folder_image_owners import (
    RecoveredCover,
    plan_folder_images,
    recovered_cover_notes,
    returning_cover_notes,
)
from beatneat.application.folder_rest import FolderRestService
from beatneat.application.folder_rest_plan import (
    MAX_FILES,
    FolderRest,
    FolderRests,
    StayingFiles,
    cue_sheet_notes,
    is_system_name,
    path_key,
    plan_folder_rests,
)
from beatneat.application.intake_inbox import is_manual_lane
from beatneat.application.library_boundaries import available_mutation_roots
from beatneat.application.lyric_export_rename import (
    ExportMove,
    changed_exports,
    export_lookup,
    move_exported_lyrics,
    record_transfers,
    rename_companions,
    restored_companion,
    retired_exports,
)
from beatneat.application.media_fields_set import FIELDS_SET_KEY
from beatneat.application.media_fields_set import document as fields_document
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
    _copy_from_stable_handle,
    _open_stable_source_handle,
    _path_identity_from_open_handle,
    capture_file_identity,
    capture_source_identity,
    checked_source_status,
)
from beatneat.application.move_folders import AWAY, FolderAwayError, MoveFolders
from beatneat.application.moved_restores import moved_note
from beatneat.application.mutation_plan import (
    CompanionFolderDeparture,
    CompanionMove,
    FolderRestRef,
    MatchingPicture,
    PathIdentity,
    SourceIdentity,
    _playlists_from_document,
    companion_departures_from_document,
    matching_pictures_from_document,
)
from beatneat.application.path_readiness import filename_limits
from beatneat.application.playlist_turns import playlist_turn
from beatneat.application.removal_settling import settle_removal
from beatneat.application.taken_names import FILENAME_PREVIEW_CHANGED, TakenNames
from beatneat.audio.media import inspect_media
from beatneat.audio.wavpack_media import wavpack_path_change_refusal
from beatneat.db.engine import SessionFactory
from beatneat.db.filename_evidence import UNREADABLE, EvidenceTooLargeError, stored
from beatneat.db.filename_rename_repository import (
    FOLLOWS_APPLY,
    FilenameRenameEvent,
    FilenameRenameEventStore,
)
from beatneat.db.lyric_exports import LyricExportStore
from beatneat.db.repositories import InventoryRecord, InventoryRepository, RootRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.folder_art import PLEX_IMAGE_SUFFIXES, album_artist_key, album_title_key
from beatneat.domain.metadata import normalize_position
from beatneat.domain.naming import (
    DISC_FOLDER,
    FilenameLimits,
    NamingMetadata,
    check_kept_path,
    place_rendered_mp3_path,
    render_relative_media_path,
    with_visible_filename,
    with_visible_folders,
)
from beatneat.domain.naming_parts import album_year
from beatneat.domain.path_limits import bounded_operation_name, bounded_plain_name
from beatneat.domain.scope import ScanRoot

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from beatneat.application.playlist_file_updates import PlaylistEdit, PlaylistProblem
    from beatneat.application.playlists_left import PlaylistLeft
    from beatneat.config import UserSettings


_NEW_PREVIEW: Final = FILENAME_PREVIEW_CHANGED
# 0.9.13: the library copy in the record of an Inbox song's move.
INBOX_COPY: Final = "inbox_copy"


# 0.9.10: with "The renamed file changed before BeatNeat recorded it." after it, the window shows
# the text ``joinalbum.restored`` in its language (ui/album_notes.rename_failure).
RENAME_RECOVERY: Final = (
    "The files need recovery after renaming. BeatNeat saved the details. "
    "Check Activity before you continue."
)
RENAME_ROLLED_BACK: Final = (
    "The rename failed, and the files moved so far are back in their places."
)


def render_rename_path(
    record: InventoryRecord,
    *,
    names: WholeAlbumRename,
    naming_template: str,
    include_disc_when_single: bool,
    library_root: Path,
    limits: FilenameLimits,
) -> tuple[NamingMetadata, PureWindowsPath]:
    """Render one inventory row before placement, collision and filesystem checks."""
    source = record.path.absolute()
    track_number, track_total = normalize_position(record.track_number, record.track_total)
    disc_number, disc_total = normalize_position(record.disc_number, record.disc_total)
    metadata = names.metadata(
        NamedSong(
            source,
            NamingMetadata(
                album_artist=record.album_artist or record.artist,
                album=record.album,
                title=record.title,
                disc_number=disc_number,
                disc_total=disc_total,
                track_number=track_number,
                track_total=track_total,
                artist=record.artist,
            ),
            record.date or record.year,
            record.genre,
        ),
        library_root=library_root,
        limits=limits,
    )
    rendered = render_relative_media_path(
        naming_template,
        metadata,
        source_suffix=source.suffix,
        include_disc_when_single=include_disc_when_single,
        limits=limits,
    )
    return metadata, rendered


class FilenameRenameError(RuntimeError):
    """A filename-only transaction could not proceed without ambiguity.

    0.7.73: ``code`` names the refusal for the interfaces (HTTP 409, a typed MCP tool error):
    ``filename_rename_refused`` (nothing was moved), ``filename_rename_rolled_back`` (a move
    failed and every completed move was restored) or ``filename_rename_recovery_required``
    (the restore did not complete; the journal keeps the evidence).
    """

    def __init__(self, message: str, *, code: str = "filename_rename_refused") -> None:
        super().__init__(message)
        self.code = code

    def document(self) -> dict[str, object]:
        """The refusal as the interfaces report it."""

        cause = self.__cause__
        return {
            "error": self.code,
            "message": str(self),
            "cause": None if cause is None else (str(cause) or type(cause).__name__),
            "files_restored": self.code == "filename_rename_rolled_back",
            "recovery_required": self.code == "filename_rename_recovery_required",
        }


@dataclass(frozen=True, slots=True)
class QuickSource(SourceIdentity):
    """A preview-only observation. An empty hash cannot describe a journaled source."""

    volume: int
    file_id: int
    changed: int | None
    links: int

    def for_move(self) -> QuickSource:
        """The writer proves moving bytes by a held read or a verified backup."""
        return replace(self, changed=None)

    def __post_init__(self) -> None:
        if (
            self.sha256_hex != ""
            or not self.path.is_absolute()
            or ".." in self.path.parts
            or self.size_bytes < 0
            or self.modified_time_ns < 0
        ):
            raise ValueError("A quick Rename observation requires an absolute path and file times.")


def quick_source(path: Path) -> QuickSource:
    """Keep the extra change time for songs that vote on a folder but stay put."""

    path = path.absolute()
    named = checked_source_status(path)
    changed: int | None = None
    try:
        fd = filesystem_safety.open_for_change(path, delete=False, share_delete=False)
    except OSError:
        # Some drives supply attributes but no readable handle. A copy still needs a full
        # verified source before intent. The move transaction requires its own held handle.
        observed = named
    else:
        try:
            observed = os.fstat(fd)
            if (
                not exact_files.readable_version(path, observed)
                or exact_files.version(named) != exact_files.version(observed)
                or (named.st_ino and observed.st_ino and not exact_files.same_id(named, observed))
            ):
                raise FilenameRenameError(f"{path.name} changed while checking its identity.")
            if os.name == "nt":
                with suppress(OSError):
                    changed = filesystem_safety.windows_file_change_time(fd)
        finally:
            os.close(fd)
    if os.name != "nt":
        changed = observed.st_ctime_ns
    return QuickSource(
        path,
        observed.st_size,
        observed.st_mtime_ns,
        "",
        observed.st_dev,
        observed.st_ino,
        changed,
        observed.st_nlink,
    )


@dataclass(frozen=True, slots=True)
class FilenameRenameMember:
    source: SourceIdentity
    target_path: Path
    library_root: Path
    companions: tuple[CompanionMove, ...] = ()
    lyrics_notes: tuple[str, ...] = ()
    matching_pictures: tuple[MatchingPicture, ...] = ()


type RenameMove = FilenameRenameMember | CompanionMove
type AlbumFolder = tuple[Path, Path, tuple[CompanionMove, ...], tuple[MatchingPicture, ...]]


@dataclass(frozen=True, slots=True)
class PublishedAlbumCopy:
    move_to_target: CompanionMove
    file_object: os.stat_result


type CompletedMove = RenameMove | PublishedAlbumCopy


@dataclass(frozen=True, slots=True)
class InboxCopy:
    """0.9.13: the library copy of a song from an Inbox folder, as it was compared."""

    path: Path
    size_bytes: int
    modified_time_ns: int
    # The removal that freed its name for the song. None: the copy goes after the move.
    removal: str | None = None
    # The choices and settings it was decided under (``inbox_rules.rules_now``). A start that
    # finds other ones doesn't finish what a stop cut in two.
    rules: str = ""
    # A replacement preview binds the bytes as well as the name and scan stamp.
    digest: str = ""

    def document(self) -> dict[str, object]:
        return {
            "path": str(self.path),
            "size_bytes": self.size_bytes,
            "modified_time_ns": self.modified_time_ns,
            **({} if self.removal is None else {"removal": self.removal}),
            **({"rules": self.rules} if self.rules else {}),
            **({"digest": self.digest} if self.digest else {}),
        }

    @classmethod
    def from_document(cls, value: object) -> InboxCopy:
        if (
            not isinstance(value, dict)
            or any(type(value[name]) is not int for name in ("size_bytes", "modified_time_ns"))
            or any(type(value.get(name, "")) is not str for name in ("removal", "rules", "digest"))
        ):
            raise ValueError("The record of the library copy is invalid.")
        return cls(
            Path(value["path"]),
            value["size_bytes"],
            value["modified_time_ns"],
            value.get("removal"),
            value.get("rules", ""),
            value.get("digest", ""),
        )


@dataclass(frozen=True, slots=True)
class InboxOrigin:
    """0.9.13: the Inbox folder the songs of a plan leave, and the permission they leave under.

    Then ``library_root`` of each song is where it goes, and it comes from below ``folder``. Only
    ``application/inbox_move`` makes such a plan. No other plan has this, so theirs stay the same.
    """

    folder: Path
    permission: int
    # An album folder stays when it is empty.
    keep_empty: bool = False
    # The copy that goes once the song is there (``application/inbox_copies``).
    replaces: InboxCopy | None = None

    def document(self) -> dict[str, object]:
        return {
            "folder": str(self.folder),
            "permission": self.permission,
            **({"keep_empty": True} if self.keep_empty else {}),
            **({} if self.replaces is None else {INBOX_COPY: self.replaces.document()}),
        }

    @classmethod
    def from_document(cls, value: object) -> InboxOrigin:
        if (
            not isinstance(value, dict)
            or type(value["permission"]) is not int
            or type(value.get("keep_empty", False)) is not bool
        ):
            raise ValueError("The record of the Inbox folder is invalid.")
        return cls(
            Path(value["folder"]),
            value["permission"],
            value.get("keep_empty", False),
            InboxCopy.from_document(value[INBOX_COPY]) if INBOX_COPY in value else None,
        )


@dataclass(frozen=True, slots=True)
class FilenameRenamePlan:
    plan_id: str
    naming_template: str
    include_disc_when_single: bool
    backup_root: Path
    members: tuple[FilenameRenameMember, ...]
    folder_departures: tuple[CompanionFolderDeparture, ...] = ()
    retains_album_companions: bool = False
    playlist_edits: tuple[PlaylistEdit, ...] = ()
    # 0.9.2: the files that move along once the songs have moved.
    folder_rest: FolderRestRef | None = None
    inbox: InboxOrigin | None = None

    @property
    def waits_for_copy(self) -> bool:
        """A conditional preview. Only a new plan naming the removal may take this place."""
        copy = self.inbox.replaces if self.inbox else None
        return bool(
            copy
            and copy.removal is None
            and any(_path_key(m.target_path) == _path_key(copy.path) for m in self.members)
        )

    @property
    def lyrics_notes(self) -> tuple[str, ...]:
        return tuple(note for member in self.members for note in member.lyrics_notes)

    @property
    def companion_moves(self) -> tuple[CompanionMove, ...]:
        return tuple(move for member in self.members for move in member.companions)

    @property
    def kept_pictures(self) -> tuple[Path, ...]:
        return tuple(
            picture.source.path for member in self.members for picture in member.matching_pictures
        )

    @property
    def moves(self) -> tuple[RenameMove, ...]:
        return (*self.members, *self.companion_moves)

    @property
    def file_count(self) -> int:
        return len(self.moves) + len(self.playlist_edits)

    @property
    def backup_bytes(self) -> int:
        return sum(item.source.size_bytes for item in self.moves) + sum(
            edit.original.identity.size_bytes for edit in self.playlist_edits
        )


@dataclass(frozen=True, slots=True)
class FilenameRenameSkip:
    source_path: Path
    target_path: Path
    reason: str
    image_conflict: ImageConflict | None = None
    name_conflict: Literal["companions", "songs"] | None = None
    changed_since_scan: bool = False


@dataclass(frozen=True, slots=True)
class FilenameRenamePreview:
    plan: FilenameRenamePlan
    requested_count: int
    unchanged_count: int
    skipped: tuple[FilenameRenameSkip, ...]
    # 0.7.73: planned destinations an unavailable record holds (a removed duplicate copy's
    # name); execute retires that record under its retired key and moves the file there.
    replaced_unavailable_paths: tuple[Path, ...] = ()
    # 0.8.x (unreleased): the planned members whose current path was too long to keep
    # (over 240 UTF-16 units below the library root, or a stricter full-path limit), by source.
    renamed_to_fit: tuple[Path, ...] = ()
    playlist_problems: tuple[PlaylistProblem, ...] = ()
    # 0.8.64: the playlist review's plain notes (no confirmation), such as Kodi's.
    playlist_notes: tuple[PlaylistProblem, ...] = ()
    # 0.9.2: albums that keep their folder because not all their songs move.
    kept_album_folders: tuple[KeptAlbumFolder, ...] = ()
    # 0.9.2: albums that get the year most of their songs carry, not all of them.
    album_years: tuple[AlbumYear, ...] = ()
    # 0.9.2: what else is in a folder all songs leave: what moves along and what stays.
    moving_along: tuple[FolderRest, ...] = ()
    staying_files: tuple[StayingFiles, ...] = ()
    cue_sheet_notes: tuple[str, ...] = ()
    folder_image_notes: tuple[str, ...] = ()
    folder_warnings: tuple[str, ...] = ()
    # Source, occupied name and proposed name. Only the actual target in the plan
    # is executable, and only under that plan's confirmation.
    numbered_names: tuple[tuple[Path, Path, Path], ...] = ()


@dataclass(frozen=True, slots=True)
class FilenameRenameReceipt:
    operation_id: str
    plan: FilenameRenamePlan
    backup_paths: tuple[Path, ...]
    companion_backup_paths: tuple[Path, ...] = ()
    lyrics_notes: tuple[str, ...] = ()
    left_lyrics: frozenset[str] = frozenset()
    plain_image_notes: tuple[str, ...] = ()
    recovered_covers: tuple[RecoveredCover, ...] = ()
    # 0.9.10: for an Undo, the playlists that something else changed since. They stay as they are.
    playlists_left: tuple[PlaylistLeft, ...] = ()
    refused: tuple[dict[str, Any], ...] = ()

    @property
    def folder_image_notes(self) -> tuple[str, ...]:
        return self.plain_image_notes + tuple(note.message for note in self.recovered_covers)

    @property
    def restored_companions(self) -> tuple[CompanionMove, ...]:
        return tuple(
            item
            for item in self.plan.companion_moves
            if not isinstance(item, ExportMove) or item.export_id not in self.left_lyrics
        )


class FilenameRenameService:
    """Build and execute exact filename-only plans against current inventory state."""

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        full_auto_intake: bool = False,
        inbox: InboxOrigin | None = None,
        destination: Path | None = None,
        beside: Path | None = None,
        inbox_fields: Mapping[str, Sequence[str]] | None = None,
    ) -> None:
        """``inbox`` and ``destination`` (0.9.13, only ``application/inbox_move``): the songs leave
        this Inbox folder for this library folder. ``beside``: a library copy that stays, so a
        song that would get its name gets a number."""

        self._session_factory = session_factory
        self._full_auto_intake = full_auto_intake
        self._inbox = inbox
        self._destination = destination
        self._beside = beside
        self._inbox_fields = inbox_fields
        self._events = FilenameRenameEventStore(session_factory)
        self._folder_rest = FolderRestService(session_factory)

    def unchanged_songs(
        self,
        plan: FilenameRenamePlan,
        *,
        confirmation_id: str,
        reviewed: tuple[SourceIdentity, ...] | None = None,
    ) -> tuple[FilenameRenamePlan, tuple[dict[str, Any], ...]]:
        """Narrow a plain Rename only when source identities alone explain the mismatch.

        The desktop owns the immutable plan. Automation has rebuilt it, so first prove
        the same ordered destinations and settings by restoring the reviewed identities.
        Neither route can split a playlist or a shared folder operation.
        """
        from beatneat.application.external_edits import changed_file

        if not plan.members:
            raise FilenameRenameError(_NEW_PREVIEW)
        _validate_plan(plan)
        if reviewed is None:
            if plan.plan_id != confirmation_id:
                raise FilenameRenameError(_NEW_PREVIEW)
            reviewed = tuple(item.source for item in plan.members)
            current = tuple(capture_source_identity(source.path) for source in reviewed)
        else:
            current = tuple(item.source for item in plan.members)
            if tuple(item.path for item in reviewed) != tuple(item.path for item in current):
                raise FilenameRenameError(_NEW_PREVIEW)
            original = tuple(
                replace(member, source=source)
                for member, source in zip(plan.members, reviewed, strict=True)
            )
            if _with_own_id(replace(plan, members=original)).plan_id != confirmation_id:
                raise FilenameRenameError(_NEW_PREVIEW)
        changed = {
            before.path: before
            for before, now in zip(reviewed, current, strict=True)
            if before != now
        }
        if not changed:
            return plan, ()
        with self._session_factory() as session:
            settings = UserSettingsRepository(session).load()
        refused = tuple(
            changed_file(settings, self._session_factory, source) for source in changed.values()
        )
        members = tuple(item for item in plan.members if item.source.path not in changed)
        if (
            not members
            or plan.playlist_edits
            or plan.folder_departures
            or plan.folder_rest
            or plan.companion_moves
            or plan.kept_pictures
            or plan.retains_album_companions
        ):
            raise FilenameRenameError(_NEW_PREVIEW)
        return _with_own_id(replace(plan, members=members)), refused

    def _capture_song(self, source: Path) -> SourceIdentity:
        try:
            return capture_source_identity(source)
        except (MetadataMutationError, OSError):
            try:
                MoveFolders.now(self._session_factory, [source.parent])
            except FolderAwayError as error:
                raise FilenameRenameError(AWAY) from error
            raise

    def _picture_paths(
        self, folder: Path, paths: tuple[Path, ...], cover_history: dict[Path, bool]
    ) -> tuple[Path, ...]:
        """A selection sees the current folder. A batch can plan earlier departures."""
        return paths

    def preview(
        self,
        paths: tuple[Path, ...],
        *,
        naming_template: str,
        include_disc_when_single: bool,
        backup_root: Path,
        over_long_only: bool = False,
        defer_album_copies: bool = False,
        include_playlist_files: bool = False,
        whole_albums: bool = False,
        move_folder_rest: bool = False,
        doubtful_folders: bool = False,
    ) -> FilenameRenamePreview:
        """Plan the standard names of ``paths`` (read-only, :meth:`_preview`).

        0.9.2: with ``whole_albums`` an album whose songs are all in ``paths`` may get another
        folder, such as one with its year (``album_name_parts``). An album of which one song
        cannot move keeps its folder for all of them. ``move_folder_rest``: what else is in a
        folder whose songs all leave goes along (``folder_rest_plan``), with ``doubtful_folders``
        also from a folder that doesn't look like one album's own.
        """

        held: dict[str, str] = {}
        cover_history: dict[Path, bool] = {}
        exports = export_lookup(self._session_factory)
        # A whole-album selection votes from the tags on disk. Don't share those
        # votes with a waiting Apply or a different selection in the same Full Auto.
        with album_names_plan(independent=whole_albums):
            while True:
                names = WholeAlbumRename(
                    self._session_factory,
                    template=naming_template,
                    selected=paths if whole_albums and not over_long_only else (),
                    held=held,
                    audio_in=audio_in_album_folder,
                )
                result = self._preview(
                    paths,
                    naming_template=naming_template,
                    include_disc_when_single=include_disc_when_single,
                    backup_root=backup_root,
                    over_long_only=over_long_only,
                    defer_album_copies=defer_album_copies,
                    include_playlist_files=include_playlist_files,
                    names=names,
                    exports=exports,
                    cover_history=cover_history,
                )
                stopped = {
                    song: _why_it_stays(skip)
                    for skip in sorted(result.skipped, key=_skipped_path, reverse=True)
                    for song in names.songs_of((skip.source_path,))
                }
                if stopped.keys() <= held.keys():
                    break
                held = {**stopped, **held}
        if whole_albums and not over_long_only:
            moved = (member.source.path for member in result.plan.members)
            result = replace(
                result, kept_album_folders=names.kept, album_years=names.years_of(moved)
            )
        return self._with_folder_rest(result, move=move_folder_rest, doubtful=doubtful_folders)

    def _with_folder_rest(
        self, preview: FilenameRenamePreview, *, move: bool, doubtful: bool
    ) -> FilenameRenamePreview:
        """Add what moves along with the songs, and name what stays."""

        plan = preview.plan
        companions = [item for item in plan.companion_moves if not item.copy]
        songs, judged = self._songs_with_a_folder(plan)
        rests = (
            plan_folder_rests(
                songs,
                companions,
                self._session_factory,
                reviewed=judged,
                doubtful=doubtful,
                kept_pictures=plan.kept_pictures,
            )
            if move and songs
            else FolderRests()
        )
        if rests.plan is not None:
            plan = bind_rename_folder_rest(plan, rests.plan.ref)
            _require_journal_room(plan)
        return replace(
            preview,
            plan=plan,
            moving_along=() if rests.plan is None else rests.plan.folders,
            staying_files=(*_staying_files(plan.members, rests), *rests.staying),
            cue_sheet_notes=cue_sheet_notes(plan.members),
        )

    def _beside_its_copy(self, settings: UserSettings, targets: Iterable[Path]) -> UserSettings:
        """0.9.13: what happens to a taken name when the library copy of an Inbox song has it. A
        copy that stays keeps it, and the song gets a number. The name of a copy that goes is not
        numbered: it waits for the song."""

        going = None if self._inbox is None else self._inbox.replaces
        copy = self._beside or (None if going is None else going.path)
        if copy is None or _path_key(copy) not in map(_path_key, targets):
            return settings
        way = "number" if self._beside is not None else "report_duplicates"
        return settings.model_copy(update={"tranche_filename_collisions": way})

    def _songs_with_a_folder(
        self, plan: FilenameRenamePlan
    ) -> tuple[Sequence[FilenameRenameMember], bool]:
        """The songs whose old folder may send its other files along, and whether that is decided.
        In an Inbox a folder can have any name, so what its songs are decides there."""

        if plan.inbox is None:
            return plan.members, False
        from beatneat.application.inbox_move import songs_of_own_folders

        return songs_of_own_folders(plan.members, plan.inbox.folder, self._session_factory), True

    def _preview(
        self,
        paths: tuple[Path, ...],
        *,
        naming_template: str,
        include_disc_when_single: bool,
        backup_root: Path,
        over_long_only: bool,
        defer_album_copies: bool,
        include_playlist_files: bool,
        names: WholeAlbumRename,
        exports: Callable[[], LyricExportStore | None],
        cover_history: dict[Path, bool],
    ) -> FilenameRenamePreview:
        """Plan the standard names of ``paths`` (read-only).

        0.8.x (unreleased): a current path over the length limit is renamed to its standard
        name shortened to fit, its folders shortened too only when the name alone cannot fit
        (``domain/naming.place_rendered_mp3_path``). ``over_long_only`` (Library health's
        Shorten names, ``library.paths.check``) renames only the files whose current path a
        write could not keep (``domain/naming.check_kept_path``); every other file counts as
        unchanged.
        """

        if not 1 <= len(paths) <= 256 or len({_path_key(path) for path in paths}) != len(paths):
            raise FilenameRenameError("Select between 1 and 256 distinct Library files.")
        backup = backup_root.absolute()
        with self._session_factory() as session:
            roots = RootRepository(session).list_roots()
            settings = UserSettingsRepository(session).load()
            mutation_roots = available_mutation_roots(roots, settings)
            inventory = InventoryRepository(session)
            records = tuple(inventory.get_by_path(path.absolute()) for path in paths)
        if any(record is None for record in records):
            raise FilenameRenameError(
                "Every selected file must be in the current Library inventory."
            )
        prepared: list[tuple[InventoryRecord, Path, Path]] = []
        skipped: list[FilenameRenameSkip] = []
        folder_warnings: list[str] = []
        unchanged = 0
        fitted: list[Path] = []
        for optional_record in records:
            if optional_record is None:  # narrowed by the all() check above
                raise FilenameRenameError("A selected Library record became unavailable.")
            record = optional_record
            # Only the read-only comparison projects the upcoming tag write. The actual
            # move is planned again from the verified inventory after that write.
            if self._inbox is not None and self._inbox_fields:
                values: dict[str, Any] = {}
                for key in (
                    "album_artist",
                    "album",
                    "title",
                    "artist",
                    "date",
                    "genre",
                    "track_number",
                    "track_total",
                    "disc_number",
                    "disc_total",
                ):
                    if planned := self._inbox_fields.get(key):
                        value = planned[0]
                        values[key] = int(value) if key.startswith(("track_", "disc_")) else value
                record = replace(record, **values)
            source = record.path.absolute()
            containing = [root for root in mutation_roots if source.is_relative_to(root)]
            if self._inbox is not None and self._destination is not None:
                containing = [self._destination]
            if not containing:
                raise FilenameRenameError(
                    f"{source.name} is not inside an available saved Library root."
                )
            library_root = max(containing, key=lambda value: len(value.parts))
            old_root = library_root if self._inbox is None else self._inbox.folder
            if backup.is_relative_to(library_root) or library_root.is_relative_to(backup):
                raise FilenameRenameError("The backup directory must be outside the Library root.")
            limits = filename_limits(settings, library_root)
            metadata, rendered = render_rename_path(
                record,
                names=names,
                naming_template=naming_template,
                include_disc_when_single=include_disc_when_single,
                library_root=library_root,
                limits=limits,
            )
            current_relative = PureWindowsPath(*source.relative_to(old_root).parts)
            if settings.hidden_folders == "make_visible":
                # 0.8.37 (part LA): the rename moves the file out of a hidden folder
                # into the folder's visible spelling.
                current_relative = with_visible_folders(current_relative)
            kept = check_kept_path(with_visible_filename(current_relative), limits)
            if over_long_only and kept.ok:
                unchanged += 1
                continue
            target_relative = place_rendered_mp3_path(
                current_relative_path=current_relative,
                rendered_path=(
                    with_visible_filename(current_relative)
                    if self._inbox is not None and settings.path_update_mode == "keep_current"
                    else full_auto_rendered(source, current_relative, rendered)
                ),
                limits=limits,
                shorten_folders=kept.too_long,
            )
            target = library_root / Path(*target_relative.parts)
            # A song that takes the name of its library copy takes it letter for letter. To
            # playlist files and to a server on a NAS, other letters are another song.
            # A lookalike on a volume that tells two Unicode spellings apart is no evidence.
            if (
                self._inbox
                and (copy := self._inbox.replaces)
                and copy.digest
                and (
                    _path_key(target) == _path_key(copy.path)
                    or (
                        unicodedata.normalize("NFC", str(target)).casefold()
                        == unicodedata.normalize("NFC", str(copy.path)).casefold()
                        and (
                            copy.removal
                            or (
                                _same_existing_file(target, copy.path)
                                and copy.path.stat().st_nlink == 1
                            )
                        )
                    )
                )
            ):
                target = copy.path
            if _path_key(source) == _path_key(target):
                unchanged += 1
                continue
            if warning := names.path_only_warning(
                source,
                target,
                metadata,
                tagged_year=album_year(record.date, record.year),
                library_root=library_root,
                limits=limits,
            ):
                folder_warnings.append(warning)
                unchanged += 1
                continue
            if (refusal := wavpack_path_change_refusal(source, target)) is not None:
                skipped.append(FilenameRenameSkip(source, target, refusal))
                continue
            if not kept.ok:
                fitted.append(source)
            prepared.append((record, library_root, target))
        numbered: dict[Path, Path] = {}
        names_policy = TakenNames(
            self._session_factory, self._beside_its_copy(settings, (row[2] for row in prepared))
        )
        if names_policy.explicit:
            # Reserve the ordinary names first. A suffix must never take another
            # song's place, including a place that is still free on disk.
            reserved = {target for _, _, target in prepared}
            claims: dict[Path, Path] = {}
            for index, (record, root, target) in enumerate(prepared):
                source = record.path.absolute()
                holder = claims.get(target)
                if path_present(target):
                    holder = None
                elif holder is None:
                    claims[target] = source
                    continue
                alternative = names_policy.alternative(
                    source, target, root, reserved=reserved, claimed_by=holder
                )
                if alternative is None or wavpack_path_change_refusal(source, alternative):
                    continue
                numbered[source] = target
                reserved.add(alternative)
                prepared[index] = record, root, alternative
        target_counts: dict[str, int] = {}
        for _record, _root, target in prepared:
            target_key = _path_key(target)
            target_counts[target_key] = target_counts.get(target_key, 0) + 1
        duplicate_targets = {key for key, count in target_counts.items() if count > 1}
        source_keys = {
            _path_key(record.path.absolute()) for record in records if record is not None
        }
        # 0.7.73: who holds each destination in the inventory. A record whose file was removed
        # (unavailable) gives its path up at execute and keeps its evidence under a retired key
        # (``InventoryRepository._retire_unavailable_occupant``); a destination another current
        # record holds is skipped here, so execute never refuses a planned move.
        list_folder = cache(folder_paths)

        @cache
        def picture_paths(folder: Path) -> tuple[Path, ...]:
            return self._picture_paths(folder, list_folder(folder), cover_history)

        check_history = _moving_cover_folders(prepared, picture_paths)
        occupants: dict[str, InventoryRecord | None] = {}
        with self._session_factory() as session:
            inventory = InventoryRepository(session)
            for record, _root, target in prepared:
                folder = record.path.parent
                if folder in check_history and folder not in cover_history:
                    occupant, previous = inventory.rename_destination_with_previous_albums(
                        target, folder
                    )
                    current = _album_key(record)
                    cover_history[folder] = any(
                        all(key) and key != current
                        for key in (
                            (album_artist_key(album_artist, artist), album_title_key(album))
                            for album_artist, artist, album in previous
                        )
                    )
                else:
                    occupant = inventory.get_by_path(target)
                occupants[_path_key(target)] = occupant
        replaced: list[Path] = []
        members_list: list[FilenameRenameMember] = []
        album_keys: dict[Path, tuple[str, str]] = {}
        planned_audio_stems = Counter(
            _path_key(target.with_suffix("")) for _, _, target in prepared
        )
        for record, _root, target in prepared:
            target_key = _path_key(target)
            source_key = _path_key(record.path.absolute())
            occupant = occupants.get(target_key)
            going = self._inbox.replaces if self._inbox else None
            reserved_for_song = bool(
                going
                and going.digest
                and going.removal is None
                and len(prepared) == 1
                and _path_key(going.path) == target_key
                and occupant is not None
                and _path_key(occupant.path) == target_key
                and _same_existing_file(target, going.path)
                and not _same_existing_file(record.path, going.path)
            )
            if (
                occupant is not None
                and not reserved_for_song
                and occupant.id != record.id
                and occupant.status != "unavailable"
                and target_key not in source_keys
                and target_key not in duplicate_targets
            ):
                skipped.append(
                    FilenameRenameSkip(
                        source_path=record.path.absolute(),
                        target_path=target,
                        reason=(
                            "The destination belongs to another current Library record; rescan "
                            "its folder first."
                        ),
                    )
                )
                continue
            if target_key in duplicate_targets:
                skipped.append(
                    FilenameRenameSkip(
                        source_path=record.path.absolute(),
                        target_path=target,
                        reason="Multiple selected files would use the same destination.",
                        name_conflict="songs",
                    )
                )
                continue
            if target_key in source_keys and target_key != source_key:
                skipped.append(
                    FilenameRenameSkip(
                        source_path=record.path.absolute(),
                        target_path=target,
                        reason="The destination is another selected source.",
                    )
                )
                continue
            if (
                not reserved_for_song
                and path_present(target)
                and not _same_existing_file(record.path, target)
            ):
                skipped.append(
                    FilenameRenameSkip(
                        source_path=record.path.absolute(),
                        target_path=target,
                        reason="The proposed destination already exists.",
                    )
                )
                continue
            source = record.path.absolute()
            try:
                lyrics_notes: list[str] = []
                companions = rename_companions(
                    exports,
                    source,
                    target,
                    list_folder(source.parent),
                    list_folder(target.parent),
                    library_root=_root,
                    notes=lyrics_notes,
                )
                if companions and planned_audio_stems[_path_key(target.with_suffix(""))] > 1:
                    raise CompanionFileError(
                        "Multiple tracks would share the proposed companion names."
                    )
            except (CompanionFileError, OSError) as exc:
                skipped.append(FilenameRenameSkip(source, target, str(exc)))
                continue
            identity = self._capture_song(source)
            # 0.9.13: in an Inbox folder another program can still be writing it.
            if (source in numbered or self._inbox is not None) and (
                identity.size_bytes,
                identity.modified_time_ns,
            ) != (record.size_bytes, record.modified_time_ns):
                skipped.append(
                    FilenameRenameSkip(
                        source,
                        target,
                        "The file changed since the last scan. Scan it, then check again.",
                        changed_since_scan=True,
                    )
                )
                continue
            if occupant is not None and occupant.id != record.id:
                replaced.append(target)
            album_keys[source] = _album_key(record)
            members_list.append(
                FilenameRenameMember(
                    source=identity,
                    target_path=target,
                    library_root=_root,
                    companions=companions,
                    lyrics_notes=tuple(lyrics_notes),
                )
            )
        members, folder_skips = _with_folder_companions(
            members_list,
            album_keys,
            picture_paths,
            copy_images=settings.copy_shared_album_images and not defer_album_copies,
            intake_folders=settings.intake_folders,
            full_auto_intake=self._full_auto_intake and settings.intake_full_auto,
            granted=self._inbox is not None,
            mixed={folder for folder, others in cover_history.items() if others},
        )
        skipped.extend(folder_skips)
        holds, image_notes = plan_folder_images(
            {member.source.path: member.target_path for member in members_list},
            (move for member in members for move in member.companions),
            {skip.source_path: skip.reason for skip in skipped},
            blocked_roles={
                skip.source_path: skip.image_conflict.role
                for skip in skipped
                if skip.image_conflict
            },
            list_folder=list_folder,
        )
        if holds:
            skipped.extend(
                FilenameRenameSkip(
                    member.source.path, member.target_path, holds[member.source.path]
                )
                for member in members
                if member.source.path in holds
            )
            members = tuple(member for member in members if member.source.path not in holds)
        image_notes += tuple(
            f"{move.source.path.name} goes along. Songs of another album were in "
            f"{move.source.path.parent.name} before, so check that it is the right cover."
            for member in members
            for move in member.companions
            if move.shared_folder
            and not move.copy
            and check_history.get(move.source.path.parent) == move.source.path
            and cover_history.get(move.source.path.parent)
        )
        image_notes += tuple(
            picture.note for member in members for picture in member.matching_pictures
        )
        retained_targets = {member.target_path for member in members}
        playlist_edits: tuple[PlaylistEdit, ...] = ()
        playlist_problems: tuple[PlaylistProblem, ...] = ()
        playlist_notes: tuple[PlaylistProblem, ...] = ()
        if include_playlist_files and settings.playlist_files_follow_changes and members:
            from beatneat.application.playlist_file_updates import (
                PlaylistReview,
                library_search,
                plan_playlist_review,
            )

            try:
                # 0.8.61: the playlist index finds the playlists that name a moving file.
                playlist_review = plan_playlist_review(
                    (ScanRoot(root.path, root.recursive) for root in roots if root.available),
                    {member.source.path: member.target_path for member in members},
                    search=library_search(self._session_factory, settings),
                )
                # An Inbox folder is no library folder. Playlists that came with the songs lie
                # beside them, and only these folders are read. One that can't be read stays
                # there as it is, and holds no song up.
                beside = (
                    plan_playlist_review(
                        (
                            ScanRoot(folder, False)
                            for folder in dict.fromkeys(m.source.path.parent for m in members)
                        ),
                        {member.source.path: member.target_path for member in members},
                    )
                    if self._inbox is not None
                    else PlaylistReview()
                )
            except CompanionFileError as exc:
                raise FilenameRenameError(str(exc)) from exc
            known = {_path_key(edit.path) for edit in playlist_review.edits}
            playlist_edits = tuple(
                sorted(
                    (
                        *playlist_review.edits,
                        # The album folder may go with its last song, the Inbox folder stays.
                        *(
                            replace(edit, library_root=self._inbox.folder)
                            for edit in beside.edits
                            if self._inbox is not None and _path_key(edit.path) not in known
                        ),
                    ),
                    key=lambda edit: _path_key(edit.path),
                )
            )
            playlist_problems = playlist_review.problems
            playlist_notes = playlist_review.notes
        plan_id = _calculate_plan_id(
            naming_template=naming_template,
            include_disc_when_single=include_disc_when_single,
            backup_root=backup,
            members=members,
            playlist_edits=playlist_edits,
            inbox=self._inbox,
        )
        plan = FilenameRenamePlan(
            plan_id=plan_id,
            naming_template=naming_template,
            include_disc_when_single=include_disc_when_single,
            backup_root=backup,
            members=members,
            playlist_edits=playlist_edits,
            inbox=self._inbox,
        )
        if members:
            _require_journal_room(plan)
        if playlist_edits:
            from beatneat.application.filename_playlist_recovery import (
                require_filename_playlist_paths,
            )

            _validate_plan(plan)
            require_filename_playlist_paths(plan, settings)
        return FilenameRenamePreview(
            plan=plan,
            requested_count=len(paths),
            unchanged_count=unchanged,
            folder_warnings=tuple(folder_warnings),
            numbered_names=tuple(
                (member.source.path, numbered[member.source.path], member.target_path)
                for member in members
                if member.source.path in numbered
            ),
            skipped=tuple(skipped),
            folder_image_notes=image_notes,
            replaced_unavailable_paths=tuple(path for path in replaced if path in retained_targets),
            playlist_problems=playlist_problems,
            playlist_notes=playlist_notes,
            renamed_to_fit=tuple(
                source
                for source in fitted
                if any(_path_key(member.source.path) == _path_key(source) for member in members)
            ),
        )

    def execute(
        self,
        plan: FilenameRenamePlan,
        *,
        confirmation_id: str,
        completed_folder_operations: Mapping[Path, str] | None = None,
        backing_up: Callable[[], None] | None = None,
        applied: Sequence[str] = (),
        before_intent: Callable[[], None] | None = None,
        on_intent: Callable[[Session, str], None] | None = None,
    ) -> FilenameRenameReceipt:
        """Run one confirmed plan. 0.8.64: ``backing_up`` is called just before the first backup
        is made (the desktop's recovery reservation: a rename refused before it left no copy).
        0.8.67: ``applied`` names the Apply whose tags were written first."""

        from beatneat.application.recovery_availability import running

        operation_id = uuid4().hex
        with running(operation_id), playlist_turn(plan.playlist_edits, error=FilenameRenameError):
            _require_full_sources(plan)
            if plan.waits_for_copy or confirmation_id != plan.plan_id or plan.inbox != self._inbox:
                raise FilenameRenameError(_NEW_PREVIEW)
            folders = self._folders(plan)
            songs, judged = self._songs_with_a_folder(plan)
            with self._folder_rest.along_with(
                operation_id,
                plan.folder_rest,
                songs,
                [item for item in plan.companion_moves if not item.copy],
                last_song=judged or len(plan.members) == 1,
                kept_pictures=plan.kept_pictures,
            ):
                return self._execute(
                    plan,
                    operation_id,
                    folders,
                    confirmation_id=confirmation_id,
                    completed_folder_operations=completed_folder_operations,
                    backing_up=backing_up,
                    applied=applied,
                    before_intent=before_intent,
                    on_intent=on_intent,
                )

    def _folders(self, plan: FilenameRenamePlan) -> MoveFolders:
        """The library and Inbox folders of a plan, as its run begins. Refuses when one is away."""

        try:
            return plan_folders(self._session_factory, plan)
        except FolderAwayError as error:
            # A folder that moved is not away. Undo of a change from before that says so.
            moved = moved_note(self._session_factory, str(error.filename))
            raise FilenameRenameError(AWAY if moved is None else f"{AWAY} {moved}") from error

    def _execute(
        self,
        plan: FilenameRenamePlan,
        operation_id: str,
        folders: MoveFolders,
        *,
        confirmation_id: str,
        completed_folder_operations: Mapping[Path, str] | None,
        backing_up: Callable[[], None] | None,
        applied: Sequence[str],
        before_intent: Callable[[], None] | None,
        on_intent: Callable[[Session, str], None] | None,
    ) -> FilenameRenameReceipt:
        from beatneat.application.filename_playlist_recovery import (
            commit_filename_playlists,
            guard_rename_plan,
            prepare_filename_playlists,
            publish_filename_playlists,
            require_filename_playlist_paths,
        )
        from beatneat.application.kept_playlists import settle_or_keep
        from beatneat.application.playlist_file_transactions import (
            PlaylistSwaps,
            discard_prepared_playlist_swaps,
        )

        if not plan.members:
            raise FilenameRenameError("No filename updates need execution.")
        _validate_plan(plan)
        if confirmation_id != plan.plan_id:
            raise FilenameRenameError(_NEW_PREVIEW)

        guard_rename_plan(self._session_factory, plan)

        def require_departures() -> None:
            if not plan.folder_departures:
                return
            from beatneat.application.apply_companions import require_folder_departures
            from beatneat.db.file_transaction_repository import FileTransactionEventStore

            try:
                require_folder_departures(
                    plan.folder_departures,
                    completed=completed_folder_operations or {},
                    file_events=FileTransactionEventStore(self._session_factory),
                )
            except MetadataMutationError as exc:
                raise FilenameRenameError(str(exc)) from exc

        require_departures()
        if plan.playlist_edits:
            from beatneat.application.playlist_file_updates import require_playlist_roots

            try:
                require_playlist_roots(
                    plan.playlist_edits,
                    self._session_factory,
                    require_resolved_removals=True,
                    inbox=None if plan.inbox is None else plan.inbox.folder,
                )
            except (MetadataMutationError, OSError) as exc:
                raise FilenameRenameError(str(exc)) from exc
            with self._session_factory() as session:
                require_filename_playlist_paths(plan, UserSettingsRepository(session).load())
        backup_paths, companion_backups = _backup_paths(plan, operation_id)
        payload = _event_payload(plan, backup_paths, companion_backups, fields_set=True)
        if applied:
            payload[FOLLOWS_APPLY] = list(applied)
        with navidrome_moves.move_intent(
            self._session_factory,
            (member.target_path for member in plan.members),
            error=FilenameRenameError,
        ):
            if before_intent is not None:
                before_intent()
            if on_intent is None:
                checkpoint = self._events.append(
                    operation_id=operation_id,
                    transaction_kind="filename_apply",
                    event_type="INTENT_RECORDED",
                    payload=payload,
                )
            else:
                with self._session_factory.begin() as session:
                    checkpoint = self._events.append_in_session(
                        session,
                        operation_id=operation_id,
                        transaction_kind="filename_apply",
                        event_type="INTENT_RECORDED",
                        payload=payload,
                    )
                    on_intent(session, operation_id)
        completed: list[CompletedMove] = []
        playlist_swaps = PlaylistSwaps()
        playlists_started = False
        try:
            album_folders = self._preflight_current(plan)
            _require_retained_album_owner(plan)
            from beatneat.application.filename_recovery import (
                incoming_snapshot,
                record_filename_preflight,
            )

            preflight = record_filename_preflight(
                plan, checkpoint, self._events, self._session_factory
            )
            if backing_up is not None:
                backing_up()
            for backup_path, item in zip(
                (*backup_paths, *companion_backups),
                plan.moves,
                strict=True,
            ):
                _verified_copy(item.source.path, backup_path, item.source)
            if plan.playlist_edits:
                playlist_swaps = prepare_filename_playlists(
                    plan, checkpoint, self._events, self._session_factory
                )
            for _, _, _, pictures in album_folders:
                require_matching_pictures(pictures)
            for index, member in enumerate(plan.members):
                self._move_member(member, operation_id=operation_id, folders=folders)
                completed.append(member)
                track_moves = tuple(move for move in member.companions if not move.shared_folder)
                if track_moves:
                    _check_track_companion_owner(member)
                for item in track_moves:
                    self._move_member(item, operation_id=operation_id, folders=folders)
                    completed.append(item)
                if track_moves:
                    _check_track_companion_owner(member)
                checkpoint = self._events.append(
                    operation_id=operation_id,
                    transaction_kind="filename_apply",
                    event_type="MEMBER_COMMITTED",
                    payload={**payload, "member_index": index},
                )
            _require_retained_album_owner(plan)
            # What this Rename itself put into a folder since: another album may take the place of
            # the one whose images are still to move. Any other audio there refuses them.
            arrived = {
                _path_key(path)
                for member in plan.members
                for path in (
                    member.target_path,
                    *(item.target_path for item in member.companions if not item.shared_folder),
                )
            }
            for folder, destination, expected, pictures in album_folders:
                if expected and expected[0].copy:
                    require_published_album_identity(folder, destination)
                    published: list[Path] = []
                    for item in expected:
                        require_album_copy_destination(destination, published=published)
                        completed.append(_publish_album_copy(item, plan.backup_root, operation_id))
                        published.append(item.target_path)
                        arrived.add(_path_key(item.target_path))
                    require_album_copy_destination(destination, published=published)
                    if any(not _matches(item.target_path, item.source) for item in expected):
                        raise FilenameRenameError("A published album image copy changed.")
                    require_published_album_identity(folder, destination)
                    continue
                if expected or pictures:
                    require_departures()
                paths = [path for path in folder_paths(folder) if _path_key(path) not in arrived]
                if any(is_audio_name(path) for path in paths):
                    raise FilenameRenameError("The folder gained audio before its images moved.")
                same: list[MatchingPicture] = []
                moves = album_companion_moves(
                    paths, folder_paths(destination), destination, matching_pictures=same
                )
                if moves != expected or tuple(same) != pictures:
                    raise FilenameRenameError("The folder or its images changed after preview.")
                for item in expected:
                    self._move_member(item, operation_id=operation_id, folders=folders)
                    completed.append(item)
                    arrived.add(_path_key(item.target_path))
                require_album_destination_roles(expected, destination)
                if expected or pictures:
                    require_departures()
            if playlist_swaps:
                playlists_started = True
                publish_filename_playlists(
                    plan, checkpoint, playlist_swaps, self._events, self._session_factory
                )
                commit_filename_playlists(
                    plan, checkpoint, self._events, self._session_factory, preflight=preflight
                )
                discard_prepared_playlist_swaps(playlist_swaps, operation_id)
                return FilenameRenameReceipt(
                    operation_id, plan, backup_paths, companion_backups, plan.lyrics_notes
                )
            with self._session_factory.begin() as session:
                inventory = InventoryRepository(session)
                for index, member in enumerate(plan.members):
                    current = _verified_destination(member.target_path, member.source)
                    inventory.relocate_filename_only(
                        source_path=member.source.path,
                        target_path=member.target_path,
                        size_bytes=current.size_bytes,
                        modified_time_ns=current.modified_time_ns,
                        previous=incoming_snapshot(preflight, index, member.source),
                        inspect_changed=inspect_media,
                    )
        except Exception as exc:
            playlist_restored = not playlists_started or settle_or_keep(
                self._session_factory,
                playlist_swaps,
                operation_id,
                backups=backup_paths[0].parent,
                commit=False,
            )
            problems: list[Exception] = [exc]
            away = folders.away()
            recovered = playlist_restored and self._restore_moves(
                reversed(completed), operation_id=operation_id, folders=folders, problems=problems
            )
            recovered = recovered and not _requires_recovery(exc)
            waits = not recovered and self._keep_waiting(plan, operation_id, problems, folders)
            if not waits:
                self._close(
                    plan, checkpoint, "ROLLED_BACK" if recovered else "RECOVERY_REQUIRED", payload
                )
            if recovered:
                discard_prepared_playlist_swaps(playlist_swaps, operation_id)
            if not completed and recovered and away:
                raise FilenameRenameError(AWAY) from exc
            if not completed and recovered and isinstance(exc, FilenameRenameError):
                raise
            message = RENAME_ROLLED_BACK if recovered else RENAME_RECOVERY
            if isinstance(exc, (FilenameRenameError, CompanionFileError)):
                message += f" {exc}"
            raise FilenameRenameError(
                f"The Rename {_WAITS}" if waits else message,
                code=(
                    "filename_rename_rolled_back"
                    if recovered
                    else "filename_rename_recovery_required"
                ),
            ) from exc
        self._close(plan, checkpoint, "COMMITTED", payload)
        return FilenameRenameReceipt(
            operation_id, plan, backup_paths, companion_backups, plan.lyrics_notes
        )

    def _close(
        self,
        plan: FilenameRenamePlan,
        checkpoint: FilenameRenameEvent,
        outcome: Literal["COMMITTED", "ROLLED_BACK", "RECOVERY_REQUIRED"],
        payload: dict[str, object],
    ) -> None:
        """Record the last event. While the library is locked, the Rename waits on Home."""
        from beatneat.application import recovery_availability as availability

        try:
            if outcome == "COMMITTED" and any(
                isinstance(item, ExportMove) for item in plan.companion_moves
            ):
                with self._session_factory.begin() as session:
                    record_transfers(
                        session,
                        plan.companion_moves,
                        checkpoint.operation_id,
                        parent_id=checkpoint.parent_operation_id,
                        preflight=self._events.recovery_evidence(checkpoint.operation_id).get(
                            -1, []
                        )
                        if checkpoint.parent_operation_id
                        else (),
                    )
                    self._events.append_in_session(
                        session,
                        operation_id=checkpoint.operation_id,
                        parent_operation_id=checkpoint.parent_operation_id,
                        transaction_kind=checkpoint.transaction_kind,
                        event_type=outcome,
                        payload=payload,
                    )
                return
            self._events.append(
                operation_id=checkpoint.operation_id,
                parent_operation_id=checkpoint.parent_operation_id,
                transaction_kind=checkpoint.transaction_kind,
                event_type=outcome,
                payload=payload,
            )
        except Exception as error:
            if availability.unavailable(error):
                self._wait(plan, checkpoint.operation_id)
            raise

    def _keep_waiting(
        self,
        plan: FilenameRenamePlan,
        operation_id: str,
        problems: Sequence[Exception],
        here: MoveFolders,
    ) -> bool:
        """A file in use or a drive that went away is not a reason to give a Rename up.

        The start and Try again now then finish it or put the songs back, from what they find.
        """
        from beatneat.application import recovery_availability as availability

        paths, folders = recovery_places(plan)
        with availability.recovery_run():
            if (
                not here.away()
                and not any(availability.unavailable(error) for error in problems)
                and availability.accessible(paths, folders=folders)
            ):
                return False
            self._wait(plan, operation_id)
            return True

    def _wait(self, plan: FilenameRenamePlan, operation_id: str) -> None:
        from beatneat.application import recovery_availability as availability

        head = self._events.load_transaction(operation_id)[-1]
        paths, _ = recovery_places(plan)
        availability.defer(self._session_factory, "rename", operation_id, head.sequence, paths)

    def undo(self, operation_id: str) -> FilenameRenameReceipt:
        from beatneat.application.recovery_availability import running

        undo_id = uuid4().hex
        plan = self.committed_receipt(operation_id).plan
        folders = self._folders(plan)
        with (
            running(undo_id),
            playlist_turn(plan.playlist_edits, error=FilenameRenameError),
            self._folder_rest.back_with(operation_id, plan.folder_rest),
        ):
            return self._undo(operation_id, undo_id, folders)

    def _undo(self, operation_id: str, undo_id: str, folders: MoveFolders) -> FilenameRenameReceipt:
        from beatneat.application.filename_playlist_recovery import (
            commit_filename_playlists,
            guard_rename_plan,
            prepare_filename_playlists,
            publish_filename_playlists,
            require_filename_playlist_paths,
        )
        from beatneat.application.kept_playlists import take_undo_back
        from beatneat.application.playlist_file_transactions import (
            PlaylistSwaps,
            discard_prepared_playlist_swaps,
        )
        from beatneat.application.playlist_file_updates import require_playlist_roots

        committed = self.preview_undo(operation_id)
        plan = committed.plan
        guard_rename_plan(self._session_factory, plan)
        backup_paths = committed.backup_paths
        companion_backups = committed.companion_backup_paths
        # The Undo's journal equals its Apply's: it records the fields set only when the
        # Apply did (an Apply journaled before 0.8.64 stays unknown).
        applied = self._events.load_transaction(operation_id)
        payload = _event_payload(
            plan,
            backup_paths,
            companion_backups,
            fields_set=bool(applied) and FIELDS_SET_KEY in applied[-1].payload,
        )
        if applied and FOLLOWS_APPLY in applied[-1].payload:
            payload[FOLLOWS_APPLY] = applied[-1].payload[FOLLOWS_APPLY]
        if plan.playlist_edits:
            try:
                require_playlist_roots(
                    plan.playlist_edits,
                    self._session_factory,
                    require_resolved_removals=True,
                    inbox=None if plan.inbox is None else plan.inbox.folder,
                )
            except (MetadataMutationError, OSError) as exc:
                raise FilenameRenameError(str(exc)) from exc
            self.require_undo_layout(committed)
            with self._session_factory() as session:
                require_filename_playlist_paths(plan, UserSettingsRepository(session).load())
        with navidrome_moves.move_intent(
            self._session_factory,
            (member.source.path for member in plan.members),
            error=FilenameRenameError,
        ):
            checkpoint = self._events.append(
                operation_id=undo_id,
                parent_operation_id=operation_id,
                transaction_kind="filename_undo",
                event_type="INTENT_RECORDED",
                payload=payload,
            )
        restored: list[CompanionMove] = []
        moving: RenameMove | None = None
        playlist_swaps = PlaylistSwaps()
        playlists_started = False
        try:
            gone, _left = self.require_undo_layout(committed)
            result = replace(committed, operation_id=undo_id, left_lyrics=gone)
            from beatneat.application.filename_recovery import (
                incoming_snapshot,
                record_filename_preflight,
            )

            preflight = record_filename_preflight(
                plan, checkpoint, self._events, self._session_factory, left=committed.left_lyrics
            )
            if plan.playlist_edits:
                playlist_swaps = prepare_filename_playlists(
                    plan, checkpoint, self._events, self._session_factory
                )
            for reverse_index, member in enumerate(reversed(plan.members)):
                moves: tuple[RenameMove, ...] = (*reversed(member.companions), member)
                for item in moves:
                    if isinstance(item, ExportMove) and item.export_id in gone:
                        continue
                    moving = item
                    reverse = (
                        _retire_album_copy(
                            item, platform_paths.managed_path(plan.backup_root), undo_id, folders
                        )
                        if isinstance(item, CompanionMove) and item.copy
                        else _reverse_move(item)
                    )
                    if not isinstance(item, CompanionMove) or not item.copy:
                        self._move_member(reverse, operation_id=undo_id, folders=folders)
                    restored.append(reverse)
                checkpoint = self._events.append(
                    operation_id=undo_id,
                    parent_operation_id=operation_id,
                    transaction_kind="filename_undo",
                    event_type="MEMBER_RESTORED",
                    payload={**payload, "member_index": len(plan.members) - reverse_index - 1},
                )
            moving = None
            if plan.playlist_edits:
                playlists_started = True
                settled = publish_filename_playlists(
                    plan, checkpoint, playlist_swaps, self._events, self._session_factory
                )
                commit_filename_playlists(
                    plan,
                    checkpoint,
                    self._events,
                    self._session_factory,
                    preflight=preflight,
                    playlists_left=settled.named,
                )
                discard_prepared_playlist_swaps(playlist_swaps, undo_id)
                return replace(result, playlists_left=settled.named)
            with self._session_factory.begin() as session:
                inventory = InventoryRepository(session)
                for index, member in enumerate(plan.members):
                    current = _verified_destination(member.source.path, member.source)
                    inventory.relocate_filename_only(
                        source_path=member.target_path,
                        target_path=member.source.path,
                        size_bytes=current.size_bytes,
                        modified_time_ns=current.modified_time_ns,
                        previous=incoming_snapshot(preflight, index, member.source),
                        inspect_changed=inspect_media,
                    )
        except Exception as exc:
            playlist_restored = not playlists_started or take_undo_back(
                self._session_factory,
                playlist_swaps,
                undo_id,
                backups=committed.backup_paths[0].parent,
            )
            problems: list[Exception] = [exc]
            away = folders.away()
            recovered = playlist_restored and self._restore_moves(
                reversed(restored), operation_id=undo_id, folders=folders, problems=problems
            )
            recovered = recovered and not _requires_recovery(exc)
            waits = not recovered and self._keep_waiting(plan, undo_id, problems, folders)
            if not waits:
                self._close(
                    plan, checkpoint, "ROLLED_BACK" if recovered else "RECOVERY_REQUIRED", payload
                )
            if recovered:
                discard_prepared_playlist_swaps(playlist_swaps, undo_id)
            if recovered and away:
                raise FilenameRenameError(AWAY, code="filename_rename_rolled_back") from exc
            if recovered and moving is None and isinstance(exc, FilenameRenameError):
                raise
            raise FilenameRenameError(
                _not_undone(exc, moving)
                if recovered
                else f"The Undo of the Rename {_WAITS}"
                if waits
                else RENAME_RECOVERY,
                code=(
                    "filename_rename_rolled_back"
                    if recovered
                    else "filename_rename_recovery_required"
                ),
            ) from exc
        self._close(plan, checkpoint, "COMMITTED", payload)
        return result

    def require_undo_layout(
        self, committed: FilenameRenameReceipt
    ) -> tuple[frozenset[str], tuple[PlaylistLeft, ...]]:
        """Check the current files, destinations and backups without recording intent. Returns the
        exported lyrics and (0.9.10) the playlists that stay as they are."""
        plan = committed.plan
        self._folders(plan)
        try:
            with self._session_factory() as session:
                gone = retired_exports(session, plan.companion_moves, committed.operation_id)
            gone |= committed.left_lyrics
        except CompanionFileError as exc:
            raise FilenameRenameError(str(exc)) from exc
        if plan.folder_departures:
            from beatneat.application.apply_companions import require_original_album_owners

            original = plan.members[0].source.path
            try:
                require_original_album_owners(
                    original, folder_paths(original.parent), plan.folder_departures
                )
            except MetadataMutationError as exc:
                raise FilenameRenameError(str(exc)) from exc
        _check_returning_covers(plan, roles_only=True)
        # 0.9.12: every file that stops the Undo, so the person can see to them all at once.
        stops: list[tuple[Path, str]] = []
        for item, backup in zip(
            plan.moves,
            (*committed.backup_paths, *committed.companion_backup_paths),
            strict=True,
        ):
            if (reason := self._undo_stop(item, backup, gone)) is not None:
                stops.append((item.target_path, reason))
        if stops:
            raise FilenameRenameError(_undo_refusal(stops))
        return gone, self._undo_playlists_left(committed)

    def _undo_stop(self, item: RenameMove, backup: Path, gone: frozenset[str]) -> str | None:
        """Why this file can't get its old name back, or None."""

        target = item.target_path
        lost_backup = f'Undo refused. The backup changed or is missing for "{target}".'
        changed = f'Undo refused. The renamed file changed or is missing. "{target}"'
        if isinstance(item, ExportMove):
            if not _matches(platform_paths.managed_path(backup), item.source):
                return lost_backup
            if item.export_id in gone:
                return None
            try:
                item.check(target)
            except (OSError, CompanionFileError, MetadataMutationError):
                return changed
        if (
            (not isinstance(item, CompanionMove) or not item.copy)
            and path_present(item.source.path)
            and _path_key(item.source.path) != _path_key(target)
        ):
            return f'Undo refused. The original name is in use for "{target}".'
        if not _matches(target, item.source):
            if isinstance(item, FilenameRenameMember):
                from beatneat.application.external_edits import external_edit

                with self._session_factory() as session:
                    settings = UserSettingsRepository(session).load()
                external_edit(
                    settings,
                    self._session_factory,
                    target,
                    item.source.size_bytes,
                    item.source.modified_time_ns,
                    item.source.sha256_hex,
                )
            return changed
        if not _matches(platform_paths.managed_path(backup), item.source):
            return lost_backup
        return None

    def _undo_playlists_left(self, committed: FilenameRenameReceipt) -> tuple[PlaylistLeft, ...]:
        """0.9.10: the playlists that an Undo leaves as they are now. It refuses when one can't be
        read, or has no whole copy of its first lines."""

        from beatneat.application.playlists_left import worth_naming

        plan = committed.plan
        left: list[PlaylistLeft] = []
        if plan.playlist_edits:
            from beatneat.application.filename_playlist_recovery import returning_songs
            from beatneat.application.playlist_file_transactions import (
                playlist_backup,
                undo_leaves_playlist,
            )

            for edit in plan.playlist_edits:
                backup = platform_paths.managed_path(
                    playlist_backup(committed.backup_paths[0].parent, edit)
                )
                # 0.9.8: or only its own entries can be put back.
                others = partial(self._events.shared_playlist_lines, committed.operation_id, edit)
                try:
                    stays = undo_leaves_playlist(edit, backup, others, returning_songs(plan))
                except CompanionFileError as exc:
                    raise FilenameRenameError(str(exc)) from exc
                if stays is not None:
                    left.append(stays)
        return worth_naming(left)

    def preview_undo(self, operation_id: str) -> FilenameRenameReceipt:
        """Name edited or missing exports before the person confirms the song's return."""
        receipt = self.committed_receipt(operation_id)
        if "COMMITTED" in self._events.undo_heads(operation_id):
            raise FilenameRenameError("Undo refused. This Rename has already been undone.")
        moves = receipt.plan.companion_moves
        receipt = replace(
            receipt,
            plain_image_notes=_check_returning_covers(receipt.plan),
            recovered_covers=recovered_cover_notes(
                {member.source.path: member.target_path for member in receipt.plan.members}, moves
            ),
            playlists_left=self._undo_playlists_left(receipt),
        )
        if not any(isinstance(move, ExportMove) for move in moves):
            return receipt
        try:
            left = changed_exports(self._session_factory, moves, operation_id)
        except CompanionFileError as exc:
            raise FilenameRenameError(str(exc)) from exc
        return replace(receipt, left_lyrics=frozenset(left), lyrics_notes=tuple(left.values()))

    def committed_receipt(
        self, operation_id: str, *, undo_of: str | None = None
    ) -> FilenameRenameReceipt:
        """Read a committed Rename, or the specific Undo the desktop asked the server to run."""

        events = self._events.load_transaction(operation_id)
        if not events or events[-1].event_type != "COMMITTED":
            raise FilenameRenameError(
                "Undo refused. This Rename did not finish, so it has no Undo. Refresh Activity to "
                "see where its files are."
            )
        if (
            events[-1].transaction_kind != ("filename_undo" if undo_of else "filename_apply")
            or events[-1].parent_operation_id != undo_of
        ):
            raise FilenameRenameError("The Rename receipt does not match the requested operation.")
        payload = events[-1].payload
        plan = _deserialize_plan(_required_text(payload, "plan_document"))
        backup_paths = tuple(Path(value) for value in _required_text_list(payload, "backup_paths"))
        companion_backups = (
            tuple(Path(value) for value in _required_text_list(payload, "companion_backup_paths"))
            if plan.companion_moves
            else ()
        )
        if len(backup_paths) != len(plan.members) or (
            plan.companion_moves
            # Undo records the original Rename's backups under its own transaction ID.
            and (backup_paths, companion_backups) != _backup_paths(plan, undo_of or operation_id)
        ):
            raise FilenameRenameError("Filename transaction backup evidence is incomplete.")
        return FilenameRenameReceipt(
            operation_id,
            plan,
            backup_paths,
            companion_backups,
            plan.lyrics_notes,
            playlists_left=self._events.playlists_left(operation_id) if undo_of else (),
        )

    def _preflight_current(self, plan: FilenameRenamePlan) -> tuple[AlbumFolder, ...]:
        list_folder = cache(folder_paths)
        exports = export_lookup(self._session_factory)
        for member in plan.members:
            if isinstance(member.source, QuickSource):
                matches = quick_source(member.source.path).for_move() == member.source
            else:
                matches = _matches(member.source.path, member.source)
            if not matches:
                raise FilenameRenameError(
                    f"The source changed after preview: {member.source.path.name}"
                )
            if (
                refusal := wavpack_path_change_refusal(member.source.path, member.target_path)
            ) is not None:
                raise FilenameRenameError(refusal)
            if path_present(member.target_path) and not _same_existing_file(
                member.source.path, member.target_path
            ):
                raise FilenameRenameError(
                    f"The proposed destination appeared after preview: {member.target_path}"
                )
            try:
                notes: list[str] = []
                current = rename_companions(
                    exports,
                    member.source.path,
                    member.target_path,
                    list_folder(member.source.path.parent),
                    list_folder(member.target_path.parent),
                    library_root=member.library_root,
                    notes=notes,
                )
                if tuple(notes) != member.lyrics_notes:
                    raise FilenameRenameError("The lyrics files changed after preview.")
            except CompanionFileError as exc:
                raise FilenameRenameError(str(exc)) from exc
            if current != tuple(item for item in member.companions if not item.shared_folder):
                raise FilenameRenameError("The companion files changed after preview.")
        album_folders: list[AlbumFolder] = []
        with self._session_factory() as session:
            inventory = InventoryRepository(session)
            settings = UserSettingsRepository(session).load()
            intake_folders = settings.intake_folders
            for source_folder, group in _members_by_folder(plan.members).items():
                expected = tuple(
                    move for member in group for move in member.companions if move.shared_folder
                )
                pictures = tuple(
                    picture for member in group for picture in member.matching_pictures
                )
                bound = bool(expected or pictures)
                if plan.inbox is not None:
                    if any(move.copy for move in expected):
                        raise FilenameRenameError("The confirmed Inbox album changed.")
                    if not bound:
                        continue
                elif self._full_auto_intake and bound:
                    if (
                        not settings.intake_full_auto
                        or not is_manual_lane(source_folder, intake_folders)
                        or any(move.copy for move in expected)
                        or not intake_cover_only(list_folder(source_folder))
                    ):
                        raise FilenameRenameError("The confirmed intake album changed.")
                elif is_manual_lane(source_folder, intake_folders):
                    if bound:
                        raise FilenameRenameError(
                            "The source is now in an intake folder. Preview Rename again."
                        )
                    continue
                if not bound and any(
                    member.target_path.parent == source_folder for member in group
                ):
                    continue
                try:
                    source_paths = list_folder(source_folder)
                    destination = _album_move_destination(group, source_folder, source_paths)
                    if expected and expected[0].copy:
                        destinations = {member.target_path.parent for member in group} - {
                            source_folder
                        }
                        if len(destinations) == 1:
                            copy_target = next(iter(destinations))
                            current = album_copy_moves(
                                source_paths,
                                list_folder(copy_target),
                                copy_target,
                                {
                                    member.source.path: None
                                    for member in group
                                    if member.target_path.parent == copy_target
                                },
                            )
                            if current == expected:
                                album_folders.append((source_folder, copy_target, expected, ()))
                                continue
                        raise FilenameRenameError("The folder or its images changed after preview.")
                    if destination is None and not bound:
                        continue
                    keys = {
                        _album_key(inventory.get_by_path(member.source.path)) for member in group
                    }
                    if destination is not None and _single_album(keys):
                        same: list[MatchingPicture] = []
                        current_folder = album_companion_moves(
                            source_paths,
                            list_folder(destination),
                            destination,
                            matching_pictures=same,
                        )
                        if current_folder == expected and tuple(same) == pictures:
                            album_folders.append((source_folder, destination, expected, pictures))
                            continue
                    elif not bound:
                        continue
                except CompanionFileError as exc:
                    raise FilenameRenameError(str(exc)) from exc
                raise FilenameRenameError("The folder or its images changed after preview.")
        return tuple(album_folders)

    @staticmethod
    def _move_member(
        member: RenameMove,
        *,
        operation_id: str,
        folders: MoveFolders,
        file_object: os.stat_result | None = None,
    ) -> None:
        source = member.source.path
        target = member.target_path
        _assert_no_reparse_components(target)
        try:
            folders.make(target.parent)
        except FolderAwayError as error:
            raise FilenameRenameError(AWAY) from error
        if isinstance(member, ExportMove):
            try:
                move_exported_lyrics(member)
            except (OSError, CompanionFileError, MetadataMutationError) as error:
                if path_present(target) and not path_present(source):
                    raise FilenameRenameError(
                        f"Check the lyrics at {target}.", code="filename_rename_recovery_required"
                    ) from error
                raise FilenameRenameError(f"Check the lyrics at {source}.") from error
            return
        case_only = _path_key(source) == _path_key(target)
        staging = rename_stage(target, operation_id)
        if path_present(staging):
            raise FilenameRenameError("The operation staging path is unexpectedly occupied.")
        if case_only:
            # A share can store Hidden for the name in between, which has a leading dot.
            visibility = visibility_at(source)
            _publish_without_replace(source, staging, expected=member.source, approved=file_object)
            try:
                _publish_without_replace(staging, target, expected=member.source)
                exact_files.keep_visibility(target, visibility)
            except Exception:
                try:
                    _publish_without_replace(staging, source, expected=member.source)
                    exact_files.keep_visibility(source, visibility)
                except (OSError, MetadataMutationError) as recovery_exc:
                    raise FilenameRenameError(
                        "The file is still under a temporary name.",
                        code="filename_rename_recovery_required",
                    ) from recovery_exc
                raise
            if not _matches(target, member.source):
                raise FilenameRenameError(
                    "The renamed target failed exact byte verification.",
                    code="filename_rename_recovery_required",
                )
            return

        descriptor = _open_stable_source_handle(source)
        source_open = True
        staged = False
        promoted = False
        try:
            before = _path_identity_from_open_handle(source, descriptor, PathIdentity)
            if file_object is not None:
                _check_published_copy_times(source, file_object)
            if not _same_bytes(before, member.source):
                raise FilenameRenameError("The source changed before its prepared move.")
            _verified_copy(source, staging, before, for_move=True)
            staged = True
            if _path_identity_from_open_handle(source, descriptor, PathIdentity) != before:
                raise FilenameRenameError("The source changed while its target was prepared.")
            if folders.away(target.parent):
                raise FolderAwayError(target.parent)
            _publish_without_replace(staging, target, expected=before)
            promoted = True
            exact_files.keep_visibility(target, own_visibility(source, descriptor.info))
            with exact_files.hold(target, before) as published:
                _assert_no_reparse_components(source)
                if _path_identity_from_open_handle(source, descriptor, PathIdentity) != before:
                    raise FilenameRenameError("The source changed before its authorized removal.")
                if file_object is not None:
                    _check_published_copy_times(source, file_object)
                approved_stat = os.fstat(descriptor)
                os.close(descriptor)
                source_open = False
                _remove_verified_source(
                    source, before, approved_stat, operation_id=operation_id, keep=published
                )
            # 0.8.65: a delete the storage is still settling is not a failure: the name may
            # stay listed while another program has the file open (a pending delete counts
            # as removed; ``application/removal_settling``).
            if settle_removal(source, present=path_present) == "present":
                raise FilenameRenameError("The authorized source removal did not complete.")
        except Exception as exc:
            if promoted:
                message = "The file is at its new place, and its old place could not be cleared."
                if isinstance(exc.__cause__, exact_files.Changed) and _matches(target, before):
                    message = f'{exc} The file from before is at "{target}".'
                raise FilenameRenameError(
                    message,
                    code="filename_rename_recovery_required",
                ) from exc
            if staged:
                with suppress(OSError):
                    exact_files.retire(staging, member.source)
            if folders.away(target.parent):
                # A part of the copy can be there. The recovery takes it away, once it can look.
                raise FilenameRenameError(
                    AWAY, code="filename_rename_recovery_required"
                ) from FolderAwayError(target.parent)
            raise
        finally:
            if source_open:
                os.close(descriptor)

    @classmethod
    def _restore_moves(
        cls,
        members: Iterable[CompletedMove],
        *,
        operation_id: str,
        folders: MoveFolders,
        problems: list[Exception] | None = None,
    ) -> bool:
        recovered = True
        for member in members:
            try:
                if isinstance(member, PublishedAlbumCopy):
                    cls._move_member(
                        _reverse_move(member.move_to_target),
                        operation_id=operation_id,
                        folders=folders,
                        file_object=member.file_object,
                    )
                else:
                    cls._move_member(
                        _reverse_move(member), operation_id=operation_id, folders=folders
                    )
            except (FilenameRenameError, MetadataMutationError, OSError) as error:
                recovered = False
                if problems is not None:
                    problems.append(error)
        return recovered


def _check_track_companion_owner(member: FilenameRenameMember) -> None:
    source = member.source.path
    target = member.target_path
    if (
        path_present(source)
        or same_stem_media(folder_paths(source.parent), source)
        or same_stem_media(folder_paths(target.parent), target)
        or not _matches(target, member.source)
    ):
        raise FilenameRenameError("The companion file's audio ownership changed during Rename.")


def _skipped_path(skip: FilenameRenameSkip) -> str:
    return _path_key(skip.source_path)


def _why_it_stays(skip: FilenameRenameSkip) -> str:
    """The reason in the line about the whole album."""

    name, reason = skip.source_path.name, skip.reason
    if skip.image_conflict and skip.image_conflict.kind == "destination_taken":
        picture = skip.image_conflict.role
        return f'The new folder already has a picture called "{picture}".'
    if skip.name_conflict == "companions":
        return "Two of its folders hold a picture or a lyrics file with the same name."
    if skip.name_conflict == "songs":
        return f'Two of its songs, such as "{name}", would get the same file name.'
    return f"{name}: {reason}"


def _require_retained_album_owner(plan: FilenameRenamePlan) -> None:
    if not plan.retains_album_companions:
        return
    source = plan.members[0].source.path
    siblings = folder_paths(source.parent)
    if any(is_album_companion(path) for path in siblings) and not any(
        path != source and is_audio_name(path) for path in siblings
    ):
        raise FilenameRenameError("The shared images have no remaining audio owner.")


def _check_returning_covers(
    plan: FilenameRenamePlan, *, roles_only: bool = False
) -> tuple[str, ...]:
    try:
        return returning_cover_notes(
            {member.source.path: member.target_path for member in plan.members},
            plan.companion_moves,
            roles_only=roles_only,
        )
    except CompanionFileError as exc:
        raise FilenameRenameError(str(exc)) from exc


def _members_by_folder(
    members: Sequence[FilenameRenameMember],
) -> dict[Path, list[FilenameRenameMember]]:
    groups: dict[Path, list[FilenameRenameMember]] = defaultdict(list)
    for member in members:
        groups[member.source.path.parent].append(member)
    return groups


def _moving_cover_folders(
    prepared: Sequence[tuple[InventoryRecord, Path, Path]],
    list_folder: Callable[[Path], tuple[Path, ...]],
) -> dict[Path, Path]:
    """Only check history where the last album in a folder may take a cover with it."""

    @cache
    def occupied(destination: Path) -> set[str]:
        try:
            return album_image_roles(list_folder(destination))
        except (CompanionFileError, OSError):
            return set()  # The normal companion pass checks the destination.

    groups: dict[Path, list[tuple[InventoryRecord, Path]]] = defaultdict(list)
    for record, _root, target in prepared:
        if record.path.parent != target.parent:
            groups[record.path.parent].append((record, target.parent))
    result = {}
    for folder, songs in groups.items():
        destinations = {target for _, target in songs}
        if len(destinations) != 1:
            continue
        (destination,) = destinations
        try:
            paths = list_folder(folder)
        except (CompanionFileError, OSError):
            continue  # The normal companion pass gives the refusal.
        cover = folder_cover(paths)
        if (
            cover is not None
            and {p for p in paths if is_audio_name(p)} == {song.path for song, _ in songs}
            and _single_album({_album_key(song) for song, _ in songs})
            and cover.stem.casefold() not in occupied(destination)
        ):
            result[folder] = cover
    return result


def _album_move_destination(
    group: Sequence[FilenameRenameMember], folder: Path, paths: Sequence[Path]
) -> Path | None:
    destinations = {member.target_path.parent for member in group}
    if len(destinations) != 1 or folder in destinations:
        return None
    if {path for path in paths if is_audio_name(path)} != {member.source.path for member in group}:
        return None
    return next(iter(destinations))


def _with_folder_companions(
    members: Sequence[FilenameRenameMember],
    album_keys: dict[Path, tuple[str, str]],
    list_folder: Callable[[Path], tuple[Path, ...]],
    *,
    copy_images: bool,
    intake_folders: Sequence[str],
    full_auto_intake: bool = False,
    granted: bool = False,
    mixed: Collection[Path] = (),
) -> tuple[tuple[FilenameRenameMember, ...], tuple[FilenameRenameSkip, ...]]:
    """``granted`` (0.9.13): the songs leave an Inbox folder under its permission. Nobody looks at
    the pictures then, so those of a folder that had another album before (``mixed``) stay, and
    so do those whose place in the new folder is taken. They hold no song back."""

    moves_by_owner: dict[Path, tuple[CompanionMove, ...]] = {}
    pictures_by_owner: dict[Path, tuple[MatchingPicture, ...]] = {}
    reasons: dict[Path, str] = {}
    image_conflicts: dict[Path, ImageConflict] = {}
    duplicate_names: set[Path] = set()
    groups = _members_by_folder(members)
    for folder, group in groups.items():
        albums = {album_keys[member.source.path] for member in group}
        intake = granted or is_manual_lane(folder, intake_folders)
        if (intake and not (full_auto_intake or granted)) or (granted and folder in mixed):
            continue
        try:
            paths = list_folder(folder)
            if intake and not intake_cover_only(paths, granted=granted):
                continue
            destination = _album_move_destination(group, folder, paths)
            if destination is not None and _single_album(albums):
                pictures: list[MatchingPicture] = []
                moves_by_owner[group[0].source.path] = album_companion_moves(
                    paths, list_folder(destination), destination, matching_pictures=pictures
                )
                pictures_by_owner[group[0].source.path] = tuple(pictures)
            elif copy_images and not intake:
                destinations = {member.target_path.parent for member in group} - {folder}
                if len(destinations) == 1:
                    destination = next(iter(destinations))
                    moving = [
                        member for member in group if member.target_path.parent == destination
                    ]
                    moves_by_owner[moving[-1].source.path] = album_copy_moves(
                        paths,
                        list_folder(destination),
                        destination,
                        {member.source.path: None for member in moving},
                    )
        except CompanionFileError as exc:
            if granted and exc.conflict:
                continue
            reasons[folder] = str(exc)
            if exc.conflict:
                image_conflicts[folder] = exc.conflict

    if granted:
        moves_by_owner = _first_of_each_picture(moves_by_owner)
    # First the very same names. Only what is left then can meet as one cover in two formats, and
    # only with a picture of the folder: a song may have two pictures of its own.
    going = [
        (
            member.source.path.parent,
            (*member.companions, *moves_by_owner.get(member.source.path, ())),
        )
        for member in members
    ]
    for key in (_companion_name, _companion_role):
        targets = Counter(key(item) for _folder, items in going for item in items)
        covers = {key(item) for _folder, items in going for item in items if item.shared_folder}
        for folder, items in going:
            if folder not in reasons and any(
                targets[key(item)] > 1 and (key is _companion_name or key(item) in covers)
                for item in items
            ):
                reasons[folder] = "Multiple companion files would use the same name."
                duplicate_names.add(folder)
        going = [(folder, items) for folder, items in going if folder not in reasons]

    retained: list[FilenameRenameMember] = []
    skipped: list[FilenameRenameSkip] = []
    for member in members:
        reason = reasons.get(member.source.path.parent)
        if reason is not None:
            folder = member.source.path.parent
            skipped.append(
                FilenameRenameSkip(
                    member.source.path,
                    member.target_path,
                    reason,
                    image_conflict=image_conflicts.get(folder),
                    name_conflict="companions" if folder in duplicate_names else None,
                )
            )
        else:
            retained.append(
                replace(
                    member,
                    companions=(*member.companions, *moves_by_owner.get(member.source.path, ())),
                    matching_pictures=pictures_by_owner.get(member.source.path, ()),
                )
            )
    return tuple(retained), tuple(skipped)


def _first_of_each_picture(
    moves: Mapping[Path, tuple[CompanionMove, ...]],
) -> dict[Path, tuple[CompanionMove, ...]]:
    """0.9.13: two Inbox folders become one, and each has a cover. The first one's pictures go."""

    taken: set[str] = set()
    found = {}
    for owner, pictures in moves.items():
        names = {key(move) for move in pictures for key in (_companion_name, _companion_role)}
        if taken.isdisjoint(names):
            taken |= names
            found[owner] = pictures
    return found


def _companion_name(move: CompanionMove) -> str:
    return _path_key(move.target_path)


def _companion_role(move: CompanionMove) -> str:
    """ "cover.jpg" and "cover.png" are one cover for Plex, so they can't both move.

    "Cover.jpg" counts as the same on Linux too, as in ``companion_files``, which refuses the write.
    """

    target = move.target_path
    picture = target.suffix.casefold() in PLEX_IMAGE_SUFFIXES
    return _path_key(target.with_name(target.stem.casefold()) if picture else target)


def _staying_files(
    members: Sequence[FilenameRenameMember], rests: FolderRests
) -> tuple[StayingFiles, ...]:
    """The files that stay behind in every folder all songs leave; the album's folder above
    "CD1" and "CD2" too. ``rests`` has spoken for the folders whose files move along."""

    moves: list[RenameMove] = [*members]
    for member in members:
        moves += member.companions
    leaving = {
        _path_key(move.source.path)
        for move in moves
        if move.source.path.parent != move.target_path.parent
        and not (isinstance(move, CompanionMove) and move.copy)
    }
    folders = dict.fromkeys(
        member.source.path.parent
        for member in members
        if member.source.path.parent != member.target_path.parent
    )
    discs = [folder for folder in folders if DISC_FOLDER.match(folder.name)]
    left = {_path_key(folder) for folder in folders}
    already_named = {
        _path_key(picture.source.path) for member in members for picture in member.matching_pictures
    }
    found = []
    for folder in (*folders, *dict.fromkeys(disc.parent for disc in discs)):
        if path_key(folder) in rests.spoken_for:
            continue
        try:
            rest = [
                path
                for path in folder_paths(folder)
                if _path_key(path) not in leaving
                and _path_key(path) not in already_named
                and _path_key(path) not in left
                and not is_system_name(path.name)
            ]
        except CompanionFileError:
            continue
        if rest and not any(is_audio_name(path) for path in rest):
            reason = rests.reasons.get(path_key(folder), "")
            # A library folder can hold everything. A smaller folder names its files one by one.
            names = (
                [path.name for path in rest]
                if reason or len(rest) > 100
                else [name for path in rest for name in _files_in(path)]
            )
            names.sort(key=lambda name: (name.casefold(), name))
            found.append(StayingFiles(folder, tuple(names), reason))
    return tuple(found)


def _files_in(path: Path) -> list[str]:
    """The files below a folder, or just its name when it holds songs or a great many files."""

    found: list[str] = []
    waiting = [path]
    while waiting:
        place = waiting.pop()
        if is_audio_name(place) or len(found) > MAX_FILES:
            return [path.name]
        if place.is_dir() and not place.is_symlink() and not place.is_junction():
            try:
                waiting.extend(folder_paths(place))
            except CompanionFileError:
                return [path.name]
        elif not is_system_name(place.name):
            found.append(place.relative_to(path.parent).as_posix())
    return found or [path.name]


def _album_key(record: InventoryRecord | None) -> tuple[str, str]:
    if record is None:
        return "", ""
    return album_artist_key(record.album_artist, record.artist), album_title_key(record.album)


def _single_album(keys: set[tuple[str, str]]) -> bool:
    return len(keys) == 1 and all(next(iter(keys)))


def _reverse_move(member: RenameMove) -> CompanionMove:
    if isinstance(member, ExportMove):
        return member.reverse()
    return CompanionMove(replace(member.source, path=member.target_path), member.source.path)


def rename_stage(target: Path, operation_id: str, *, album_copy: bool = False) -> Path:
    return target.parent / bounded_operation_name(
        stem=target.stem,
        token=operation_id,
        marker="album-copy-stage" if album_copy else "rename-stage",
        suffix=target.suffix,
        parent=target.parent,
    )


def _album_copy_recovery(move: CompanionMove, backup_root: Path, operation_id: str) -> Path:
    folder = backup_root / "shared-album-image-copies" / operation_id
    return folder / bounded_plain_name(
        prefix=hashlib.sha256(os.fsencode(move.target_path)).hexdigest()[:16] + "-",
        stem=move.source.path.stem,
        suffix=move.source.path.suffix,
        parent=folder,
    )


def _publish_album_copy(
    move: CompanionMove, backup_root: Path, operation_id: str
) -> PublishedAlbumCopy:
    """Publish a verified creation under the parent's durable intent; keep its source."""
    target = move.target_path
    stage = rename_stage(target, operation_id, album_copy=True)
    if not _matches(move.source.path, move.source):
        raise FilenameRenameError("The reviewed album image changed before it could be copied.")
    proof = None
    promoted = False
    try:
        _verified_copy(move.source.path, stage, move.source, for_move=True)
        proof = stage.lstat()
        if not _matches(move.source.path, move.source):
            raise FilenameRenameError("The reviewed album image changed during copying.")
        _publish_without_replace(stage, target, expected=move.source, approved=proof)
        promoted = True
        exact_files.keep_visibility(target, visibility_at(move.source.path))
        # The share can round times or assign a new file ID at publication.
        published = target.lstat()
        if not _matches(target, move.source):
            raise FilenameRenameError("The published image copy could not be verified.")
    except Exception as exc:
        if proof is not None and not promoted:
            with suppress(OSError):
                promoted = exact_files.matches_name(target, proof, exact_files.content(move.source))
        if promoted:
            raise FilenameRenameError(
                "BeatNeat could not check the copied album picture.",
                code="filename_rename_recovery_required",
            ) from exc
        if proof is not None:
            with suppress(OSError, MetadataMutationError, FilenameRenameError):
                before = capture_file_identity(stage)
                if _same_bytes(before, move.source):
                    _remove_verified_source(stage, before, proof, operation_id=operation_id)
        if path_present(stage):
            raise FilenameRenameError(
                "BeatNeat could not check the copied album picture.",
                code="filename_rename_recovery_required",
            ) from exc
        raise
    recovery = _album_copy_recovery(move, backup_root, operation_id)
    return PublishedAlbumCopy(CompanionMove(replace(move.source, path=recovery), target), published)


def _check_published_copy_times(path: Path, published: os.stat_result) -> None:
    """Only rollback can take back a just-published shared picture. Respect a later save."""
    named = path.lstat()
    if named.st_mtime_ns != published.st_mtime_ns or (
        os.name == "nt" and named.st_birthtime_ns != published.st_birthtime_ns
    ):
        raise FilenameRenameError("The shared picture changed after it was published.")


def _retire_album_copy(
    move: CompanionMove,
    backup_root: Path,
    operation_id: str,
    folders: MoveFolders,
) -> CompanionMove:
    """Recover the verified created file without touching the original shared image."""
    reverse = CompanionMove(
        replace(move.source, path=move.target_path),
        _album_copy_recovery(move, backup_root, operation_id),
    )
    FilenameRenameService._move_member(reverse, operation_id=operation_id, folders=folders)
    return reverse


def plan_folders(factory: SessionFactory, plan: FilenameRenamePlan) -> MoveFolders:
    """The library and Inbox folders of this plan as they are now."""

    return MoveFolders.now(
        factory,
        (path.parent for move in plan.moves for path in (move.source.path, move.target_path)),
        known=(
            *(member.library_root for member in plan.members),
            *(() if plan.inbox is None else (plan.inbox.folder,)),
        ),
    )


def recovery_places(plan: FilenameRenamePlan) -> tuple[list[Path], list[Path]]:
    """The places whose drives a Rename needs, and the library folders among them."""
    folders = [
        *(member.library_root for member in plan.members),
        *(() if plan.inbox is None else (plan.inbox.folder,)),
        *(edit.library_root for edit in plan.playlist_edits),
    ]
    paths = [plan.backup_root, *folders, *(edit.path for edit in plan.playlist_edits)]
    return paths, folders


def _undo_refusal(stops: Sequence[tuple[Path, str]]) -> str:
    """The first file with its reason, and the names of the others. The desktop shows these
    sentences in its language (``ui/album_notes.rename_failure``)."""

    others = [path.name for path, _reason in stops[1:]]
    if not others:
        return stops[0][1]
    files = ", ".join(f'"{name}"' for name in others[:3]) + (", …" if len(others) > 3 else "")
    noun = "file" if len(others) == 1 else "files"
    return f"{stops[0][1]} Undo would also stop at {len(others):,} more {noun}: {files}."


def _not_undone(exc: Exception, item: RenameMove | None) -> str:
    """0.9.12: an Undo that put every file back names the one it stopped at, and why."""

    from beatneat.application.apply_failure_text import failure_reason
    from beatneat.application.system_errors import plain_reason

    reason = plain_reason(exc)
    if reason is None:
        clause = failure_reason(exc)
        reason = f"{clause[:1].upper()}{clause[1:]}."
    if item is None:
        return f"Nothing was undone. {reason}"
    return f'Nothing was undone. "{item.target_path}" could not get its earlier name back. {reason}'


def _requires_recovery(exc: Exception) -> bool:
    return isinstance(exc, FilenameRenameError) and exc.code == "filename_rename_recovery_required"


def extension_change_plan(
    session_factory: SessionFactory,
    source: Path,
    *,
    suffix: str,
    backup_root: Path,
    reviewed_target: Path | None = None,
) -> FilenameRenamePlan:
    """0.7.97 part B (ruling dj): the plan that renames one current Library file to
    the same name with another extension (``.mp2`` for MPEG Layer II audio under an ``.mp3``
    name), executed and undone like any filename-only plan (verified backup, journal, Undo). The
    naming template recorded is ``extension:<suffix>``; the target must not exist."""

    return extension_changes_plan(
        session_factory,
        ((source, suffix),),
        backup_root=backup_root,
        naming_template=f"extension:{suffix}",
        reviewed_targets={source.absolute(): reviewed_target}
        if reviewed_target is not None
        else None,
    )


# 0.8.x (unreleased; part C): the naming template of ``library.content_mismatch.rename``'s plans.
# What a person reads when a Rename or its Undo has to wait (0.8.67).
_WAITS: Final = (
    "stopped in the middle, because a file is open in another program or a drive did not answer. "
    "It waits on Home. Close that program or reconnect the drive, then choose Try again now."
)
CONTENT_EXTENSION_TEMPLATE: Final = "content-extension:v1"


def extension_changes_plan(
    session_factory: SessionFactory,
    changes: Sequence[tuple[Path, str]],
    *,
    backup_root: Path,
    naming_template: str,
    playlist_edits: tuple[PlaylistEdit, ...] = (),
    reviewed_targets: dict[Path, Path] | None = None,
) -> FilenameRenamePlan:
    """The plan that renames current Library files to the same names with other extensions
    (``extension_change_plan``; 0.8.x, unreleased: several files in one plan for
    ``library.content_mismatch.rename``). Each target is in the source's folder and must be
    free: no file of that name and no current Library record holds it.

    ``playlist_edits`` (0.8.62): the local playlist lines that follow the renames, as the
    caller's preview read them (``playlist_file_updates.review_library_playlist_review``); the
    plan binds them, and its execution and Undo write and restore them like a rename's."""

    if not 1 <= len(changes) <= 256:
        raise FilenameRenameError("Filename plans require 1-256 changed files.")
    backup = backup_root.absolute()
    with session_factory() as session:
        roots = RootRepository(session).list_roots()
        settings = UserSettingsRepository(session).load()
        inventory = InventoryRepository(session)
        located = [
            (
                source.absolute(),
                suffix,
                inventory.get_by_path(source.absolute()),
                inventory.get_by_path(source.absolute().with_suffix(suffix)),
            )
            for source, suffix in changes
        ]
    available = available_mutation_roots(roots, settings)
    members: list[FilenameRenameMember] = []
    targets: set[str] = set()
    for path, suffix, record, occupant in located:
        if not suffix.startswith(".") or len(suffix) > 8 or not suffix[1:].isalnum():
            raise FilenameRenameError(
                "The new extension must be a dot and up to 7 letters or digits."
            )
        target = path.with_suffix(suffix)
        if reviewed_targets is not None:
            reviewed = reviewed_targets.get(path)
            if str(reviewed) != str(target):
                alternative = TakenNames(session_factory, settings).alternative(
                    path, target, path.parent
                )
                if alternative is None or str(alternative) != str(reviewed):
                    raise FilenameRenameError(_NEW_PREVIEW)
                target = alternative
                with session_factory() as session:
                    occupant = InventoryRepository(session).get_by_path(target)
        if _path_key(target) == _path_key(path):
            raise FilenameRenameError("The file already has that extension.")
        if (refusal := wavpack_path_change_refusal(path, target)) is not None:
            raise FilenameRenameError(refusal)
        if record is None:
            raise FilenameRenameError("The file must be in the current Library inventory.")
        containing = [root for root in available if path.is_relative_to(root)]
        if not containing:
            raise FilenameRenameError(f"{path.name} is not inside an available saved Library root.")
        library_root = max(containing, key=lambda value: len(value.parts))
        if backup.is_relative_to(library_root) or library_root.is_relative_to(backup):
            raise FilenameRenameError("The backup directory must be outside the Library root.")
        if (
            path_present(target)
            or (occupant is not None and occupant.status != "unavailable")
            or _path_key(target) in targets
        ):
            raise FilenameRenameError(f"The name {target.name} is already taken.")
        targets.add(_path_key(target))
        members.append(
            FilenameRenameMember(
                source=capture_source_identity(path), target_path=target, library_root=library_root
            )
        )
    frozen = tuple(members)
    plan = FilenameRenamePlan(
        plan_id=_calculate_plan_id(
            naming_template=naming_template,
            include_disc_when_single=False,
            backup_root=backup,
            members=frozen,
            playlist_edits=playlist_edits,
        ),
        naming_template=naming_template,
        include_disc_when_single=False,
        backup_root=backup,
        members=frozen,
        playlist_edits=playlist_edits,
    )
    if playlist_edits:
        from beatneat.application.filename_playlist_recovery import (
            require_filename_playlist_paths,
        )

        _validate_plan(plan)
        require_filename_playlist_paths(plan, settings)
    return plan


def _calculate_plan_id(
    *,
    naming_template: str,
    include_disc_when_single: bool,
    backup_root: Path,
    members: tuple[FilenameRenameMember, ...],
    folder_departures: tuple[CompanionFolderDeparture, ...] = (),
    retains_album_companions: bool = False,
    playlist_edits: tuple[PlaylistEdit, ...] = (),
    folder_rest: FolderRestRef | None = None,
    inbox: InboxOrigin | None = None,
) -> str:
    payload: dict[str, object] = {
        "naming_template": naming_template,
        "include_disc_when_single": include_disc_when_single,
        "backup_root": str(backup_root),
        "members": [_member_payload(member) for member in members],
    }
    if folder_departures:
        payload["folder_departures"] = [departure.document() for departure in folder_departures]
    if retains_album_companions:
        payload["retains_album_companions"] = True
    if playlist_edits:
        payload["playlist_edits"] = [edit.document() for edit in playlist_edits]
    if folder_rest is not None:
        payload["folder_rest"] = folder_rest.document()
    if inbox is not None:
        payload["inbox"] = inbox.document()
    document = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(document.encode("utf-8")).hexdigest()


def _serialize_plan(plan: FilenameRenamePlan) -> str:
    payload: dict[str, object] = {
        "plan_id": plan.plan_id,
        "naming_template": plan.naming_template,
        "include_disc_when_single": plan.include_disc_when_single,
        "backup_root": str(plan.backup_root),
        "members": [_member_payload(member) for member in plan.members],
    }
    if plan.folder_departures:
        payload["folder_departures"] = [
            departure.document() for departure in plan.folder_departures
        ]
    if plan.retains_album_companions:
        payload["retains_album_companions"] = True
    if plan.playlist_edits:
        payload["playlist_edits"] = [edit.document() for edit in plan.playlist_edits]
    if plan.folder_rest is not None:
        payload["folder_rest"] = plan.folder_rest.document()
    if plan.inbox is not None:
        payload["inbox"] = plan.inbox.document()
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def bind_rename_folder_rest(
    plan: FilenameRenamePlan, rest: FolderRestRef | None
) -> FilenameRenamePlan:
    """0.9.2: the plan with the files that move along once its songs have moved."""

    return _with_own_id(replace(plan, folder_rest=rest))


def bind_confirmed_rest(
    plan: FilenameRenamePlan, factory: SessionFactory, confirmed: Collection[FolderRestRef]
) -> FilenameRenamePlan:
    """0.9.2: the rename of an album's last song in Full Auto, with the files its preview listed
    to move along. They stay when anything in the folder differs from that list."""

    companions = [item for item in plan.companion_moves if not item.copy]
    rest = plan_folder_rests(
        plan.members, companions, factory, reviewed=True, kept_pictures=plan.kept_pictures
    ).plan
    return (
        bind_rename_folder_rest(plan, rest.ref)
        if rest is not None and rest.ref in confirmed
        else plan
    )


def _with_own_id(plan: FilenameRenamePlan) -> FilenameRenamePlan:
    return replace(
        plan,
        plan_id=_calculate_plan_id(
            naming_template=plan.naming_template,
            include_disc_when_single=plan.include_disc_when_single,
            backup_root=plan.backup_root,
            members=plan.members,
            folder_departures=plan.folder_departures,
            retains_album_companions=plan.retains_album_companions,
            playlist_edits=plan.playlist_edits,
            folder_rest=plan.folder_rest,
            inbox=plan.inbox,
        ),
    )


def bind_filename_companion_scope(
    plan: FilenameRenamePlan,
    *,
    departures: tuple[CompanionFolderDeparture, ...],
    retains_album_companions: bool,
) -> FilenameRenamePlan:
    """Bind the predecessor identities from a larger confirmed Full Auto album."""

    return _with_own_id(
        replace(
            plan,
            folder_departures=departures,
            retains_album_companions=retains_album_companions,
        )
    )


def _deserialize_plan(document: str) -> FilenameRenamePlan:
    try:
        payload = json.loads(document)
        members = tuple(
            FilenameRenameMember(
                source=_identity_from_payload(item["source"], SourceIdentity),
                target_path=Path(item["target_path"]),
                library_root=Path(item["library_root"]),
                lyrics_notes=tuple(item.get("lyrics_notes", ())),
                matching_pictures=matching_pictures_from_document(
                    item.get("matching_pictures", [])
                ),
                companions=tuple(
                    restored_companion(
                        _identity_from_payload(companion["source"], PathIdentity), companion
                    )
                    for companion in item.get("companions", ())
                ),
            )
            for item in payload["members"]
        )
        plan = FilenameRenamePlan(
            plan_id=payload["plan_id"],
            naming_template=payload["naming_template"],
            include_disc_when_single=payload["include_disc_when_single"],
            backup_root=Path(payload["backup_root"]),
            members=members,
            folder_departures=companion_departures_from_document(
                payload.get("folder_departures", [])
            ),
            retains_album_companions=payload.get("retains_album_companions", False),
            playlist_edits=_playlists_from_document(payload.get("playlist_edits", [])),
            folder_rest=(
                FolderRestRef.from_document(payload["folder_rest"])
                if "folder_rest" in payload
                else None
            ),
            inbox=InboxOrigin.from_document(payload["inbox"]) if "inbox" in payload else None,
        )
        _validate_plan(plan)
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise FilenameRenameError(UNREADABLE) from exc
    if _serialize_plan(plan) != document:
        raise FilenameRenameError(UNREADABLE)
    return plan


def _require_full_sources(plan: FilenameRenamePlan) -> None:
    if any(isinstance(item.source, QuickSource) for item in plan.moves):
        raise FilenameRenameError("A quick preview cannot authorize a filename transaction.")


def _validate_plan(plan: FilenameRenamePlan, *, preview_only: bool = False) -> None:
    if not preview_only:
        _require_full_sources(plan)
    if not 1 <= len(plan.members) <= 256:
        raise FilenameRenameError("Filename plans require 1-256 changed files.")
    expected = _calculate_plan_id(
        naming_template=plan.naming_template,
        include_disc_when_single=plan.include_disc_when_single,
        backup_root=plan.backup_root,
        members=plan.members,
        folder_departures=plan.folder_departures,
        retains_album_companions=plan.retains_album_companions,
        playlist_edits=plan.playlist_edits,
        folder_rest=plan.folder_rest,
        inbox=plan.inbox,
    )
    if plan.plan_id != expected:
        raise FilenameRenameError("The filename plan identity is invalid.")
    if plan.inbox is not None:
        _validate_inbox_places(plan, plan.inbox.folder)
    has_pictures = any(member.matching_pictures for member in plan.members)
    for member in plan.members:
        if len(member.matching_pictures) > 32 or any(
            picture.source.path.parent != member.source.path.parent
            or picture.destination.path.parent != member.target_path.parent
            for picture in member.matching_pictures
        ):
            raise FilenameRenameError("The matching pictures do not belong to this rename.")
    if not isinstance(plan.retains_album_companions, bool) or (
        plan.retains_album_companions
        and (
            len(plan.members) != 1
            or plan.members[0].source.path.parent == plan.members[0].target_path.parent
            or has_pictures
            or any(move.shared_folder and not move.copy for move in plan.companion_moves)
        )
    ):
        raise FilenameRenameError("The filename plan has an invalid shared image hold.")
    if plan.folder_departures and (
        len(plan.members) != 1
        or len(plan.folder_departures) > 255
        or (
            not has_pictures
            and not any(move.shared_folder and not move.copy for move in plan.companion_moves)
        )
    ):
        raise FilenameRenameError("The shared album plan has invalid preceding owners.")
    if plan.playlist_edits:
        _validate_rename_playlist_scope(plan)
    if not plan.companion_moves:
        return
    paths_seen: set[str] = {
        _path_key(path)
        for member in plan.members
        for path in (member.source.path, member.target_path)
    }
    for member in plan.members:
        old_root = member.library_root if plan.inbox is None else plan.inbox.folder
        for companion in member.companions:
            source = companion.source.path
            target = companion.target_path
            correct_name = (
                is_album_companion(source)
                and target == member.target_path.parent / source.name
                and source.parent != target.parent
                if companion.shared_folder
                else (
                    not is_album_companion(source)
                    and os.path.normcase(source.stem) == os.path.normcase(member.source.path.stem)
                    and (
                        source.suffix.casefold() in TRACK_COMPANION_SUFFIXES
                        or isinstance(companion, ExportMove)
                    )
                    and target == member.target_path.with_suffix(source.suffix)
                )
            )
            if (
                not isinstance(companion.shared_folder, bool)
                or type(companion.copy) is not bool
                or (
                    companion.copy
                    and (not companion.shared_folder or not is_copyable_album_image(source))
                )
                or not correct_name
                or source.parent != member.source.path.parent
                or any(
                    not path.is_absolute()
                    or ".." in path.parts
                    or not path.is_relative_to(root)
                    or _path_key(path) in paths_seen
                    for path, root in ((source, old_root), (target, member.library_root))
                )
                or _path_key(source) == _path_key(target)
            ):
                raise FilenameRenameError("The filename plan has an invalid companion path.")
            paths_seen.update((_path_key(source), _path_key(target)))
    last = plan.members[-1]
    for departure in plan.folder_departures:
        source, target = departure.source.path, departure.target_path
        if (
            source.parent != last.source.path.parent
            or target.parent != last.target_path.parent
            or not target.is_absolute()
            or ".." in target.parts
            or source.suffix.casefold() != target.suffix.casefold()
            or any(_path_key(path) in paths_seen for path in (source, target))
        ):
            raise FilenameRenameError("A preceding audio owner is outside the shared album.")
        paths_seen.update((_path_key(source), _path_key(target)))


def _validate_inbox_places(plan: FilenameRenamePlan, folder: Path) -> None:
    """Every song comes from below the Inbox folder and goes below its library folder, and none of
    these holds the backups."""

    for member in plan.members:
        root, source, target = member.library_root, member.source.path, member.target_path
        if (
            any(not path.is_absolute() or ".." in path.parts for path in (folder, root, target))
            or not source.is_relative_to(folder)
            or not target.is_relative_to(root)
            or root.is_relative_to(folder)
            or any(
                plan.backup_root.is_relative_to(place) or place.is_relative_to(plan.backup_root)
                for place in (folder, root)
            )
        ):
            raise FilenameRenameError("The plan leaves the Inbox folder or its library folder.")


def _validate_rename_playlist_scope(plan: FilenameRenamePlan) -> None:
    from beatneat.application.playlist_file_updates import MAX_PLAYLIST_EDITS
    from beatneat.domain.playlist_files import playlist_path_key

    paths = [_path_key(edit.path) for edit in plan.playlist_edits]
    # 0.9.8: only a member whose source an entry names can match it, so look those up, and
    # check each library folder once.
    members: dict[str, list[FilenameRenameMember]] = {}
    for member in plan.members:
        members.setdefault(playlist_path_key(member.source.path), []).append(member)
    roots = {edit.library_root for edit in plan.playlist_edits}
    if (
        len(paths) > MAX_PLAYLIST_EDITS
        or sorted(set(paths)) != paths
        or any(
            root.is_relative_to(plan.backup_root) or plan.backup_root.is_relative_to(root)
            for root in roots
        )
        or any(
            not all(
                any(
                    edit.matches_change(entry, member.source.path, member.target_path)
                    for member in members.get(edit.source_key(entry) or "", ())
                )
                for entry in edit.entries
            )
            for edit in plan.playlist_edits
        )
    ):
        raise FilenameRenameError("Playlist edits must match the exact reviewed filename moves.")


def _identity_from_payload[T: PathIdentity](value: object, identity_type: type[T]) -> T:
    if not isinstance(value, dict):
        raise ValueError("Stored filename source identity is invalid.")
    return identity_type(
        path=Path(value["path"]),
        size_bytes=value["size_bytes"],
        modified_time_ns=value["modified_time_ns"],
        sha256_hex=value["sha256_hex"],
    )


def _move_payload(item: RenameMove) -> dict[str, object]:
    source = asdict(item.source)
    source["path"] = str(item.source.path)
    result: dict[str, object] = {"source": source, "target_path": str(item.target_path)}
    if isinstance(item, ExportMove):
        result.update(lyrics_export=item.export_id, device=item.device, inode=item.inode)
    if isinstance(item, CompanionMove) and item.shared_folder:
        result["shared_folder"] = True
        if item.copy:
            result["copy"] = True
    return result


def _member_payload(member: FilenameRenameMember) -> dict[str, object]:
    result = {**_move_payload(member), "library_root": str(member.library_root)}
    if member.lyrics_notes:
        result["lyrics_notes"] = list(member.lyrics_notes)
    if member.companions:
        result["companions"] = [_move_payload(companion) for companion in member.companions]
    if member.matching_pictures:
        result["matching_pictures"] = [picture.document() for picture in member.matching_pictures]
    return result


def _backup_paths(
    plan: FilenameRenamePlan, operation_id: str
) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
    # Keep historical audio backup paths and number companions after the audio paths.
    folder = plan.backup_root / "filename-renames" / operation_id
    paths = tuple(
        folder
        / bounded_plain_name(
            prefix=f"{index:04d}-",
            stem=item.source.path.stem,
            suffix=item.source.path.suffix,
            parent=folder,
        )
        for index, item in enumerate(plan.moves, start=1)
    )
    return paths[: len(plan.members)], paths[len(plan.members) :]


def _event_payload(
    plan: FilenameRenamePlan,
    backup_paths: tuple[Path, ...],
    companion_backups: tuple[Path, ...],
    *,
    fields_set: bool = False,
) -> dict[str, object]:
    result: dict[str, object] = {
        "plan_id": plan.plan_id,
        "plan_document": _serialize_plan(plan),
        "backup_paths": [str(path) for path in backup_paths],
        "member_count": len(plan.members),
    }
    if fields_set:
        # 0.8.64 (bus 0122, 0123): a rename moves each file's bytes unchanged, so it sets
        # no tag field (application/media_fields_set), for the media servers that read the
        # file again.
        result[FIELDS_SET_KEY] = fields_document(())
    if companion_backups:
        result["companion_backup_paths"] = [str(path) for path in companion_backups]
    return result


def _require_journal_room(plan: FilenameRenamePlan) -> None:
    """Refuse a Rename the journal cannot record, in its preview (0.9.2).

    0.9.1 found that out after the confirmation. Room is kept for the Applies the Rename may
    follow, so a plan that passes here can be recorded.
    """

    from beatneat.application.filename_playlist_recovery import longest_checkpoint
    from beatneat.db.filename_rename_repository import CHECKPOINT_LIMIT

    payload = _event_payload(plan, *_backup_paths(plan, "0" * 32), fields_set=True)
    if any(isinstance(member.source, QuickSource) for member in plan.members):
        # Size the eventual copy receipt. Its compact form can reproduce an exact source,
        # but not the preview-only file IDs and link counts. An invalid digest of the
        # right length keeps this estimate unusable as evidence. Never change the plan.
        document = json.loads(str(payload["plan_document"]))
        for member in document["members"]:
            source = member["source"]
            member["source"] = {
                "path": source["path"],
                "size_bytes": source["size_bytes"],
                "modified_time_ns": source["modified_time_ns"],
                "sha256_hex": "?" * 64,
            }
        payload["plan_document"] = json.dumps(
            document, ensure_ascii=False, separators=(",", ":"), sort_keys=True
        )
    payload[FOLLOWS_APPLY] = ["0" * 32] * len(plan.members)
    try:
        stored(payload)
        if longest_checkpoint(plan) > CHECKPOINT_LIMIT:
            raise EvidenceTooLargeError("A playlist checkpoint is not bounded.")
    except EvidenceTooLargeError as exc:
        raise FilenameRenameError(
            f"These {len(plan.members)} songs have so many long names, lyrics files or playlist "
            "lines that one Rename can't record them all. Nothing was renamed. Select fewer songs "
            "and rename them in two or more steps."
        ) from exc


def _verified_copy(
    source: Path, target: Path, expected: PathIdentity, *, for_move: bool = False
) -> None:
    _assert_no_reparse_components(source)
    _assert_no_reparse_components(target)
    if not for_move:  # A move makes its folders itself. This one is in the recovery folder.
        target.parent.mkdir(parents=True, exist_ok=True)
    _copy_from_stable_handle(source, target)
    # For a staged move, verify through the renaming handle at publication.
    # A durable backup needs its own check here.
    if not for_move and not _matches(target, expected):
        raise FilenameRenameError("A filename transaction copy failed exact verification.")


def _publish_without_replace(
    staged: Path,
    target: Path,
    *,
    expected: exact_files.Expected | None = None,
    approved: os.stat_result | None = None,
) -> None:
    """Move a checked file to a free name. Other writers supply only a private stage."""
    exact_files.move(staged, target, expected, approved=approved)


def _remove_verified_source(
    source: Path,
    before: PathIdentity,
    approved_stat: os.stat_result,
    *,
    operation_id: str,
    protect_streams: bool = False,
    keep: exact_files.Held | None = None,
    release: Callable[[], None] | None = None,
) -> None:
    """Remove the approved file object without selecting a replacement by pathname."""

    try:
        exact_files.retire(
            source,
            before,
            approved=approved_stat,
            modified=before.modified_time_ns,
            protect_streams=protect_streams,
            keep=keep,
            release=release,
        )
    except exact_files.Changed as exc:
        raise FilenameRenameError(str(exc)) from exc
    except OSError as exc:
        raise FilenameRenameError(
            f"{source.name} is open in another program, or it can't be changed."
        ) from exc


def _verified_destination(path: Path, expected: PathIdentity) -> SourceIdentity:
    """Bind the Library update to the bytes authorized for Rename or Undo."""
    current = capture_source_identity(path)
    if not _same_bytes(current, expected):
        raise FilenameRenameError("The renamed file changed before BeatNeat recorded it.")
    return current


def _matches(path: Path, expected: PathIdentity) -> bool:
    try:
        current = capture_file_identity(path)
    except (OSError, MetadataMutationError, ValueError) as error:
        from beatneat.application.recovery_availability import check_read

        check_read(error)
        return False
    return _same_bytes(current, expected)


def _same_bytes(current: PathIdentity, expected: PathIdentity) -> bool:
    return current.size_bytes == expected.size_bytes and current.sha256_hex == expected.sha256_hex


def _same_existing_file(source: Path, target: Path) -> bool:
    try:
        return source.samefile(target)
    except OSError:
        return False


def _path_key(path: Path) -> str:
    return os.path.normcase(str(path.absolute()))


def _required_text(payload: dict[str, object], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise FilenameRenameError("Filename transaction evidence is incomplete.")
    return value


def _required_text_list(payload: dict[str, object], key: str) -> list[str]:
    value = payload.get(key)
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise FilenameRenameError("Filename transaction backup evidence is incomplete.")
    return value
