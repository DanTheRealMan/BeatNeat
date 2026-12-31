"""Plan a frozen Library as complete albums using the selected Rename transaction."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import astuple, dataclass, replace
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import func, literal_column, select

from beatneat.application import filename_rename, move_without_copy
from beatneat.application import playlist_file_updates as playlists
from beatneat.application.album_name_parts import (
    RENAME_LIMIT,
    matching_album_titles,
    sanitize_segment,
    shared_album_titles,
)
from beatneat.application.companion_files import CompanionFileError, is_album_companion
from beatneat.application.filename_playlist_recovery import require_filename_playlist_paths
from beatneat.application.filename_rename import (
    FilenameRenameError,
    FilenameRenamePlan,
    FilenameRenamePreview,
    FilenameRenameService,
    QuickSource,
    _require_journal_room,
    _validate_plan,
    _with_own_id,
)
from beatneat.application.folder_image_owners import plan_folder_images
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    capture_source_identity,
)
from beatneat.application.mutation_plan import CompanionMove
from beatneat.config import UserSettings
from beatneat.db.data_generations import Generations, read_session_generations
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import library_files
from beatneat.db.lyric_exports import active_export_targets
from beatneat.db.models import InventoryRecordModel as Song
from beatneat.db.repositories import RootRecord, RootRepository, normalize_path
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.naming import name_key
from beatneat.domain.pipeline import ReviewState
from beatneat.domain.playlist_files import (
    PlaylistEntryChange,
    PlaylistFormatError,
    replace_playlist_lines,
    split_playlist_lines,
)
from beatneat.domain.scope import ScanRoot

type Status = Literal["move", "unchanged", "held", "unavailable"]
type _Progress = Callable[[int, int, str], None]
type _AlbumKey = tuple[Path, str, str]
_CHANGED = "The Library changed. Preview Rename whole library again."
_FILE_ERRORS = (FilenameRenameError, MetadataMutationError, CompanionFileError, OSError, ValueError)


@dataclass(frozen=True, slots=True)
class LibrarySong:
    source: Path
    target: Path
    status: Status
    reason: str
    record_id: int
    reopens_approval: bool = False
    observation: QuickSource | None = None


@dataclass(frozen=True, slots=True)
class SharedPlaylist:
    """0.9.8: a playlist this album shares with other albums of the same whole-library Rename.

    ``size`` and ``sha256`` describe the playlist as the preview read it, ``entries`` this
    album's own lines in it. The album's Rename changes only these lines. It does so in the
    playlist as the albums before it left it, which may differ only in their own lines."""

    path: Path
    size: int
    sha256: str
    entries: tuple[PlaylistEntryChange, ...]

    def document(self) -> dict[str, object]:
        return {
            "path": str(self.path),
            "size": self.size,
            "sha256": self.sha256,
            "entries": [[entry.line, entry.before, entry.after] for entry in self.entries],
        }

    @classmethod
    def from_document(cls, value: Mapping[str, Any]) -> SharedPlaylist:
        """Read a sealed preview page's playlist (anything unexpected: preview again)."""

        try:
            entries = tuple(
                PlaylistEntryChange(line, before, after)
                for line, before, after in value["entries"]
                if type(line) is int and isinstance(before, str) and isinstance(after, str)
            )
            result = cls(Path(value["path"]), value["size"], value["sha256"], entries)
        except (KeyError, TypeError, ValueError) as exc:
            raise FilenameRenameError(_CHANGED) from exc
        if (
            len(entries) != len(value["entries"])
            or type(result.size) is not int
            or not isinstance(result.sha256, str)
        ):
            raise FilenameRenameError(_CHANGED)
        return result


@dataclass(frozen=True, slots=True)
class LibraryAlbum:
    name: str
    songs: tuple[LibrarySong, ...]
    status: Status
    reason: str
    preview: FilenameRenamePreview | None
    digest: str
    requires: tuple[Path, ...] = ()
    tracked_lyrics: bool = False
    # 0.9.8: the playlists it shares with other albums, and the plan identity the preview
    # seals (a shared playlist by its entries and the playlist the preview read).
    shared_playlists: tuple[SharedPlaylist, ...] = ()
    reviewed_id: str = ""

    @property
    def paths(self) -> tuple[Path, ...]:
        return tuple(song.source for song in self.songs)


