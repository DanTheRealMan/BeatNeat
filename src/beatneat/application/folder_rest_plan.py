"""What is left in an album's folder goes along when the whole album moves (0.9.2).

Scans, logs, cue sheets and playlists belong to the album. This module lists them without changing
anything. All songs of the folder have to go to one new folder, and the folder has to be clearly
this album's own (``domain/album_extras``). A Rename may take the files of a doubtful folder along
when the person asks for it. Files of any other kind stay in every case."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import unicodedata
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Final, Literal, Protocol
from urllib.parse import unquote

from beatneat.application import exact_files
from beatneat.application.companion_files import (
    CompanionFileError,
    ConfirmedCompanionMoves,
    is_album_companion,
    is_audio_name,
    path_present,
)
from beatneat.application.cue_sheets import CueSheetPlan
from beatneat.application.intake_inbox import is_manual_lane
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
)
from beatneat.application.mutation_plan import FolderRestRef, MutationManifest, bind_folder_rest
from beatneat.application.part_folders import as_planned, place_now, planned_departures
from beatneat.application.path_readiness import (
    PlannedPath,
    settings_max_path,
    write_path_violations,
)
from beatneat.application.pending_file_recovery import files_of_waiting_changes
from beatneat.application.recovery_limit import format_bytes
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_path_history import left_folder
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.album_extras import (
    ALBUM_FILE_SUFFIXES,
    NAMING_SUFFIXES,
    AlbumNames,
    comes_with_an_album,
    is_an_albums_folder,
    names_a_file_outside,
)
from beatneat.domain.folder_art import PLEX_IMAGE_SUFFIXES, album_title_key
from beatneat.domain.naming import DISC_FOLDER
from beatneat.domain.placeholder_tags import generic_folder_names, name_tokens
from beatneat.domain.playlist_files import (
    PLAYLIST_SUFFIXES,
    PlaylistFormatError,
    relocate_playlist,
)

MAX_FILES: Final = 1_000
# The journal holds the list, and a playlist's old text.
MAX_PLAN_TEXT: Final = 1_000_000
MAX_PLAYLIST_BYTES: Final = 512 * 1024
# What one write reads at most where file numbers don't last: nothing shows how far it is.
MAX_READ: Final = 500_000_000
_REPARSE_POINT: Final = 0x400
# What Windows, macOS and NAS systems put into folders by themselves. They go along unmentioned.
_SYSTEM_NAMES: Final = frozenset(
    {"thumbs.db", "desktop.ini", ".ds_store", ".@__thumb", "@eadir", "__macosx"}
)

TAKEN: Final = "The new folder already has a file with that name."
LINK: Final = "Links stay where they are."
TOO_LONG: Final = "The new path would be too long."
PLAYLIST: Final = "BeatNeat can't change the entries of this playlist."
_LIMIT: Final = f"There are more than {MAX_FILES:,} files."
_LIST_LIMIT: Final = "The list is too long for one go. Rename fewer albums at a time."
_NOT_READ: Final = "BeatNeat couldn't read the whole folder."
DOUBT: Final = "This folder doesn't look like one album's own folder."
SHARED: Final = "This is a library folder or an Intake folder."
OTHER_KIND: Final = "Only files that come with an album move along."
NAMES_ONE: Final = "It names a file that stays."
UNREADABLE: Final = "BeatNeat couldn't read it."
NAMES_OUTSIDE: Final = "It names a file outside this folder."
WAITS: Final = "An interrupted change of it isn't finished yet."
TOO_LARGE: Final = (
    "This drive gives files no lasting number, so BeatNeat would have to read all of it first."
)


# One Rename's choice. None: as the setting says. "own": only from folders that are clearly one
# album's own. True: also from doubtful ones, which the preview then names. False: none.
type FolderRestChoice = bool | Literal["own"] | None


class Move(Protocol):
    """A song, or a file that belongs to one, and its confirmed new place."""

    @property
    def source(self) -> _HasPath: ...

    @property
    def target_path(self) -> Path: ...


class _HasPath(Protocol):
    @property
    def path(self) -> Path: ...


class NewTags(Protocol):
    """What the same write puts into a song's tags. None: the tag stays, unless it is cleared."""

    @property
    def album(self) -> str | None: ...

    @property
    def album_artist(self) -> str | None: ...

    @property
    def artist(self) -> str | None: ...

    @property
    def date(self) -> str | None: ...

    @property
    def cleared(self) -> tuple[str, ...]: ...


