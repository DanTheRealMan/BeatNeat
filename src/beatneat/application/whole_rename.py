"""Plan a frozen Library as complete albums using the selected Rename transaction."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import astuple, dataclass, replace
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Literal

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
from beatneat.db.lyric_exports import active_export_targets
from beatneat.db.models import InventoryRecordModel as Song
from beatneat.db.repositories import RootRecord, RootRepository, normalize_path
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.naming import name_key
from beatneat.domain.pipeline import ReviewState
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
class LibraryAlbum:
    name: str
    songs: tuple[LibrarySong, ...]
    status: Status
    reason: str
    preview: FilenameRenamePreview | None
    digest: str
    requires: tuple[Path, ...] = ()
    tracked_lyrics: bool = False
    playlist_holds: tuple[tuple[Path, str], ...] = ()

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
    factory: SessionFactory, scope: _Scope, paths: Sequence[Path] | None = None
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
        reason = f"An album with more than {RENAME_LIMIT} songs cannot be renamed in one step."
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


def _playlist_hold(name: str, albums: int, songs: int) -> str:
    why = f"{albums:,} albums wait because {name} names them all."
    if songs <= RENAME_LIMIT:
        return f"{why} Rename them together in one selection."
    return (
        f"These {why} Together they have more songs than one Rename can take "
        f"({RENAME_LIMIT:,}), so they stay where they are for now."
    )


def _playlists(factory: SessionFactory, scope: _Scope, albums: list[LibraryAlbum]) -> None:
    """Search once. Never give two transactions the same original playlist."""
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
    )
    edits: dict[int, list[playlists.PlaylistEdit]] = defaultdict(list)
    shared: dict[int, list[tuple[Path, str]]] = defaultdict(list)
    for edit in review.edits:
        matches = {owners.get(edit.source_key(entry) or "") for entry in edit.entries}
        if not matches or None in matches:
            raise FilenameRenameError("A playlist does not match the previewed songs.")
        participants = sorted(index for index in matches if index is not None)
        # The shared edit cannot execute. Keep its lines just once for the Playlists page.
        edits[participants[0]].append(edit)
        if len(participants) > 1:
            reason = _playlist_hold(
                edit.path.name, len(participants), sum(len(albums[i].songs) for i in participants)
            )
            for index in participants:
                shared[index].append((edit.path, reason))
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
        album = replace(album, preview=preview)
        if index in shared:
            album = _hold(
                replace(album, playlist_holds=tuple(shared[index])),
                " ".join(reason for _, reason in shared[index]),
            )
        elif problems := playlists.problems_needing_choice(review.problems):
            album = _hold(album, problems[0].reason)
        elif plan.playlist_edits:
            try:
                _validate_plan(plan, preview_only=True)
                _require_journal_room(plan)
                require_filename_playlist_paths(plan, scope.settings)
            except _FILE_ERRORS as exc:
                album = _hold(album, str(exc))
        albums[index] = album


def _plan(
    factory: SessionFactory,
    scope: _Scope,
    template: str,
    paths: Sequence[Path] | None,
    progress: _Progress | None,
) -> tuple[LibraryAlbum, ...]:
    albums: list[LibraryAlbum] = []
    service = _PreviewPlanner(factory)
    with shared_album_titles():
        groups = _inventory(factory, scope, paths)
        for index, rows in enumerate(groups.values()):
            if progress:
                progress(index, len(groups), rows[0].album or rows[0].path.name)
            album = _album(service, rows, scope, template)
            albums.append(album)
            service.remember(index, album)
    if progress:
        progress(len(albums), len(albums), "Checking playlists")
    _playlists(factory, scope, albums)
    for index, rows in enumerate(groups.values()):
        album = albums[index]
        if album.status == "move" and album.preview:
            voters = [
                astuple(song.observation)
                for song in album.songs
                if song.status == "unchanged" and song.observation is not None
            ]
            proof = (
                [astuple(row) for row in rows],
                voters,
                album.preview.plan.plan_id,
                [astuple(folder) for folder in album.preview.moving_along],
            )
            encoded = json.dumps(proof, default=str, separators=(",", ":"))
            albums[index] = replace(album, digest=hashlib.sha256(encoded.encode()).hexdigest())
    ordered = _ordered(albums, service.picture_waits)
    if scope != _Scope.read(factory):
        raise FilenameRenameError(_CHANGED)
    return tuple(ordered)


def preview_library(
    factory: SessionFactory, *, naming_template: str, progress: _Progress | None = None
) -> tuple[LibraryAlbum, ...]:
    """Read all saved roots, then close the snapshot only if its inputs still agree."""
    return _plan(factory, _Scope.read(factory), naming_template, None, progress)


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
) -> FilenameRenamePreview:
    """Rebuild a single approved album. No new or reduced child can borrow its consent."""
    if not digest or not 1 <= len(paths) <= RENAME_LIMIT:
        raise FilenameRenameError(_CHANGED)
    scope = _Scope.read(factory)
    albums = _plan(factory, scope, naming_template, paths, None)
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
    if expected_plan_id is not None and preview.plan.plan_id != expected_plan_id:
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
