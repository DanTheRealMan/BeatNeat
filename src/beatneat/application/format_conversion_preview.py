"""Read-only destination, audio and companion planning for format conversion."""

from __future__ import annotations

import os
import unicodedata
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Final, Literal

from mutagen import MutagenError

from beatneat.application.companion_files import (
    CompanionFileError,
    album_companion_moves,
    album_image_identity,
    folder_paths,
    is_audio_name,
    is_copyable_album_image,
    one_album,
    path_present,
    require_album_copy_destination,
    track_companion_moves,
)
from beatneat.application.intake_inbox import is_manual_lane
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
    capture_file_identity,
    checked_source_status,
)
from beatneat.application.mutation_plan import CompanionMove, PathIdentity
from beatneat.application.recovery_capacity import (
    RecoveryCapacityAssessment,
    RecoveryCapacityError,
)
from beatneat.audio.lossless_codec import (
    LosslessCodecError,
    LosslessDecodeError,
    read_wav_info_tags,
)
from beatneat.audio.media import inspect_media
from beatneat.audio.wavpack_media import wavpack_path_change_refusal
from beatneat.db.inventory_scope import normalize_path
from beatneat.domain.chapters import NO_CHAPTERS, ChapterPreview
from beatneat.domain.format_conversion import (
    DAMAGED_SONG,
    ConversionAudioPlan,
    ConversionOptions,
    ConversionPlanningError,
    ConversionSourceAudio,
    ConversionTarget,
    conversion_error,
    plan_conversion_audio,
)
from beatneat.domain.naming import sanitize_windows_segment, windows_segment_is_safe
from beatneat.domain.path_limits import path_limit_violations
from beatneat.filesystem.file_identity import require_conversion_access


def _write_problem(folder: Path) -> str:
    # A mirror or export can start several levels below an existing folder.
    place = folder
    try:
        while True:
            try:
                place.stat()
                break
            except FileNotFoundError:
                if place.parent == place:
                    raise
                place = place.parent
        require_conversion_access(place)
    except OSError:
        return (
            f"BeatNeat may not write in '{place.name or place.anchor}'. "
            "Check folder permissions or choose another place."
        )
    return ""


class ConversionLocation(StrEnum):
    BESIDE = "beside"
    MIRROR_TREE = "mirror_tree"
    REPLACE = "replace"
    EXPORT_ONLY = "export_only"


@dataclass(frozen=True, slots=True)
class ConversionPlacement:
    location: ConversionLocation = ConversionLocation.BESIDE
    output_root: Path | None = None
    export_by_album: bool = False
    recovery_root: Path | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.location, ConversionLocation):
            raise ConversionPlanningError("Choose a conversion location.")
        uses_output = self.location in {
            ConversionLocation.MIRROR_TREE,
            ConversionLocation.EXPORT_ONLY,
        }
        if uses_output != (self.output_root is not None):
            raise ConversionPlanningError("Mirror and Export require an output folder.")
        if self.output_root is not None:
            _require_absolute(self.output_root)
        if self.recovery_root is not None:
            _require_absolute(self.recovery_root)
            if self.location is not ConversionLocation.REPLACE:
                raise ConversionPlanningError("Choose a recovery folder for Replace.")
        if self.export_by_album and self.location is not ConversionLocation.EXPORT_ONLY:
            raise ConversionPlanningError("Only Export can group tracks by artist and album.")


@dataclass(frozen=True, slots=True)
class ConversionCandidate:
    """A scope row before file reads. The library root preserves the mirror's relative layout."""

    path: Path
    library_root: Path | None = None
    album_artist: str | None = None
    artist: str | None = None
    album: str | None = None


SAME_TARGET: Final = "Another selected track uses this path."


@dataclass(frozen=True, slots=True)
class TagNotes:
    unmapped: tuple[str, ...] = ()
    loudness: str | None = None
    names: tuple[str, ...] = ()
    chapters: ChapterPreview = NO_CHAPTERS


type InspectTags = Callable[[Path, ConversionAudioPlan], TagNotes]


