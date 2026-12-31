"""0.9.10: what the parts of one Review Apply share.

``automation/review_runs`` writes a long Apply in parts, each with its own journal, and plans them
all before the first is written. A part has to know what the parts before it do:

* **Folders.** A part sees every folder as the parts before it leave it (``part_folders``), so the
  picture beside the songs is in the confirmed plan of the last song that leaves.
* **Playlists.** A playlist can name songs of several parts. Each part changes only the lines of
  its own songs (:attr:`PlaylistEdit.shared_base`, as a whole-library Rename and Artist names do),
  so the playlist is right after every part, and the Undos bring it back exactly. Apart from the
  lines of the parts before, it must be as Preview read it. If another program changed it, the
  songs go on, and the playlist stays as it is and is named (:data:`PLAYLISTS_LEFT`).
* **Size.** The journal of the last song that a playlist names holds the lines of all of the part's
  songs in it. That is room for about 45 of them. :class:`PartQueue` makes the parts as large as
  fits, with whole albums where it can.
* **What was confirmed.** A part writes the confirmed songs, tags and names. What goes along is
  read again just before: by then the parts before are written (:func:`confirmed_plan`). A song
  whose new name something took meanwhile keeps its name, and is named, too."""

from __future__ import annotations

import json
from collections import deque
from collections.abc import Callable, Container, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Any, Final

from beatneat.application.companion_files import CompanionFileError
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.mutation_plan import (
    MutationManifest,
    serialize_mutation_manifest,
    song_alone,
)
from beatneat.application.part_folders import PlannedFolders, seeing
from beatneat.application.playlist_file_updates import (
    PlaylistEdit,
    PlaylistProblem,
    PlaylistReview,
    require_playlist_original,
)
from beatneat.application.playlists_left import NAMES_KEPT, PLAYLISTS_LEFT, PlaylistLeft
from beatneat.application.run_playlists import RunPlaylist, RunPlaylists, _Cost, _Group
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.review_runs import digest
from beatneat.domain.playlist_files import playlist_path_key, unmarked_encoding

type Document = dict[str, Any]
type Row = dict[str, str]
_COMPANION_ROOM: Final = 2_000
_TOO_MANY: Final = (
    "One Apply can't hold all the playlist lines of these songs. Apply fewer of them at once, or "
    "turn off updating playlists with file changes."
)


class TooManyPlaylistLines(ValueError):
    """The playlists name more songs of one part than its journal can hold."""

    def __init__(self, room: _Room | None = None) -> None:
        super().__init__(_TOO_MANY)
        self._room = room

    def groups(self, albums: Iterable[Sequence[Row]]) -> list[list[Row]]:
        """The songs again, in parts that fit: whole albums where one fits."""

        units = [list(album) for album in albums]
        rows = [row for unit in units for row in unit]
        found = [] if self._room is None else self._room.parts(units)
        if len(found) > 1:
            return found
        half = (len(rows) + 1) // 2  # what it needs was guessed too low
        return [part for part in (rows[:half], rows[half:]) if part]


# -- the size of a part -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Song:
    path: Path
    size_bytes: int
    modified_time_ns: int
    library_root: Path
    values: ManagedID3Values
    target_path: Path
    length: int
    companions: int


