"""Extra checks on a partial album's copy and on a moved cover returning in Undo."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from beatneat.application.album_handover import folder_image_holds, is_cover
from beatneat.application.companion_files import (
    AlbumImageIdentity,
    CompanionFileError,
    album_image_identity,
    folder_paths,
    is_audio_name,
    one_album,
)
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    capture_file_identity,
    checked_source_status,
)
from beatneat.application.mutation_plan import CompanionMove, MutationManifest, PathIdentity
from beatneat.audio.id3_writer import ManagedID3Values


@dataclass(frozen=True, slots=True)
class RecoveredCover:
    """A folder that loses a copied or moved front cover while songs of its album stay.

    ``moved_back``: the Rename moved the picture, so Undo moves it back to
    ``original_folder``; a copy goes to recovery and the original may have changed since.
    """

    folder: str
    songs: str
    picture: str
    original_folder: str | None
    moved_back: bool = False

    @property
    def message(self) -> str:
        note = f"After this Undo, {self.songs} will stay in {self.folder} without {self.picture}."
        if self.original_folder and self.moved_back:
            note += f" The picture goes back to {self.original_folder}."
        elif self.original_folder:
            note += f" The picture is still in {self.original_folder}."
        return note


def _remaining_songs(folder: Path, owner: Path, departing: set[Path]) -> str:
    """Name a few neighbours on disk, including songs that have not been scanned."""
    paths = [path for path in folder_paths(folder) if path not in departing]
    if any(is_cover(path) for path in paths):
        return ""
    songs = [path for path in paths if is_audio_name(path)]
    if not songs:
        return ""
    album = album_image_identity(owner)
    names: list[str] = []
    for song in songs:
        try:
            if not album.agrees(album_image_identity(song)):
                continue
        except (MetadataMutationError, OSError, ValueError):
            continue  # An unreadable neighbour cannot prevent an exact Undo.
        if len(names) == 3:
            return ", ".join(names) + ", …"
        names.append(song.stem)
    return ", ".join(names)


def _original_folder(source: PathIdentity) -> str | None:
    """The independent original may have changed or gone since the copy."""
    try:
        if checked_source_status(source.path).st_size != source.size_bytes:
            return None
        current = capture_file_identity(source.path)
    except (MetadataMutationError, OSError, ValueError):
        return None
    if current.size_bytes == source.size_bytes and current.sha256_hex == source.sha256_hex:
        return source.path.parent.name
    return None


def recovered_cover_notes(
    moves: Mapping[Path, Path], companions: Sequence[CompanionMove]
) -> tuple[RecoveredCover, ...]:
    """Undo sends the created copy to recovery, or moves a moved cover back, even when other
    songs of the album have joined it since."""
    covers = [
        item
        for item in companions
        if (item.copy or item.shared_folder) and is_cover(item.target_path)
    ]
    if not covers:
        return ()
    departing = set(moves.values()) | {item.target_path for item in companions}
    owners = {(old.parent, new.parent): new for old, new in moves.items()}

    @cache
    def remaining(folder: Path, owner: Path) -> str:
        return _remaining_songs(folder, owner, departing)

    notes = []
    for item in covers:
        source, folder = item.source, item.target_path.parent
        owner = owners.get((source.path.parent, folder))
        if owner is None:
            continue
        try:
            songs = remaining(folder, owner)
        except (CompanionFileError, MetadataMutationError, OSError, ValueError):
            continue  # These warnings never grant or refuse permission to recover a copy.
        if not songs:
            continue
        if item.copy:
            original = _original_folder(source)
            notes.append(RecoveredCover(folder.name, songs, item.target_path.name, original))
        else:
            picture, back = item.target_path.name, source.path.parent.name
            notes.append(RecoveredCover(folder.name, songs, picture, back, moved_back=True))
    return tuple(notes)


def returning_cover_notes(
    moves: Mapping[Path, Path], companions: Iterable[CompanionMove], *, roles_only: bool = False
) -> tuple[str, ...]:
    """Warn about late songs and covers. Only an occupied original name stops a return.

    A song filling the vacated folder as part of this very Rename also leaves in the
    Undo, regardless of the journal's member order. A copied image never moves back.
    """
    notes: list[str] = []
    covers: dict[Path, list[Path]] = defaultdict(list)
    departing = set(moves.values())
    for image in companions:
        departing.add(image.target_path)
        if image.shared_folder and not image.copy and is_cover(image.source.path):
            covers[image.source.path.parent].append(image.source.path)
    for folder, images in covers.items():
        paths = [path for path in folder_paths(folder) if path not in departing]
        roles = {image.stem.casefold(): image for image in images}
        for path in paths:
            expected = roles.get(path.stem.casefold())
            if expected is None or not is_cover(path):
                continue
            if expected.name.casefold() == path.name.casefold():
                raise CompanionFileError(
                    f"Undo cannot return {expected.name} because {path.name} is in {folder.name}."
                )
            notes.append(
                f"{folder.name} now has two covers, {expected.name} and {path.name}. "
                "Remove one before you rename this album again."
            )
        remaining = [path for path in paths if is_audio_name(path)]
        if roles_only or not remaining:
            continue
        returning = [target for source, target in moves.items() if source.parent == folder]
        try:
            if one_album([album_image_identity(path) for path in (*returning, *remaining)]):
                continue
        except (MetadataMutationError, OSError, ValueError):
            pass  # A new, unreadable neighbour cannot prevent an exact Undo.
        notes.append(
            f"{images[0].name} goes back to {folder.name}, where songs of another album are now."
        )
    return tuple(notes)


def _label(album: AlbumImageIdentity) -> str:
    return f'"{album.album_name}" by {album.artist_name}'


def apply_folder_image_notes(manifest: MutationManifest) -> tuple[str, ...]:
    """A single Apply can meet neighbours, but cannot block another selected album."""
    source = manifest.source.path
    _, notes = folder_image_holds(
        {source: manifest.target_path},
        manifest.companions,
        {},
        values={source: manifest.managed_values},
    )
    return notes + tuple(picture.note for picture in manifest.matching_pictures)


def _conflict(image: Path, owner: AlbumImageIdentity, other: AlbumImageIdentity) -> str:
    return (
        f"{_label(other)} stays in its folder because {image.name} "
        f'in "{image.parent.name}" belongs to {_label(owner)}.'
    )


def plan_folder_images(
    moves: Mapping[Path, Path],
    companions: Iterable[CompanionMove],
    stopped: Mapping[Path, str],
    *,
    values: Mapping[Path, ManagedID3Values] | None = None,
    list_folder: Callable[[Path], tuple[Path, ...]] = folder_paths,
    blocked_roles: Mapping[Path, str] | None = None,
) -> tuple[dict[Path, str], tuple[str, ...]]:
    """Both ends of an actual copy must still be one album when the copy is published.

    This is independent of attributing a folder's cover to an outgoing album. Check
    only copies accepted by the existing shared-image checks.
    """
    images = tuple(image for image in companions if image.shared_folder)
    copies = {
        (image.source.path.parent, image.target_path.parent): image
        for image in images
        if image.copy
    }
    held: dict[Path, str] = {}
    if copies:
        arrivals: dict[Path, set[Path]] = defaultdict(set)
        groups: dict[tuple[Path, Path], set[Path]] = defaultdict(set)
        shared = {(image.source.path.parent, image.target_path.parent) for image in images}
        for source, target in moves.items():
            if source.parent != target.parent and source not in stopped:
                arrivals[target.parent].add(source)
                groups[source.parent, target.parent].add(source)

        @cache
        def album(path: Path) -> AlbumImageIdentity:
            try:
                return album_image_identity(path, None if values is None else values.get(path))
            except (MetadataMutationError, OSError, ValueError):
                return AlbumImageIdentity(None, "", "")

        for key, image in copies.items():
            songs = groups[key]
            if not songs or songs & held.keys():
                continue
            for endpoint in (image.source.path, image.target_path):
                others = arrivals[endpoint.parent] - songs - held.keys()
                if not others:
                    continue
                owners = [album(path) for path in sorted(songs)]
                if not one_album(owners):
                    continue
                for source in sorted(others):
                    incoming = album(source)
                    if not one_album([incoming]) or one_album([*owners, incoming]):
                        continue
                    other = source.parent, moves[source].parent
                    for path in groups[other] if other in shared else (source,):
                        held.setdefault(path, _conflict(endpoint, owners[0], incoming))
    extra, notes = folder_image_holds(
        moves,
        images,
        {**stopped, **held} if held else stopped,
        values=values,
        list_folder=list_folder,
        blocked_roles=blocked_roles,
    )
    return {**held, **extra}, notes
