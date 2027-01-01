"""Take a damaged file's audio from a backup copy, keeping its own tags (0.8.x, part D3).

Example: The Guess Who "American Woman" and "Laughing" under Device Backups decode with
"Header missing" errors, while the copies in both library backups (a backup drive and a NAS
share) decode cleanly to the same length. The library copies carry the tags BeatNeat
wrote since, so replacing the whole file would lose them: only the audio is taken.

* :func:`copy_candidates` finds the copies of a Library file in the folders that mirror its
  Library root (``genre_restore_mirror_roots``, ``domain/genre_restore.mirror_paths``): the copy at
  the same relative path, or else a file of the same format in the mirrored folder whose name has
  the same title (track numbers, case and punctuation left out).
* :func:`build_replacement` builds the new bytes: for an MP3 the Library file's ID3v2 tag, the
  copy's audio (everything between the copy's own ID3v2 tag and its ID3v1/APEv2 trailer) and the
  Library file's trailer; for a FLAC the copy's STREAMINFO, seek table and frames with every other
  metadata block of the Library file (``flac_rebuild.carry_flac_metadata``).

* :func:`same_encoding` proves the usual case: the copy is this very file from before the damage.

Whether a copy is the same recording (the same encoded audio or matching Chromaprint fingerprints,
and not more than a second shorter) and decodes with fewer errors is decided by the caller, which
decodes both. Nothing here writes outside the staging path it is given.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any, Final, Literal

from beatneat.audio.mpeg_header_repair import id3v2_end, trailer_start
from beatneat.domain.genre_restore import MirrorRoot, mirror_paths
from beatneat.media_reads import read_song_bytes

SAME_RECORDING_SECONDS: Final = 1.0
SUPPORTED_SUFFIXES: Final = frozenset({".mp3", ".flac"})
_MAX_FOLDER_ENTRIES: Final = 5_000
_PIECES: Final = 64
_PIECE_BYTES: Final = 48

Match = Literal["same_path", "same_title"]


class BackupAudioError(ValueError):
    """The replacement cannot be built; nothing changed."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class CopyCandidate:
    """One copy of a Library file in a mirror folder."""

    path: Path
    mirror_root: str
    match: Match

    def document(self) -> dict[str, Any]:
        return {"path": str(self.path), "mirror_root": self.mirror_root, "match": self.match}


def title_key(name: str) -> str:
    """A file name's title for matching: no extension, track number, case or punctuation."""

    stem = PureWindowsPath(name).stem.casefold().replace("\u2019", "'")
    stem = "".join(
        character
        for character in unicodedata.normalize("NFKD", stem)
        if not unicodedata.combining(character)
    )
    stem = re.sub(r"^\d+\s*[-.]?\s*", "", stem)
    return re.sub(r"[^a-z0-9]+", " ", stem).strip()


def copy_candidates(library_path: str, roots: Sequence[MirrorRoot]) -> list[CopyCandidate]:
    """The copies of ``library_path`` in the mirror folders, in the roots' order (read-only)."""

    suffix = PureWindowsPath(library_path).suffix.casefold()
    wanted = title_key(PureWindowsPath(library_path).name)
    found: list[CopyCandidate] = []
    seen: set[str] = set()
    for root, mirror in mirror_paths(library_path, roots):
        candidate = Path(mirror)
        try:
            if candidate.is_file():
                key = str(candidate).casefold()
                if key not in seen:
                    seen.add(key)
                    found.append(CopyCandidate(candidate, root.mirror_root, "same_path"))
                continue
            folder = candidate.parent
            if not wanted or not folder.is_dir():
                continue
            for count, entry in enumerate(sorted(folder.iterdir())):
                if count >= _MAX_FOLDER_ENTRIES:
                    break
                if (
                    entry.suffix.casefold() == suffix
                    and title_key(entry.name) == wanted
                    and entry.is_file()
                    and str(entry).casefold() not in seen
                ):
                    seen.add(str(entry).casefold())
                    found.append(CopyCandidate(entry, root.mirror_root, "same_title"))
        except OSError:
            continue
    return found


