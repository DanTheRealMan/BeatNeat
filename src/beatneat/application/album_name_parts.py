"""The year, genre and first letter all songs of one album share in their names (0.9.2).

Every path BeatNeat plans goes through :func:`with_album_parts` (a written song) or
:class:`WholeAlbumRename` (a Rename of selected songs), so Preview, Apply, Full Auto, Rename and
the shortening of long paths give the same folder. ``domain/album_name_rule`` decides; this module
reads what it needs from the Library.

**One album** are the songs of one library root that share a folder without these values
(``naming.base_folder_key``): with ``{album}< ({year})>`` every song of one album title, whatever
its artist is. When the folders of a pattern do not hold the album title, it is the songs with the
same album artist and album title, as Windows compares names.

**What a song says.** Its present folder, when the pattern can give it with true values: a year,
the right first letter, and a genre one of the album's songs has or had, or BeatNeat knows. Its
year and genre: those of its waiting approval when the approval is for this album, else its tags.
A value counts as researched when the approved proposal carries it, so one proven year outweighs
the reissue years of songs BeatNeat has not looked at yet.

**The folder itself is shared**, not only the values: a song that joins its album gets the folder
the others are in, letter for letter, and the songs of one plan get the folder of the first one.

:func:`album_names_plan` ties the songs of one plan together: the first decision for an album
holds for its later songs, also when the Library cannot show yet that they belong together.

**Two albums and one folder name.** "Coastlines" of 1969 never gets the new folder
"Coastlines (1969)" when songs of another album are in it, or an album of that very title has
approved or applied songs. One that only waits in Review changes nothing. A folder the album is in
already stays its own, unless more songs of others are in it than of its own.

A pattern written before 0.9.2 never comes here: it names everything as 0.9.1 does.
"""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from functools import lru_cache
from itertools import combinations
from pathlib import Path, PureWindowsPath
from types import MappingProxyType
from typing import Any, Final

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from beatneat.application.full_auto_albums import AlbumChoice, album_choices, album_folder
from beatneat.application.known_genres import known_genres
from beatneat.application.release_folder_evidence import (
    ApprovedRelease,
    displayed_release,
    read_approved_releases,
)
from beatneat.config import UserSettings
from beatneat.db.data_generations import Generations, read_session_generations
from beatneat.db.rehearsal import active_rehearsal
from beatneat.db.repositories import normalize_path
from beatneat.domain.album_name_rule import (
    AlbumSong,
    parts_for_song,
    parts_for_whole_album,
    release_parts,
    settled_parts,
    songs_by_year,
    usual_folder,
    year_of_song,
)
from beatneat.domain.naming import (
    DEFAULT_FILENAME_LIMITS,
    DISC_FOLDER,
    FilenameLimits,
    NamingMetadata,
    album_parts_of_folder,
    album_titles_of,
    base_folder_key,
    folder_key,
    folder_of_0_9_1,
    folder_values,
    name_key,
    new_parts_fit,
    render_album_folders,
    sanitize_windows_segment,
)
from beatneat.domain.naming_parts import (
    RELEASE_PARTS,
    AlbumParts,
    NamingPattern,
    album_genre,
    album_year,
    first_letter,
    parse_naming_pattern,
)
from beatneat.domain.release_names import ReleaseNames

_WATCHED: Final = ("inventory", "identification")
_BATCH: Final = 900
# The most songs one Rename takes (``filename_rename``).
RENAME_LIMIT: Final = 256
# Names this long may be shortened: album titles that begin alike so far can be one folder.
_LONG_FOLDER: Final = 40
_NO_ALBUM: Final = "Unknown Album"

type _AlbumKey = tuple[str, ...]
# Opens a database session: the application's factory, or a read-only one.
type SessionSource = Callable[[], Session]


@dataclass(frozen=True, slots=True)
class _Row:
    """One Library song of an album title."""

    record_id: int
    path: str
    artist: str | None
    album_artist: str | None
    album: str | None
    title: str | None
    disc_number: int | None
    track_number: int | None
    year: str | None
    genre: str | None
    waiting: bool


@dataclass(frozen=True, slots=True)
class _Approval:
    """The last approval of a song's research proposal."""

    album: str
    year: str | None
    genre: str | None
    year_researched: bool
    genre_researched: bool
    # The genre of this and every earlier approval: a folder may still carry one of them.
    genres: tuple[str, ...] = ()
    # And the letter of each approved album artist.
    letters: tuple[str, ...] = ()
    # The title and the album artist as approved, and whether this approval is written.
    title: str | None = None
    artist: str | None = None
    applied: bool = False


@dataclass(slots=True)
class _Plan:
    """What the songs of one plan share."""

    decided: dict[_AlbumKey, AlbumParts] = field(default_factory=dict)
    generations: Generations | None = None
    # How the Library spells each album title; None until it is read.
    spellings: Mapping[str, tuple[str, ...]] | None = None
    rows: dict[str, tuple[_Row, ...]] = field(default_factory=dict)
    approvals: dict[int, _Approval | None] = field(default_factory=dict)
    releases: dict[int, ApprovedRelease | None] = field(default_factory=dict)
    # Full Auto rehearses one song at a time. Only the planned release labels survive
    # each rollback, and only for the remaining rehearsals in this plan.
    rehearsed: dict[int, ApprovedRelease] = field(default_factory=dict)
    release_notes: dict[_AlbumKey, AlbumYear] = field(default_factory=dict)
    applied: _Plan | None = None
    songs: dict[str, _Row] = field(default_factory=dict)
    facts: dict[_AlbumKey, _Facts] = field(default_factory=dict)
    # The songs in a folder, and whose folder it is when it isn't the album's.
    places: dict[str, tuple[_Row, ...]] = field(default_factory=dict)
    taken: dict[_AlbumKey, str | None] = field(default_factory=dict)
    # The songs approved for an album title and not written yet; None until they are read.
    approved: Mapping[str, tuple[int, ...]] | None = None
    # The songs a Rename gives new names: these count as approved ones do. A Rename writes no tags
    # and withdraws an approval that waits, so of these songs only the tags count.
    renamed: frozenset[str] = frozenset()
    tags_only: set[int] = field(default_factory=set)
    # Full Auto approves one song at a time, then applies tags or renames unchanged
    # bytes. Both paths must use one vote for all selected songs of a whole album.
    full_auto: frozenset[str] = frozenset()
    choices: dict[Path, AlbumChoice] = field(default_factory=dict)
    full_auto_folders: dict[tuple[_AlbumKey, str], AlbumParts] = field(default_factory=dict)
    awaiting_research: dict[str, Path] = field(default_factory=dict)
    # The album, and its title, that got each new folder in this plan.
    given: dict[str, tuple[str, str]] = field(default_factory=dict)

    def refresh(self, session: Session) -> None:
        """Forget what was read when the Library changed since (always inside a rehearsal)."""

        current = (
            None if active_rehearsal() is not None else read_session_generations(session, _WATCHED)
        )
        if current is None or current != self.generations:
            self.spellings, self.rows, self.approvals = None, {}, {}
            self.songs, self.facts, self.places, self.taken = {}, {}, {}, {}
            self.approved = None
            self.releases.clear()
            if current is None:
                self.releases.update(self.rehearsed)
        self.generations = current

    def read_titles(self, session: Session) -> None:
        if self.spellings is None:
            shared = _shared_titles(session, self)
            if shared.spellings is None:
                shared.spellings = _spellings(tuple(map(str, session.scalars(_ALBUM_TITLES))))
            self.spellings = shared.spellings


@lru_cache(maxsize=2)
def _spellings(titles: tuple[str, ...]) -> Mapping[str, tuple[str, ...]]:
    """Every album title of the Library by its key. A written song seldom changes them."""

    found: dict[str, list[str]] = {}
    for title in titles:
        found.setdefault(_title_key(_clean(title)), []).append(title)
    return {key: tuple(values) for key, values in found.items()}


_PLAN: ContextVar[_Plan | None] = ContextVar("beatneat_album_names_plan", default=None)
_TITLES: ContextVar[dict[tuple[object, Generations], _Plan] | None] = ContextVar(
    "beatneat_album_titles", default=None
)


@contextmanager
def shared_album_titles() -> Iterator[None]:
    """Share the two Library-wide title reads, never an album's vote or its selected songs."""
    token = _TITLES.set({})
    try:
        yield
    finally:
        _TITLES.reset(token)


def _shared_titles(session: Session, plan: _Plan) -> _Plan:
    cache = _TITLES.get()
    if cache is None or plan.generations is None:
        return plan
    key = session.get_bind(), plan.generations
    if key not in cache:
        cache.clear()
        cache[key] = _Plan()
    return cache[key]