@dataclass(frozen=True, slots=True)
class StayingFiles:
    """What stays in a folder when all its songs leave. ``can_go``: the folder is a doubtful one,
    and some of its files go along if the person asks for it."""

    folder: Path
    names: tuple[str, ...]
    reason: str = ""
    can_go: bool = False

    @property
    def message(self) -> str:
        count = len(self.names)
        return (
            f"{count:,} other {'file stays' if count == 1 else 'files stay'} in the old folder "
            f'"{self.folder.name}": {listed(self.names)}.' + (f" {self.reason}" * bool(self.reason))
        )

    def document(self) -> dict[str, object]:
        return {
            "folder": str(self.folder),
            "count": len(self.names),
            "names": list(self.names[:MAX_FILES]),
            "reason": self.reason,
            "message": self.message,
            "can_go": self.can_go,
        }


@dataclass(frozen=True, slots=True)
class RestFile:
    """One file below the old folder, named from there with "/"."""

    name: str
    size_bytes: int
    modified_time_ns: int

    @property
    def playlist(self) -> bool:
        return PurePosixPath(self.name).suffix.casefold() in PLAYLIST_SUFFIXES

    @property
    def system(self) -> bool:
        return is_system_name(self.name)


def is_system_name(name: str) -> bool:
    return any(part.casefold() in _SYSTEM_NAMES for part in name.split("/"))


@dataclass(frozen=True, slots=True)
class FolderRest:
    """An album's old folder: its other files move along, and the empty folder goes.
    ``doubtful``: only because the person asked for it."""

    source: Path
    target: Path
    files: tuple[RestFile, ...]
    discs: tuple[str, ...] = ()
    doubtful: bool = False

    @property
    def shown(self) -> tuple[RestFile, ...]:
        return tuple(file for file in self.files if not file.system)

    @property
    def message(self) -> str:
        files = self.shown
        if not files:
            return f'The old folder "{self.source.name}" is removed once it is empty.'
        size = sum(file.size_bytes for file in files)
        return (
            f"{len(files):,} other {'file' if len(files) == 1 else 'files'} "
            + (f'of "{self.source.name}" ' if self.doubtful else "")
            + f"{'moves' if len(files) == 1 else 'move'} along to "
            f'"{self.target.name}" ({format_bytes(size)}): '
            f"{listed([file.name for file in files])}. The old folder is removed once it is empty."
        )

    def document(self) -> dict[str, object]:
        files = self.shown
        return {
            "folder": str(self.source),
            "target": str(self.target),
            "count": len(files),
            "bytes": sum(file.size_bytes for file in files),
            "names": [file.name for file in files],
            "message": self.message,
            "doubtful": self.doubtful,
        }


@dataclass(frozen=True, slots=True)
class FolderRestPlan:
    """Everything that moves along with one write, exactly as the preview lists it."""

    folders: tuple[FolderRest, ...]
    rewrite_playlists: bool

    @property
    def ref(self) -> FolderRestRef:
        # An earlier song of the same album may still change a playlist beside it, and the system
        # its own files at any time.
        text = json.dumps(self.document(exact=False), separators=(",", ":"))
        return FolderRestRef(
            hashlib.sha256(text.encode()).hexdigest(),
            sum(len(folder.shown) for folder in self.folders),
            any(folder.doubtful for folder in self.folders),
        )

    def document(self, *, exact: bool = True) -> dict[str, object]:
        return {
            "rewrite_playlists": self.rewrite_playlists,
            "folders": [
                {
                    "source": str(folder.source),
                    "target": str(folder.target),
                    "discs": list(folder.discs),
                    "files": [
                        [file.name, file.size_bytes, file.modified_time_ns]
                        if exact or not file.playlist
                        else [file.name]
                        for file in (folder.files if exact else folder.shown)
                    ],
                }
                for folder in self.folders
            ],
        }

    @classmethod
    def from_document(cls, value: dict[str, object]) -> FolderRestPlan:
        folders = value["folders"]
        if not isinstance(folders, list):
            raise TypeError("The record of an album's other files has no list of folders.")
        return cls(
            tuple(
                FolderRest(
                    Path(folder["source"]),
                    Path(folder["target"]),
                    tuple(RestFile(*file) for file in folder["files"]),
                    tuple(folder["discs"]),
                )
                for folder in folders
            ),
            value["rewrite_playlists"] is True,
        )


