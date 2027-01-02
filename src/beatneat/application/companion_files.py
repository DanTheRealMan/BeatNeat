"""Exact identities and conservative ownership for files that accompany audio."""

from __future__ import annotations

import os
import re
import unicodedata
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Final, Literal

from beatneat.application.intake_inbox import is_manual_lane
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
    capture_file_identity,
)
from beatneat.application.mutation_plan import (
    CompanionFolderDeparture,
    CompanionMove,
    FolderRestRef,
    MatchingPicture,
    PathIdentity,
)
from beatneat.application.part_folders import as_planned, place_now, planned_tags
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.audio.media import SUPPORTED_MEDIA_SUFFIXES, inspect_media
from beatneat.audio.release_identity import read_release_identifiers
from beatneat.audio.unsupported_audio import UNSUPPORTED_AUDIO
from beatneat.domain.folder_art import PLEX_IMAGE_SUFFIXES, folder_art_kind

TRACK_COMPANION_SUFFIXES: Final = frozenset({".lrc", *PLEX_IMAGE_SUFFIXES})
# 0.9.13: what a removal may take along. A cue sheet goes only with an album that was split.
REMOVABLE_COMPANION_SUFFIXES: Final = TRACK_COMPANION_SUFFIXES | {".cue"}
COMPANION_PATH_HOLD: Final = "has companion files: use Rename to move them together"
SHARED_FOLDER_HOLD: Final = "Use Rename to review this folder's shared companion files."
SHARED_COMPANION_UNDO_NOTE: Final = (
    "This track also moved the album's shared images. Undo this track last to put them back."
)


@dataclass(frozen=True, slots=True)
class ConfirmedCompanionPlan:
    companions: tuple[dict[str, object], ...]
    folder_departures: tuple[CompanionFolderDeparture, ...] = ()
    retains_album_companions: bool = False
    # 0.9.2: what moves along after this song, the album's last.
    folder_rest: FolderRestRef | None = None
    # Only Full Auto's exact whole-album preview can supply this permission.
    intake_album: bool = False
    matching_pictures: tuple[MatchingPicture, ...] = ()


type ConfirmedCompanionMoves = Mapping[str, Sequence[ConfirmedCompanionPlan]]


def album_copy_deferred(plans: Sequence[ConfirmedCompanionPlan]) -> bool:
    """Respect the owner chosen for a group. Show a late image in the fresh plan."""
    return any(plan.retains_album_companions for plan in plans) and not any(
        move.get("copy") is True for plan in plans for move in plan.companions
    )


def occupied_image_message(role: str) -> str:
    return f"A folder companion destination already exists: {role}"


@dataclass(frozen=True, slots=True)
class ImageConflict:
    """The role that blocked a move, independently of the text shown to the user."""

    kind: Literal["destination_taken", "two_covers_same_role"]
    role: str


class CompanionFileError(RuntimeError):
    """An accompanying file could not be planned unambiguously."""

    def __init__(self, message: str, *, conflict: ImageConflict | None = None) -> None:
        super().__init__(message)
        self.conflict = conflict


@dataclass(slots=True)
class CompanionReviewRequired(RuntimeError):
    """A possible move, known only after confirmation. Never an execution manifest."""

    target_path: Path
    companions: tuple[CompanionMove, ...]

    def document(self) -> dict[str, object]:
        return {
            "target_path": str(self.target_path),
            "companions": [move.document() for move in self.companions],
        }


def is_audio_name(path: Path) -> bool:
    return (
        path.suffix.casefold() in SUPPORTED_MEDIA_SUFFIXES
        or path.suffix.casefold() in UNSUPPORTED_AUDIO
    )


def is_album_companion(path: Path) -> bool:
    return folder_art_kind(path.name) is not None or (
        path.suffix.casefold() in PLEX_IMAGE_SUFFIXES
        and re.fullmatch(r"back|disc[0-9]*", path.stem.casefold()) is not None
    )