def matching_album_titles(session: Session, album: str | None) -> tuple[str, ...]:
    """Every current spelling under the same name, including for a flat Rename pattern."""
    plan = _Plan()
    plan.refresh(session)
    plan.read_titles(session)
    return (plan.spellings or {}).get(_title_key(_clean(album)), ())


@contextmanager
def album_names_plan(*, independent: bool = False) -> Iterator[None]:
    """Share folder decisions within a plan, unless starting an independent preview."""

    if not independent and _PLAN.get() is not None:
        yield
        return
    token = _PLAN.set(_Plan())
    try:
        yield
    finally:
        _PLAN.reset(token)


@dataclass(frozen=True, slots=True)
class NamedSong:
    """One song whose path is planned: its values as they will be written."""

    source: Path
    metadata: NamingMetadata
    date: object = None
    genre: str | None = None
    # None: the Library's approval says whether research found the date and the genre.
    researched: bool | None = None


def needs_album_parts(template: str) -> bool:
    """Whether names of ``template`` depend on the song's whole album."""

    return _asks_for_the_album(parse_naming_pattern(template))


def _asks_for_the_album(pattern: NamingPattern) -> bool:
    """A value the album shares, or folders: these are shortened differently than by 0.9.1."""

    return not pattern.plain and bool(pattern.album_fields or pattern.folder_fields)


def full_auto_selection(
    paths: Iterable[Path],
    factory: SessionSource,
    template: str,
    settings: UserSettings,
    *,
    awaiting_research: Mapping[str, str] | None = None,
) -> dict[Path, dict[str, Any]]:
    """Remember the selection and where companions were expected before fresh research.

    Only the separate companion manifests authorize the exact moves.
    """
    plan = _PLAN.get()
    if plan is not None:
        sources = tuple(paths)
        plan.full_auto = frozenset(map(_path_key, sources))
        plan.awaiting_research = {
            _path_key(source): Path(target) for source, target in (awaiting_research or {}).items()
        }
        pattern = parse_naming_pattern(template)
        # Plain album names carry no release evidence, even when an old folder
        # happens to end in parentheses. Keep their ordinary per-song placement.
        plan.choices = {}
        if pattern.folder_fields & (RELEASE_PARTS | {"year"}):
            with factory() as session:
                plan.choices = album_choices(session, sources, pattern.folder_fields, settings)
            return {
                path: choice.review(path)
                for path, choice in plan.choices.items()
                if path in choice.held
            }
    return {}


def unrelated_album_folders(sources: Iterable[Path]) -> set[Path]:
    """Skip empty-folder planning only when every song rules out this folder."""
    plan = _PLAN.get()
    if not plan or not plan.choices:
        return set()
    unrelated = set()
    possible = set()
    for source in sources:
        choice = plan.choices.get(source)
        if choice and source in choice.songs_outside_album_folder:
            unrelated.add(source.parent)
        else:
            possible.add(source.parent)
    return unrelated - possible


def may_be_settled(source: Path) -> bool:
    """Also explain a deferred folder change when no companion needs a preview."""
    plan = _PLAN.get()
    choice = plan.choices.get(source) if plan else None
    return choice is not None and choice.may_be_settled(source)


def full_auto_rendered(
    source: Path, current_relative: PureWindowsPath, rendered: PureWindowsPath
) -> PureWindowsPath:
    """A one-component name asks the regular placement checks to keep the parent.

    Also recognize a former label when an optional release part renders empty.
    The album and the complete path above it must still match.
    """
    plan = _PLAN.get()
    choice = plan.choices.get(source) if plan else None
    if not choice or len(rendered.parts) < 2:
        return rendered
    if album_folder(source) in choice.staying:
        return PureWindowsPath(rendered.name)
    if not choice.may_be_settled(source):
        return rendered
    current = current_relative.parent
    target = rendered.parent
    if DISC_FOLDER.match(current.name):
        current = current.parent
    title = sanitize_windows_segment(choice.title)
    if (
        name_key(target.name) == name_key(title)
        and current.parent == target.parent
        and name_key(current.name).startswith((name_key(title + " ("), name_key(title + " [")))
        and current.name.endswith((")", "]"))
    ):
        choice.notices["settled"] = f"Rename would move {current.name} to {target.name}."
        return PureWindowsPath(rendered.name)
    return rendered


def with_album_parts(
    session_factory: SessionSource | None,
    song: NamedSong,
    *,
    template: str,
    library_root: Path | None,
    limits: FilenameLimits = DEFAULT_FILENAME_LIMITS,
    proposed_candidate_id: str | None = None,
) -> NamingMetadata:
    """``song.metadata`` with its album's values for ``template`` (unchanged when it needs none).

    Without a session factory or a library root only the song itself is asked.
    """

    pattern = parse_naming_pattern(template)
    if not _asks_for_the_album(pattern):
        return song.metadata
    namer = _AlbumNamer(pattern, library_root, limits)
    if session_factory is None or library_root is None:
        return replace(song.metadata, album_parts=namer.alone(song))
    # Never let a proposed choice enter an approved naming plan.
    projected = proposed_candidate_id if pattern.folder_fields & RELEASE_PARTS else None
    plan = _Plan() if projected else _PLAN.get() or _Plan()
    if _path_key(song.source) in plan.full_auto and pattern.album_folder_fields:
        return WholeAlbumRename(
            session_factory, template=template, selected=(), audio_in=audio_in_album_folder
        ).metadata(song, library_root=library_root, limits=limits)
    with session_factory() as session:
        plan.refresh(session)
        if projected and (row := _song_row(session, plan, song.source)) is not None:
            plan.releases[row.record_id] = displayed_release(session, row.record_id, projected)
        return replace(song.metadata, album_parts=namer.song_parts(session, plan, song))


def album_namer(
    session_factory: SessionSource,
    *,
    source: Path,
    template: str,
    library_root: Path | None,
    limits: FilenameLimits,
    date: object,
    genre: str | None,
    researched: bool | None = None,
) -> Callable[[NamingMetadata], NamingMetadata]:
    """``with_album_parts`` for one song, asked only when its name is really rendered."""

    def named(metadata: NamingMetadata) -> NamingMetadata:
        return with_album_parts(
            session_factory,
            NamedSong(source, metadata, date, genre, researched),
            template=template,
            library_root=library_root,
            limits=limits,
        )

    return named


def own_album_parts(
    song: NamedSong,
    *,
    template: str,
    library_root: Path | None,
    limits: FilenameLimits = DEFAULT_FILENAME_LIMITS,
) -> NamingMetadata:
    """``with_album_parts`` from the song alone, for lists of many songs (no database read).

    Whether a song stays in its folder is exact; a folder it would join is not.
    """

    return with_album_parts(None, song, template=template, library_root=library_root, limits=limits)


@dataclass(frozen=True, slots=True)
class KeptAlbumFolder:
    """An album that keeps its folder because a Rename does not move all that is in it."""

    album: str
    selected: int
    songs: int
    # Audio files in the album's folder that this Rename does not move: those the Library does
    # not have yet, and songs of other albums.
    unscanned: int = 0
    others: int = 0
    # Why one of its songs can't move.
    held: str = ""

    @property
    def message(self) -> str:
        reason = f'"{self.album}" keeps its folder: '
        if self.unscanned:
            one = self.unscanned == 1
            return (
                f"{reason}{self.unscanned:,} {'file' if one else 'files'} in it "
                f"{"isn't" if one else "aren't"} in the Library yet. Scan "
                f"{'it' if one else 'them'}, then rename the whole album."
            )
        if self.others:
            one = self.others == 1
            return (
                f"{reason}{self.others:,} {'song' if one else 'songs'} of another album "
                f"{'is' if one else 'are'} in it too. Select {'it' if one else 'them'} as well."
            )
        if self.songs > RENAME_LIMIT:
            return (
                f'"{self.album}" has {self.songs:,} songs. BeatNeat renames up to {RENAME_LIMIT} '
                "at a time, so its folder keeps its name."
            )
        if self.selected < self.songs:
            return (
                f"{reason}{self.selected:,} of its {self.songs:,} songs are selected. Select "
                "all of them to give the folder its new name."
            )
        why = f" {self.held}" if self.held else ""
        return f"{reason}a song of it can't move, and the album stays together.{why}"

    def document(self) -> dict[str, object]:
        return {
            "album": self.album,
            "selected": self.selected,
            "songs": self.songs,
            "unscanned_files": self.unscanned,
            "songs_of_other_albums": self.others,
            "message": self.message,
        }


