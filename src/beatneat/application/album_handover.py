"""Preview a change of albums in a folder, and order sequential writes before arrivals.

Only a cover the plan tried to move and could not move identifies an owner. Neighbours
alone are a reason to mention the cover, never a reason to stop a song.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from functools import cache
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

from beatneat.application.companion_files import CompanionFileError, folder_paths, is_audio_name
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
)
from beatneat.application.mutation_plan import CompanionMove
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.audio.media import inspect_media
from beatneat.domain.folder_art import album_artist_key, album_title_key, folder_art_kind
from beatneat.domain.naming import DISC_FOLDER


def is_cover(path: Path) -> bool:
    """The filenames players use for a folder's poster, excluding disc and background art."""
    return folder_art_kind(path.name) in ("plex_poster", "wmp_album_art")


def folder_cover(paths: Iterable[Path]) -> Path | None:
    return next((path for path in paths if is_cover(path)), None)


def handover_order(
    moves: Mapping[Path, Path], companions: Iterable[CompanionMove]
) -> tuple[Path, ...]:
    """All songs of a departing album precede arrivals, still in their own reviewed order.

    The last departure carries the folder companions. Its source must still be
    free of new songs, and an arriving image would change the reviewed companions
    of songs still due to leave its destination.
    """
    image_moves = {
        (image.source.path.parent, image.target_path.parent)
        for image in companions
        if image.shared_folder and not image.copy
    }
    if not image_moves:
        return tuple(moves)
    leaving = {origin for origin, _ in image_moves}
    affected = leaving | {destination for _, destination in image_moves}
    before: dict[Path, list[Path]] = defaultdict(list)
    for source, target in moves.items():
        if source.parent in affected and source.parent != target.parent:
            before[source.parent].append(source)
    waits = {
        source: target.parent
        for source, target in moves.items()
        if target.parent in before
        and source.parent != target.parent
        and (target.parent in leaving or (source.parent, target.parent) in image_moves)
    }
    if not waits:
        return tuple(moves)
    position = {path: index for index, path in enumerate(moves)}
    if all(position[before[folder][-1]] < position[path] for path, folder in waits.items()):
        return tuple(moves)
    # Each folder depends on all its departing songs. One dependency per arriving
    # song suffices, even when a large album takes the place of another.
    order: TopologicalSorter[Path] = TopologicalSorter()
    for source in moves:
        order.add(source)
    for folder in dict.fromkeys(waits.values()):
        order.add(folder, *before[folder])
    for source, folder in waits.items():
        order.add(source, folder)
    return tuple(path for path in order.static_order() if path in moves)


@dataclass(frozen=True, slots=True)
class _Album:
    artist: str
    title: str
    artist_name: str = field(compare=False)
    name: str = field(compare=False)


def _album(path: Path, managed: ManagedID3Values | None) -> _Album | None:
    """Compare the same album and artist as the shared-folder planner, including its fallback."""
    try:
        if managed is None:
            _assert_no_reparse_components(path)
            current = inspect_media(path).metadata
            album_artist, name = current.album_artist, current.album
            fallback = "; ".join(current.artists)
        else:
            album_artist, name, fallback = managed.album_artist, managed.album, managed.artist or ""
    except (MetadataMutationError, OSError, ValueError):
        return None
    artist = album_artist_key(album_artist, fallback)
    title = album_title_key(name)
    if not artist or not title:
        return None
    return _Album(artist, title, album_artist or fallback, name or "")