class _Room(RunPlaylists):
    """How many of these songs fit one journal together with the playlist lines that name them."""

    def __init__(
        self,
        factory: SessionFactory,
        edits: Sequence[PlaylistEdit],
        manifests: Sequence[MutationManifest],
        encodings: Mapping[str, str],
    ) -> None:
        songs = [
            _Song(
                item.source.path,
                item.source.size_bytes,
                item.source.modified_time_ns,
                item.library_root,
                item.managed_values,
                item.target_path,
                len(json.dumps(serialize_mutation_manifest(item), ensure_ascii=True)),
                len(item.companions),
            )
            for item in manifests
        ]
        super().__init__(
            factory,
            [_run_playlist(edit, encodings.get(normalize_path(edit.path))) for edit in edits],
            songs,
            manifests[0].backup_path.parent.parent,
        )

    def _own(self, song: Any) -> _Cost:
        guess = super()._own(song)
        return _Cost(
            max(guess.manifest, song.length), guess.event + _COMPANION_ROOM * song.companions
        )

    def fits(self) -> bool:
        return self._joined(_Group(), list(self._songs.values())) is not None

    def parts(self, albums: Iterable[Sequence[Row]]) -> list[list[Row]]:
        found: list[tuple[_Group, list[Row]]] = []
        for rows in albums:
            known = [row for row in rows if self._song(row) is not None]
            joined = self._joined(found[-1][0], self._songs_of(known)) if found else None
            if joined is not None:
                found[-1] = joined, [*found[-1][1], *rows]
            elif (alone := self._joined(_Group(), self._songs_of(known))) is not None:
                found.append((alone, list(rows)))
            else:
                by_key = {playlist_path_key(Path(row["path"])): row for row in known}
                groups = self._groups(self._songs_of(known), len(known))
                found.extend(
                    (group, [by_key[playlist_path_key(song.path)] for song in group.songs])
                    for group in groups
                )
                # A song that Preview leaves out goes with the others and is named there.
                found[-1][1].extend(row for row in rows if self._song(row) is None)
        return [rows for _group, rows in found]

    def _song(self, row: Row) -> Any:
        return self._songs.get(playlist_path_key(Path(row["path"])))

    def _songs_of(self, rows: Sequence[Row]) -> list[Any]:
        return [self._song(row) for row in rows]

    def _joined(self, group: _Group, songs: Sequence[Any]) -> _Group | None:
        joined = _Group(
            list(group.songs), {key: list(value) for key, value in group.playlists.items()}
        )
        for song in songs:
            if not self._fits(joined, song):
                return None
            self._add(joined, song)
        return joined


def _run_playlist(edit: PlaylistEdit, encoding: str | None) -> RunPlaylist:
    lines = tuple((edit.source_key(entry) or "", entry) for entry in edit.entries)
    return RunPlaylist(edit.library_root, edit.original, lines, edit.kodi, encoding)


class PartQueue:
    """The parts of an Apply in turn. One that doesn't fit comes again in smaller ones, and so do
    the next ones while their songs are in playlists, too."""

    def __init__(self, parts: Iterator[list[Row]], albums: Mapping[str, str], largest: int) -> None:
        self._parts = parts
        self._albums = albums
        self._largest = self._size = largest
        self._waiting: deque[list[Row]] = deque()

    def __iter__(self) -> Iterator[list[Any]]:
        while self._waiting or self._fill():
            yield self._waiting.popleft()

    def split(self, part: Sequence[Row], error: TooManyPlaylistLines) -> None:
        if len(part) < 2:
            raise error
        groups = error.groups(self._by_album(part))
        self._size = max(map(len, groups))
        self._waiting.extendleft(reversed(groups))

    def fitted(self, playlist_lines: int) -> None:
        """The last part fits, with this many lines in playlists."""

        if playlist_lines * 2 < self._size:
            self._size = self._largest

    def _fill(self) -> bool:
        part = next(self._parts, None)
        if part is None:
            return False
        groups: list[list[Row]] = [[]]
        for album in self._by_album(part) if len(part) > self._size else [part]:
            if groups[-1] and len(groups[-1]) + len(album) > self._size:
                groups.append([])
            groups[-1].extend(album)
        self._waiting.extend(groups)
        return True

    def _by_album(self, part: Sequence[Row]) -> list[list[Row]]:
        found: dict[tuple[bool, str], list[Row]] = {}
        for row in part:
            album = self._albums.get(row["candidate_id"])
            found.setdefault((bool(album), album or row["candidate_id"]), []).append(row)
        return list(found.values())


# -- the preview --------------------------------------------------------------------------------


def approval_mark(decision_id: str, source: Mapping[str, Any]) -> str:
    """One approved song of a run: its approval, and its file as it was approved."""

    file = [source[key] for key in ("path", "size_bytes", "modified_time_ns", "sha256_hex")]
    return digest([decision_id, *file])