@dataclass(frozen=True, slots=True)
class FolderRests:
    """The plan, and what stays in the folders it looked at (``spoken_for``)."""

    plan: FolderRestPlan | None = None
    staying: tuple[StayingFiles, ...] = ()
    spoken_for: frozenset[str] = frozenset()
    reasons: dict[str, str] = field(default_factory=dict)


def plan_folder_rests(
    songs: Sequence[Move],
    companions: Sequence[Move],
    factory: SessionFactory,
    *,
    settings: UserSettings | None = None,
    tags: Mapping[Path, NewTags | None] | None = None,
    reviewed: bool = False,
    doubtful: bool = False,
    kept_pictures: Iterable[Path] = (),
) -> FolderRests:
    """List what moves along with ``songs``, and what stays although all songs of a folder leave.

    ``companions`` are the covers and lyrics that move with the songs, so they are not listed.
    ``tags`` holds what the songs' tags get now, by their paths. With ``reviewed``, the preview has
    decided whether the files go, and some songs may have left already. With ``doubtful`` the
    person asks for the files of a folder that doesn't look like the album's own."""

    groups: dict[Path, list[Move]] = {}
    for song in songs:
        groups.setdefault(album_folder(song.source.path), []).append(song)
    owner = _Owner(factory, settings, tags or {})
    carried = {path_key(move.source.path) for move in companions}
    # These pictures already have their own note. Count them as staying even if a disc
    # folder will disappear from the new name and the corresponding relative path is free.
    kept = {path_key(path) for path in kept_pictures}
    taken = {path_key(move.target_path) for move in (*songs, *companions)}
    roles = {_role(move.target_path) for move in companions if is_album_companion(move.target_path)}
    folders: list[FolderRest] = []
    staying: list[StayingFiles] = []
    reasons: dict[str, str] = {}
    spoken_for: set[str] = set()
    length = 64
    for folder, group in groups.items():
        target = _new_album_folder(group[0])
        if (
            any(path_key(_new_album_folder(song)) != path_key(target) for song in group)
            or _inside(target, folder)
            or any(_inside(target, song.source.path.parent) for song in group)
        ):
            continue
        key = path_key(folder)
        if not reviewed and owner.is_shared(folder):
            reasons[key] = SHARED
            continue
        leaving = {path_key(song.source.path) for song in group}
        try:
            found = _look(folder, leaving, carried)
        except (CompanionFileError, MetadataMutationError, OSError):
            reasons[key] = _NOT_READ
            continue
        if found is None:
            continue
        spoken_for.add(key)
        spoken_for.update(path_key(song.source.path.parent) for song in group)
        if len(found.files) > MAX_FILES:
            staying.append(_all_stay(folder, found, _LIMIT))
            continue
        doubt = not reviewed and not owner.is_this_album(
            folder, [song.source.path for song in group], target
        )
        if doubt and not doubtful:
            staying.append(_all_stay(folder, found, DOUBT, can_go=True))
            continue
        stays: dict[str, str] = dict.fromkeys(found.links, LINK)
        new_folder = path_present(target)
        unread = MAX_READ if _numbers_change(folder, found.files) else None
        waiting = files_of_waiting_changes(factory)
        for file in found.files:
            if kept and path_key(folder / file.name) in kept:
                stays[file.name] = TAKEN
                continue
            if file.system:
                continue
            place = target / file.name
            role = _role(place) if is_album_companion(place) else None
            problem = (
                OTHER_KIND
                if not comes_with_an_album(file.name)
                else TAKEN
                if path_key(place) in taken
                or (role is not None and role in roles)
                or (new_folder and (path_present(place) or _role_on_disk(place)))
                else TOO_LONG
                if owner.too_long(place)
                else PLAYLIST
                if file.playlist and owner.rewrites and not _can_move(folder, target, file)
                else why
                if not (file.playlist and owner.rewrites)
                and (why := _way_changes(folder, file)) is not None
                else WAITS
                if path_key(folder / file.name) in waiting
                else TOO_LARGE
                if unread is not None and file.size_bytes > unread
                else None
            )
            if problem is not None:
                stays[file.name] = problem
                continue
            if unread is not None:
                unread -= file.size_bytes
            taken.add(path_key(place))
            if role is not None:
                roles.add(role)
        _keep_those_that_name(folder, found.files, stays)
        # What the system puts into folders goes only with the last other file.
        moving = [file for file in found.files if file.name not in stays and not file.system]
        if not stays:
            moving = found.files
        rest = FolderRest(folder, target, tuple(moving), tuple(sorted(found.discs)), doubtful=doubt)
        length += len(json.dumps([str(folder), str(target), [f.name for f in moving]])) + 40 * len(
            moving
        )
        if length > MAX_PLAN_TEXT:
            staying.append(_all_stay(folder, found, _LIST_LIMIT))
            continue
        if moving or not stays:
            folders.append(rest)
        for problem in dict.fromkeys(stays.values()):
            names = tuple(name for name, why in stays.items() if why == problem)
            staying.append(StayingFiles(folder, names, problem))
    if kept:
        staying = [
            replace(
                item,
                names=tuple(
                    name for name in item.names if path_key(item.folder / name) not in kept
                ),
            )
            for item in staying
        ]
    return FolderRests(
        plan=FolderRestPlan(tuple(folders), owner.rewrites) if folders else None,
        staying=tuple(item for item in staying if item.names),
        spoken_for=frozenset(spoken_for),
        reasons=reasons,
    )