@dataclass(frozen=True, slots=True)
class AlbumYear:
    """What a preview says about the year of an album: its new name holds the year that most of its
    songs carry, not all of them; or it does without the year or the genre because ``another``
    album has that name; or it stays in several ``folders`` with a year each."""

    album: str
    year: str | None
    songs: int = 0
    dated_songs: int = 0
    another: str | None = None
    left_out: tuple[str, ...] = ()
    folders: int = 1
    release_note: str = ""
    deferred_folder: str = ""

    @property
    def message(self) -> str:
        if self.deferred_folder:
            detail = f"the year {self.year}" if self.year else "new release details"
            return (
                f"New research gives {detail}. "
                f"Rename the album to move it to {self.deferred_folder}."
            )
        if self.release_note:
            text = {
                "too_long": "The edition is longer than 40 characters, so it is left out.",
                "path_limit": "The release labels would make the path too long.",
                "disputed": "Two versions of this album share one folder. "
                "Give them different album titles to keep them apart.",
            }[self.release_note]
            if self.another is not None or self.folders > 1 or self.dated_songs:
                return f"{replace(self, release_note='').message} {text}"
            return f'"{self.album}" — {text}'
        if self.folders > 1:
            count = {2: "two", 3: "three"}.get(self.folders, f"{self.folders:,}")
            return f'"{self.album}" stays in {count} folders because the years differ.'
        if self.another is not None:
            what = " and ".join(self.left_out)
            return (
                f'Another album is called "{self.another}", so the {what} '
                f"{'is' if len(self.left_out) == 1 else 'are'} left out."
            )
        return (
            f'"{self.album}" gets the year {self.year}: {self.songs:,} of {self.dated_songs:,} '
            f"songs say {self.year}."
        )

    def document(self) -> dict[str, object]:
        return {
            "album": self.album,
            "year": self.year,
            "songs": self.songs,
            "dated_songs": self.dated_songs,
            "another_album": self.another,
            "left_out": list(self.left_out),
            "folders": self.folders,
            **({"release_note": self.release_note} if self.release_note else {}),
            **({"deferred_folder": self.deferred_folder} if self.deferred_folder else {}),
            "message": self.message,
        }


def _album_year(metadata: NamingMetadata, parts: AlbumParts) -> AlbumYear | None:
    album = str(metadata.album)
    if parts.left_out:
        another, *left_out = parts.left_out
        return AlbumYear(
            album,
            parts.year,
            another=another,
            left_out=tuple(left_out),
            release_note=parts.release_note,
        )
    if parts.year is None or parts.year_said is None:
        return (
            AlbumYear(album, None, release_note=parts.release_note) if parts.release_note else None
        )
    return AlbumYear(album, parts.year, *parts.year_said, release_note=parts.release_note)


def year_of_new_folder(
    metadata: NamingMetadata, *, current: PureWindowsPath, target: PureWindowsPath
) -> AlbumYear | None:
    """The line for a written song whose new folder holds a year not all its album's songs carry,
    or does without one because of another album."""

    parts = metadata.album_parts
    if parts is None:
        return None
    if parts.release_note:
        return _album_year(metadata, parts)
    if target.parent == current.parent:
        return None
    if not parts.left_out and (parts.year or "") not in str(target.parent):
        return None
    return _album_year(metadata, parts)


def album_year_documents(years: Iterable[AlbumYear | None]) -> list[dict[str, object]]:
    """``album_years`` of a preview: each album once."""

    return [year.document() for year in dict.fromkeys(years) if year is not None]


def remember_planned_release(source: Path) -> None:
    """Let later songs in a dry run count an earlier song's planned release vote."""
    plan = _PLAN.get()
    if plan is None or not plan.releases:
        return
    row = plan.songs.get(_path_key(source))
    if row is not None and (release := plan.releases.get(row.record_id)) is not None:
        plan.rehearsed[row.record_id] = release


def release_notes() -> list[dict[str, object]]:
    """Full Auto asks about both approved and current names. Show one note per album."""
    plan = _PLAN.get()
    if plan is None:
        return []
    notes = [note.document() for note in plan.release_notes.values()]
    for album in {id(a): a for a in plan.choices.values()}.values():
        notes.extend(
            {"album": album.title, "folder_notice": kind, "message": message}
            for kind, message in album.notices.items()
        )
    return notes


def audio_in_album_folder(folder: Path) -> tuple[Path, ...]:
    """Inspect the album and disc folders. The companion checks report listing errors."""
    from beatneat.application.companion_files import CompanionFileError, folder_paths, is_audio_name

    try:
        entries = folder_paths(folder)
        for disc in entries:
            if DISC_FOLDER.match(disc.name) and disc.is_dir():
                entries = (*entries, *folder_paths(disc))
    except (CompanionFileError, OSError):
        return ()
    return tuple(path for path in entries if is_audio_name(path))


class WholeAlbumRename:
    """The album values of a Rename of selected songs.

    An album whose songs are all ``selected`` may get another folder, such as one with its year;
    any other album keeps its folder and is listed in ``kept``. ``held``: songs that cannot move
    after all; their albums keep their folders too. So does an album whose folder holds audio
    files this Rename leaves there (``audio_in`` lists them): it would be in two folders.
    """

    def __init__(
        self,
        session_factory: SessionSource,
        *,
        template: str,
        selected: Iterable[Path],
        held: Mapping[str, str] = MappingProxyType({}),
        audio_in: Callable[[Path], Iterable[Path]] = lambda _folder: (),
    ) -> None:
        self._factory = session_factory
        self._audio_in = audio_in
        self._pattern = parse_naming_pattern(template)
        self._selected = frozenset(_path_key(path) for path in selected)
        self._held = held
        self._plan = _PLAN.get() or _Plan()
        if self._plan.full_auto:
            # Full Auto's filename-only step is still governed by its approval.
            self._selected = self._plan.full_auto
        elif self._pattern.folder_fields & RELEASE_PARTS and _PLAN.get() is not None:
            # Full Auto also previews Rename. Keep its applied evidence separate
            # from Apply's waiting approvals in the same plan.
            if self._plan.applied is None:
                self._plan.applied = _Plan(release_notes=self._plan.release_notes)
            self._plan = self._plan.applied
        self._plan.renamed = frozenset() if self._plan.full_auto else self._selected
        # Every song of a moved album, by each of its songs, and what each album gets.
        self._together: dict[str, frozenset[str]] = {}
        self._whole: dict[_AlbumKey, dict[str | None, _Whole]] = {}
        self._kept: dict[frozenset[str], KeptAlbumFolder] = {}
        self._staying: dict[_AlbumKey, tuple[int, int]] = {}
        self._years: dict[str, AlbumYear] = {}

    def metadata(
        self, song: NamedSong, *, library_root: Path, limits: FilenameLimits
    ) -> NamingMetadata:
        """``song.metadata`` with the values this Rename gives its album."""

        if not _asks_for_the_album(self._pattern):
            return song.metadata
        namer = _AlbumNamer(self._pattern, library_root, limits)
        with self._factory() as session:
            self._plan.refresh(session)
            kept = namer.song_parts(session, self._plan, song)
            if namer.nameless(song.metadata):
                return self._named(song, namer.single(song.metadata, kept))
            if not self._pattern.album_folder_fields:
                return self._named(song, kept)
            album = namer.album(session, self._plan, song)
            own = album.own.folder
            choice = self._plan.choices.get(song.source)
            if choice and not _same(choice.title, song.metadata.album):
                choice = None
            key = (*namer.key(song.metadata), album.own.place)
            album_key = key
            if (
                not self._held
                and (chosen := self._plan.full_auto_folders.get((key, _path_key(song.source))))
                is not None
            ):
                return self._named(
                    song, replace(chosen, disc_folder=None if own is None else own.disc_folder)
                )
            if key not in self._whole:
                self._whole[key] = namer.whole(session, self._plan, song.metadata, album, choice)
        wholes = self._whole[key]
        year = (
            next(iter(wholes))
            if len(wholes) == 1
            else year_of_song(album.own, {year: whole.songs for year, whole in wholes.items()})
        )
        found, key = wholes[year], (*key, year or "")
        if (whole := found.parts) is None:
            return self._named(song, kept)
        keys = album.facts.paths | {_path_key(song.source)}
        if not keys <= self._selected or keys & self._held.keys():
            if folder_key(kept.folder or ()) != folder_key(whole.folder or ()):
                why = next((self._held[key] for key in sorted(keys & self._held.keys())), "")
                self._kept[keys] = KeptAlbumFolder(
                    str(song.metadata.album), len(keys & self._selected), len(keys), held=why
                )
            return self._named(song, kept)
        if key not in self._staying:
            self._staying[key] = self._left_there(found, library_root)
        unscanned, others = self._staying[key]
        if unscanned or others:
            self._kept[keys] = KeptAlbumFolder(
                str(song.metadata.album), len(keys), len(keys), unscanned, others
            )
            return self._named(song, kept)
        self._together[_path_key(song.source)] = keys
        if self._plan.awaiting_research and len(wholes) == 1:
            whole = namer.confirmed_folder(self._plan, song.metadata, album, whole)
        namer.gets(self._plan, song.metadata, whole)
        if self._plan.full_auto and len(wholes) == 1:
            # The next vote would otherwise see a different selection as each
            # previous song moves and its waiting approval is retired.
            for path in keys:
                self._plan.full_auto_folders[(album_key, path)] = whole
        return self._named(
            song,
            replace(whole, disc_folder=None if own is None else own.disc_folder),
            folders=found.folders,
        )

    def path_only_warning(
        self,
        source: Path,
        target: Path,
        metadata: NamingMetadata,
        *,
        tagged_year: str | None,
        library_root: Path,
        limits: FilenameLimits,
    ) -> str | None:
        """An unresearched song must support the release labels it would move under."""
        choice = self._plan.choices.get(source)
        if not choice or not choice.values or source not in choice.unresearched:
            return None
        folder = album_folder(target)
        parts = metadata.album_parts
        if not parts or folder == album_folder(source):
            return None
        # A settled or confirmed folder can differ from the vote. Compare the
        # labels actually shown, never an incidental number in the album title.
        shown = (
            _parts_of_folder(
                self._pattern,
                metadata,
                target.parent.relative_to(library_root).parts,
                _distinct(parts.genre),
                _distinct(parts.first_letter),
                limits,
            )
            or parts
        )
        # The inventory has a year tag. Edition and type come only from research.
        if not (shown.edition or shown.release_type or (shown.year and shown.year != tagged_year)):
            return None
        tags = f"say {tagged_year}" if tagged_year else "give no release details"
        return f"{folder.name} comes from another song's research; this song's tags {tags}."

    def _named(self, song: NamedSong, parts: AlbumParts, *, folders: int = 1) -> NamingMetadata:
        year = _album_year(song.metadata, parts)
        if folders > 1:
            year = AlbumYear(
                str(song.metadata.album), None, folders=folders, release_note=parts.release_note
            )
        if year is not None and (
            year.left_out
            or year.release_note
            or folders > 1
            or "year" in self._pattern.album_fields
        ):
            self._years[_path_key(song.source)] = year
        return replace(song.metadata, album_parts=parts)

    def _left_there(self, whole: _Whole, root: Path) -> tuple[int, int]:
        """The audio files in the folders this Rename would give another name that it does not
        move: how many the Library does not know, and how many it does."""

        given = folder_key(() if whole.parts is None else whole.parts.folder or ())
        present = {
            said.folder.folder
            for said in whole.songs
            if said.folder is not None and said.folder.folder
        }
        staying = [
            path
            for folder in present
            if folder_key(folder) != given
            for path in self._audio_in(root.joinpath(*folder))
            if (key := _path_key(path)) not in self._selected or key in self._held
        ]
        with self._factory() as session:
            known = sum(_song_row(session, self._plan, path) is not None for path in staying)
        return len(staying) - known, known

    @property
    def kept(self) -> tuple[KeptAlbumFolder, ...]:
        return tuple(self._kept.values())

    def years_of(self, paths: Iterable[Path]) -> tuple[AlbumYear, ...]:
        """The albums of these songs that get a year which not all their songs carry, and every
        album that does without one because of another or stays in several folders."""

        moved = {_path_key(path) for path in paths}
        return tuple(
            dict.fromkeys(
                year
                for key, year in self._years.items()
                if key in moved or year.left_out or year.release_note or year.folders > 1
            )
        )

    def songs_of(self, paths: Iterable[Path]) -> frozenset[str]:
        """The songs of every album moved as a whole that one of ``paths`` belongs to."""

        found: set[str] = set()
        for path in paths:
            found |= self._together.get(_path_key(path), frozenset())
        return frozenset(found)