def mp3_audio(data: bytes) -> bytes:
    """An MP3's audio region: between its ID3v2 tag and its ID3v1/APEv2 trailer."""

    return data[id3v2_end(data) : trailer_start(data)]


def _encoded_audio(path: Path) -> bytes:
    """The encoded audio alone. Tags are left out: two songs of an album share their cover."""

    data = read_song_bytes(path)
    if path.suffix.casefold() == ".flac":
        from beatneat.audio.flac_media import FlacStructureError, read_flac_layout

        try:
            with path.open("rb") as stream:
                return data[read_flac_layout(stream, len(data)).audio_offset :]
        except (FlacStructureError, ValueError):
            return b""
    if data.startswith(b"ID3") and not id3v2_end(data):
        return b""  # an unreadable tag: its cover could pass for audio
    return mp3_audio(data)


def same_encoding(library: Path, copy: Path) -> bool:
    """The copy holds the encoded audio that ``library`` still has where it is not damaged.

    Pieces from the whole copy are looked up in the Library file. Another song or another encoding
    has none of them; a file damaged in places still has most. Too little audio proves nothing.
    """

    try:
        own, other = _encoded_audio(library), _encoded_audio(copy)
    except OSError:
        return False
    step = (len(other) - _PIECE_BYTES) // _PIECES
    if step < _PIECE_BYTES or not own:
        return False
    pieces = [other[at : at + _PIECE_BYTES] for at in range(0, step * _PIECES, step)]
    # Padding and silence look alike in every file.
    telling = [piece for piece in pieces if len(set(piece)) >= _PIECE_BYTES // 2]
    if len(telling) < _PIECES // 4:
        return False
    return 4 * sum(piece in own for piece in telling) >= len(telling)


def build_replacement_mp3(library: bytes, copy: bytes) -> bytes:
    """The Library file's tags around the copy's audio."""

    audio = mp3_audio(copy)
    if not audio:
        raise BackupAudioError("The copy holds no audio between its tags.", code="no_audio")
    return library[: id3v2_end(library)] + audio + library[trailer_start(library) :]


def build_replacement(library: Path, copy: Path, staged: Path) -> dict[str, Any]:
    """Write the replacement to ``staged`` (must not exist); returns what it is made of."""

    from beatneat.audio import tag_preservation
    from beatneat.audio.flac_rebuild import FlacRebuildError, carry_flac_metadata
    from beatneat.audio.id3_writer import ID3WriteError

    suffix = library.suffix.casefold()
    if suffix not in SUPPORTED_SUFFIXES or copy.suffix.casefold() != suffix:
        raise BackupAudioError(
            "Only an MP3 or FLAC file with a copy of the same format is replaced.",
            code="unsupported_format",
        )
    if staged.exists():
        raise BackupAudioError("The staging name is taken.", code="staging_exists")
    if suffix == ".mp3":
        library_bytes = read_song_bytes(library)
        data = build_replacement_mp3(library_bytes, read_song_bytes(copy))
        with staged.open("xb") as handle:
            handle.write(data)
        try:
            tag_preservation.require_preserved(
                tag_preservation.capture(library),
                tag_preservation.capture(staged, suffix),
                tag_preservation.WriteScope(frozenset(), "backup audio"),
                label="replaced",
            )
        except ID3WriteError as exc:
            staged.unlink(missing_ok=True)
            raise BackupAudioError(str(exc)[:300], code="tags_not_preserved") from exc
        return {"method": "mp3_audio_region", "audio_bytes": len(mp3_audio(data))}
    with staged.open("xb") as handle:
        handle.write(read_song_bytes(copy))
    try:
        carried = carry_flac_metadata(library, staged)
    except (FlacRebuildError, OSError, ValueError) as exc:
        staged.unlink(missing_ok=True)
        raise BackupAudioError(str(exc)[:300], code="tags_not_preserved") from exc
    return {"method": "flac_metadata_carry", "carried_blocks": carried}


__all__ = [
    "SAME_RECORDING_SECONDS",
    "SUPPORTED_SUFFIXES",
    "BackupAudioError",
    "CopyCandidate",
    "build_replacement",
    "build_replacement_mp3",
    "copy_candidates",
    "mp3_audio",
    "same_encoding",
    "title_key",
]