def _keep_those_that_name(folder: Path, files: Sequence[RestFile], stays: dict[str, str]) -> None:
    """A cue sheet, playlist or checksum file stays beside a file it names."""

    while stays:
        more = [
            file.name
            for file in files
            if file.name not in stays
            and PurePosixPath(file.name).suffix.casefold() in NAMING_SUFFIXES
            and _names_one_of(folder / file.name, stays)
        ]
        if not more:
            return
        stays.update(dict.fromkeys(more, NAMES_ONE))


def _names_one_of(path: Path, names: Iterable[str]) -> bool:
    """Whether the text of ``path`` holds one of these file names. If it can't be read: yes."""

    files = [PurePosixPath(name) for name in names]
    if path.suffix.casefold() == ".cue" and any(
        file.stem.casefold() == path.stem.casefold()
        and file.suffix.casefold() not in ALBUM_FILE_SUFFIXES
        for file in files
    ):
        return True  # the image of the disc, under whatever name the sheet has for it
    texts = _texts(path)
    if texts is None:
        return True
    text = "\n".join(map(_folded, texts))
    return any(_folded(file.name) in text for file in files)


def _way_changes(folder: Path, file: RestFile) -> str | None:
    """Why a list that BeatNeat doesn't write again has to stay: the way to a file outside
    ``folder`` would be another one from the new folder."""

    name = PurePosixPath(file.name)
    if name.suffix.casefold() not in NAMING_SUFFIXES:
        return None
    texts = _texts(folder / file.name)
    if texts is None:
        return UNREADABLE
    outside = any(
        names_a_file_outside(text, name.suffix, depth=len(name.parts) - 1, folder=str(folder))
        for text in texts
    )
    return NAMES_OUTSIDE if outside else None


def _texts(path: Path) -> list[str] | None:
    """What a list says, in each way it can be meant. None: it can't be read."""

    from beatneat.application.plex_nfo_planning import read_sidecar_file

    try:
        _facts, data = read_sidecar_file(path, maximum_bytes=MAX_PLAYLIST_BYTES)
    except (CompanionFileError, MetadataMutationError, OSError, ValueError):
        return None
    wide = data.startswith((b"\xff\xfe", b"\xfe\xff"))
    plain = [
        data.decode(code, "replace") for code in (("utf-16",) if wide else ("utf-8", "cp1252"))
    ]
    return [text for one in plain for text in (one, unquote(one))]