@dataclass(slots=True)
class PlannedParts:
    """The preview of an Apply in parts: what each part writes, for the parts after it."""

    folders: PlannedFolders = field(default_factory=PlannedFolders)
    _part: _Planned | None = None

    @contextmanager
    def next_part(self) -> Iterator[None]:
        self._part = _Planned()
        token = _current.set(self._part)
        try:
            with seeing(self.folders):
                yield
        finally:
            _current.reset(token)

    def accept(self, preview: Mapping[str, Any]) -> Document:
        """The part is confirmed as ``preview`` shows it. What its write has to know of that."""

        part = self._part
        if part is None or not part.plan_id:
            return {}
        for manifest in part.manifests:
            source = manifest.source.path
            if manifest.requires_source_removal:
                self.folders.move(source, manifest.target_path, tags=manifest.managed_values)
            for move in manifest.companions:
                self.folders.move(move.source.path, move.target_path, copy=move.copy)
        for rest in part.rests:
            for file in rest.files:
                self.folders.move(rest.source / file.name, rest.target / file.name)
        waits = {normalize_path(Path(path)) for path in preview.get("moves_after_navidrome") or ()}
        found: Document = {
            "plan_id": part.plan_id,
            "songs": _songs(part.manifests, waits),
            "along": sorted(_along(part.manifests, part.rests)),
        }
        if edits := preview.get("playlist_edits"):
            found["playlists"] = [
                [edit, part.encodings.get(normalize_path(Path(_path_of(edit))))] for edit in edits
            ]
        if problems := preview.get("playlist_problems"):
            found["playlist_problems"] = problems
        return found


@dataclass(slots=True)
class _Planned:
    plan_id: str = ""
    manifests: tuple[MutationManifest, ...] = ()
    rests: tuple[Any, ...] = ()
    encodings: dict[str, str] = field(default_factory=dict)

    def settle(
        self,
        review: PlaylistReview,
        manifests: Sequence[MutationManifest],
        factory: SessionFactory,
    ) -> PlaylistReview:
        for edit in review.edits:
            if edit.path.suffix.casefold() == ".m3u" and (
                encoding := unmarked_encoding(edit.path, require_playlist_original(edit))
            ):
                self.encodings[normalize_path(edit.path)] = encoding
        if review.edits:
            room = _Room(factory, review.edits, manifests, self.encodings)
            if not room.fits():
                raise TooManyPlaylistLines(room)
        return review


def _path_of(edit: Mapping[str, Any]) -> str:
    return str(edit["original"]["identity"]["path"])


def _songs(manifests: Iterable[MutationManifest], waits: Container[str] = ()) -> list[list[Any]]:
    """Each song with the identity of its own write, and its new name unless it moves later."""

    return [
        [
            str(item.source.path),
            song_alone(item).manifest_id,
            None if normalize_path(item.source.path) in waits else str(item.target_relative_path),
        ]
        for item in manifests
    ]


def _along(manifests: Iterable[MutationManifest], rests: Iterable[Any]) -> set[str]:
    """The pictures and other files that go along, each with its place and what is in it."""

    pictures = (move for item in manifests for move in item.companions)
    return {
        *(f"{move.source.path}|{move.target_path}|{move.source.sha256_hex}" for move in pictures),
        *(
            f"{rest.source / file.name}|{rest.target / file.name}|{file.size_bytes}"
            for rest in rests
            for file in rest.files
        ),
    }


# -- the write ----------------------------------------------------------------------------------