@dataclass(frozen=True, slots=True)
class _Scope:
    settings: UserSettings
    roots: tuple[RootRecord, ...]
    generations: Generations

    @classmethod
    def read(cls, factory: SessionFactory) -> _Scope:
        with factory() as session:
            generations = read_session_generations(session, ("inventory", "identification"))
            if generations is None:
                raise FilenameRenameError(_CHANGED)
            return cls(
                UserSettingsRepository(session).load(),
                tuple(RootRepository(session).list_roots()),
                generations,
            )


@dataclass(frozen=True, slots=True)
class _Row:
    root: RootRecord
    record_id: int
    path: Path
    artist: str
    album: str
    status: str
    size: int
    modified: int
    review_state: str
    tracked_lyrics: bool
    tags: tuple[object, ...]

    @property
    def key(self) -> _AlbumKey:
        # Rendered destinations can coincide for unrelated albums. Keep artists separate
        # even when the pattern omits them. An unlabelled rip has no cross-folder proof.
        return (
            self.root.path if self.album else self.path.parent,
            name_key(sanitize_segment(self.artist)) if self.artist else "",
            name_key(sanitize_segment(self.album)) if self.album else "",
        )


def _inventory(
    factory: SessionFactory,
    scope: _Scope,
    paths: Sequence[Path] | None = None,
    *,
    selection: bool = False,
) -> dict[_AlbumKey, list[_Row]]:
    """One narrow ordered read. Exclude retired keys, hidden songs and old removed roots."""
    statement = select(
        Song.id,
        Song.path,
        Song.normalized_path,
        Song.artist,
        Song.album_artist,
        Song.album,
        Song.status,
        Song.size_bytes,
        Song.modified_time_ns,
        Song.title,
        Song.track_number,
        Song.track_total,
        Song.disc_number,
        Song.disc_total,
        Song.year,
        Song.date,
        Song.genre,
        Song.review_state,
    ).order_by(Song.id)
    roots = sorted(scope.roots, key=lambda root: len(root.path.parts), reverse=True)
    groups: dict[_AlbumKey, list[_Row]] = defaultdict(list)
    with factory() as session:
        if selection:
            statement = statement.where(*library_files(session))
        exports = active_export_targets(session, paths)
        if paths is not None:
            # The saved-view album index covers this expression. Restrict the second read
            # by title, not by approved IDs, so a newly scanned sibling invalidates consent.
            title = session.scalar(
                select(Song.album).where(Song.normalized_path == normalize_path(paths[0]))
            )
            spellings = matching_album_titles(session, title)
            if not spellings or len(spellings) > 900:
                raise FilenameRenameError(_CHANGED)
            statement = statement.where(
                func.coalesce(Song.album, literal_column("''")).in_(spellings)
            )
        for record in session.execute(statement):
            path = Path(record.path)
            if path.name.startswith(".") or record.normalized_path != normalize_path(path):
                continue
            for root in roots:
                if path.parent == root.path or (root.recursive and path.is_relative_to(root.path)):
                    row = _Row(
                        root,
                        record.id,
                        path,
                        record.album_artist or record.artist or "",
                        record.album or "",
                        record.status,
                        record.size_bytes,
                        record.modified_time_ns,
                        record.review_state,
                        bool(exports)
                        and any(str(path.with_suffix(ext)) in exports for ext in (".txt", ".lrc")),
                        (
                            record.album_artist,
                            record.artist,
                            record.title,
                            record.track_number,
                            record.track_total,
                            record.disc_number,
                            record.disc_total,
                            record.year,
                            record.date,
                            record.genre,
                        ),
                    )
                    groups[row.key].append(row)
                    break
    if paths is not None:
        return {k: group for k, group in groups.items() if any(r.path == paths[0] for r in group)}
    return groups


def _hold(album: LibraryAlbum, reason: str) -> LibraryAlbum:
    return replace(
        album,
        status="held",
        reason=reason,
        digest="",
        requires=(),
        songs=tuple(
            replace(song, status="held", reason=reason, reopens_approval=False)
            if song.status == "move"
            else song
            for song in album.songs
        ),
    )