type ConversionPreviewStatus = Literal[
    "ready",
    "collision",
    "unsupported",
    "unreadable",
    "companions_blocked",
    "recovery_blocked",
    "already",
]


@dataclass(frozen=True, slots=True)
class ConversionPreviewItem:
    source: Path
    target: Path | None
    status: ConversionPreviewStatus
    reason: str | None = None
    source_identity: PathIdentity | None = None
    audio: ConversionAudioPlan | None = None
    lyrics_copies: tuple[CompanionMove, ...] = ()
    enter_library: bool = True
    retire_source: bool = False
    same_path_replacement: bool = False
    notice: str | None = None
    tags_to_copy: tuple[str, ...] = ()
    unmapped_fields: tuple[str, ...] = ()
    loudness: str | None = None
    chapters: ChapterPreview = NO_CHAPTERS


@dataclass(frozen=True, slots=True)
class ConversionAlbumCopies:
    """One set of shared companions, bound once for every track using an album folder."""

    sources: tuple[Path, ...]
    moves: tuple[CompanionMove, ...]


@dataclass(frozen=True, slots=True)
class ConversionPreview:
    items: tuple[ConversionPreviewItem, ...]
    album_copies: tuple[ConversionAlbumCopies, ...]
    recovery_assessment: RecoveryCapacityAssessment | None


def preview_format_conversion(
    candidates: Iterable[ConversionCandidate],
    audio: ConversionOptions,
    placement: ConversionPlacement,
    *,
    probe: Callable[[Path], ConversionSourceAudio],
    assess_recovery: Callable[[Path, int, int], RecoveryCapacityAssessment] | None = None,
    max_path_length: int | None = None,
    inspect_tags: InspectTags | None = None,
    already: Callable[[Path, ConversionAudioPlan], bool] | None = None,
    leave_headroom: Callable[[Path, ConversionAudioPlan], ConversionAudioPlan] | None = None,
    intake_folders: Sequence[str],
) -> ConversionPreview:
    """Inspect a counted scope without creating directories, staging files or write authority."""

    if not isinstance(audio.target, ConversionTarget):
        raise ConversionPlanningError("Choose a supported conversion format.")
    ready_targets: set[str] = set()
    seen_sources: set[str] = set()
    items = [
        _preview_item(
            candidate,
            audio,
            placement,
            ready_targets,
            seen_sources,
            probe,
            max_path_length,
            inspect_tags,
            already,
            leave_headroom,
        )
        for candidate in candidates
    ]
    album_copies = plan_companions(items, ready_targets, {}, intake_folders)
    recovery = None
    if placement.location is ConversionLocation.REPLACE:
        recovery, reason = _recovery_for_replacements(
            items, placement.recovery_root, assess_recovery
        )
        if reason is not None:
            items = [
                replace(item, status="recovery_blocked", reason=reason)
                if item.status == "ready"
                else item
                for item in items
            ]
    return ConversionPreview(tuple(items), album_copies, recovery)


def _require_absolute(path: Path) -> None:
    if not path.is_absolute() or ".." in path.parts:
        raise ConversionPlanningError(
            "Choose an absolute folder or file path without parent steps."
        )


def _key(path: Path) -> str:
    return normalize_path(unicodedata.normalize("NFC", os.fspath(path)))


def _target_for(
    candidate: ConversionCandidate, suffix: str, placement: ConversionPlacement
) -> Path:
    _require_absolute(candidate.path)
    if not is_audio_name(candidate.path):
        raise ConversionPlanningError("The source does not have a recognized audio filename.")
    name = candidate.path.with_suffix(suffix).name
    if not windows_segment_is_safe(name, file_name=True):
        raise ConversionPlanningError(
            "The proposed filename cannot be used on a music library drive."
        )
    root = placement.output_root
    if root is None:
        return candidate.path.with_name(name)
    if placement.location is ConversionLocation.MIRROR_TREE:
        library_root = candidate.library_root
        if library_root is None:
            raise ConversionPlanningError("The source's library folder is required for a mirror.")
        _require_absolute(library_root)
        try:
            relative = candidate.path.parent.relative_to(library_root)
        except ValueError as exc:
            raise ConversionPlanningError(
                "The source is outside its selected library folder."
            ) from exc
        if not all(windows_segment_is_safe(part, file_name=False) for part in relative.parts):
            raise ConversionPlanningError("A source folder name cannot be used in the mirror.")
        return root / relative / name
    if placement.export_by_album:
        artist = sanitize_windows_segment(
            candidate.album_artist or candidate.artist or "Unknown Artist"
        )
        album = sanitize_windows_segment(candidate.album or "Unknown Album")
        return root / artist / album / name
    return root / name