def is_copyable_album_image(path: Path) -> bool:
    return is_album_companion(path) and folder_art_kind(path.name) != "plex_background"


def intake_cover_only(siblings: Sequence[Path], *, granted: bool = False) -> bool:
    """Only cover art can leave a hand-managed intake folder with its complete album.
    ``granted`` (0.9.13): every picture of the album may, under the folder's own permission."""
    images = [path for path in siblings if is_album_companion(path)]
    return bool(images) and all(
        granted or folder_art_kind(path.name) in {"plex_poster", "wmp_album_art"} for path in images
    )


@dataclass(frozen=True, slots=True)
class AlbumImageIdentity:
    release_id: str | None
    album: str
    artist: str
    # Keep the spelling from the tags for the preview. Only the fields above decide ownership.
    album_name: str = field(default="", compare=False)
    artist_name: str = field(default="", compare=False)

    def agrees(self, other: AlbumImageIdentity) -> bool:
        if self.release_id and other.release_id:
            return self.release_id == other.release_id
        return bool(
            self.album and self.artist and (self.album, self.artist) == (other.album, other.artist)
        )


def album_image_identity(path: Path, values: ManagedID3Values | None = None) -> AlbumImageIdentity:
    """Use on-disk tags so an unscanned or retagged neighbour is accounted for."""
    values = values or planned_tags(path)
    path = place_now(path)
    _assert_no_reparse_components(path)
    release_id = read_release_identifiers(path).album_id
    if values is None:
        current = inspect_media(path).metadata
        album = current.album
        artist = current.album_artist
    else:
        album = values.album
        artist = values.album_artist
        if values.musicbrainz is not None and values.musicbrainz.album_id is not None:
            release_id = next(iter(values.musicbrainz.album_id), None)
    # Keep edition qualifiers and accents. Collapsing them can mix different albums.
    return AlbumImageIdentity(
        release_id, _album_text(album), _album_text(artist), album or "", artist or ""
    )


def _album_text(value: str | None) -> str:
    return " ".join(unicodedata.normalize("NFC", value or "").casefold().split())


def album_copy_moves(
    source_paths: Sequence[Path],
    target_paths: Sequence[Path],
    destination: Path,
    moving: Mapping[Path, ManagedID3Values | None],
) -> tuple[CompanionMove, ...]:
    """Bind one set of copies for a partial move with one proven album on both sides."""
    images = tuple(path for path in source_paths if is_copyable_album_image(path))
    if not images or not moving:
        return ()
    audio = tuple(path for path in source_paths if is_audio_name(path))
    if not moving.keys() <= set(audio) or not any(path not in moving for path in audio):
        return ()
    try:
        identities = [album_image_identity(path) for path in audio]
        identities.extend(
            album_image_identity(path, values)
            for path, values in moving.items()
            if values is not None
        )
        identities.extend(
            album_image_identity(path) for path in target_paths if is_audio_name(path)
        )
    except (OSError, MetadataMutationError, ValueError):
        return ()
    if not one_album(identities):
        return ()
    if _has_these_pictures(target_paths, images):
        return ()  # 0.9.10: an earlier part of the same Apply copied them
    require_album_copy_destination(destination, target_paths=target_paths)
    return album_companion_moves(images, target_paths, destination, copy=True)


def _has_these_pictures(paths: Sequence[Path], images: Sequence[Path]) -> bool:
    """Whether the folder pictures among ``paths`` are exact copies of ``images``, each one."""

    there = {path.name.casefold(): path for path in paths if is_album_companion(path)}
    if there.keys() != {image.name.casefold() for image in images}:
        return False
    try:
        return all(
            _identity(image).sha256_hex == _identity(there[image.name.casefold()]).sha256_hex
            for image in images
        )
    except (OSError, MetadataMutationError, ValueError):
        return False


