"""0.9.9: the local playlists (M3U, M3U8) one tag-writing run keeps right as it moves songs.

Library > Artist names writes up to 256 songs in one or more transactions of the metadata
transaction, each with its own receipt and Undo. A playlist can name songs of several of them.

* :func:`plan_run_playlists` reads the playlists that name a moved song, as the preview shows
  them: the ones the last playlist check found and the Kodi devices' playlist folders. It lists
  no library folder. A playlist that can't be changed is a problem that the preview names.
* :meth:`RunPlaylists.split` groups the songs so that each transaction's journal can hold its
  playlist changes.
* :meth:`RunPlaylists.bind` gives one transaction its playlist edits just before it is written.
  Each playlist must still be as the preview read it, except for the lines this run already
  changed. Only the lines of the songs that this transaction moves are in the edit. The songs of
  any other playlist are left out, and the rest is written.
* An edit of a playlist that several transactions of the run share holds the preview's version
  (:attr:`PlaylistEdit.shared_base`). An Undo then puts back only that transaction's lines
  (``playlist_file_transactions.undo_shared_playlist``), in any order.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol

from beatneat.application.companion_files import CompanionFileError
from beatneat.application.kodi_playlists import KodiPlaylistForm
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.mutation_plan import (
    CompanionFolderDeparture,
    MutationManifest,
    SourceIdentity,
    bind_mutation_playlists,
    managed_values_document,
)
from beatneat.application.playlist_file_updates import (
    MAX_PLAYLIST_BYTES,
    MAX_PLAYLIST_EDITS,
    PlaylistEdit,
    PlaylistProblem,
    library_search,
    plan_known_playlists,
    plan_playlist_contents,
    require_playlist_recovery_root,
    require_playlist_roots,
)
from beatneat.application.plex_nfo_planning import NfoFileSnapshot, read_sidecar_file
from beatneat.db.inventory_scope import normalize_path
from beatneat.domain.playlist_files import (
    PlaylistEntryChange,
    PlaylistFormatError,
    playlist_path_key,
    replace_playlist_lines,
)

if TYPE_CHECKING:
    from beatneat.audio.id3_writer import ManagedID3Values
    from beatneat.config import UserSettings
    from beatneat.db.engine import SessionFactory

# What one transaction's journal holds: a file's manifest (as the journal writes it) and its
# whole event, with room for what later steps add. The exact limits are checked when it is
# written; these keep a run from reaching them.
_MANIFEST_ROOM: Final = 32_768 - 512
_EVENT_ROOM: Final = 65_536 - 512
_MANIFEST_REST: Final = 1_600
_EVENT_REST: Final = 4_000
_SHA: Final = "0" * 64
_NUMBER: Final = 2**64
PLAYLIST_CHANGED: Final = "playlist_changed"
PLAYLIST_FAILED: Final = "playlist_not_updated"
TOO_MANY_PLAYLIST_LINES: Final = "too_many_playlist_lines"
# The steps of a file's transaction that prepare and publish its playlist changes.
PLAYLIST_STEPS: Final = frozenset({"prepare_playlist_updates", "update_playlist_files"})

type PlaylistState = Literal["checked", "index_off", "not_checked", "busy", "setting_off"]


class SongMove(Protocol):
    """One previewed song: where it is, where it goes and what is written to it."""

    @property
    def path(self) -> Path: ...

    @property
    def size_bytes(self) -> int: ...

    @property
    def modified_time_ns(self) -> int: ...

    @property
    def library_root(self) -> Path: ...

    @property
    def values(self) -> ManagedID3Values: ...

    @property
    def target_path(self) -> Path: ...


@dataclass(frozen=True, slots=True)
class RunPlaylist:
    """A playlist as the preview read it, and the lines of the moved songs in it, each with the
    song it names (its path key). ``encoding``: how the preview read its text, when nothing in
    the file says it (``unmarked_encoding``)."""

    library_root: Path
    original: NfoFileSnapshot
    lines: tuple[tuple[str, PlaylistEntryChange], ...]
    kodi: KodiPlaylistForm | None = None
    encoding: str | None = None
    key: str = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "key", normalize_path(self.path))

    @property
    def path(self) -> Path:
        return self.original.identity.path

    @property
    def content(self) -> tuple[int, str]:
        return self.original.identity.size_bytes, self.original.identity.sha256_hex

    def entries(self, songs: Collection[str]) -> tuple[PlaylistEntryChange, ...]:
        return tuple(entry for song, entry in self.lines if song in songs)

    def authority(self) -> dict[str, object]:
        """What the preview's confirmation binds."""

        size, sha256 = self.content
        return {
            "path": str(self.path),
            "library_root": str(self.library_root),
            "size": size,
            "sha256": sha256,
            "kodi": None if self.kodi is None else self.kodi.document(),
            "lines": [[entry.line, entry.before, entry.after] for _song, entry in self.lines],
        }