@dataclass(frozen=True, slots=True)
class PlacedSong:
    """Where one song goes. ``status`` is None when it can't go there: ``item`` says why."""

    item: ConversionPreviewItem
    status: os.stat_result | None = None


def place_song(
    candidate: ConversionCandidate,
    suffix: str,
    placement: ConversionPlacement,
    ready_targets: Collection[str],
    seen_sources: set[str],
    max_path_length: int | None,
) -> PlacedSong:
    """Choose the target of a song that becomes a file with ``suffix``, and look what is in the
    way there. The audio is not read."""

    source = candidate.path
    if (
        placement.location is ConversionLocation.BESIDE
        and source.suffix.casefold() == suffix
        and source.is_absolute()
        and ".." not in source.parts
        and windows_segment_is_safe(source.name, file_name=True)
    ):
        return PlacedSong(
            ConversionPreviewItem(
                source, source, "collision", reason="The destination is the source file."
            )
        )
    base = ConversionPreviewItem(
        source,
        None,
        "unsupported",
        enter_library=placement.location is not ConversionLocation.EXPORT_ONLY,
        retire_source=placement.location is ConversionLocation.REPLACE,
    )
    source_status = None
    try:
        if (
            placement.export_by_album
            and not (candidate.album and (candidate.album_artist or candidate.artist))
            and is_audio_name(source)
        ):
            _require_absolute(source)
            source_status = checked_source_status(source)
            metadata = inspect_media(source).metadata
            wav_info = (
                read_wav_info_tags(source) if source.suffix.casefold() in {".wav", ".wave"} else {}
            )
            candidate = replace(
                candidate,
                album_artist=metadata.album_artist or candidate.album_artist,
                artist="; ".join(metadata.artists) or wav_info.get("IART") or candidate.artist,
                album=metadata.album or wav_info.get("IPRD") or candidate.album,
            )
        target = _target_for(candidate, suffix, placement)
    except ValueError as exc:
        return PlacedSong(replace(base, reason=conversion_error(exc)))
    except (MetadataMutationError, MutagenError, OSError) as exc:
        return PlacedSong(replace(base, status="unreadable", reason=conversion_error(exc)))
    source_key, target_key = _key(source), _key(target)
    same_path = source_key == target_key
    same_path_replacement = same_path and base.retire_source
    if same_path_replacement:
        target = source
    base = replace(
        base,
        target=target,
        same_path_replacement=same_path_replacement,
        notice=(
            "Replaces this file in place. The original is kept in recovery and can be restored."
            if same_path_replacement
            else None
        ),
    )
    if same_path and not same_path_replacement:
        return PlacedSong(
            replace(base, status="collision", reason="The destination is the source file.")
        )
    if source_key in seen_sources or target_key in ready_targets:
        return PlacedSong(replace(base, status="collision", reason=SAME_TARGET))
    seen_sources.add(source_key)
    violations = path_limit_violations(
        target, role="conversion destination", max_path=max_path_length
    )
    if violations:
        return PlacedSong(replace(base, reason=violations[0].summary()))
    try:
        _assert_no_reparse_components(target.parent)
        if not same_path_replacement and path_present(target):
            return PlacedSong(
                replace(base, status="collision", reason="The destination already exists.")
            )
        if problem := _write_problem(target.parent):
            return PlacedSong(replace(base, status="unreadable", reason=problem))
        before = source_status if source_status is not None else checked_source_status(source)
        if (refusal := wavpack_path_change_refusal(source)) is not None:
            return PlacedSong(replace(base, reason=refusal))
    except (LosslessCodecError, MetadataMutationError, MutagenError, OSError, ValueError) as exc:
        return PlacedSong(replace(base, status="unreadable", reason=str(exc)))
    return PlacedSong(base, before)


