"""Read-only comparison of a Library song and its explicitly selected lyrics.

The caller supplies a current in-scope inventory identity. A comparison is not a
write authorization. A transaction must check both sides again when confirmed.
"""

from __future__ import annotations

import ntpath
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from mutagen import MutagenError

from beatneat.application.companion_files import CompanionFileError, is_audio_name, path_present
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
    capture_source_identity,
)
from beatneat.application.mutation_plan import SourceIdentity
from beatneat.application.plex_nfo_planning import (
    NfoFileSnapshot,
    SidecarReadLimitError,
    read_sidecar_file,
)
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.local_lyrics import LocalLyricTags, local_lyric_tags
from beatneat.domain.local_lyrics import (
    MAX_COMPANION_BYTES,
    LocalLyrics,
    LocalLyricsError,
    decode_companion,
)

type Direction = Literal["export", "import"]
_READ_ERRORS = (OSError, CompanionFileError, MetadataMutationError, MutagenError, ID3WriteError)


@dataclass(frozen=True, slots=True)
class LyricComparison:
    owner: SourceIdentity
    direction: Direction
    tags: LocalLyricTags
    number: int | None
    path: Path
    existing: NfoFileSnapshot | None
    words: LocalLyrics
    reason: str

    @property
    def ready(self) -> bool:
        return not self.reason

    def require_current(self) -> None:
        if not self.ready:
            raise LocalLyricsError(self.reason)
        current = (
            plan_lyric_export(self.owner, self.number)
            if self.direction == "export"
            else plan_lyric_import(self.owner, self.path)
        )
        if self != current:
            raise LocalLyricsError(f"Check the song and {self.path.name} again before copying.")


def _tags(owner: SourceIdentity) -> LocalLyricTags:
    if capture_source_identity(owner.path) != owner:
        raise LocalLyricsError(f"{owner.path.name} changed. Check its lyrics again.")
    tags = local_lyric_tags(owner.path)
    if capture_source_identity(owner.path) != owner:
        raise LocalLyricsError(f"{owner.path.name} changed while its lyrics were read.")
    return tags


def _matching_file(song: Path, path: Path) -> bool:
    """Exclude case collisions and competing owners without opening other files."""
    _assert_no_reparse_components(song.parent)
    present = False
    song_stem = ntpath.normcase(song.stem)
    sidecar_name = ntpath.normcase(path.name)
    with os.scandir(song.parent) as entries:
        for entry in entries:
            candidate = Path(entry.name)
            if (
                entry.name != song.name
                and ntpath.normcase(candidate.stem) == song_stem
                and is_audio_name(candidate)
            ):
                raise LocalLyricsError("Another song uses the same lyrics file name.")
            if ntpath.normcase(entry.name) == sidecar_name:
                if present or entry.name != path.name:
                    raise LocalLyricsError("Check the exact spelling of the lyrics file name.")
                present = True
    if present != path_present(path):
        raise LocalLyricsError("The lyrics file changed while the folder was being checked.")
    return present


def plan_lyric_export(owner: SourceIdentity, number: int | None = None) -> LyricComparison:
    """An occupied destination is a refusal. Never open an adjacent note to check its text."""
    try:
        tags = _tags(owner)
        words = tags.select(number).words
        target = owner.path.with_suffix(words.suffix)
        occupied = _matching_file(owner.path, target)
    except _READ_ERRORS as exc:
        raise LocalLyricsError("The song or its folder could not be checked safely.") from exc
    reason = f"{target.name} already exists. It will stay as it is." if occupied else ""
    return LyricComparison(owner, "export", tags, number, target, None, words, reason)


def _single_file(path: Path) -> os.stat_result:
    _assert_no_reparse_components(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise LocalLyricsError("Choose a regular lyrics file with no links.")
    return info


def plan_lyric_import(owner: SourceIdentity, selected: Path) -> LyricComparison:
    """The caller must supply the exact sibling. Do not search for a likely text file."""
    if selected.suffix.casefold() not in {".lrc", ".txt"} or str(selected) != str(
        owner.path.with_suffix(selected.suffix)
    ):
        raise LocalLyricsError("Choose the matching .lrc or .txt file beside the song.")
    try:
        tags = _tags(owner)
        if not _matching_file(owner.path, selected):
            raise LocalLyricsError(f"{selected.name} is no longer beside the song.")
        before = _single_file(selected)
        proof, data = read_sidecar_file(selected, maximum_bytes=MAX_COMPANION_BYTES)
        after = _single_file(selected)
        if not os.path.samestat(before, after) or (proof.device, proof.inode) != (
            after.st_dev,
            after.st_ino,
        ):
            raise LocalLyricsError(f"{selected.name} changed while it was being read.")
    except SidecarReadLimitError as exc:
        raise LocalLyricsError("Choose a lyrics file with at most 20,000 characters.") from exc
    except _READ_ERRORS as exc:
        raise LocalLyricsError(
            f"Could not safely check {owner.path.name} and {selected.name}."
        ) from exc
    words = decode_companion(selected.suffix, data)
    reason = ""
    if not tags.can_import:
        reason = tags.reason or "The song already has lyrics."
        if any(choice.words == words for choice in tags.choices):
            reason = "The song already has these lyrics."
    return LyricComparison(owner, "import", tags, None, selected, proof, words, reason)