class _PreviewPlanner(FilenameRenameService):
    """Every changed source must come from this album's quick identity checks."""

    observations: dict[Path, QuickSource]

    def __init__(self, factory: SessionFactory) -> None:
        super().__init__(factory)
        self.departures: dict[Path, dict[Path, int]] = defaultdict(dict)
        self.picture_waits: dict[int, set[int]] = defaultdict(set)

    def _picture_paths(
        self, folder: Path, paths: tuple[Path, ...], cover_history: dict[Path, bool]
    ) -> tuple[Path, ...]:
        """Only earlier departures disappear. Keep every other song in the ownership check."""
        earlier = self.departures.get(folder)
        if not earlier or not any(path in self.observations for path in paths):
            return paths
        if not any(is_album_companion(path) for path in paths):
            return paths
        cover_history[folder] = True
        return tuple(path for path in paths if path not in earlier)

    def remember(self, index: int, album: LibraryAlbum) -> None:
        """Bind each picture to the successful departures that make its plan possible."""
        if album.status != "move" or not album.preview:
            return
        plan = album.preview.plan
        pictures = {item.source.path for item in plan.companion_moves if item.shared_folder}
        for picture in pictures.union(plan.kept_pictures):
            if earlier := self.departures.get(picture.parent):
                self.picture_waits[index].update(earlier.values())
        for member in plan.members:
            source = member.source.path
            if source.parent != member.target_path.parent:
                self.departures[source.parent][source] = index

    def _capture_song(self, source: Path) -> QuickSource:
        try:
            return self.observations[source].for_move()
        except KeyError as exc:
            raise FilenameRenameError(_CHANGED) from exc


OVERSIZED_ALBUM = (
    "This album stays together. To rename it in parts, select up to "
    f"{RENAME_LIMIT} songs at a time in Library and choose Rename."
)


def _album(
    service: _PreviewPlanner, rows: list[_Row], scope: _Scope, template: str
) -> LibraryAlbum:
    settings = scope.settings
    backup = settings.backup_directory
    if not backup:
        raise FilenameRenameError("Choose a recovery folder before renaming the Library.")
    first = rows[0]
    name = (
        " / ".join(part for part in (first.artist, first.album) if part) or first.path.parent.name
    )
    unavailable: dict[Path, str] = {}
    service.observations = {}
    reason = ""
    for row in rows:
        if not row.root.available or row.status == "unavailable":
            unavailable[row.path] = (
                f"{row.path.name} is unavailable. Reconnect and rescan its folder."
            )
            continue
        try:
            observed = filename_rename.quick_source(row.path)
        except FilenameRenameError as exc:
            reason = str(exc)
            continue
        except (MetadataMutationError, OSError) as exc:
            unavailable[row.path] = str(exc)
            continue
        service.observations[row.path] = observed
        if (observed.size_bytes, observed.modified_time_ns) != (row.size, row.modified):
            reason = f"{row.path.name} changed. Rescan its folder first."
    if unavailable:
        reason = next(iter(unavailable.values()))
    if len(rows) > RENAME_LIMIT:
        reason = OVERSIZED_ALBUM
    preview = None
    targets: dict[Path, Path] = {}
    if not reason:
        try:
            preview = service.preview(
                tuple(row.path for row in rows),
                naming_template=template,
                include_disc_when_single=settings.include_disc_when_single,
                backup_root=Path(backup).expanduser().resolve(strict=False),
                whole_albums=True,
                move_folder_rest=settings.move_folder_rest,
            )
            targets = {m.source.path: m.target_path for m in preview.plan.members}
            targets.update((s.source_path, s.target_path) for s in preview.skipped)
            if preview.skipped:
                reason = preview.skipped[0].reason
            elif preview.folder_warnings:
                reason = preview.folder_warnings[0]
        except _FILE_ERRORS as exc:
            reason = str(exc) or "The album cannot be renamed safely."
    songs = tuple(
        LibrarySong(
            row.path,
            targets.get(row.path, row.path),
            "unavailable"
            if row.path in unavailable
            else "held"
            if reason
            else "move"
            if row.path in targets
            else "unchanged",
            unavailable.get(row.path, reason),
            row.record_id,
            not reason and row.path in targets and row.review_state == ReviewState.APPROVED.value,
            service.observations.get(row.path),
        )
        for row in rows
    )
    return LibraryAlbum(
        name,
        songs,
        "unavailable"
        if len(unavailable) == len(rows)
        else "held"
        if reason
        else "move"
        if targets
        else "unchanged",
        reason,
        preview,
        "",
        tracked_lyrics=any(row.tracked_lyrics for row in rows),
    )