@dataclass(frozen=True, slots=True)
class _Cost:
    """How much of a transaction's journal something takes: in the manifest and in the event."""

    manifest: int = 0
    event: int = 0

    def __add__(self, other: _Cost) -> _Cost:
        return _Cost(self.manifest + other.manifest, self.event + other.event)


@dataclass(frozen=True, slots=True)
class _SongCost:
    """What a moved song takes: its own journal, its part of another song's (it left before
    that one), and its lines by playlist."""

    own: _Cost
    departure: int
    lines: dict[str, int]


@dataclass(slots=True)
class _Group:
    """The songs of one transaction so far, and for each playlist that names one of them those
    songs' keys."""

    songs: list[Any] = field(default_factory=list)
    playlists: dict[str, list[str]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class BoundPlaylists:
    """The manifests of one transaction with their playlist edits, and the songs (by position)
    that must be left out, with why."""

    manifests: tuple[MutationManifest, ...]
    left_out: dict[int, dict[str, Any]]


class RunPlaylists:
    """The previewed playlist changes of one run (see the module)."""

    def __init__(
        self,
        factory: SessionFactory,
        playlists: Iterable[RunPlaylist],
        songs: Iterable[SongMove],
        backup_root: Path,
    ) -> None:
        self._factory = factory
        self._backup_root = backup_root
        self.playlists = tuple(playlists)
        self._by_song: dict[str, list[RunPlaylist]] = {}
        for playlist in self.playlists:
            for song in dict.fromkeys(song for song, _entry in playlist.lines):
                self._by_song.setdefault(song, []).append(playlist)
        self._songs = {playlist_path_key(song.path): song for song in songs}
        self._costs: dict[str, _SongCost] = {}
        self._playlist_costs: dict[str, _Cost] = {}
        self._shared: frozenset[str] = frozenset()
        self._written: dict[str, list[PlaylistEntryChange]] = {}

    # -- the preview ------------------------------------------------------------------------

    def without(self, songs: Collection[str]) -> RunPlaylists:
        """The same playlists, without the lines of some songs."""

        kept = (
            replace(playlist, lines=tuple(line for line in playlist.lines if line[0] not in songs))
            for playlist in self.playlists
        )
        return RunPlaylists(
            self._factory,
            (playlist for playlist in kept if playlist.lines),
            (song for key, song in self._songs.items() if key not in songs),
            self._backup_root,
        )

    def too_large(self) -> dict[str, int]:
        """The songs whose own playlist lines don't fit one transaction, and in how many
        playlists each is."""

        return {
            key: len(playlists)
            for key, playlists in self._by_song.items()
            if not self._fits(_Group(), self._songs[key])
        }

    def backup_sizes(self, files: Sequence[SongMove], size: int) -> list[int]:
        """The most the playlist backups of the run take: one for each playlist in each
        transaction that changes it."""

        sizes: list[int] = []
        for group in self._groups(files, size):
            sizes.extend(
                playlist.content[0]
                + sum(
                    len((entry.after or "").encode("utf-16-le", "surrogatepass"))
                    for _song, entry in playlist.lines
                )
                for playlist in self.playlists
                if playlist.key in group.playlists
            )
        return sizes

    def transactions(self, files: Sequence[SongMove], size: int) -> int:
        """How many transactions the files need, with at most ``size`` songs in each."""

        return len(self._groups(files, size))

    # -- the write --------------------------------------------------------------------------

    def split(self, files: Sequence[Any], size: int) -> list[list[Any]]:
        """The files of each transaction, in order: at most ``size`` songs, and no more than its
        journal can hold with their playlist lines."""

        groups = self._groups(files, size)
        seen: set[str] = set()
        shared: set[str] = set()
        for group in groups:
            shared |= seen & group.playlists.keys()
            seen |= group.playlists.keys()
        self._shared = frozenset(shared)
        return [group.songs for group in groups]

    def bind(self, manifests: Sequence[MutationManifest]) -> BoundPlaylists:
        """One transaction's manifests with their playlist edits, from the playlists' current
        bytes. Each playlist changes once, with the last song it names (the manifests' order)."""

        songs = {
            playlist_path_key(manifest.source.path): index
            for index, manifest in enumerate(manifests)
            if manifest.requires_source_removal
        }
        active = {key: index for key, index in songs.items() if key in self._by_song}
        left_out: dict[int, dict[str, Any]] = {}
        edits: dict[str, PlaylistEdit] = {}
        waiting = {playlist.key: playlist for key in active for playlist in self._by_song[key]}

        def leave(names: Iterable[str], reason: str, message: str) -> None:
            for name in list(names):
                index = active.pop(name)
                left_out[index] = {
                    "reason": reason,
                    "message": f"{manifests[index].source.path}: {message}",
                }
                waiting.update({item.key: item for item in self._by_song[name]})

        while True:
            while waiting:
                key, playlist = waiting.popitem()
                edits.pop(key, None)
                owners = [
                    song
                    for song in dict.fromkeys(song for song, _entry in playlist.lines)
                    if song in active
                ]
                if not owners:
                    continue
                changes = {
                    manifests[active[song]].source.path: manifests[active[song]].target_path
                    for song in owners
                }
                try:
                    edits[key] = self._edit(playlist, owners, changes)
                except (CompanionFileError, MetadataMutationError, OSError, ValueError) as exc:
                    leave(
                        owners,
                        PLAYLIST_CHANGED,
                        f'the playlist "{playlist.path.name}" that names it could not be '
                        f"updated ({exc}). The song was left out and not written. Preview again.",
                    )
            bound = list(manifests)
            refused = self._assign(bound, edits, active)
            if refused is None:
                return BoundPlaylists(tuple(bound), left_out)
            leave(
                [song for song in active if active[song] in refused],
                TOO_MANY_PLAYLIST_LINES,
                "its playlist lines don't fit one change. The song was left out and not "
                "written. Preview again.",
            )

    def committed(self, manifests: Iterable[MutationManifest]) -> None:
        """The run wrote these manifests: their lines may now differ from the preview's."""

        for manifest in manifests:
            for edit in manifest.playlist_edits:
                self._written.setdefault(normalize_path(edit.path), []).extend(edit.entries)

    @property
    def updated(self) -> list[str]:
        """The playlists the run has changed so far."""

        return [str(item.path) for item in self.playlists if item.key in self._written]

    def sharing(
        self, failed: SongMove, files: Iterable[SongMove], playlist: Path | None = None
    ) -> list[Any]:
        """The other files that ``playlist`` names: the one that could not be changed. When it
        isn't known, the other files that any playlist of ``failed`` names."""

        names = {item.key for item in self._by_song.get(playlist_path_key(failed.path), ())}
        if playlist is not None and (key := normalize_path(playlist)) in names:
            names = {key}
        return [
            song
            for song in files
            if song is not failed
            and any(
                item.key in names for item in self._by_song.get(playlist_path_key(song.path), ())
            )
        ]

    # -- how it is done ---------------------------------------------------------------------

    def _edit(
        self, playlist: RunPlaylist, owners: Sequence[str], changes: Mapping[Path, Path]
    ) -> PlaylistEdit:
        """The exact edit of these songs' lines in the playlist's current bytes."""

        changed = CompanionFileError("it changed since the preview")
        snapshot, data = read_sidecar_file(playlist.path, maximum_bytes=MAX_PLAYLIST_BYTES)
        written = self._written.get(playlist.key, ())
        try:
            reviewed = (
                replace_playlist_lines(
                    playlist.path,
                    data,
                    {
                        entry.line: ((entry.before, entry.after or ""), entry.before)
                        for entry in written
                    },
                    encoding=playlist.encoding,
                )
                if written
                else data
            )
            if (len(reviewed), hashlib.sha256(reviewed).hexdigest()) != playlist.content:
                raise changed
            shared = playlist.key in self._shared
            edit = plan_playlist_contents(
                playlist.library_root,
                snapshot,
                data,
                changes,
                form=playlist.kodi,
                shared_base=playlist.content if shared else None,
                encoding=playlist.encoding if shared else None,
            )
        except PlaylistFormatError as exc:
            raise changed from exc
        if edit is None or edit.entries != playlist.entries(owners):
            raise changed
        require_playlist_roots((edit,), self._factory, require_resolved_removals=True)
        require_playlist_recovery_root((edit,), self._backup_root)
        return edit

    def _assign(
        self,
        manifests: list[MutationManifest],
        edits: Mapping[str, PlaylistEdit],
        active: Mapping[str, int],
    ) -> set[int] | None:
        """Bind each edit to the last song it names, as a bulk Apply does. The songs (by
        position) whose lines don't fit their manifest, if any."""

        held: dict[int, list[PlaylistEdit]] = {}
        departures: dict[int, set[int]] = {}
        grouped: set[int] = set()
        for _key, edit in sorted(edits.items()):
            owners = {active[edit.source_key(entry) or ""] for entry in edit.entries}
            final = max(owners)
            held.setdefault(final, []).append(edit)
            if len(owners) > 1:
                grouped |= owners
                departures.setdefault(final, set()).update(owners - {final})
        reviewed = tuple(manifests)
        for index in sorted(grouped | set(held)):
            try:
                manifests[index] = bind_mutation_playlists(
                    reviewed[index],
                    tuple(held.get(index, ())),
                    departures=tuple(
                        CompanionFolderDeparture(
                            reviewed[prior].source, reviewed[prior].target_path
                        )
                        for prior in sorted(departures.get(index, ()))
                    ),
                    bulk_undo=index in grouped,
                )
            except ValueError:
                return {index, *departures.get(index, ())}
        return None

    def _groups(self, files: Sequence[Any], size: int) -> list[_Group]:
        groups: list[_Group] = []
        for song in files:
            if not groups or len(groups[-1].songs) >= size or not self._fits(groups[-1], song):
                groups.append(_Group())
            self._add(groups[-1], song)
        if len(groups) > 1 and len(groups[-1].songs) == 1 and len(groups[-2].songs) > 2:
            # A last song on its own takes one from the group before it, as every chunked run.
            *kept, moved = groups[-2].songs
            pair = self._group([moved])
            if self._fits(pair, groups[-1].songs[0]):
                self._add(pair, groups[-1].songs[0])
                groups[-2:] = [self._group(kept), pair]
        return groups

    def _group(self, songs: Iterable[Any]) -> _Group:
        group = _Group()
        for song in songs:
            self._add(group, song)
        return group

    def _add(self, group: _Group, song: Any) -> None:
        group.songs.append(song)
        key = playlist_path_key(song.path)
        for playlist in self._by_song.get(key, ()):
            group.playlists.setdefault(playlist.key, []).append(key)

    def _fits(self, group: _Group, song: Any) -> bool:
        """Whether the journal of one transaction can hold ``song`` after the group's songs."""

        playlists = self._by_song.get(playlist_path_key(song.path), ())
        if not playlists:
            return True
        used = self._journal(group, song)
        return (
            len(playlists) <= MAX_PLAYLIST_EDITS
            and used.manifest <= _MANIFEST_ROOM
            and used.manifest + used.event <= _EVENT_ROOM
        )

    def _journal(self, group: _Group, song: Any) -> _Cost:
        """The most the journal of ``song`` holds in one transaction with the group's songs.

        The last song a playlist names holds its edit, with the lines and the departures of the
        songs before it. So this counts every playlist of ``song`` with its songs in the group.
        The song can't hold more when some of the others are left out of the write, and joining
        it never adds to what the songs before it hold."""

        key = playlist_path_key(song.path)
        cost = self._cost(key)
        used = cost.own
        manifest = 0
        departures: set[str] = set()
        for playlist in self._by_song[key]:
            if (held := self._playlist_costs.get(playlist.key)) is None:
                held = self._playlist_costs[playlist.key] = _playlist_cost(playlist)
            used += held
            earlier = group.playlists.get(playlist.key, ())
            departures.update(earlier)
            manifest += cost.lines[playlist.key]
            manifest += sum(self._cost(other).lines[playlist.key] for other in earlier)
        manifest += sum(self._cost(other).departure for other in departures)
        return used + _Cost(manifest)

    def _cost(self, key: str) -> _SongCost:
        """What a moved song takes in the journal (``key``: its path key)."""

        if (found := self._costs.get(key)) is not None:
            return found
        song = self._songs[key]
        departure = _written_length(
            CompanionFolderDeparture(
                SourceIdentity(song.path, song.size_bytes, song.modified_time_ns, _SHA),
                song.target_path,
            ).document()
        )
        lines = {
            playlist.key: sum(
                _written_length({"line": entry.line, "before": entry.before, "after": entry.after})
                for name, entry in playlist.lines
                if name == key
            )
            for playlist in self._by_song[key]
        }
        found = self._costs[key] = _SongCost(self._own(song), departure, lines)
        return found

    def _own(self, song: Any) -> _Cost:
        """What the journal of a moved song holds without any playlist."""

        source, target = str(song.path), str(song.target_path)
        paths = _written_length([source, source, target, target, target])
        backup = _written_length([str(self._backup_root), str(song.library_root)])
        return _Cost(
            paths
            + backup
            + _written_length(managed_values_document(song.values, 4))
            + _MANIFEST_REST,
            paths + backup + _EVENT_REST,
        )


def _playlist_cost(playlist: RunPlaylist) -> _Cost:
    """What a playlist takes besides its lines: in the manifest, and as the evidence of its
    replacement (three files) in an Apply's event and twice in its Undo's."""

    size, sha256 = playlist.content
    original = replace(playlist.original, device=_NUMBER, inode=_NUMBER).document()
    edit: dict[str, object] = {
        "library_root": str(playlist.library_root),
        "original": original,
        "updated_size": size,
        "updated_sha256": _SHA,
        "entries": [],
        "shared": {"size": size, "sha256": sha256},
    }
    if playlist.kodi is not None:
        edit["kodi"] = playlist.kodi.document()
    if playlist.encoding is not None:
        edit["encoding"] = playlist.encoding
    file = len(json.dumps(original, ensure_ascii=True, separators=(",", ":"))) + 64
    return _Cost(_written_length(edit), 2 * 3 * file)


def _written_length(value: object) -> int:
    """How long ``value`` is inside a manifest document, as the journal writes that document."""

    document = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return len(json.dumps(document, ensure_ascii=True))


@dataclass(frozen=True, slots=True)
class RunPlaylistPlan:
    """What a preview says about the local playlists of the songs a run moves. ``state``:
    whether the library's playlists were looked at (``checked``) or why not; ``named``: with
    the setting off, the playlists that name a moved song and stay as they are."""

    playlists: RunPlaylists | None
    state: PlaylistState
    checked_ns: int | None = None
    problems: tuple[PlaylistProblem, ...] = ()
    notes: tuple[PlaylistProblem, ...] = ()
    named: tuple[str, ...] = ()

    def authority(self) -> dict[str, object]:
        """What the confirmation binds: every playlist's exact bytes and lines, and the
        playlists that name a song and stay as they are. Empty when there are none."""

        document: dict[str, object] = {}
        if self.playlists is not None and self.playlists.playlists:
            document["changes"] = [item.authority() for item in self.playlists.playlists]
        if self.problems:
            document["left_unchanged"] = [problem.document() for problem in self.problems]
        return document


def _refused_playlists(
    edits: tuple[PlaylistEdit, ...], factory: SessionFactory, backup_root: Path
) -> dict[Path, PlaylistProblem]:
    """The playlists a transaction would refuse to change, each with why. They are checked
    together, and one by one only when that refuses."""

    def check(some: tuple[PlaylistEdit, ...]) -> None:
        require_playlist_roots(some, factory, require_resolved_removals=True)
        require_playlist_recovery_root(some, backup_root)

    refused: dict[Path, PlaylistProblem] = {}
    errors = (MetadataMutationError, OSError, ValueError)
    try:
        check(edits)
    except errors:
        for edit in edits:
            try:
                check((edit,))
            except errors as exc:
                refused[edit.path] = PlaylistProblem(edit.path, str(exc))
    return refused


def plan_run_playlists(
    factory: SessionFactory,
    settings: UserSettings,
    songs: Sequence[SongMove],
    backup_root: Path,
    *,
    former: Callable[[int], Iterable[Path]],
    wait_seconds: float = 0.0,
) -> RunPlaylistPlan | None:
    """The playlists that name a song the run moves (None: it moves none). See the module."""

    moving = [
        song for song in songs if normalize_path(song.path) != normalize_path(song.target_path)
    ]
    if not moving:
        return None
    changes: dict[Path, Path | None] = {song.path: song.target_path for song in moving}
    search = library_search(factory, settings)
    if not settings.playlist_files_follow_changes:
        known = search.index.known_playlists(changes) if search.use_index else None
        return RunPlaylistPlan(None, "setting_off", named=() if known is None else known.naming)
    found = plan_known_playlists(search, factory, changes, former=former, wait_seconds=wait_seconds)
    problems = list(found.review.problems)
    playlists: list[RunPlaylist] = []
    refused = _refused_playlists(found.review.edits, factory, backup_root)
    problems.extend(refused.values())
    for edit in found.review.edits:
        if edit.path in refused:
            continue
        lines = tuple((edit.source_key(entry) or "", entry) for entry in edit.entries)
        playlists.append(
            RunPlaylist(
                edit.library_root, edit.original, lines, edit.kodi, found.encodings.get(edit.path)
            )
        )
    return RunPlaylistPlan(
        RunPlaylists(factory, playlists, moving, backup_root),
        found.state,
        found.checked_ns,
        tuple(problems),
        found.review.notes,
    )


__all__ = [
    "PLAYLIST_CHANGED",
    "PLAYLIST_FAILED",
    "PLAYLIST_STEPS",
    "TOO_MANY_PLAYLIST_LINES",
    "BoundPlaylists",
    "RunPlaylist",
    "RunPlaylistPlan",
    "RunPlaylists",
    "SongMove",
    "plan_run_playlists",
]