@dataclass(frozen=True, slots=True)
class _Facts:
    """One album as the Library has it, read once for all songs of a plan."""

    rows: tuple[_Row, ...]
    # What each song says, and how often the same is said.
    said: Mapping[int, AlbumSong]
    songs: Counter[AlbumSong]
    paths: frozenset[str]
    # What a genre or a letter in a folder of this album may be.
    genres: tuple[str, ...]
    letters: tuple[str, ...]
    release_note: str = ""


@dataclass(frozen=True, slots=True)
class _Album:
    """A song and its album."""

    own: AlbumSong
    others: Counter[AlbumSong]
    facts: _Facts
    # The song's row in the Library, and whether its tags still say another album.
    row: _Row | None
    joins: bool

    @property
    def songs(self) -> Counter[AlbumSong]:
        return self.others + Counter((self.own,))


@dataclass(frozen=True, slots=True)
class _Whole:
    """What a Rename gives the songs of an album, or those of one of its ``folders``. Without
    ``parts`` they keep what they have."""

    parts: AlbumParts | None
    songs: Counter[AlbumSong]
    folders: int = 1

    @property
    def places(self) -> set[tuple[str, ...]]:
        """The folder they get, or those they keep."""

        if self.parts is not None:
            return {self.parts.folder or ()}
        return {said.folder.folder or () for said in self.songs if said.folder is not None}