def _folded(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def _each(artists: str) -> set[str]:
    return {artist.strip() for artist in (artists, *artists.split(";"))}


def _numbers_change(folder: Path, files: Sequence[RestFile]) -> bool:
    """Whether the drive's file numbers are no proof, so that a file must be read to be moved."""

    if not files:
        return False
    path = folder / files[0].name
    try:
        return not exact_files.same_id(path.lstat(), path.lstat())
    except OSError:
        return True


def _all_stay(folder: Path, found: _Found, reason: str, *, can_go: bool = False) -> StayingFiles:
    names = (*(file.name for file in found.files if not file.system), *found.links)
    return StayingFiles(
        folder,
        names,
        reason,
        can_go and any(comes_with_an_album(name) for name in names if name not in found.links),
    )


@dataclass(frozen=True, slots=True)
class LastSong:
    """The write of an album's last song, with what moves along after it and what stays."""

    manifest: MutationManifest
    moving_along: tuple[FolderRest, ...] = ()
    staying_files: tuple[StayingFiles, ...] = ()


def exported_text_staying(
    manifests: Sequence[MutationManifest],
    factory: SessionFactory,
    *,
    moving: Sequence[FolderRest] = (),
    staying: Sequence[StayingFiles] = (),
) -> tuple[StayingFiles, ...]:
    """Only describe the file. The reviewed Apply and album document plan stay unchanged."""
    from beatneat.db.lyric_exports import LyricExportStore

    paths = [
        song.source.path.with_suffix(".txt")
        for song in manifests
        if song.source.path.with_suffix(".txt") != song.target_path.with_suffix(".txt")
    ]
    store = LyricExportStore(factory)
    if not paths or not store.any_active():
        return ()
    covered = {folder.source / file.name for folder in moving for file in folder.files}
    covered.update(folder.folder / name for folder in staying for name in folder.names)
    return tuple(
        StayingFiles(path.parent, (path.name,), "Apply leaves the exported lyrics here.")
        for path in paths
        if path not in covered and store.named(path) and path.is_file()
    )


def bind_last_song(
    manifest: MutationManifest,
    factory: SessionFactory,
    settings: UserSettings,
    *,
    earlier: Sequence[MutationManifest] = (),
    confirmed: Collection[FolderRestRef] | None = None,
) -> LastSong:
    """Bind what moves along once ``manifest`` has written the last song of its folder.

    ``earlier`` are the album's other songs in the same batch. With ``confirmed``, a preview has
    listed the files before: only exactly these move, and the other songs have left already. An
    empty folder needs no list."""

    if not settings.move_folder_rest or manifest.source.path.parent == manifest.target_path.parent:
        return LastSong(manifest, staying_files=exported_text_staying((manifest,), factory))
    songs = (*earlier, manifest)
    rests = plan_folder_rests(
        songs,
        [move for song in songs for move in song.companions if not move.copy],
        factory,
        settings=settings,
        tags={song.source.path: song.managed_values for song in songs},
        reviewed=bool(confirmed),
        kept_pictures=(picture.source.path for song in songs for picture in song.matching_pictures),
    )
    plan = rests.plan
    if plan is None or (
        confirmed is not None and plan.ref.file_count and plan.ref not in confirmed
    ):
        notes = exported_text_staying(songs, factory, staying=rests.staying)
        return LastSong(manifest, staying_files=(*rests.staying, *notes))
    notes = exported_text_staying(songs, factory, moving=plan.folders, staying=rests.staying)
    return LastSong(bind_folder_rest(manifest, plan.ref), plan.folders, (*rests.staying, *notes))


def songs_of_whole_folders(songs: Sequence[Path]) -> frozenset[Path]:
    """The songs in folders that hold no other song. A quick first look."""

    albums: dict[Path, list[Path]] = {}
    for song in songs:
        albums.setdefault(album_folder(song), []).append(song)
    found: set[Path] = set()
    for folder, members in albums.items():
        try:
            whole = _look(folder, {path_key(song) for song in members}, set()) is not None
        except (CompanionFileError, OSError):
            continue
        if whole:
            found.update(members)
    return frozenset(found)


def confirmed_rests(
    confirmed: ConfirmedCompanionMoves | None, target: Path
) -> tuple[FolderRestRef, ...] | None:
    """What a Full Auto preview listed to move along after a song. None: this is no such run."""

    if confirmed is None:
        return None
    plans = confirmed.get(str(target), ())
    return tuple(plan.folder_rest for plan in plans if plan.folder_rest is not None)


def cue_sheet_notes(songs: Sequence[Move]) -> tuple[str, ...]:
    """The cue sheets that name a song under the file name it loses."""

    sheets = CueSheetPlan()
    found: dict[str, None] = {}
    for song in songs:
        source, target = song.source.path, song.target_path
        if source.name.casefold() == target.name.casefold():
            continue
        match = sheets.match(source)
        if match is not None and match.kind == "names":
            found[match.sheet] = None
    return tuple(
        f'The cue sheet "{sheet}" names songs that get new file names. BeatNeat doesn\'t change '
        "cue sheets, so programs that read it won't find these songs."
        for sheet in found
    )


class _Owner:
    """Whether a folder is the album's own. Every doubt leaves the files where they are."""

    def __init__(
        self,
        factory: SessionFactory,
        settings: UserSettings | None,
        tags: Mapping[Path, NewTags | None],
    ) -> None:
        self._factory = factory
        self._tags = tags
        with factory() as session:
            self._settings = settings or UserSettingsRepository(session).load()
            self._roots = tuple(root.path for root in RootRepository(session).list_roots())
        self._generic = generic_folder_names(
            self._settings.library_container_folders, self._settings.intake_folders
        )
        self._max_path = settings_max_path(self._settings)
        self.rewrites = self._settings.playlist_files_follow_changes

    def is_shared(self, folder: Path) -> bool:
        """A library folder, an Intake folder, or one behind a link: never one album's own."""

        try:
            _assert_no_reparse_components(folder)
        except (MetadataMutationError, OSError):
            return True
        return any(_inside(root, folder) for root in self._roots) or is_manual_lane(
            folder, self._settings.intake_folders
        )

    def is_this_album(self, folder: Path, songs: Sequence[Path], target: Path) -> bool:
        names = self._names(songs)
        return (
            names is not None
            and is_an_albums_folder(folder.name, folder.parent.name, names, generic=self._generic)
            and self._most_go_there(folder, len(songs), target)
        )

    def _most_go_there(self, folder: Path, leaving: int, target: Path) -> bool:
        """Songs that left this folder before can be in another one now. The files belong where
        most of them are."""

        with self._factory() as session:
            places = [
                path_key(album_folder(now))
                for before, now in (*left_folder(session, folder), *planned_departures(folder))
                if path_key(album_folder(before)) == path_key(folder)
            ]
        elsewhere = Counter(place for place in places if place != path_key(folder))
        going = leaving + elsewhere.pop(path_key(target), 0)
        return going > max(elsewhere.values(), default=0)

    def _names(self, songs: Sequence[Path]) -> AlbumNames | None:
        """What the songs' tags say after this write. None: they aren't one album."""

        albums: set[tuple[tuple[str, ...], str]] = set()
        found: dict[str, set[str]] = {
            name: set() for name in ("album", "album_artist", "artist", "before", "year")
        }
        with self._factory() as session:
            inventory = InventoryRepository(session)
            for path in songs:
                row = inventory.get_by_path(path)
                if row is None:
                    return None
                new = self._tags.get(path)
                now: dict[str, str] = {}
                for name in ("album", "album_artist", "artist"):
                    value = getattr(row, name) or ""
                    if name != "album":
                        found["before"].update(_each(value))
                    if new is not None:
                        value = getattr(new, name) or ("" if name in new.cleared else value)
                    now[name] = value.strip()
                    found[name].update(_each(value) if name == "artist" else {value.strip()})
                found["year"].update(
                    str(date)[:4] for date in (row.year, row.date, new and new.date) if date
                )
                artist = now["album_artist"] or now["artist"].split(";")[0]
                albums.add((name_tokens(artist), album_title_key(now["album"])))
        if len(albums) != 1 or not all(next(iter(albums))):
            return None
        titles, album_artists, artists, before, years = (
            frozenset(filter(None, values)) for values in found.values()
        )
        return AlbumNames(titles, album_artists, artists, years, before)

    def too_long(self, place: Path) -> bool:
        return bool(
            write_path_violations(
                [PlannedPath("companion_target", place, strict_name=False)], max_path=self._max_path
            )
        )


@dataclass(slots=True)
class _Found:
    files: list[RestFile] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    discs: list[str] = field(default_factory=list)


def _look(folder: Path, leaving: set[str], carried: set[str]) -> _Found | None:
    """Everything below ``folder`` but its songs and their companions. None: another song is
    there, or one of these isn't. Links are listed and never followed."""

    found = _Found()
    songs = 0
    waiting = [folder]
    while waiting:
        place = waiting.pop()
        with os.scandir(place) as entries:
            paths = sorted((Path(entry.path) for entry in entries), key=str)
        for path in as_planned(place, paths):
            facts = place_now(path).lstat()
            name = path.relative_to(folder).as_posix()
            if stat.S_ISLNK(facts.st_mode) or (
                getattr(facts, "st_file_attributes", 0) & _REPARSE_POINT
            ):
                found.links.append(name)
            elif stat.S_ISDIR(facts.st_mode):
                waiting.append(path)
                if DISC_FOLDER.match(name):
                    found.discs.append(name)
            elif not stat.S_ISREG(facts.st_mode):
                found.links.append(name)
            elif is_audio_name(path):
                if path_key(path) not in leaving:
                    return None
                songs += 1
            elif path_key(path) not in carried:
                found.files.append(RestFile(name, facts.st_size, facts.st_mtime_ns))
                if len(found.files) > MAX_FILES:
                    return found
    found.files.sort(key=lambda file: (file.name.casefold(), file.name))
    return found if songs == len(leaving) else None


def _can_move(folder: Path, target: Path, file: RestFile) -> bool:
    from beatneat.application.plex_nfo_planning import read_sidecar_file

    playlist = folder / file.name
    try:
        _facts, data = read_sidecar_file(playlist, maximum_bytes=MAX_PLAYLIST_BYTES)
        changed = relocate_playlist(playlist, data, target / file.name, folder=folder) != data
        if changed and os.name == "nt" and not playlist.stat().st_mode & stat.S_IWRITE:
            return False  # Windows keeps a read-only file, so the old playlist couldn't go
    except (CompanionFileError, MetadataMutationError, PlaylistFormatError, OSError, ValueError):
        return False
    return True


def _new_album_folder(song: Move) -> Path:
    """The new one. An album in "CD1" and "CD2" can keep these."""

    target = song.target_path
    return (
        album_folder(target) if DISC_FOLDER.match(song.source.path.parent.name) else (target.parent)
    )


def _role(image: Path) -> tuple[str, str]:
    return path_key(image.parent), image.stem.casefold()


def _role_on_disk(place: Path) -> bool:
    """Whether another cover does the same job there: "cover.png" beside "cover.jpg"."""

    return is_album_companion(place) and any(
        path_present(place.with_suffix(suffix)) for suffix in PLEX_IMAGE_SUFFIXES
    )


def _inside(path: Path, folder: Path) -> bool:
    """Whether ``path`` is ``folder`` or below it."""

    return path_key(path) == path_key(folder) or path_key(path).startswith(
        path_key(folder).rstrip(os.sep) + os.sep
    )


def album_folder(song: Path) -> Path:
    """The folder of an album, also above "CD1" and "CD2"."""

    folder = song.parent
    return folder.parent if DISC_FOLDER.match(folder.name) else folder


def path_key(path: Path) -> str:
    return os.path.normcase(os.path.normpath(path))


def listed(names: Sequence[str], most: int = 3) -> str:
    more = len(names) - most
    return ", ".join(names[:most]) + (f" and {more:,} more" if more > 0 else "")


__all__ = [
    "DOUBT",
    "LINK",
    "NAMES_ONE",
    "NAMES_OUTSIDE",
    "OTHER_KIND",
    "PLAYLIST",
    "TAKEN",
    "TOO_LARGE",
    "TOO_LONG",
    "FolderRest",
    "FolderRestChoice",
    "FolderRestPlan",
    "FolderRests",
    "LastSong",
    "NewTags",
    "RestFile",
    "StayingFiles",
    "album_folder",
    "bind_last_song",
    "confirmed_rests",
    "cue_sheet_notes",
    "exported_text_staying",
    "is_system_name",
    "listed",
    "path_key",
    "plan_folder_rests",
    "songs_of_whole_folders",
]