def folder_image_holds(
    moves: Mapping[Path, Path],
    companions: Iterable[CompanionMove],
    stopped: Mapping[Path, str],
    *,
    values: Mapping[Path, ManagedID3Values] | None = None,
    list_folder: Callable[[Path], tuple[Path, ...]] = folder_paths,
    completed: bool = False,
    blocked_roles: Mapping[Path, str] | None = None,
) -> tuple[dict[Path, str], tuple[str, ...]]:
    """Return only additional holds. Never replace the reason for the original refusal.

    A sequential write supplies its approved values, including any held at the old path.
    The ordinary Rename moves the songs together, before it moves any shared images.
    After a write, only notes about existing neighbours are possible. Read the
    arrivals at their new paths and exclude them from the old neighbours.
    """
    arrived = frozenset(moves.values()) if completed else frozenset()
    if completed and (stopped or values is not None or any(companions)):
        raise ValueError("Completed arrivals only describe songs that moved.")
    arrivals: dict[Path, list[Path]] = defaultdict(list)
    for source, target in moves.items():
        if source.parent != target.parent and source not in stopped:
            arrivals[target.parent].append(source)
    if not arrivals:
        return {}, ()
    images = tuple(image for image in companions if image.shared_folder and not image.copy)
    covers = {image.source.path.parent: image for image in images if is_cover(image.source.path)}
    holds: dict[Path, str] = {}
    if values is not None and images:
        # No possible order for a closed loop. Keep the affected paths before the first write.
        while True:
            try:
                handover_order(
                    {s: t for s, t in moves.items() if s not in holds and s not in stopped}, images
                )
                break
            except CycleError as exc:
                cycle = {source.parent for source in exc.args[1] if source in moves}
                for source in moves:
                    if source.parent in cycle and source not in stopped:
                        holds[source] = (
                            "Two folders need each other's songs to leave first. Use Rename."
                        )

    @cache
    def album(path: Path) -> _Album | None:
        if completed:
            return _album(moves.get(path, path), None)
        return _album(path, None if values is None else values.get(path))

    @cache
    def files(folder: Path) -> tuple[Path, ...]:
        try:
            paths = list_folder(folder)
            return tuple(path for path in paths if path not in arrived) if arrived else paths
        except (CompanionFileError, OSError):
            return ()  # Existing companion checks report any refusal.

    def owner(songs: Iterable[Path]) -> _Album | None:
        albums = {album(song) for song in songs}
        return next(iter(albums)) if len(albums) == 1 else None

    # Each occupied folder is examined once. A chain extends only when this plan
    # would have moved the next album's own cover as well.
    waiting: dict[Path, str] = {}
    for source, reason in stopped.items():
        folder = source.parent
        if folder not in arrivals or not blocked_roles or source not in blocked_roles:
            continue
        role = blocked_roles[source].casefold()
        if any(path.stem.casefold() == role and is_cover(path) for path in files(folder)):
            waiting[folder] = reason
    pending = deque(waiting)
    while pending:
        folder = pending.popleft()
        former = owner(path for path in files(folder) if is_audio_name(path))
        if former is None:
            continue
        for source in arrivals[folder]:
            arriving = album(source)
            if arriving is None or arriving == former or source in holds:
                continue
            reason = waiting[folder].rstrip(".")
            holds[source] = (
                f"{arriving.name} waits because {former.name} can't leave {folder.name}: {reason}."
            )
            origin = source.parent
            if origin in covers and origin in arrivals and origin not in waiting:
                waiting[origin] = f"{covers[origin].source.path.name} has to stay in {origin.name}"
                pending.append(origin)

    def stays(path: Path) -> bool:
        return path in stopped or path in holds or moves.get(path, path).parent == path.parent

    incoming: dict[Path, CompanionMove] = {}
    leaving: set[Path] = set()
    for directory, image in covers.items():
        if not any(stays(path) for path in files(directory) if is_audio_name(path)):
            incoming[image.target_path.parent] = image
            leaving.add(directory)
    notes: list[str] = []
    for folder, songs in arrivals.items():
        entering = [path for path in songs if path not in holds]
        if not entering:
            continue
        paths = files(folder)
        cover = None if folder in leaving else folder_cover(paths)
        joining = incoming.get(folder)
        if not cover and not joining:
            continue
        neighbours = [p for p in paths if is_audio_name(p) and stays(p)]
        if cover:
            resident = owner(neighbours)
            if resident and any(album(p) not in (None, resident) for p in entering):
                notes.append(
                    f"{cover.name} in {folder.name} may belong to {resident.name}, "
                    "whose songs are still there."
                )
                continue
            if not neighbours:
                # Only the disc folders, never an unrestricted directory walk. A parent cover
                # doesn't become a new companion of the last disc in this operation.
                discs = [
                    p
                    for sub in paths
                    if DISC_FOLDER.match(sub.name)
                    for p in files(sub)
                    if is_audio_name(p)
                ]
                previous = owner(discs)
                if previous and any(album(p) not in (None, previous) for p in entering):
                    notes.append(
                        f"{cover.name} in {folder.name} stays above the disc folders. "
                        f"It may belong to {previous.name}."
                    )
                    continue
        if joining:
            source_folder = joining.source.path.parent
            if not neighbours and all(path.parent == source_folder for path in entering):
                continue
            bringing = owner(p for p in entering if p.parent == source_folder)
            if bringing:
                for path in (*neighbours, *entering):
                    other = album(path)
                    if other and other != bringing:
                        notes.append(
                            f"{joining.target_path.name} goes to {folder.name}, which also holds "
                            f"songs from {other.name} by {other.artist_name}."
                        )
                        break
    return holds, tuple(notes)