class _AlbumNamer:
    """Answers for one pattern below one library root."""

    def __init__(
        self, pattern: NamingPattern, library_root: Path | None, limits: FilenameLimits
    ) -> None:
        self._pattern = pattern
        self._root = library_root
        self._limits = limits
        self._by_folder = "album" in pattern.base_folder_fields
        self._in_name = pattern.album_name_fields
        self._release_fields = pattern.folder_fields & RELEASE_PARTS
        self._where = (pattern.text, "" if library_root is None else _path_key(library_root))

    def nameless(self, metadata: NamingMetadata) -> bool:
        """A song without an album: what it shares a folder with is no album."""

        return _title_key(metadata.album) in {"", _title_key(_NO_ALBUM)}

    def key(self, metadata: NamingMetadata) -> _AlbumKey:
        """The same for all songs of one album, and for no other song."""

        if self._by_folder:
            return (*self._where, self.place(metadata))
        return (*self._where, _artist_key(metadata), _title_key(metadata.album))

    def place(self, metadata: NamingMetadata) -> str:
        """The folder the older parts give the song: the album's, or one of the song's own."""

        return _base_key(self._pattern, _for_folders(self._pattern, metadata), self._limits)

    def alone(self, song: NamedSong) -> AlbumParts:
        """The song's values from itself: its present folder, else its own year and genre."""

        own = self._own(song, None, genres=(), letters=())
        nameless = self.nameless(song.metadata)
        settled = self._no_album(song.metadata) if nameless else settled_parts((own,))
        return settled if own.folder is None else self._with_names(own.folder, lambda: settled)

    def _no_album(self, metadata: NamingMetadata) -> AlbumParts:
        """No year and no genre; a letter when the folder is one artist's anyway."""

        one_artist = not self._by_folder or "album_artist" in self._pattern.base_folder_fields
        return AlbumParts(first_letter=_letter(metadata) if one_artist else None)

    def song_parts(self, session: Session, plan: _Plan, song: NamedSong) -> AlbumParts:
        """The values for a song that is written on its own."""

        nameless = self.nameless(song.metadata)
        letter = "first_letter" in self._pattern.folder_fields
        if nameless and not (self._by_folder and letter):
            # No value tells them apart, so each goes where the older parts put it, below its
            # artist's letter.
            parts = self.alone(song)
            if parts.folder is not None or letter:
                return parts
            before = folder_of_0_9_1(self._pattern, song.metadata, limits=self._limits)
            return replace(parts, folder=before or None)
        key = self.key(song.metadata)
        row = _song_row(session, plan, song.source)
        if (
            not self._release_fields
            and not nameless
            and row is not None
            and self.key(_row_metadata(row)) == key
        ):
            # A song that is in its album's folder stays there; the album need not be read.
            own = self._own(song, None, genres=(row.genre,), letters=())
            stays = self._mine(session, plan, song.metadata, own.folder)
            if stays is not None and not self._unsaid(stays):
                return stays
        album = self.album(session, plan, song)
        place = (*key, album.own.place)
        remembered = plan.decided.get(place) or plan.decided.get(key)

        def evidence() -> Iterator[AlbumSong]:
            if row is not None and album.joins:
                yield from self._fellows(session, plan, row, song.metadata)

        def settled() -> AlbumParts:
            if nameless:
                return self._no_album(song.metadata)
            if apart := self._apart(album.songs):
                return settled_parts(apart[year_of_song(album.own, apart)])
            return remembered or settled_parts(album.songs, evidence())

        parts = parts_for_song(
            album.own,
            album.others,
            joins=album.joins,
            remembered=remembered,
            left=None if nameless or not album.joins else self._left(row, song.metadata),
            evidence=evidence(),
        )
        if nameless and parts.folder is None:
            parts = settled()
        if parts.folder is None:
            parts = self._free(session, plan, song.metadata, parts)
            parts = replace(parts, folder=self._rendered(song.metadata, parts) or None)
            self.gets(plan, song.metadata, parts)
        elif self._release_fields and not parts.release_note:
            # Joining an established folder bypasses the vote. Still explain a shared folder.
            note = (
                release_parts(album.songs + Counter(evidence()))[2]
                if album.joins
                else album.facts.release_note
            )
            if note:
                parts = replace(parts, release_note=note)
        parts = self._with_names(parts, settled)
        choice = plan.choices.get(song.source)
        if choice and choice.held and parts.release_note == "disputed":
            # A held release does not share the majority's new folder.
            parts = replace(parts, release_note="")
        if parts.release_note:
            plan.release_notes.setdefault(
                key, AlbumYear(str(song.metadata.album), None, release_note=parts.release_note)
            )
        # Later songs of this plan follow, each in its own disc folder if it has one.
        plan.decided.setdefault(place, replace(parts, disc_folder=None))
        plan.decided.setdefault(key, replace(parts, disc_folder=None, folder=None))
        return parts

    def single(self, metadata: NamingMetadata, parts: AlbumParts) -> AlbumParts:
        """A renamed song without an album: below its artist's letter, where its album's songs
        go too."""

        own = self._no_album(metadata).first_letter
        if self._by_folder or parts.first_letter or own is None or parts.folder is None:
            return parts
        return replace(parts, first_letter=own, folder=None)

    def _free(
        self, session: Session, plan: _Plan, metadata: NamingMetadata, parts: AlbumParts
    ) -> AlbumParts:
        """``parts`` without what would give the album the folder of another one."""

        fields = self._pattern.album_folder_fields
        if (parts.edition or parts.release_type) and not new_parts_fit(
            self._pattern, replace(metadata, album_parts=parts), limits=self._limits
        ):
            parts = replace(
                parts,
                edition=None,
                release_type=None,
                release_note=parts.release_note or "path_limit",
            )
        if not self._by_folder or not ({"year", "genre"} | RELEASE_PARTS) & fields:
            return parts
        another: str | None = None
        present = [
            name
            for name in ("year", "genre", "edition", "release_type")
            if name in fields and getattr(parts, name)
        ]
        # Leave out as few requested values as possible. The order for year and
        # genre is the same as before. A combined optional group goes as a whole.
        found = parts
        for removed in (
            item for size in range(len(present) + 1) for item in combinations(present, size)
        ):
            found = replace(
                parts,
                year=None if "year" in removed else parts.year,
                year_said=None if "year" in removed else parts.year_said,
                genre=None if "genre" in removed else parts.genre,
                edition=None if "edition" in removed else parts.edition,
                release_type=None if "release_type" in removed else parts.release_type,
            )
            taken = self._other_album(session, plan, metadata, self._rendered(metadata, found))
            if taken is None or len(removed) == len(present):
                break
            another = another or taken
        if another is None:
            return found
        # "< ({year}, {genre})>" is left out as a whole.
        before, after = (folder_values(self._pattern, metadata, said) for said in (parts, found))
        left = ("year",) * (before.year != after.year)
        left += ("genre",) * (before.genre != after.genre)
        left += ("edition",) * (before.edition != after.edition)
        left += ("release type",) * (before.release_type != after.release_type)
        return replace(found, left_out=(another, *left))

    def _mine(
        self, session: Session, plan: _Plan, metadata: NamingMetadata, parts: AlbumParts | None
    ) -> AlbumParts | None:
        """The folder a song is in, unless it is another album's."""

        if parts is None or not self._by_folder or parts.folder is None:
            return parts
        taken = self._other_album(session, plan, metadata, parts.folder)
        return parts if taken is None else None

    def _other_album(
        self, session: Session, plan: _Plan, metadata: NamingMetadata, folders: tuple[str, ...]
    ) -> str | None:
        """The title of the album these ``folders`` belong to, or None when this one may use them.

        The folder with nothing but its title is always the album's own, as in 0.9.1.
        """

        place, mine = name_key("/".join(folders)), self.place(metadata)
        title = _title_key(metadata.album)
        if not title or place in self._bare(metadata):
            return None
        asked = (title, mine, place)
        if asked not in plan.taken:
            own, others = self._songs_in(session, plan, folders, *asked)
            if own or others:
                taken = others[0] if len(others) > own else None
            else:
                taken = self._very_title(session, plan, title, place)
            plan.taken[asked] = taken
        first, its_title = plan.given.get(place, (mine, ""))
        if first != mine and not self._songs_in(session, plan, folders, *asked)[0]:
            return its_title  # another album of this plan
        return plan.taken[asked]

    def _bare(self, metadata: NamingMetadata) -> tuple[str, str]:
        """The folder of an album without a year and a genre, without its letter and with it."""

        lettered = self._rendered(metadata, AlbumParts(first_letter=_letter(metadata)))
        return self.place(metadata), name_key("/".join(lettered))

    def gets(self, plan: _Plan, metadata: NamingMetadata, parts: AlbumParts) -> None:
        """Note a new folder: no other album of this plan gets it too."""

        if self._by_folder and parts.folder and not self.nameless(metadata):
            place = name_key("/".join(parts.folder))
            plan.given.setdefault(place, (self.place(metadata), str(metadata.album)))

    def _songs_in(
        self,
        session: Session,
        plan: _Plan,
        folders: tuple[str, ...],
        title: str,
        mine: str,
        place: str,
    ) -> tuple[int, list[str]]:
        """How many songs of the album are in ``folders``, and the album titles of the others
        there. A song that waits for this album's tags is one of it. Another one counts when the
        pattern gives it this folder too, not when it is misfiled."""

        own, others = 0, []
        rows = self._rows_in(session, plan, folders)
        approvals = _approvals(session, plan, [row.record_id for row in rows if row.waiting])
        for row in rows:
            metadata = _row_metadata(row)
            approval = approvals.get(row.record_id) if row.waiting else None
            if self.place(metadata) == mine or (approval is not None and approval.album == title):
                own += 1
                continue
            found = self._folder_parts(row.path, metadata, (row.genre,), ())
            if found is not None and name_key("/".join(found.folder or ())) == place:
                others.append(str(row.album))
        return own, others

    def _very_title(self, session: Session, plan: _Plan, title: str, place: str) -> str | None:
        """Another album whose very title is this new folder's name, when songs of it are approved,
        written, or renamed together with this one."""

        plan.read_titles(session)
        waiting = _approved_titles(session, plan)
        for level in place.split("/"):
            for other in _pieces(level) if title in level else ():
                if title not in other or other == title:
                    continue
                rows = [
                    *_album_rows(session, plan, other),
                    *_rows_of(session, plan, waiting.get(other, ())),
                ]
                approvals = _approvals(session, plan, [row.record_id for row in rows])
                for row in rows:
                    approval, named = approvals.get(row.record_id), _row_metadata(row)
                    settled = _path_key(row.path) in plan.renamed
                    if approval is not None and approval.album == other:
                        if row.waiting:
                            artist = approval.artist or named.album_artist
                            named = replace(named, album=approval.title, album_artist=artist)
                        settled = settled or row.waiting or approval.applied
                    if settled and place in self._bare(named):
                        return named.album
        return None

    def _rows_in(self, session: Session, plan: _Plan, folders: tuple[str, ...]) -> tuple[_Row, ...]:
        """The Library songs below a folder of the library root."""

        if self._root is None:
            return ()
        start = normalize_path(self._root.joinpath(*folders)) + os.sep
        if start not in plan.places:
            found = session.execute(_FOLDER_SONGS, {"start": start, "end": start + _LAST})
            plan.places[start] = tuple(_row(values, plan) for values in found)
        return plan.places[start]

    def _apart(self, songs: Counter[AlbumSong]) -> dict[str | None, Counter[AlbumSong]]:
        """The songs of an album that stays in several folders, by the year of their folder.

        Only folders that name the album can stay apart. Any other says nothing about the album:
        its songs get one year wherever they are.
        """

        asked = self._by_folder and "year" in self._pattern.folder_fields
        return songs_by_year(songs) if asked else {}

    def whole(
        self,
        session: Session,
        plan: _Plan,
        metadata: NamingMetadata,
        album: _Album,
        choice: AlbumChoice | None = None,
    ) -> dict[str | None, _Whole]:
        """What a Rename of all songs of ``album`` gives them: one folder (""), or one for each
        year when its folders stay apart, and one without a year (None) for the songs of those
        that have none.

        The folder is spelled as most of its songs spell it, in whatever order they are asked.
        A folder the album has stays when it says the same and is not a shorter version of it.
        """

        if choice:
            voted = choice.parts(parts_for_whole_album(album.songs))
            whole = self._one_folder(session, plan, metadata, album, album.songs, voted)
            if whole.parts and whole.parts.folder:
                whole = self._settled_album(session, plan, metadata, album, whole, choice)
            return {"": whole}
        apart = self._apart(album.songs)
        if not apart:
            found = parts_for_whole_album(album.songs)
            return {"": self._one_folder(session, plan, metadata, album, album.songs, found)}
        wholes = {}
        for year, songs in apart.items():
            found = parts_for_whole_album(songs)
            said = found.year_said if found.year == year else None
            found = replace(found, year=year, year_said=said)
            wholes[year] = self._one_folder(session, plan, metadata, album, songs, found)
        # Fewer when a year has no room in a name, or would give the name of another album.
        folders = {folder_key(folder) for whole in wholes.values() for folder in whole.places}
        return {year: replace(whole, folders=len(folders)) for year, whole in wholes.items()}

    def _settled_album(
        self,
        session: Session,
        plan: _Plan,
        metadata: NamingMetadata,
        album: _Album,
        whole: _Whole,
        choice: AlbumChoice,
    ) -> _Whole:
        """A release label alone never relocates an album that has its own folder."""
        target = whole.parts
        if not target or not target.folder:
            return whole
        settled = None
        for folder, _ in choice.residents.most_common():
            if settled is not None and folder not in choice.unresolved:
                continue
            present = self._folder_parts(
                folder / "song", metadata, album.facts.genres, album.facts.letters
            )
            kept = self._mine(session, plan, metadata, present)
            if not kept or not kept.folder:
                continue
            compared = replace(
                target, year=kept.year, edition=kept.edition, release_type=kept.release_type
            )
            if folder_key(self._rendered(metadata, compared)) != folder_key(kept.folder):
                continue
            # Only a complete pattern match can keep unresolved neighbours together.
            # A split album may have more than one such folder, but still has one
            # preferred destination for newcomers.
            if notice := choice.unresolved.get(folder):
                choice.staying.add(folder)
                kind, message = notice
                choice.notices[kind] = message
            if settled is not None:
                continue
            if folder_key(kept.folder) != folder_key(target.folder):
                choice.notices["settled"] = (
                    f"Rename would move {choice.title} to {target.folder[-1]}."
                )
            settled = replace(whole, parts=replace(target, folder=kept.folder))
            if not choice.unresolved:
                break
        return settled or whole

    def _one_folder(
        self,
        session: Session,
        plan: _Plan,
        metadata: NamingMetadata,
        album: _Album,
        songs: Counter[AlbumSong],
        found: AlbumParts,
    ) -> _Whole:
        def fits(parts: AlbumParts) -> bool:
            named = replace(metadata, album_parts=parts)
            return new_parts_fit(self._pattern, named, limits=self._limits)

        place = album.own.place
        found = self._free(session, plan, metadata, found)
        if not fits(found):
            # What its folder says now stays. Several folders get what the songs settle, or nothing.
            present = {
                name_key("/".join(song.folder.folder or ()))
                for song in songs
                if song.folder is not None
            }
            if len(present) == 1:
                return _Whole(None, songs)
            found = self._free(session, plan, metadata, settled_parts(songs))
            if not fits(found):
                found = replace(
                    found, year=None, genre=None, year_said=None, edition=None, release_type=None
                )
        shown = Counter(
            self._rendered(named, found)
            for named in map(_row_metadata, album.facts.rows)
            if self.place(named) == place
        ) or Counter((self._rendered(metadata, found),))
        usual = min(shown, key=lambda folders: (-shown[folders], folders))
        there = usual_folder(songs, folder_values(self._pattern, metadata, found), place)
        if there is not None:
            same = folder_key(there) == folder_key(usual)
            if there in shown if same else _length(there) >= _length(usual):
                usual = there
        if not usual:
            return _Whole(None, songs)  # The pattern has no folder for this album.
        said = folder_values(self._pattern, metadata, found)
        said = replace(
            said,
            folder=usual,
            year_said=found.year_said if said.year else None,
            left_out=found.left_out,
            release_note=found.release_note,
        )
        said = self._with_names(said, lambda: settled_parts(songs))
        return _Whole(said, songs)

    def _rendered(self, metadata: NamingMetadata, parts: AlbumParts) -> tuple[str, ...]:
        """A new folder for these values."""

        plain = replace(parts, folder=None, disc_folder=None)
        return render_album_folders(
            self._pattern, replace(metadata, album_parts=plain), limits=self._limits
        )

    def _unsaid(self, parts: AlbumParts) -> bool:
        """Whether the file name holds a value the folder does not say."""

        return any(getattr(parts, name) is None for name in self._in_name)

    def _with_names(self, parts: AlbumParts, settled: Callable[[], AlbumParts]) -> AlbumParts:
        """``parts`` with what the file name holds and the folder does not say, as the album has
        it now: that moves no song to another folder."""

        if not self._unsaid(parts):
            return parts
        found, named = settled(), self._in_name
        return replace(
            parts,
            year=parts.year or (found.year if "year" in named else None),
            year_said=parts.year_said
            or (found.year_said if "year" in named and not parts.year else None),
            genre=parts.genre or (found.genre if "genre" in named else None),
        )

    def _release(
        self,
        plan: _Plan,
        row: _Row | None,
        metadata: NamingMetadata,
    ) -> ReleaseNames | None:
        if not self._release_fields:
            return None
        known = plan.releases.get(row.record_id) if row else None
        if known is None or not known.matches_album(metadata.album):
            return None
        # Omit an unrequested label entirely, including its preview notes.
        labels = known.labels
        return ReleaseNames(
            labels.release_id,
            labels.edition if "edition" in self._release_fields else None,
            labels.release_type if "release_type" in self._release_fields else None,
            labels.too_long and "edition" in self._release_fields,
        )

    def album(self, session: Session, plan: _Plan, song: NamedSong) -> _Album:
        """The song and what the other songs of its album say."""

        facts = self._facts(session, plan, song.metadata)
        row = _song_row(session, plan, song.source)
        approval = None
        others = facts.songs
        if row is not None:
            approval = _approvals(session, plan, [row.record_id]).get(row.record_id)
            if self._release_fields and row.record_id not in plan.releases:
                read_approved_releases(
                    session, [row.record_id], plan.releases, rename=bool(plan.renamed)
                )
            if (said := facts.said.get(row.record_id)) is not None:
                others = others.copy()
                others[said] -= 1
                if not others[said]:
                    del others[said]
        joins = row is None or self.key(_row_metadata(row)) != self.key(song.metadata)
        own = self._own(
            song,
            approval,
            genres=(
                None if row is None else row.genre,
                *(() if approval is None else approval.genres),
                *facts.genres,
            ),
            letters=(*facts.letters, *(() if approval is None else approval.letters)),
            release=self._release(plan, row, song.metadata),
        )
        own = replace(own, folder=self._mine(session, plan, song.metadata, own.folder))
        return _Album(own, others, facts, row, joins)

    def _facts(self, session: Session, plan: _Plan, metadata: NamingMetadata) -> _Facts:
        key = self.key(metadata)
        found = plan.facts.get(key)
        if found is not None:
            return found
        rows = tuple(
            row
            for row in self._rows(session, plan, metadata)
            if self.key(_row_metadata(row)) == key
        )
        approvals = _approvals(session, plan, [row.record_id for row in rows])
        known = [approval for row in rows if (approval := approvals.get(row.record_id)) is not None]
        # Titles that share a folder are one album: more than one where a long title was cut.
        titles = frozenset((_title_key(metadata.album), *(_title_key(row.album) for row in rows)))
        genres = _distinct(
            *(row.genre for row in rows),
            *(genre for approval in known for genre in approval.genres),
        )
        letters = _distinct(
            *map(_letter, map(_row_metadata, rows)),
            *(letter for approval in known for letter in approval.letters),
        )
        if self._release_fields:
            read_approved_releases(
                session, (row.record_id for row in rows), plan.releases, rename=bool(plan.renamed)
            )
        said = {}
        for row in rows:
            says = self._says(
                row,
                approvals.get(row.record_id),
                titles,
                genres,
                letters,
                self._release(plan, row, _row_metadata(row)),
            )
            counts = self._mine(session, plan, _row_metadata(row), says.folder)
            said[row.record_id] = replace(says, folder=counts)
        songs = Counter(said.values())
        found = _Facts(
            rows,
            said,
            songs,
            frozenset(_path_key(row.path) for row in rows),
            genres,
            letters,
            release_parts(songs)[2] if self._release_fields else "",
        )
        plan.facts[key] = found
        return found

    def _fellows(
        self, session: Session, plan: _Plan, mine: _Row, metadata: NamingMetadata
    ) -> Iterator[AlbumSong]:
        """The other songs tagged as ``mine`` is now, which the plan may give the same new album
        tags: they speak for the album's year and genre."""

        tagged = _row_metadata(mine)
        if tagged.album is None:
            return
        title = _title_key(metadata.album)
        members = self._facts(session, plan, metadata).said
        rows = self._facts(session, plan, tagged).rows
        approvals = _approvals(session, plan, [row.record_id for row in rows])
        for row in rows:
            if row.record_id == mine.record_id or row.record_id in members:
                continue
            approval = approvals.get(row.record_id)
            # With the same title (only the album artist is corrected) their tags count; with
            # another one, only an approval for this album does.
            if row.waiting and approval is not None:
                counts = approval.album == title
            else:
                counts = _title_key(row.album) == title
            if counts:
                says = self._says(
                    row,
                    approval,
                    frozenset((title,)),
                    (),
                    (),
                    self._release(plan, row, metadata),
                )
                yield replace(says, album_artist=_artist_key(metadata), album=title)

    def _left(self, row: _Row | None, metadata: NamingMetadata) -> AlbumParts | None:
        """The year and genre of the folder the song leaves because its album artist is
        corrected."""

        if row is None or _title_key(row.album) != _title_key(metadata.album):
            return None
        if not self._pattern.album_folder_fields:
            return None
        left = self._folder_parts(row.path, _row_metadata(row), (row.genre,), ())
        return (
            left
            if left is not None and (left.year or left.genre or left.edition or left.release_type)
            else None
        )

    def _own(
        self,
        song: NamedSong,
        approval: _Approval | None,
        *,
        genres: Sequence[str | None],
        letters: Sequence[str],
        release: ReleaseNames | None = None,
    ) -> AlbumSong:
        year, genre = album_year(song.date), album_genre(song.genre)
        researched = song.researched
        if approval is not None and approval.album != _title_key(song.metadata.album):
            approval = None  # It was for another album.
        place = self.place(song.metadata)
        return AlbumSong(
            folder=self._folder_parts(song.source, song.metadata, (genre, *genres), letters),
            release=release,
            year=year,
            genre=genre,
            year_researched=(
                researched
                if researched is not None
                else approval is not None and approval.year_researched and approval.year == year
            ),
            genre_researched=(
                researched
                if researched is not None
                else approval is not None
                and approval.genre_researched
                and _same(approval.genre, genre)
            ),
            disc_number=song.metadata.disc_number,
            album_artist=_artist_key(song.metadata),
            album=_title_key(song.metadata.album),
            first_letter=_letter(song.metadata),
            place=place,
            before=(
                folder_key(folder_of_0_9_1(self._pattern, song.metadata, limits=self._limits))
                if len(place) >= _LONG_FOLDER
                else place
            ),
        )

    def _says(
        self,
        row: _Row,
        approval: _Approval | None,
        titles: frozenset[str],
        genres: Sequence[str | None],
        letters: Sequence[str],
        release: ReleaseNames | None,
    ) -> AlbumSong:
        metadata = _row_metadata(row)
        year, genre = row.year, row.genre
        year_researched = genre_researched = False
        if approval is not None and row.waiting:
            if approval.album not in titles:
                # It leaves this album: its tags say nothing about the album any more.
                year = genre = None
            else:
                year, genre = approval.year or year, approval.genre or genre
                year_researched = approval.year_researched
                genre_researched = approval.genre_researched
        elif approval is not None and approval.applied and approval.album in titles:
            year_researched = approval.year_researched and approval.year == year
            genre_researched = approval.genre_researched and _same(approval.genre, genre)
        return AlbumSong(
            folder=self._folder_parts(row.path, metadata, genres, letters),
            release=release,
            year=year,
            genre=genre,
            year_researched=year_researched,
            genre_researched=genre_researched,
            disc_number=row.disc_number,
            album_artist=_artist_key(metadata),
            album=_title_key(metadata.album),
            first_letter=_letter(metadata),
            place=self.place(metadata),
        )

    def confirmed_folder(
        self, plan: _Plan, metadata: NamingMetadata, album: _Album, whole: AlbumParts
    ) -> AlbumParts:
        """Keep a newly researched album together when a companion binds the old labels."""

        if album.joins or album.row is None or not whole.folder:
            return whole
        original = _row_metadata(album.row)
        if not _same(original.album, metadata.album) or not _same(
            original.album_artist, metadata.album_artist or metadata.artist
        ):
            return whole
        previous = None
        for path in album.facts.paths:
            if (target := plan.awaiting_research.get(path)) is None:
                continue
            parts = self._folder_parts(target, metadata, album.facts.genres, album.facts.letters)
            if parts is None or (previous and previous.folder != parts.folder):
                return whole
            previous = parts
        if previous is None or not (folder := previous.folder) or folder == whole.folder:
            return whole
        if (
            self._rendered(
                metadata,
                replace(
                    whole,
                    year=previous.year,
                    edition=previous.edition,
                    release_type=previous.release_type,
                ),
            )
            != folder
        ):
            return whole
        plan.release_notes[self.key(metadata)] = AlbumYear(
            str(metadata.album),
            whole.year if whole.year != previous.year else None,
            deferred_folder=whole.folder[-1],
        )
        return replace(whole, folder=folder)

    def _folder_parts(
        self,
        path: str | Path,
        metadata: NamingMetadata,
        genres: Sequence[str | None],
        letters: Sequence[str],
    ) -> AlbumParts | None:
        """What the folder at ``path`` says, when the pattern can give this song that folder."""

        folders = _folders_below(path, self._root)
        if folders is None:
            return None
        fields = self._pattern.folder_fields
        # Only a long folder depends on the song's own name, as 0.9.1 shortened it.
        long = len(self.place(metadata)) >= _LONG_FOLDER
        return _parts_of_folder(
            self._pattern,
            metadata if long else _for_folders(self._pattern, metadata),
            folders,
            _distinct(*genres) if "genre" in fields else (),
            tuple(letters) if "first_letter" in fields else (),
            self._limits,
        )

    def _rows(self, session: Session, plan: _Plan, metadata: NamingMetadata) -> list[_Row]:
        """The Library songs that may be of the album ``metadata`` names."""

        plan.read_titles(session)
        titles = {_title_key(metadata.album)}
        if self.nameless(metadata):
            titles |= {"", _title_key(_NO_ALBUM)}
        elif self._by_folder:
            titles |= _titles_of(self._pattern, _for_folders(self._pattern, metadata))
            for own in tuple(titles):
                if len(own) >= _LONG_FOLDER:
                    start = own[:_LONG_FOLDER]
                    titles |= {title for title in plan.spellings or () if title.startswith(start)}
        prefix = None if self._root is None else _root_prefix(self._root)
        return [
            row
            for title in sorted(titles)
            for row in _album_rows(session, plan, title)
            if prefix is None or _path_key(row.path).startswith(prefix)
        ]


