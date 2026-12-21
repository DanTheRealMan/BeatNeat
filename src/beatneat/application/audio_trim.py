"""What trimming a song's start and end does, checked before anything is written (0.9.1).

:func:`preview_item` takes one :class:`~beatneat.domain.audio_trim.TrimRequest` and answers in plain
words: what goes at each end, the new length, which tags are removed because they measured the
whole old audio, how much space the copy needs, or why the file is refused. It reads the file, its
folder and nothing else; nothing is written.

A request is bound to the file it was made for: another size or modification time is refused. The
preview then takes the SHA-256, which the confirmation and every later step hold on to.

The change itself runs through the lossless repairs' journaled transaction
(``automation/audio_trim_operations``): the same backup, staging, proof, promotion and Undo.
:func:`stage_trim` is the part of it that makes and proves the new file.
"""

from __future__ import annotations

import shutil
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from beatneat.application.companion_files import CompanionFileError, folder_paths
from beatneat.application.cue_sheets import CueSheetPlan
from beatneat.application.metadata_mutation import MetadataMutationError, capture_source_identity
from beatneat.audio.audio_trim import AudioTrimError, TrimPlan, plan_trim, write_trimmed
from beatneat.audio.trim_tags import last_lyric_time
from beatneat.domain.audio_trim import TrimReason, TrimRequest

KIND: Final = "edge_trim"
REASON_WORDS: Final[dict[TrimReason, str]] = {
    "silence": "silence",
    "previous_song": "maybe the previous song",
    "next_song": "maybe the next song",
}
_MAX_SIDECAR_BYTES: Final = 1024 * 1024
# Room beside the song for the staged copy, besides its size.
_SPARE_BYTES: Final = 16 * 1024 * 1024


@dataclass(slots=True)
class FolderNotes:
    """The lyric files and cue sheets of each folder, read once per preview."""

    _folders: dict[Path, tuple[Path, ...]] = field(default_factory=dict)
    _cues: CueSheetPlan = field(default_factory=CueSheetPlan)

    def timed_sidecar(self, song: Path, *, cuts_start: bool, kept_seconds: float) -> str | None:
        """Why a file beside ``song`` would hold wrong times after the cut, else None."""

        folder = song.parent
        if folder not in self._folders:
            try:
                self._folders[folder] = folder_paths(folder)
            except CompanionFileError:
                return "The folder could not be checked for lyrics and cue sheets."
        found = self._folders[folder]
        if (match := self._cues.match(song, siblings=found)) is not None:
            if match.kind == "names":
                return (
                    f"The cue sheet {match.sheet} gives times in this file; after the cut they "
                    "would point to the wrong moment."
                )
            return f"The cue sheet {match.sheet} could not be read. It may give times in this file."
        for path in found:
            if path.stem.casefold() not in {song.stem.casefold(), song.name.casefold()}:
                continue
            if path.suffix.casefold() == ".cue":
                return f"The cue sheet {path.name} belongs to this song and gives times in it."
            if path.suffix.casefold() != ".lrc":
                continue
            latest = last_lyric_time(_text(path))
            if latest is not None and (cuts_start or latest > kept_seconds):
                return (
                    f"The lyrics file {path.name} gives each line a time; after the cut they "
                    "would point to the wrong moment."
                )
        return None


def _text(path: Path) -> str:
    with path.open("rb") as stream:
        raw = stream.read(_MAX_SIDECAR_BYTES)
    with suppress(UnicodeDecodeError):
        return raw.decode("utf-16" if raw[:2] in {b"\xff\xfe", b"\xfe\xff"} else "utf-8-sig")
    return raw.decode("cp1252", "replace")


def preview_item(
    request: TrimRequest,
    path: Path,
    folders: FolderNotes,
    *,
    keep_artist_list_version: bool = False,
) -> dict[str, Any]:
    """One request's answer: ``ready`` with the plan, ``not_needed`` or ``refused``."""

    item: dict[str, Any] = {"path": str(path), "kind": KIND}
    if not request.cuts_start and not request.cuts_end:
        return {**item, "status": "not_needed", "reason": "nothing_to_trim"}
    try:
        if not path.is_file():
            return _refused(
                item,
                "unreadable",
                "The file is not at its place now. Scan its folder, then look for the cut again.",
            )
        identity = capture_source_identity(path)
    except (MetadataMutationError, OSError, ValueError) as error:
        return _refused(item, "unreadable", f"The file cannot be read: {str(error)[:200]}")
    item.update(
        size_bytes=identity.size_bytes,
        modified_time_ns=identity.modified_time_ns,
        sha256=identity.sha256_hex,
    )
    if (identity.size_bytes, identity.modified_time_ns) != (
        request.size_bytes,
        request.modified_time_ns,
    ):
        return _refused(
            item,
            "changed_since_plan",
            "The file changed since the cut was planned. Look for the cut again.",
        )
    seconds = request.kept_samples / request.sample_rate
    try:
        plan = plan_trim(path, request, keep_artist_list_version=keep_artist_list_version)
        beside = folders.timed_sidecar(path, cuts_start=request.cuts_start, kept_seconds=seconds)
        free = shutil.disk_usage(path.parent).free
    except AudioTrimError as error:
        return {**_refused(item, error.code, str(error)), **error.details}
    except (OSError, ValueError) as error:
        return _refused(item, "unreadable", f"The file cannot be read: {str(error)[:200]}")
    except Exception as error:  # one odd file never ends the preview of the others
        return _refused(
            item,
            "unreadable",
            f"The file could not be checked ({type(error).__name__}): {error}"[:300],
        )
    if beside is not None:
        return _refused(item, "timed_sidecar", beside)
    needed = max(plan.estimated_bytes, identity.size_bytes) + _SPARE_BYTES
    if free < needed:
        return _refused(
            item,
            "no_space",
            f"The drive needs {needed / 1_000_000:.0f} MB free for the new copy and has "
            f"{free / 1_000_000:.0f} MB.",
        )
    return {
        **item,
        "status": "ready",
        "action": "trim",
        "message": summary(request),
        "removed": _removed(request),
        "length_before_seconds": round(request.total_samples / request.sample_rate, 3),
        "length_after_seconds": round(seconds, 3),
        "staging_bytes": needed,
        "header_ignored": _header_ignored(plan),
        "plan": {"request": request.document(), **plan.document()},
    }