def _identity(path: Path) -> PathIdentity:
    """The file at ``path``, or the one that an earlier part of the same Apply brings there."""

    place = place_now(path)
    found = capture_file_identity(place)
    return found if place == path else replace(found, path=path)


def one_album(identities: Sequence[AlbumImageIdentity]) -> bool:
    if not identities:
        return False
    anchor = next(
        (identity for identity in identities if identity.release_id is None), identities[0]
    )
    known = {identity.release_id for identity in identities if identity.release_id}
    return len(known) <= 1 and all(anchor.agrees(identity) for identity in identities)


def require_published_album_identity(
    source: Path, target: Path, *, departing: Collection[Path] = ()
) -> None:
    source_audio = [
        path for path in folder_paths(source) if is_audio_name(path) and path not in departing
    ]
    target_audio = [path for path in folder_paths(target) if is_audio_name(path)]
    if (
        not source_audio
        or not target_audio
        or not one_album([album_image_identity(path) for path in (*source_audio, *target_audio)])
    ):
        raise CompanionFileError("The source and destination no longer hold the same album.")


def require_album_copy_destination(
    destination: Path,
    *,
    target_paths: Sequence[Path] | None = None,
    published: Collection[Path] = (),
) -> None:
    paths = folder_paths(destination) if target_paths is None else target_paths
    for path in paths:
        if is_album_companion(path) and path not in published:
            raise CompanionFileError(
                f"A shared album image already exists at the destination: {path.name}"
            )


def same_stem_media(names: Sequence[Path], audio: Path) -> bool:
    """Whether another known audio pathname could own this track's companion."""

    stem_key = os.path.normcase(audio.stem)
    return any(
        candidate != audio
        and os.path.normcase(candidate.stem) == stem_key
        and is_audio_name(candidate)
        for candidate in names
    )


def apply_path_hold(source: Path, target: Path) -> str | None:
    """Keep metadata writes from detaching a possible track or folder companion."""
    return companion_path_check(source, target)[0]


def companion_path_check(source: Path, target: Path) -> tuple[str | None, bool]:
    """Return the hold and whether a possible companion needs explicit review."""
    if str(source) == str(target):
        return None, False
    try:
        siblings = folder_paths(source.parent)
    except CompanionFileError:
        return "Could not check for companion files. Use Rename to review the path change.", False
    if has_possible_companions(source, siblings, folder_may_change=source.parent != target.parent):
        return COMPANION_PATH_HOLD, True
    return None, False


def has_possible_companions(
    source: Path, siblings: Sequence[Path], *, folder_may_change: bool
) -> bool:
    stem = os.path.normcase(source.stem)
    return any(
        folder_may_change
        if is_album_companion(path)
        else (
            path.suffix.casefold() in TRACK_COMPANION_SUFFIXES
            and os.path.normcase(path.stem) == stem
        )
        for path in siblings
    )


def matching_companion_plan(
    target: Path,
    moves: Sequence[CompanionMove],
    confirmed: ConfirmedCompanionMoves,
    *,
    retains_album_companions: bool,
    matching_pictures: Sequence[MatchingPicture] = (),
) -> ConfirmedCompanionPlan | None:
    choices = confirmed.get(str(target), ())
    if not matching_pictures and any(plan.matching_pictures for plan in choices):
        # The source can disappear after Full Auto confirms the batch. A plain audio
        # move then has no companion to trigger the usual path hold.
        raise CompanionReviewRequired(target, tuple(moves))
    current = tuple(move.document() for move in moves)
    return next(
        (
            planned
            for planned in choices
            if current == planned.companions
            and tuple(matching_pictures) == planned.matching_pictures
            and retains_album_companions == planned.retains_album_companions
        ),
        None,
    )