def _ordered(albums: list[LibraryAlbum], picture_waits: dict[int, set[int]]) -> list[LibraryAlbum]:
    """Resolve competing claims before any order can turn one into a winner."""
    destinations: dict[Path, set[int]] = defaultdict(set)
    targets: dict[Path, list[Path]] = defaultdict(list)
    images: dict[tuple[Path, str], set[int]] = defaultdict(set)
    departures: dict[Path, set[int]] = defaultdict(set)
    moves: dict[Path, Path] = {}
    stopped: dict[Path, str] = {}
    roles: dict[Path, str] = {}
    owners: dict[Path, int] = {}
    companions: list[CompanionMove] = []
    for index, album in enumerate(albums):
        preview = album.preview
        if not preview:
            continue
        for skip in preview.skipped:
            if skip.image_conflict:
                roles[skip.source_path] = skip.image_conflict.role
        for song in album.songs:
            if song.source != song.target:
                moves[song.source] = song.target
                owners[song.source] = index
                if album.status != "move":
                    stopped[song.source] = album.reason
        if album.status != "move":
            continue
        companions.extend(preview.plan.companion_moves)
        for image in preview.plan.companion_moves:
            if image.shared_folder:
                images[image.target_path.parent, image.target_path.stem.casefold()].add(index)
        # Preserve each spelling, even on Windows where two Path keys can compare equal.
        planned = targets[preview.plan.members[0].library_root]
        for move in preview.plan.moves:
            planned.append(move.target_path)
            destinations[move.target_path].add(index)
        for member in preview.plan.members:
            if member.source.path.parent != member.target_path.parent:
                departures[member.source.path.parent].add(index)
        for folder in preview.moving_along:
            for file in folder.files:
                target = folder.target / file.name
                planned.append(target)
                destinations[target].add(index)

    # Check the whole root before choosing either transaction. A spelling conflict can
    # span albums. Keep their departures above so dependent arrivals also have to wait.
    refused: dict[int, dict[str, None]] = defaultdict(dict)
    for root, paths in targets.items():
        for problem in move_without_copy.target_name_problems(paths, library_root=root):
            affected = destinations.get(problem.target)
            if not affected:
                raise FilenameRenameError(_CHANGED)
            for index in affected:
                refused[index][problem.message] = None
    for index, reasons in refused.items():
        reason = " ".join(reasons)
        album = _hold(albums[index], reason)
        albums[index] = replace(album, preview=None)
        stopped.update(dict.fromkeys(album.paths, reason))
    for (_, role), indices in images.items():
        if len(indices) > 1:
            for index in indices:
                if albums[index].status == "move":
                    albums[index] = _hold(
                        albums[index], f"Two albums would put a {role} picture in the same folder."
                    )
    for indices in destinations.values():
        if len(indices) > 1:
            for index in indices:
                if albums[index].status == "move":
                    albums[index] = _hold(
                        albums[index], "Two albums would use the same destination."
                    )
    holds, _ = plan_folder_images(moves, companions, stopped, blocked_roles=roles)
    for source, reason in holds.items():
        index = owners[source]
        albums[index] = _hold(albums[index], reason)
    waits = {
        i: {
            j
            for s in album.songs
            if s.status == "move" and s.source.parent != s.target.parent
            for j in departures.get(s.target.parent, ())
            if i != j
        }
        for i, album in enumerate(albums)
    }
    for index, predecessors in picture_waits.items():
        if albums[index].status == "move":
            waits[index].update(predecessors)
    while True:
        try:
            order = tuple(TopologicalSorter(waits).static_order())
            break
        except CycleError as exc:
            for index in exc.args[1]:
                albums[index] = _hold(
                    albums[index], "Two albums need each other's folders to be empty first."
                )
                waits[index].clear()
    ordered = []
    for index in order:
        album = albums[index]
        if album.status == "move" and waits[index]:
            required = sorted(waits[index])
            if any(albums[j].status != "move" for j in picture_waits.get(index, ())):
                album = _hold(album, "Another album cannot leave the shared picture folder.")
            elif any(albums[j].status != "move" for j in required):
                album = _hold(album, "Another album cannot leave the destination folder.")
            else:
                album = replace(album, requires=tuple(albums[j].songs[0].source for j in required))
        albums[index] = album
        ordered.append(album)
    return ordered