# ---- the Library ---------------------------------------------------------------------------------

_COLUMNS: Final = (
    "id, path, artist, album_artist, album, title, disc_number, date, genre, review_state, year, "
    "track_number"
)
_ONE_SONG: Final = text(
    f"SELECT {_COLUMNS} FROM inventory_records WHERE normalized_path = :path"  # nosec B608
)
_ALBUM_TITLES: Final = text("SELECT DISTINCT coalesce(album, '') FROM inventory_records")
_ALBUM_SONGS: Final = text(
    f"SELECT {_COLUMNS} FROM inventory_records "  # nosec B608
    "WHERE coalesce(album, '') IN :titles AND status != 'unavailable'"
).bindparams(bindparam("titles", expanding=True))
_FOLDER_SONGS: Final = text(
    f"SELECT {_COLUMNS} FROM inventory_records "  # nosec B608
    "WHERE normalized_path > :start AND normalized_path < :end AND status != 'unavailable'"
)
# Behind every path of a folder.
_LAST: Final = "\U0010ffff"
_SONGS: Final = text(
    f"SELECT {_COLUMNS} FROM inventory_records "  # nosec B608
    "WHERE id IN :ids AND status != 'unavailable'"
).bindparams(bindparam("ids", expanding=True))
_APPROVED_TITLES: Final = text(
    "SELECT d.proposed_album, d.inventory_record_id FROM identification_candidates c "
    "JOIN review_decisions d ON d.candidate_id = c.id "
    "WHERE c.status = 'selected' AND d.decision = 'approved'"
)
_APPROVALS: Final = text(
    "SELECT d.inventory_record_id, d.proposed_album, d.proposed_date, d.proposed_genre, "
    "c.original_release_date, c.release_date, c.genre, "
    "coalesce(nullif(trim(c.album_artist), ''), d.proposed_artist), c.status "
    "FROM review_decisions d JOIN identification_candidates c ON c.id = d.candidate_id "
    "WHERE d.inventory_record_id IN :ids AND d.decision = 'approved' ORDER BY d.sequence"
).bindparams(bindparam("ids", expanding=True))