def changed_since(source: Path, before: os.stat_result, identity: PathIdentity) -> bool:
    """Whether a song is another file than when its preview began."""

    after = checked_source_status(source)
    known = (identity.size_bytes, identity.modified_time_ns)
    return (
        not os.path.samestat(before, after)
        or before.st_ctime_ns != after.st_ctime_ns
        or (before.st_size, before.st_mtime_ns) != known
        or (after.st_size, after.st_mtime_ns) != known
    )


def _preview_item(
    candidate: ConversionCandidate,
    audio: ConversionOptions,
    placement: ConversionPlacement,
    ready_targets: set[str],
    seen_sources: set[str],
    probe: Callable[[Path], ConversionSourceAudio],
    max_path_length: int | None,
    inspect_tags: InspectTags | None,
    already: Callable[[Path, ConversionAudioPlan], bool] | None,
    leave_headroom: Callable[[Path, ConversionAudioPlan], ConversionAudioPlan] | None,
) -> ConversionPreviewItem:
    source = candidate.path
    placed = place_song(
        candidate, audio.target.suffix, placement, ready_targets, seen_sources, max_path_length
    )
    base = placed.item
    if placed.status is None or base.target is None:
        return base
    try:
        audio_plan = plan_conversion_audio(probe(source), audio)
        if already and already(source, audio_plan):
            name = {ConversionTarget.OPUS: "Opus", ConversionTarget.OGG_VORBIS: "Ogg Vorbis"}.get(
                audio.target, audio.target.value.upper()
            )
            return replace(base, status="already", reason=f"Already {name}")
        if leave_headroom is not None:
            audio_plan = leave_headroom(source, audio_plan)
        tags = TagNotes() if inspect_tags is None else inspect_tags(source, audio_plan)
        if tags.chapters.reason:
            return replace(base, status="unsupported", reason=tags.chapters.reason)
        identity = capture_file_identity(source)
        if changed_since(source, placed.status, identity):
            return replace(base, status="unreadable", reason="The audio changed during preview.")
    except LosslessDecodeError:
        return replace(base, status="unreadable", reason=DAMAGED_SONG)
    except ConversionPlanningError as exc:
        return replace(base, reason=conversion_error(exc))
    except (LosslessCodecError, MetadataMutationError, MutagenError, OSError, ValueError) as exc:
        return replace(base, status="unreadable", reason=conversion_error(exc))
    ready_targets.add(_key(base.target))
    return replace(
        base,
        status="ready",
        source_identity=identity,
        audio=audio_plan,
        tags_to_copy=tags.names,
        unmapped_fields=tags.unmapped,
        loudness=tags.loudness,
        chapters=tags.chapters,
    )