type _Shared = Mapping[str, tuple[SharedPlaylist, tuple[PlaylistEntryChange, ...]]]


def _playlist_bytes(edit: playlists.PlaylistEdit) -> bytes:
    """The exact playlist the review read, read again."""
    try:
        return playlists.require_playlist_original(edit)
    except (CompanionFileError, MetadataMutationError, OSError) as exc:
        raise FilenameRenameError(_CHANGED) from exc


def _split(
    edit: playlists.PlaylistEdit, owned: Mapping[int, list[PlaylistEntryChange]]
) -> dict[int, tuple[playlists.PlaylistEdit, SharedPlaylist]]:
    """Give each album its own edit of a playlist several albums share: only its own lines.

    One version of the playlist at a time: only its size and SHA-256 stay. Each album's Rename
    reads the playlist again and makes its own bytes just before it changes it."""
    identity = edit.original.identity
    base = identity.size_bytes, identity.sha256_hex
    groups = (
        {entry.line: (entry.before, entry.after or "") for entry in own} for own in owned.values()
    )
    split: dict[int, tuple[playlists.PlaylistEdit, SharedPlaylist]] = {}
    try:
        versions = split_playlist_lines(edit.path, _playlist_bytes(edit), groups)
        for (index, own), data in zip(owned.items(), versions, strict=True):
            split[index] = (
                playlists.PlaylistEdit(
                    edit.library_root,
                    edit.original,
                    len(data),
                    hashlib.sha256(data).hexdigest(),
                    tuple(own),
                    kodi=edit.kodi,
                    shared_base=base,
                ),
                SharedPlaylist(edit.path, *base, tuple(own)),
            )
            del data
    except PlaylistFormatError as exc:
        raise FilenameRenameError(_CHANGED) from exc
    return split


def _still_shared(
    edit: playlists.PlaylistEdit, item: SharedPlaylist, others: Sequence[PlaylistEntryChange]
) -> tuple[playlists.PlaylistEdit, SharedPlaylist]:
    """The playlist must be as the preview read it, except for the lines of the albums before
    this one, which may have their old or their new text. Then only this album's lines change."""
    changed = FilenameRenameError(
        f'"{edit.path.name}" changed after the preview. Preview Rename whole library again.'
    )
    lines = {entry.line: ((entry.before, entry.after or ""), entry.before) for entry in others}
    if any(entry.line in lines for entry in edit.entries):
        raise changed
    try:
        normalized = replace_playlist_lines(edit.path, _playlist_bytes(edit), lines)
    except PlaylistFormatError as exc:
        raise changed from exc
    if (len(normalized), hashlib.sha256(normalized).hexdigest()) != (item.size, item.sha256):
        raise changed
    return replace(edit, shared_base=(item.size, item.sha256)), replace(item, entries=edit.entries)


def _playlists(
    factory: SessionFactory, scope: _Scope, albums: list[LibraryAlbum], shared: _Shared
) -> None:
    """Search once. Each album gets its own edits: a playlist that several albums name gets
    one edit per album, with only that album's lines (0.9.8). ``shared``: rechecking one
    album, the playlists it shares, with the lines of the albums before it."""
    if not scope.settings.playlist_files_follow_changes:
        return
    changed = {
        song.source: (index, song.target)
        for index, album in enumerate(albums)
        for song in album.songs
        if song.status == "move"
    }
    if not changed:
        return
    owners = {normalize_path(path): index for path, (index, _) in changed.items()}
    review = playlists.plan_playlist_review(
        (ScanRoot(r.path, r.recursive) for r in scope.roots if r.available),
        {path: target for path, (_, target) in changed.items()},
        search=playlists.library_search(factory, scope.settings),
        # The limit of one Rename applies to each album below.
        limit_edits=False,
    )
    edits: dict[int, list[playlists.PlaylistEdit]] = defaultdict(list)
    bound: dict[int, list[SharedPlaylist]] = defaultdict(list)
    for edit in review.edits:
        owned: dict[int, list[PlaylistEntryChange]] = defaultdict(list)
        for entry in edit.entries:
            index = owners.get(edit.source_key(entry) or "")
            if index is None:
                raise FilenameRenameError("A playlist does not match the previewed songs.")
            owned[index].append(entry)
        if len(owned) > 1:
            for index, (own, item) in _split(edit, owned).items():
                edits[index].append(own)
                bound[index].append(item)
            continue
        (index,) = owned
        if (known := shared.get(normalize_path(edit.path))) is not None:
            edit, item = _still_shared(edit, *known)
            bound[index].append(item)
        edits[index].append(edit)
    for index, album in enumerate(albums):
        preview = album.preview
        if album.status != "move" or not preview:
            continue
        plan = preview.plan
        if index in edits:
            plan = _with_own_id(replace(plan, playlist_edits=tuple(edits[index])))
        preview = replace(
            preview, plan=plan, playlist_notes=review.notes, playlist_problems=review.problems
        )
        album = replace(album, preview=preview, shared_playlists=tuple(bound[index]))
        if problems := playlists.problems_needing_choice(review.problems):
            album = _hold(album, problems[0].reason)
        elif len(plan.playlist_edits) > playlists.MAX_PLAYLIST_EDITS:
            album = _hold(
                album,
                f"More than {playlists.MAX_PLAYLIST_EDITS} playlists name songs of this album. "
                "One Rename can change at most that many.",
            )
        elif plan.playlist_edits:
            try:
                _validate_plan(plan, preview_only=True)
                _require_journal_room(plan)
                require_filename_playlist_paths(plan, scope.settings)
            except _FILE_ERRORS as exc:
                album = _hold(album, str(exc))
        albums[index] = album