def _refused(item: Mapping[str, Any], code: str, message: str) -> dict[str, Any]:
    return {**item, "status": "refused", "reason": code, "error": message}


def _removed(request: TrimRequest) -> dict[str, Any]:
    rate = request.sample_rate
    return {
        "start_seconds": round(request.keep_from / rate, 3),
        "start_reason": request.start_reason,
        "end_seconds": round((request.total_samples - request.keep_to) / rate, 3),
        "end_reason": request.end_reason,
    }


def _clock(seconds: float) -> str:
    tenths = round(seconds * 10)
    return f"{tenths // 600}:{tenths % 600 // 10:02d}.{tenths % 10}"


def cut_words(request: TrimRequest) -> str:
    """What goes, for a sentence: ``12.3 s at the start (maybe the previous song)``."""

    rate = request.sample_rate
    parts = [
        f"{samples / rate:.2f} s at the {place} ({REASON_WORDS[reason]})"
        for samples, place, reason in (
            (request.keep_from, "start", request.start_reason),
            (request.total_samples - request.keep_to, "end", request.end_reason),
        )
        if samples and reason is not None
    ]
    return " and ".join(parts)


def summary(request: TrimRequest) -> str:
    before = _clock(request.total_samples / request.sample_rate)
    after = _clock(request.kept_samples / request.sample_rate)
    return f"Removes {cut_words(request)}. The song goes from {before} to {after}."


def done_message(plan: object) -> str:
    """What a finished trim's journal entry says, from the plan its STARTED event holds."""

    request = TrimRequest.from_document(plan["request"] if isinstance(plan, Mapping) else None)
    return f"Removed {cut_words(request)}. The original is in recovery."


def _header_ignored(plan: TrimPlan) -> dict[str, Any] | None:
    """How far off a player is that ignores an MP3's gapless header, in milliseconds."""

    ignored = plan.method.get("header_ignored")
    if not isinstance(ignored, dict):
        return None

    def milliseconds(samples: int) -> float:
        return round(samples * 1000 / plan.sample_rate, 1)

    early = max(0, ignored["early_samples"] - ignored["early_samples_before"])
    silent = milliseconds(ignored["header_samples"] + ignored["silent_samples"])
    old = milliseconds(early)
    late = milliseconds(ignored["late_samples"])
    return {
        "silence_before_ms": silent,
        "old_audio_before_ms": old,
        "old_audio_after_ms": late,
        "message": (
            "Players that support gapless playback start and stop exactly at the cut. Others "
            f"play up to {old + silent:.0f} ms more at the start and {late:.0f} ms at the end."
        ),
    }


def stage_trim(
    path: Path,
    staged: Path,
    item: Mapping[str, Any],
    *,
    ffmpeg: str,
    compression_level: int,
    keep_artist_list_version: bool = False,
) -> dict[str, Any]:
    """Make and prove the trimmed copy of one previewed item. Raises ``AudioTrimError``."""

    request = TrimRequest.from_document(item["plan"]["request"])
    if capture_source_identity(path).sha256_hex != item["sha256"]:
        raise AudioTrimError("The file changed after the preview.", code="source_changed")
    if item["plan"].get("keep_artist_list_version", False) is not keep_artist_list_version:
        raise AudioTrimError(
            "The separate artist setting changed. Preview again.", code="source_changed"
        )
    made = write_trimmed(
        path,
        staged,
        request,
        ffmpeg=ffmpeg,
        compression_level=compression_level,
        keep_artist_list_version=keep_artist_list_version,
    )
    if made["plan"] != {key: value for key, value in item["plan"].items() if key != "request"}:
        staged.unlink(missing_ok=True)
        raise AudioTrimError("The file's cut differs from the preview.", code="source_changed")
    return {**made, "removed": _removed(request)}


__all__ = [
    "KIND",
    "REASON_WORDS",
    "FolderNotes",
    "cut_words",
    "done_message",
    "preview_item",
    "stage_trim",
    "summary",
]