def track_companions(audio: Path, siblings: Sequence[Path]) -> tuple[PathIdentity, ...]:
    """Read remaining same-stem lyrics and images that belong to one audio pathname."""

    stem_key = os.path.normcase(audio.stem)
    candidates = tuple(
        path
        for path in siblings
        if os.path.normcase(path.stem) == stem_key
        and path.suffix.casefold() in TRACK_COMPANION_SUFFIXES
        and not is_album_companion(path)
    )
    if not candidates or same_stem_media(siblings, audio):
        return ()
    try:
        return tuple(capture_file_identity(path) for path in candidates)
    except (OSError, MetadataMutationError, ValueError) as exc:
        raise CompanionFileError("A matching companion could not be verified.") from exc


def track_companion_moves(
    source: Path,
    target: Path,
    source_siblings: Sequence[Path],
    target_siblings: Sequence[Path],
) -> tuple[CompanionMove, ...]:
    """Plan unambiguous same-stem companions without replacing an existing name."""

    if os.path.normcase(str(source.with_suffix(""))) == os.path.normcase(
        str(target.with_suffix(""))
    ):
        return ()
    identities = track_companions(source, source_siblings)
    if identities and same_stem_media(target_siblings, target):
        raise CompanionFileError("Another audio file uses the proposed companion names.")
    companions = tuple(
        CompanionMove(item, target.with_suffix(item.path.suffix)) for item in identities
    )
    for item in companions:
        if path_present(item.target_path):
            raise CompanionFileError(
                f"A companion destination appeared or already exists: {item.target_path}"
            )
    return companions


def apply_companion_moves(
    source: Path,
    target: Path,
    *,
    allow_folder_companions: bool,
    allow_intake_album: bool = False,
    predecessor_paths: Collection[Path] = (),
    copy_values: ManagedID3Values | None = None,
    matching_pictures: list[MatchingPicture] | None = None,
    intake_folders: Sequence[str],
) -> tuple[tuple[CompanionMove, ...], bool]:
    """Plan the companions a reviewed single audio path change would carry."""

    if os.path.normcase(str(source)) == os.path.normcase(str(target)):
        return (), False
    source_siblings = folder_paths(source.parent)
    target_siblings = (
        source_siblings if source.parent == target.parent else folder_paths(target.parent)
    )
    moves = track_companion_moves(source, target, source_siblings, target_siblings)
    retains_album_companions = False
    if source.parent != target.parent and any(is_album_companion(path) for path in source_siblings):
        manual_lane = is_manual_lane(source.parent, intake_folders)
        remaining_audio = {
            path
            for path in source_siblings
            if is_audio_name(path) and path not in predecessor_paths
        }
        if source not in remaining_audio:
            raise CompanionFileError("The audio source left the folder during companion planning.")
        if remaining_audio == {source}:
            if not allow_folder_companions or (
                manual_lane and not (allow_intake_album and intake_cover_only(source_siblings))
            ):
                raise CompanionFileError(SHARED_FOLDER_HOLD)
            moves += album_companion_moves(
                source_siblings, target_siblings, target.parent, matching_pictures=matching_pictures
            )
        else:
            retains_album_companions = True
            if copy_values is not None and not manual_lane:
                moves += album_copy_moves(
                    source_siblings, target_siblings, target.parent, {source: copy_values}
                )
    if moves and any(
        path.with_suffix("") == target.with_suffix("")
        and path.suffix.casefold() in TRACK_COMPANION_SUFFIXES
        and not is_album_companion(path)
        for path in target_siblings
    ):
        raise CompanionFileError("The destination already has a track companion.")
    if not any(not move.shared_folder for move in moves) and has_possible_companions(
        source, source_siblings, folder_may_change=False
    ):
        raise CompanionFileError(COMPANION_PATH_HOLD)
    return moves, retains_album_companions


def album_image_roles(paths: Sequence[Path]) -> set[str]:
    """Names already taken by images in the destination, regardless of format."""
    return {path.stem.casefold() for path in paths if path.suffix.casefold() in PLEX_IMAGE_SUFFIXES}