def _reviewed_id(plan: FilenameRenamePlan, shared: Sequence[SharedPlaylist]) -> str:
    """0.9.8: the plan identity the preview seals. A shared playlist counts by its entries and
    by the playlist the preview read, not by the file the albums before this one leave: the
    Rename reads that file again just before it changes it."""
    if not shared:
        return plan.plan_id
    edits = {normalize_path(edit.path): edit for edit in plan.playlist_edits if edit.shared}
    rest = tuple(edit for edit in plan.playlist_edits if not edit.shared)
    document = {
        "plan_id": _with_own_id(replace(plan, playlist_edits=rest)).plan_id,
        "shared_playlists": [
            {
                **item.document(),
                "library_root": str(edit.library_root),
                "kodi": None if edit.kodi is None else edit.kodi.document(),
            }
            for item in shared
            for edit in (edits[normalize_path(item.path)],)
        ],
    }
    encoded = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def _selected_groups(
    groups: dict[_AlbumKey, list[_Row]], selected: Sequence[Path]
) -> tuple[dict[_AlbumKey, list[_Row]], list[LibraryAlbum]]:
    """A selected run may never add album siblings to a person's choice."""
    wanted = {normalize_path(path): path for path in selected}
    if not wanted or len(wanted) != len(selected):
        raise FilenameRenameError("Select distinct Library files.")
    kept = {}
    held = []
    for key, rows in groups.items():
        picked = [row for row in rows if wanted.pop(normalize_path(row.path), None) is not None]
        if not picked:
            continue
        if len(picked) == len(rows):
            kept[key] = rows
            continue
        reason = "Only part of this album was selected."
        songs = tuple(
            LibrarySong(row.path, row.path, "held", reason, row.record_id) for row in picked
        )
        held.append(
            LibraryAlbum(picked[0].album or picked[0].path.name, songs, "held", reason, None, "")
        )
    for path in wanted.values():
        reason = "This song is outside the current Library."
        song = LibrarySong(path, path, "unavailable", reason, 0)
        held.append(LibraryAlbum(path.name, (song,), "unavailable", reason, None, ""))
    return kept, held