class WrittenParts:
    """An Apply in parts while it is written: what the parts before did, and what stayed."""

    def __init__(
        self,
        factory: SessionFactory,
        known: Mapping[str, Any],
        remember: Callable[[Document], None],
    ) -> None:
        self._factory = factory
        self._remember = remember
        self.as_confirmed = False
        self._lines: dict[str, list[Any]] = {}
        self._left = {each["path"]: each for each in known.get(PLAYLISTS_LEFT) or ()}
        self._kept = {each["path"]: each for each in known.get(NAMES_KEPT) or ()}

    @contextmanager
    def writing(self, page: Document, *, renew: bool = False) -> Iterator[None]:
        """Plan and write the part of ``page`` as confirmed. ``as_confirmed`` then says whether its
        plan was still that one. ``renew``: its songs were put back and got new approvals."""

        self.as_confirmed = "plan_id" not in page
        if self.as_confirmed:  # an earlier version confirmed it
            yield
            return
        token = _current.set(_Written(self, page, renew))
        try:
            yield
        finally:
            _current.reset(token)

    def passed(self, page: Mapping[str, Any]) -> None:
        for document, _encoding in page.get("playlists", ()):
            edit = PlaylistEdit.from_document(document)
            self._lines.setdefault(normalize_path(edit.path), []).extend(edit.entries)

    def leave(self, path: Path, code: Any) -> None:
        if str(path) not in self._left:
            self._left[str(path)] = PlaylistLeft(path, code).document()
            self._remember(self.document())

    def keep_name(self, path: Path, wanted: Path) -> None:
        if str(path) not in self._kept:
            self._kept[str(path)] = {"path": str(path), "wanted": str(wanted)}
            self._remember(self.document())

    def document(self) -> Document:
        found = {PLAYLISTS_LEFT: list(self._left.values()), NAMES_KEPT: list(self._kept.values())}
        return {key: value for key, value in found.items() if value}


class _Written:
    """The part that is written now."""

    def __init__(self, parts: WrittenParts, page: Document, renew: bool) -> None:
        self.parts = parts
        self.page = page
        self.renew = renew
        self.plan_id = str(page["plan_id"])
        self.along = frozenset(page["along"])
        self.songs = {
            normalize_path(Path(path)): (identity, target)
            for path, identity, target in page["songs"]
        }
        self.playlists = [
            _run_playlist(PlaylistEdit.from_document(document), encoding)
            for document, encoding in page.get("playlists", ())
        ]
        self.problems = tuple(
            PlaylistProblem(
                None if each["path"] is None else Path(each["path"]),
                each["reason"],
                each.get("kind") or "playlist",
            )
            for each in page.get("playlist_problems", ())
        )

    def settle(
        self,
        review: PlaylistReview,
        manifests: Sequence[MutationManifest],
        factory: SessionFactory,
    ) -> PlaylistReview:
        moves = {
            playlist_path_key(item.source.path): item
            for item in manifests
            if item.requires_source_removal
        }
        run = _PartPlaylists(factory, self.playlists, manifests, self.parts._lines)
        edits, known = [], {playlist.key for playlist in self.playlists}
        for playlist in self.playlists:
            owners = [
                song
                for song in dict.fromkeys(song for song, _entry in playlist.lines)
                if song in moves
            ]
            if not owners:
                continue
            try:
                edits.append(run.edit(playlist, owners, moves))
            except (CompanionFileError, MetadataMutationError, OSError, ValueError):
                gone = not playlist.path.exists() and playlist.library_root.is_dir()
                self.parts.leave(
                    playlist.path, "playlist_missing" if gone else "playlist_old_names"
                )
        # Playlists that name one of these songs only since the preview.
        for edit in review.edits:
            if normalize_path(edit.path) not in known:
                self.parts.leave(edit.path, "playlist_old_names")
        asked = {(problem.path, problem.reason) for problem in self.problems}
        for problem in review.problems:
            if (
                problem.needs_choice
                and problem.path is not None
                and (problem.path, problem.reason) not in asked
                and normalize_path(problem.path) not in known
            ):
                self.parts.leave(problem.path, "playlist_old_names")
        return PlaylistReview(tuple(edits), self.problems, review.notes)

    def confirmed(
        self, actual: str, manifests: Sequence[MutationManifest], rests: Iterable[Any]
    ) -> str:
        """The confirmed plan when these are its songs, and nothing else goes along with them."""

        if len(manifests) != len(self.songs) or not _along(manifests, rests) <= self.along:
            return actual
        if self.renew:  # review_runs compares the songs, which have new approvals
            later = {path for path, (_identity, target) in self.songs.items() if target is None}
            self.page.update(plan_id=actual, songs=_songs(manifests, later))
            return actual
        kept = []
        for item in manifests:
            identity, target = self.songs.get(normalize_path(item.source.path), ("", None))
            if song_alone(item).manifest_id == identity:
                continue
            if target is None or item.target_path != item.source.path:
                return actual
            wanted = song_alone(item, PureWindowsPath(target))
            if wanted.manifest_id != identity:
                return actual
            kept.append((item.source.path, wanted.target_path))
        for path, wanted_path in kept:
            self.parts.keep_name(path, wanted_path)
        self.parts.as_confirmed = True
        return self.plan_id