def plan_companions(
    items: list[ConversionPreviewItem],
    claimed: set[str],
    source_folders: dict[Path, set[Path]],
    intake_folders: Sequence[str],
) -> tuple[ConversionAlbumCopies, ...]:
    """Plan the lyrics and album images that go along to another folder.

    ``claimed`` (every planned target) and ``source_folders`` (by target folder) grow, so that a
    long check can plan one folder after the other."""

    groups: dict[tuple[Path, Path], list[int]] = {}
    for index, item in enumerate(items):
        if item.status != "ready" or item.target is None:
            continue
        if _key(item.source.parent) == _key(item.target.parent):
            continue
        source_folder, target_folder = item.source.parent, item.target.parent
        groups.setdefault((source_folder, target_folder), []).append(index)
        source_folders.setdefault(target_folder, set()).add(source_folder)

    copies: list[ConversionAlbumCopies] = []
    for (source_folder, target_folder), indexes in groups.items():
        try:
            siblings = folder_paths(source_folder)
            targets = folder_paths(target_folder)
            sibling_keys = {_key(path) for path in siblings}
            if any(_key(items[index].source) not in sibling_keys for index in indexes):
                raise CompanionFileError("An audio source left its folder during preview.")
            images = tuple(path for path in siblings if is_copyable_album_image(path))
            album_moves = _album_copies(
                images,
                siblings,
                targets,
                target_folder,
                source_folders[target_folder],
                intake_folders,
            )
            lyrics_by_index = {
                index: _lyrics_copies(items[index], siblings, targets) for index in indexes
            }
            all_moves = (
                *album_moves,
                *(move for moves in lyrics_by_index.values() for move in moves),
            )
            group_keys = {_key(move.target_path) for move in all_moves}
            if len(group_keys) != len(all_moves) or group_keys & claimed:
                raise CompanionFileError("Another conversion uses a planned companion destination.")
        except (CompanionFileError, MetadataMutationError, OSError, ValueError) as exc:
            for index in indexes:
                items[index] = replace(
                    items[index], status="companions_blocked", reason=conversion_error(exc)
                )
            continue
        claimed.update(group_keys)
        for index, track_moves in lyrics_by_index.items():
            items[index] = replace(items[index], lyrics_copies=track_moves)
        if album_moves:
            copies.append(
                ConversionAlbumCopies(tuple(items[i].source for i in indexes), album_moves)
            )
    return tuple(copies)


def _album_copies(
    images: tuple[Path, ...],
    siblings: tuple[Path, ...],
    targets: tuple[Path, ...],
    target_folder: Path,
    planned_source_folders: set[Path],
    intake_folders: Sequence[str],
) -> tuple[CompanionMove, ...]:
    if not images:
        return ()
    if len(planned_source_folders) != 1 or is_manual_lane(images[0].parent, intake_folders):
        raise CompanionFileError("The shared album images cannot be assigned to one album folder.")
    source_audio = tuple(path for path in siblings if is_audio_name(path))
    destination_audio = tuple(path for path in targets if is_audio_name(path))
    album_audio = (*source_audio, *destination_audio)
    if len(album_audio) != 1 and not one_album(
        [album_image_identity(path) for path in album_audio]
    ):
        raise CompanionFileError("The source and destination do not prove one shared album.")
    require_album_copy_destination(target_folder, target_paths=targets)
    return album_companion_moves(images, targets, target_folder, copy=True)


def _lyrics_copies(
    item: ConversionPreviewItem, siblings: tuple[Path, ...], targets: tuple[Path, ...]
) -> tuple[CompanionMove, ...]:
    lyrics = tuple(path for path in siblings if path.suffix.casefold() == ".lrc")
    if not any(_key(path.with_suffix("")) == _key(item.source.with_suffix("")) for path in lyrics):
        return ()
    if item.target is None:
        raise CompanionFileError("Choose a destination before planning companion lyrics.")
    relevant_siblings = (*lyrics, *(path for path in siblings if is_audio_name(path)))
    moves = track_companion_moves(item.source, item.target, relevant_siblings, targets)
    if not moves:
        raise CompanionFileError("More than one audio file could own the companion lyrics.")
    return tuple(replace(move, copy=True) for move in moves)


def _recovery_for_replacements(
    items: list[ConversionPreviewItem],
    root: Path | None,
    assess: Callable[[Path, int, int], RecoveryCapacityAssessment] | None,
) -> tuple[RecoveryCapacityAssessment | None, str | None]:
    sources = [
        item.source_identity
        for item in items
        if item.status == "ready" and item.source_identity is not None
    ]
    if not sources:
        return None, None
    if root is None or assess is None:
        return None, "Choose managed recovery and check its available space before replacing files."
    try:
        _assert_no_reparse_components(root)
        needed_bytes = sum(source.size_bytes for source in sources)
        assessment = assess(root, len(sources), needed_bytes)
    except (OSError, MetadataMutationError, RecoveryCapacityError) as exc:
        return None, conversion_error(exc)
    if assessment.planned_file_count != len(sources) or assessment.planned_bytes != needed_bytes:
        return assessment, "The recovery check did not cover every planned original."
    return assessment, None if assessment.allowed else assessment.message