def _song_row(session: Session, plan: _Plan, source: Path) -> _Row | None:
    key = _path_key(source)
    if key not in plan.songs:
        found = session.execute(_ONE_SONG, {"path": normalize_path(source)}).first()
        if found is None:
            return None
        plan.songs[key] = _row(found, plan)
    return plan.songs[key]


def _row(values: Any, plan: _Plan) -> _Row:
    record_id = int(values[0])
    if plan.renamed and _path_key(str(values[1])) in plan.renamed:
        plan.tags_only.add(record_id)
    return _Row(
        record_id=record_id,
        path=str(values[1]),
        artist=_clean(values[2]),
        album_artist=_clean(values[3]),
        album=_clean(values[4]),
        title=_clean(values[5]),
        disc_number=values[6] if isinstance(values[6], int) else None,
        track_number=values[11] if isinstance(values[11], int) and 0 < values[11] <= 9999 else None,
        year=album_year(values[7], values[10]),
        genre=album_genre(values[8]),
        waiting=values[9] == "approved",
    )


def _album_rows(session: Session, plan: _Plan, album: str) -> tuple[_Row, ...]:
    """Every present Library song whose album title gives the folder name ``album``."""

    found = plan.rows.get(album)
    if found is not None:
        return found
    plan.read_titles(session)
    rows: list[_Row] = []
    spellings = (plan.spellings or {}).get(album, ())
    for start in range(0, len(spellings), _BATCH):
        batch = list(spellings[start : start + _BATCH])
        found_rows = session.execute(_ALBUM_SONGS, {"titles": batch})
        rows += [_row(values, plan) for values in found_rows]
    plan.rows[album] = tuple(rows)
    plan.songs.update((_path_key(row.path), row) for row in rows)
    return plan.rows[album]