class _PartPlaylists(RunPlaylists):
    """The playlists of the part that is written now, each one shared with the other parts."""

    def __init__(
        self,
        factory: SessionFactory,
        playlists: Sequence[RunPlaylist],
        manifests: Sequence[MutationManifest],
        written: dict[str, list[Any]],
    ) -> None:
        super().__init__(factory, playlists, (), manifests[0].backup_path.parent.parent)
        self._shared = frozenset(playlist.key for playlist in playlists)
        self._written = written

    def edit(
        self, playlist: RunPlaylist, owners: Sequence[str], moves: Mapping[str, MutationManifest]
    ) -> PlaylistEdit:
        changes = {moves[song].source.path: moves[song].target_path for song in owners}
        return self._edit(playlist, owners, changes)


# -- where the plans ask ------------------------------------------------------------------------


_current: ContextVar[_Planned | _Written | None] = ContextVar("apply_part", default=None)


def part_playlists(
    review: PlaylistReview, manifests: Sequence[MutationManifest], factory: SessionFactory
) -> PlaylistReview:
    """The playlists that this part of an Apply changes. Without parts: all that were found."""

    part = _current.get()
    return review if part is None or not manifests else part.settle(review, manifests, factory)


def too_many_lines(
    review: PlaylistReview, manifests: Sequence[MutationManifest], factory: SessionFactory
) -> TooManyPlaylistLines | None:
    """Why these playlist changes can't be bound, when it is their number."""

    if not review.edits:
        return None
    room = _Room(factory, review.edits, manifests, {})
    return None if room.fits() else TooManyPlaylistLines(room)


def confirmed_plan(
    actual: str, manifests: Sequence[MutationManifest], rests: Iterable[Any] = ()
) -> str:
    """The plan that a confirmation of these songs names: ``actual``, or, for a part of an Apply
    that is written now, the plan that its preview showed for the same songs, tags and names."""

    part = _current.get()
    if isinstance(part, _Planned):
        part.plan_id, part.manifests, part.rests = actual, tuple(manifests), tuple(rests)
    elif part is not None:
        return part.confirmed(actual, manifests, rests)
    return actual


def look_at_later(factory: SessionFactory, header: Mapping[str, Any]) -> None:
    """An Apply in parts ended. The next check of the playlists finds the ones that it left with
    old names (Playlists to catch up)."""

    from beatneat.application.playlist_index import playlist_index_for

    if left := header.get(PLAYLISTS_LEFT):
        playlist_index_for(factory).compare_again(Path(each["path"]) for each in left)


def names_are_confirmed() -> bool:
    """A part of an Apply is written now, so no song gets a number that Preview did not show."""

    return isinstance(_current.get(), _Written)


def confirmed_name(source: Path, planned: PureWindowsPath) -> PureWindowsPath:
    """The new name of a song: ``planned``, or, in an Apply in parts, the confirmed one. A name
    that was taken then can be free now, and the other way round."""

    part = _current.get()
    if not isinstance(part, _Written):
        return planned
    _identity, target = part.songs.get(normalize_path(source), ("", None))
    return planned if target is None else PureWindowsPath(target)


__all__ = [
    "PartQueue",
    "PlannedParts",
    "TooManyPlaylistLines",
    "WrittenParts",
    "confirmed_name",
    "confirmed_plan",
    "look_at_later",
    "names_are_confirmed",
    "part_playlists",
    "too_many_lines",
]