def _matching_picture(
    source: Path, source_paths: Sequence[Path], target_paths: Sequence[Path]
) -> MatchingPicture | None:
    """A single destination may satisfy a single source of this role, without a write."""
    role = source.stem.casefold()

    def pictures(paths: Sequence[Path]) -> list[Path]:
        return [
            path
            for path in paths
            if path.suffix.casefold() in PLEX_IMAGE_SUFFIXES and path.stem.casefold() == role
        ]

    targets = pictures(target_paths)
    if len(targets) != 1 or pictures(source_paths) != [source]:
        return None
    try:
        return MatchingPicture(_identity(source), _identity(targets[0]))
    except (OSError, MetadataMutationError, ValueError):
        return None


def require_matching_pictures(pictures: Sequence[MatchingPicture]) -> None:
    """Check the confirmed identities and unique roles again before the audio moves."""
    if not pictures:
        return
    sources = folder_paths(pictures[0].source.path.parent)
    targets = folder_paths(pictures[0].destination.path.parent)
    for picture in pictures:
        if _matching_picture(picture.source.path, sources, targets) != picture:
            raise CompanionFileError("The album pictures changed after preview.")


def album_companion_moves(
    source_paths: Sequence[Path],
    target_paths: Sequence[Path],
    target_folder: Path,
    *,
    copy: bool = False,
    matching_pictures: list[MatchingPicture] | None = None,
) -> tuple[CompanionMove, ...]:
    """Bind folder images. A caller can separately bind identical pairs left in place."""

    names_in_use = album_image_roles(target_paths)
    moves: list[CompanionMove] = []
    matches: list[MatchingPicture] = []
    for path in source_paths:
        if not is_album_companion(path):
            continue
        if path.stem.casefold() in names_in_use:
            if not copy and matching_pictures is not None:
                match = _matching_picture(path, source_paths, target_paths)
                if match is not None:
                    matches.append(match)
                    continue
            for move in moves:
                other = move.source.path
                if other.stem.casefold() == path.stem.casefold() and other.parent == path.parent:
                    raise CompanionFileError(
                        f"{path.parent.name} has both {other.name} and {path.name}. "
                        "Move one picture out of the folder before trying again.",
                        conflict=ImageConflict("two_covers_same_role", path.stem),
                    )
            raise CompanionFileError(
                occupied_image_message(path.stem),
                conflict=ImageConflict("destination_taken", path.stem),
            )
        names_in_use.add(path.stem.casefold())
        try:
            source = _identity(path)
        except (OSError, MetadataMutationError, ValueError) as exc:
            raise CompanionFileError("A matching folder image could not be verified.") from exc
        moves.append(
            CompanionMove(source, target_folder / path.name, shared_folder=True, copy=copy)
        )
    if matching_pictures is not None:
        matching_pictures.extend(matches)
    return tuple(moves)


def require_album_destination_roles(moves: Sequence[CompanionMove], target_folder: Path) -> None:
    """A late image of the same role must never coexist with the newly published one."""

    roles = {
        move.target_path.stem.casefold(): move.target_path for move in moves if move.shared_folder
    }
    if roles and any(
        path.suffix.casefold() in PLEX_IMAGE_SUFFIXES
        and (expected := roles.get(path.stem.casefold())) is not None
        and path != expected
        for path in folder_paths(target_folder)
    ):
        raise CompanionFileError("A folder companion destination role is occupied.")


def folder_paths(folder: Path) -> tuple[Path, ...]:
    """List immediate entries in deterministic order, without following their links."""

    try:
        _assert_no_reparse_components(folder)
        with os.scandir(folder) as entries:
            paths = tuple(sorted((Path(item.path) for item in entries), key=str))
    except FileNotFoundError:
        paths = ()
    except (OSError, MetadataMutationError) as exc:
        raise CompanionFileError("The companion folder could not be listed.") from exc
    return as_planned(folder, paths)


def path_present(path: Path) -> bool:
    """Reject even a dangling link that occupies an otherwise unoccupied name."""

    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True