def _plan(
    factory: SessionFactory,
    scope: _Scope,
    template: str,
    paths: Sequence[Path] | None,
    progress: _Progress | None,
    shared: _Shared | None = None,
    selected: Sequence[Path] | None = None,
) -> tuple[LibraryAlbum, ...]:
    albums: list[LibraryAlbum] = []
    service = _PreviewPlanner(factory)
    with shared_album_titles():
        groups = _inventory(factory, scope, paths, selection=selected is not None)
        held: list[LibraryAlbum] = []
        if selected is not None:
            groups, held = _selected_groups(groups, selected)
        for index, rows in enumerate(groups.values()):
            if progress:
                progress(index, len(groups), rows[0].album or rows[0].path.name)
            album = _album(service, rows, scope, template)
            albums.append(album)
            service.remember(index, album)
    if progress:
        progress(len(albums), len(albums), "Checking playlists")
    _playlists(factory, scope, albums, shared or {})
    for index, rows in enumerate(groups.values()):
        album = albums[index]
        if album.status == "move" and album.preview:
            voters = [
                astuple(song.observation)
                for song in album.songs
                if song.status == "unchanged" and song.observation is not None
            ]
            reviewed = _reviewed_id(album.preview.plan, album.shared_playlists)
            proof = (
                [astuple(row) for row in rows],
                voters,
                reviewed,
                [astuple(folder) for folder in album.preview.moving_along],
            )
            encoded = json.dumps(proof, default=str, separators=(",", ":"))
            albums[index] = replace(
                album, digest=hashlib.sha256(encoded.encode()).hexdigest(), reviewed_id=reviewed
            )
    ordered = _ordered(albums, service.picture_waits)
    if scope != _Scope.read(factory):
        raise FilenameRenameError(_CHANGED)
    return (*ordered, *held)


def preview_library(
    factory: SessionFactory,
    *,
    naming_template: str,
    progress: _Progress | None = None,
    selected: Sequence[Path] | None = None,
) -> tuple[LibraryAlbum, ...]:
    """Read all saved roots, then close the snapshot only if its inputs still agree."""
    return _plan(factory, _Scope.read(factory), naming_template, None, progress, selected=selected)


def _changed_voter(path: Path) -> FilenameRenameError:
    return FilenameRenameError(
        f'"{path.name}" changed since the preview, and the album\'s folder depends on it. '
        "Preview again."
    )


def recheck_album(
    factory: SessionFactory,
    paths: Sequence[Path],
    *,
    naming_template: str,
    digest: str,
    for_copy: bool = False,
    expected_plan_id: str | None = None,
    voter_changes: dict[str, int | None] | None = None,
    shared_playlists: Sequence[SharedPlaylist] = (),
    earlier: Mapping[Path, Sequence[PlaylistEntryChange]] | None = None,
) -> FilenameRenamePreview:
    """Rebuild a single approved album. No new or reduced child can borrow its consent.

    0.9.8: ``shared_playlists`` are the playlists the preview found this album shares with
    other albums, and ``earlier`` the lines the albums before it in the same Rename have in
    each of them: their Renames may have changed those lines."""
    if not digest or not 1 <= len(paths) <= RENAME_LIMIT:
        raise FilenameRenameError(_CHANGED)
    scope = _Scope.read(factory)
    lines = {normalize_path(path): entries for path, entries in (earlier or {}).items()}
    shared = {
        key: (item, tuple(lines.get(key, ())))
        for item in shared_playlists
        for key in (normalize_path(item.path),)
    }
    albums = _plan(factory, scope, naming_template, paths, None, shared)
    if len(albums) != 1:
        raise FilenameRenameError(_CHANGED)
    album = albums[0]
    if voter_changes:
        for song in album.songs:
            if (
                str(song.source) in voter_changes
                and song.observation is not None
                and song.observation.changed != voter_changes[str(song.source)]
            ):
                raise _changed_voter(song.source)
    if album.digest != digest or album.paths != tuple(paths) or album.preview is None:
        raise FilenameRenameError(album.reason or _CHANGED)
    preview = album.preview
    if expected_plan_id is not None and album.reviewed_id != expected_plan_id:
        raise FilenameRenameError(_CHANGED)
    if not for_copy:
        return preview
    # Only now, after matching the sealed quick facts, read each changing source.
    # An exchange during this read, even on a song that stayed put, invalidates the vote.
    try:
        members = tuple(
            replace(member, source=capture_source_identity(member.source.path))
            for member in preview.plan.members
        )
        for song in album.songs:
            current = filename_rename.quick_source(song.source)
            if song.status == "unchanged":
                if current != song.observation:
                    raise _changed_voter(song.source)
            elif song.observation is None or current.for_move() != song.observation.for_move():
                raise FilenameRenameError(_CHANGED)
    except (MetadataMutationError, OSError, ValueError) as exc:
        raise FilenameRenameError(_CHANGED) from exc
    if scope != _Scope.read(factory):
        raise FilenameRenameError(_CHANGED)
    plan = _with_own_id(replace(preview.plan, members=members))
    _validate_plan(plan)
    _require_journal_room(plan)
    return replace(preview, plan=plan)