def _approvals(session: Session, plan: _Plan, ids: Sequence[int]) -> Mapping[int, _Approval | None]:
    missing = [record_id for record_id in ids if record_id not in plan.approvals]
    for start in range(0, len(missing), _BATCH):
        batch = missing[start : start + _BATCH]
        plan.approvals.update(dict.fromkeys(batch))
        for values in session.execute(_APPROVALS, {"ids": batch}):
            if values[8] != "applied" and int(values[0]) in plan.tags_only:
                continue
            year, genre = album_year(values[2]), album_genre(values[3])
            earlier = plan.approvals.get(int(values[0]))
            plan.approvals[int(values[0])] = _Approval(
                album=_title_key(_clean(values[1])),
                year=year,
                genre=genre,
                year_researched=year is not None
                and year in {album_year(values[4]), album_year(values[5])},
                genre_researched=genre is not None and _same(album_genre(values[6]), genre),
                genres=_distinct(*(() if earlier is None else earlier.genres), genre),
                letters=_distinct(
                    *(() if earlier is None else earlier.letters),
                    first_letter(_title_key(_clean(values[7]) or "Unknown Artist")),
                ),
                title=_clean(values[1]),
                artist=_clean(values[7]),
                applied=values[8] == "applied",
            )
    return plan.approvals


def _approved_titles(session: Session, plan: _Plan) -> Mapping[str, tuple[int, ...]]:
    """The songs that wait for the tags of an album, by its title."""

    shared = _shared_titles(session, plan)
    if shared.approved is None:
        found: dict[str, dict[int, None]] = {}
        for title, record_id in session.execute(_APPROVED_TITLES):
            found.setdefault(_title_key(_clean(title)), {})[int(record_id)] = None
        shared.approved = {title: tuple(ids) for title, ids in found.items()}
    plan.approved = shared.approved
    return plan.approved


def _rows_of(session: Session, plan: _Plan, ids: Sequence[int]) -> Iterator[_Row]:
    for start in range(0, len(ids), _BATCH):
        found = session.execute(_SONGS, {"ids": list(ids[start : start + _BATCH])})
        yield from (_row(values, plan) for values in found)


# ---- names ---------------------------------------------------------------------------------------


def _clean(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    return value.replace("\x00", "").strip()[:4096].strip() or None


def _same(left: str | None, right: str | None) -> bool:
    return left is not None and right is not None and left.casefold() == right.casefold()


@lru_cache(maxsize=65_536)
def _title_key(album: str | None) -> str:
    return name_key(sanitize_segment(album)) if album else ""


def _pieces(level: str) -> Iterator[str]:
    """Every run of whole words in a folder name, longest first."""

    words = level.split(" ")
    for length in range(len(words), 0, -1):
        for start in range(len(words) - length + 1):
            yield " ".join(words[start : start + length])


def _artist_key(metadata: NamingMetadata) -> str:
    return _title_key(metadata.album_artist or metadata.artist or "Unknown Artist")


@lru_cache(maxsize=65_536)
def sanitize_segment(value: str) -> str:
    """``value`` as a name part, however long it is."""

    return sanitize_windows_segment(value[:255])


def _row_metadata(row: _Row) -> NamingMetadata:
    return NamingMetadata(
        album_artist=row.album_artist or row.artist,
        album=row.album,
        title=row.title,
        disc_number=None,
        disc_total=None,
        track_number=row.track_number,
        track_total=None,
        artist=row.artist,
    )


def _letter(metadata: NamingMetadata) -> str:
    """The letter the song's album artist is filed under, the same for every spelling Windows
    calls the same name."""

    return first_letter(_artist_key(metadata))


def _length(folders: tuple[str, ...]) -> int:
    return sum(map(len, folders))


def _distinct(*values: str | None) -> tuple[str, ...]:
    return tuple(dict.fromkeys(value for value in values if value))


def _for_folders(pattern: NamingPattern, metadata: NamingMetadata) -> NamingMetadata:
    """``metadata`` with only what the folders hold (and the album artist, for its letter), so
    that the songs of an album are asked once."""

    fields = pattern.folder_fields
    return NamingMetadata(
        album_artist=metadata.album_artist,
        album=metadata.album,
        title=metadata.title if "title" in fields else None,
        disc_number=None,
        disc_total=None,
        track_number=None,
        track_total=None,
        artist=metadata.artist if "artist" in fields else None,
    )


@lru_cache(maxsize=65_536)
def _base_key(pattern: NamingPattern, metadata: NamingMetadata, limits: FilenameLimits) -> str:
    return base_folder_key(pattern, metadata, limits=limits)


@lru_cache(maxsize=4_096)
def _titles_of(pattern: NamingPattern, metadata: NamingMetadata) -> frozenset[str]:
    return album_titles_of(pattern, metadata)


@lru_cache(maxsize=16_384)
def _parts_of_folder(
    pattern: NamingPattern,
    metadata: NamingMetadata,
    folders: tuple[str, ...],
    genres: tuple[str, ...],
    letters: tuple[str, ...],
    limits: FilenameLimits,
) -> AlbumParts | None:
    return album_parts_of_folder(
        pattern,
        metadata,
        folders,
        genres=genres,
        letters=letters,
        known_genres=known_genres() if "genre" in pattern.folder_fields else frozenset(),
        limits=limits,
    )


def _path_key(path: str | Path) -> str:
    return os.path.normcase(os.fspath(path))


@lru_cache(maxsize=64)
def _root_prefix(root: Path) -> str:
    key = _path_key(root)
    return key if key.endswith(("\\", "/")) else key + os.sep


def _folders_below(path: str | Path, root: Path | None) -> tuple[str, ...] | None:
    if root is None:
        return None
    located = os.fspath(path)
    prefix = _root_prefix(root)
    if not _path_key(located).startswith(prefix):
        return None
    below = located[len(prefix) :]
    parts = PureWindowsPath(below).parts if os.name == "nt" else tuple(Path(below).parts)
    return parts[:-1]


__all__ = [
    "RENAME_LIMIT",
    "AlbumYear",
    "KeptAlbumFolder",
    "NamedSong",
    "WholeAlbumRename",
    "album_namer",
    "album_names_plan",
    "album_year_documents",
    "audio_in_album_folder",
    "full_auto_rendered",
    "full_auto_selection",
    "may_be_settled",
    "needs_album_parts",
    "own_album_parts",
    "release_notes",
    "remember_planned_release",
    "with_album_parts",
    "year_of_new_folder",
]
