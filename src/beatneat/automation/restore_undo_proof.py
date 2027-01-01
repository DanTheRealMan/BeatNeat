"""0.9.10: is the file at the kept copy's path still the recording a removal kept?

The Undo of a restore moves a song away because another copy stays. A current name, size and date
do not prove that copy: another song can be saved under the name, and a file can be overwritten
with nothing at the same size and date. So each kept copy is read. One of these must hold:

* the whole file is what the journal recorded for the kept copy, or became what it is now through
  BeatNeat's own tag and cover writes;
* its audio (every tag left out) is the audio the removal recorded for it, or the song's own audio;
* the removal recorded no audio, the kept copy is not damaged, and both files name the same version,
  have the same channels and length, and match to their ends: fingerprints of the whole files,
  measured now, agree in every part of about five seconds.

Everything else refuses. The reason says another recording only when the fingerprints show one; a
tag another program put behind an MP3's audio is not a reason. Read-only; the reads run beside each
other and honor Stop.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final

from beatneat.application.batch_reads import ordered_reads
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.metadata_mutation import MetadataMutationError, capture_file_identity
from beatneat.application.removal_playlists import retained_audio_digest
from beatneat.application.sound_match import every_part_matches, mpeg_audio_end
from beatneat.audio.id3_writer import mp3_audio_payload_span
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.repositories import InventoryRecord
from beatneat.db.repositories import normalize_path as _key
from beatneat.domain.chromaprint import (
    MATCH_BIT_ERROR_RATE,
    SECONDS_PER_ITEM,
    Fingerprint,
    decompress_fingerprint,
    fingerprint_bit_error_rate,
)
from beatneat.media_reads import read_slot

if TYPE_CHECKING:
    from beatneat.application.duplicate_copies import FileReader
    from beatneat.automation.service import AutomationService
    from beatneat.config import UserSettings

OTHER_RECORDING: Final = "kept_copy_other_recording"
NOT_PROVEN: Final = "kept_copy_not_proven"

type FileIdentity = tuple[int, str]  # size and SHA-256 of the whole file

# BeatNeat's own writes that leave the audio as it is.
_TAG_WRITES: Final = frozenset({"metadata", "artwork"})
_MOST_WRITES: Final = 64
# The fingerprint covers the first two minutes of a file in this many items.
_FIRST_ITEMS: Final = 948
_CHUNK: Final = 1024 * 1024


@dataclass(frozen=True, slots=True)
class KeptLink:
    """One song and the copy its removal kept."""

    song: InventoryRecord
    kept: InventoryRecord
    # The kept copy's audio digest, when the removal recorded it (it changed playlists).
    audio: str | None = None
    # The kept copy's whole-file identities the removal's own writes recorded.
    files: frozenset[FileIdentity] = field(default_factory=frozenset)

    @property
    def key(self) -> tuple[str, str]:
        return _key(self.song.path), _key(self.kept.path)


def audio_digest(path: Path) -> str | None:
    """The file's audio with every tag left out; None when it can't be read or verified."""

    try:
        return retained_audio_digest(path)
    except CompanionFileError:
        return None


def audio_digests(path: Path) -> frozenset[str]:
    """The file's audio with every tag left out, as a removal records it. For an MP3 with APEv2 or
    Lyrics3 tags behind its audio, also without those: the recorded digest counts them as audio."""

    digest = audio_digest(path)
    if digest is None:
        return frozenset()
    bare = _bare_mp3_digest(path) if path.suffix.casefold() in {".mp3", ".mp2"} else None
    return frozenset({digest} if bare is None else {digest, bare})


@read_slot()
def _bare_mp3_digest(path: Path) -> str | None:
    """The digest of an MP3's audio without the tags behind it; None when it has none."""

    try:
        before = path.stat()
        start, end = mp3_audio_payload_span(path)
        with path.open("rb") as stream:
            audio_end = mpeg_audio_end(stream, start, end)
            if audio_end == end:
                return None
            digest = hashlib.sha256()
            stream.seek(start)
            for offset in range(start, audio_end, _CHUNK):
                digest.update(stream.read(min(_CHUNK, audio_end - offset)))
        after = path.stat()
    except (OSError, ValueError):
        return None
    same = (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
    return digest.hexdigest() if same else None


def match_to_the_end(song: Fingerprint, kept: Fingerprint, *, tolerance_seconds: float) -> bool:
    """Whether two whole files' fingerprints match in every part, from the first to the last.

    The files may start and end ``tolerance_seconds`` apart."""

    allowed = math.ceil(tolerance_seconds / SECONDS_PER_ITEM) + 1
    whole = fingerprint_bit_error_rate(song.items, kept.items, max_offset=allowed)
    if (
        whole is None
        or song.algorithm != kept.algorithm
        or not whole.matches(MATCH_BIT_ERROR_RATE)
        or abs(len(song.items) - len(kept.items)) > allowed
    ):
        return False
    return every_part_matches(song, kept, whole.offset_items)


class KeptCopyProof:
    """The proof of every kept copy one Undo relies on (see the module)."""

    def __init__(
        self,
        service: AutomationService,
        settings: UserSettings,
        stopped: Callable[[], bool],
        reader: FileReader | None = None,
    ) -> None:
        self._factory = service.session_factory
        self._settings = settings
        self._stopped = stopped
        self._given_reader = reader
        self._writes = FileTransactionEventStore(service.session_factory)

    def refusals(self, links: Sequence[KeptLink]) -> dict[tuple[str, str], str]:
        """The refusal code of each link that is not proven."""

        waiting = [link for link in links if not self._is_recorded_file(link)]
        kept = self._digests([link.kept.path for link in waiting])
        waiting = [link for link in waiting if link.audio not in kept[_key(link.kept.path)]]
        songs = self._digests([link.song.path for link in waiting])
        waiting = [
            link for link in waiting if not songs[_key(link.song.path)] & kept[_key(link.kept.path)]
        ]
        found: dict[tuple[str, str], str] = {}
        compare: list[KeptLink] = []
        for link in waiting:
            if kept[_key(link.kept.path)]:
                compare.append(link)
            else:
                found[link.key] = NOT_PROVEN
        for link, code in zip(
            compare, ordered_reads(self._compared, compare, stop=self._stopped), strict=False
        ):
            if code is not None:
                found[link.key] = code
            elif link.audio is not None:
                # The removal recorded the kept copy's audio and this is not it, byte for byte:
                # a poorer encoding matches too, so matching fingerprints are no proof here.
                found[link.key] = NOT_PROVEN
        return found

    def _digests(self, paths: Sequence[Path]) -> dict[str, frozenset[str]]:
        wanted = {_key(path): path for path in paths}
        read = ordered_reads(audio_digests, list(wanted.values()), stop=self._stopped)
        return dict.fromkeys(wanted, frozenset[str]()) | dict(zip(wanted, read, strict=False))

    def _is_recorded_file(self, link: KeptLink) -> bool:
        """The kept file is one the journal recorded, or BeatNeat's own tag writes made it."""

        if not link.files or self._stopped():
            return False
        path = link.kept.path
        try:
            found = capture_file_identity(path)
        except (MetadataMutationError, OSError):
            return False
        now, reached = (found.size_bytes, found.sha256_hex), set(link.files)
        waiting = list(link.files)
        for _write in range(_MOST_WRITES):
            if now in reached:
                return True
            if not waiting:
                return False
            for event in self._writes.committed_writes_from(*waiting.pop()):
                after = (event.after.size_bytes, event.after.sha256)
                if (
                    event.kind in _TAG_WRITES
                    and _key(Path(event.after.path)) == _key(path)
                    and after not in reached
                ):
                    reached.add(after)
                    waiting.append(after)
        return False

    def _compared(self, link: KeptLink) -> str | None:
        """Both files compared to their ends; None: the same recording, and nothing speaks
        against it."""

        from beatneat.application.duplicate_copies import print_agreement
        from beatneat.domain.duplicate_copies import durations_agree
        from beatneat.domain.source_damage import classify_source_integrity

        reader = self._reader()
        integrity = reader.structural_integrity(str(link.kept.path))
        if integrity is None or classify_source_integrity(*integrity).classification == "damaged":
            return NOT_PROVEN
        song, kept = (
            None if text is None else decompress_fingerprint(text)
            for text in (
                reader.whole_fingerprint(str(link.song.path)),
                reader.whole_fingerprint(str(link.kept.path)),
            )
        )
        if song is None or kept is None or song.algorithm != kept.algorithm:
            return NOT_PROVEN
        agreement = print_agreement(
            song.items[:_FIRST_ITEMS],
            kept.items[:_FIRST_ITEMS],
            other_mix=self._settings.duplicate_copies_other_mix,
        )
        if agreement.verdict in {"different", "other_mix"}:
            return OTHER_RECORDING
        tolerance = self._settings.duplicate_copies_duration_tolerance_seconds
        proven = (
            agreement.verdict == "same"
            and self._versions(link.song) == self._versions(link.kept)
            and link.song.channels is not None
            and link.song.channels == link.kept.channels
            and durations_agree(link.song.duration_seconds, link.kept.duration_seconds, tolerance)
            and match_to_the_end(song, kept, tolerance_seconds=tolerance)
        )
        return None if proven else NOT_PROVEN

    def _versions(self, record: InventoryRecord) -> frozenset[str]:
        """The version a file names (Live, Clean, a remix ...), as the duplicates check reads it."""

        from beatneat.application.release_policy import (
            looks_like_live_album_title,
            looks_like_remix_album_title,
        )
        from beatneat.domain.duplicate_copies import version_words

        words = version_words(
            record.title,
            album_live=looks_like_live_album_title(record.album),
            album_remix=looks_like_remix_album_title(record.album),
        )
        one = self._settings.duplicate_copies_quality_remaster == "after_measured"
        return words - {"remaster"} if one else words

    def _reader(self) -> FileReader:
        if self._given_reader is None:
            from beatneat.application.duplicate_copies import FileReader

            self._given_reader = FileReader(
                self._factory, fingerprint_executable=self._settings.fingerprint_executable
            )
        return self._given_reader


__all__ = [
    "NOT_PROVEN",
    "OTHER_RECORDING",
    "FileIdentity",
    "KeptCopyProof",
    "KeptLink",
    "audio_digest",
    "audio_digests",
    "match_to_the_end",
]
