"""Write the songs of a one-file album, all or none (0.9.13).

This is the order that keeps the music safe. Each step uses the write engine of the conversions,
with its journal, its hidden stages and its Undo:

1. The big file is opened and read once. Until the end no other program can change it unseen.
2. Each song is cut into a hidden file beside its place, gets its tags, and is decoded again.
3. All songs joined together have to give exactly the samples of the big file.
4. Only then the songs get their names, one after the other.

The big file is only read. When something goes wrong or the person stops the split, no song stays.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from beatneat.application.exact_files import Changed, Held
from beatneat.application.format_conversion_transactions import (
    ConversionStage,
    FormatConversionTransactions,
    StageAudioProof,
    StagePreparation,
    StageVerifier,
)
from beatneat.application.mutation_plan import PathIdentity
from beatneat.application.split_album_plan import song_tags
from beatneat.audio.album_split import (
    JOINED_SAMPLES,
    AlbumAudio,
    AlbumSplitError,
    JoinedSongs,
    PcmReader,
    cut_song,
    read_album_audio,
    samples_checksum,
)
from beatneat.audio.format_conversion_tags import (
    ConversionTags,
    Fields,
    read_conversion_tags,
    write_conversion_tags,
)
from beatneat.audio.lossless_codec import LosslessCodecCancelled, LosslessCodecError
from beatneat.db.plex_repair_journal import JournalEntry
from beatneat.domain.format_conversion import ConversionTarget

STOPPED: Final = "The split was stopped. The big file is as it was."
CHANGED: Final = "The big file changed after the preview. Look at the album again."


@dataclass(frozen=True, slots=True)
class SongToWrite:
    number: int
    start: int
    end: int
    fields: Fields
    target: Path


@dataclass(frozen=True, slots=True)
class AlbumToSplit:
    """Exactly what the person confirmed."""

    source: Path
    size_bytes: int
    modified_time_ns: int
    audio: AlbumAudio
    songs: tuple[SongToWrite, ...]


class AlbumSplitter:
    def __init__(
        self,
        transactions: FormatConversionTransactions,
        codec: PcmReader,
        *,
        ffmpeg: str,
        compression_level: int,
        cover_max_dimension: int | None,
        should_stop: Callable[[], bool],
        progress: Callable[[int, int, Path], None],
    ) -> None:
        self._transactions = transactions
        self._codec = codec
        self._ffmpeg = ffmpeg
        self._level = compression_level
        self._cover = cover_max_dimension
        self._should_stop = should_stop
        self._progress = progress

    def split(
        self, album: AlbumToSplit, *, recovery_root: Path, run_id: str
    ) -> tuple[JournalEntry, ...]:
        """The songs as their entries ended. ``ValueError``: nothing was begun."""

        try:
            with self._transactions.holding(album.source) as held:
                return self._split(album, held, recovery_root=recovery_root, run_id=run_id)
        except Changed as error:
            raise ValueError(CHANGED) from error

    def _split(
        self, album: AlbumToSplit, held: Held, *, recovery_root: Path, run_id: str
    ) -> tuple[JournalEntry, ...]:
        total = len(album.songs)
        self._progress(0, total, album.source)
        if (held.info.st_size, held.info.st_mtime_ns) != (
            album.size_bytes,
            album.modified_time_ns,
        ):
            raise ValueError(CHANGED)
        audio = read_album_audio(album.source)
        if _shape(audio) != _shape(album.audio):
            raise ValueError(CHANGED)
        ends = [0, *(song.end for song in album.songs)]
        if [song.start for song in album.songs] != ends[:-1] or ends[-1] != audio.total_samples:
            raise ValueError(CHANGED)
        try:
            whole = samples_checksum(
                album.source, audio, self._codec, is_cancelled=self._should_stop
            )
        except LosslessCodecCancelled:
            return ()
        except LosslessCodecError as error:
            raise ValueError(str(error)) from error
        big = read_conversion_tags(album.source, ConversionTarget.FLAC)
        original = PathIdentity(album.source, held.data[0], album.modified_time_ns, held.data[1])
        joined = JoinedSongs(audio, self._codec, is_cancelled=self._should_stop)
        # The run's own id names its one album.
        stages: list[ConversionStage] = []
        problem: str | None = None
        for completed, song in enumerate(album.songs, 1):
            if self._should_stop():
                problem = STOPPED
                break
            work = self._transactions.begin_split(
                original,
                song.target,
                part={"album": run_id, "songs": total, "number": song.number},
                recovery_root=recovery_root,
                run_id=run_id,
                operation_id=_entry_id(run_id, song.number),
            )
            if isinstance(work, JournalEntry):
                problem = work.message
                break
            stage = self._transactions.stage_prepared(work, self._prepare(big, audio, song, joined))
            stages.append(stage)
            if stage.error or stage.proof is None:
                problem = stage.error or "The new song could not be made."
                break
            self._progress(completed, total, song.target)
        if problem is None:
            try:
                joined.require(whole)
            except AlbumSplitError as error:
                problem = str(error)
        if problem is None and self._should_stop():
            problem = STOPPED
        if problem is not None:
            reason = STOPPED if self._should_stop() else problem
            # These songs were checked by this very program and have no names yet, so they are taken
            # away here. What a stopped program leaves goes to the recovery folder instead, where
            # nothing ever clears it.
            for stage in stages:
                if stage.proof is not None:
                    self._transactions.discard_prepared(stage, reason, interrupted=True)
            return self._transactions.settle_split(run_id, run_id, reason=reason)
        return self._transactions.publish_split(stages)

    def _prepare(
        self, big: ConversionTags, audio: AlbumAudio, song: SongToWrite, joined: JoinedSongs
    ) -> StagePreparation:
        def prepare(source: Path, stage: Path) -> StageVerifier:
            cut_song(
                source,
                stage,
                audio,
                song.start,
                song.end,
                ffmpeg=self._ffmpeg,
                compression_level=self._level,
                is_cancelled=self._should_stop,
            )
            # Every planned field and the cover are read back right after they are written.
            write_conversion_tags(
                stage,
                song_tags(big, song.fields),
                ConversionTarget.FLAC,
                cover_max_dimension=self._cover,
            )

            def verify() -> StageAudioProof:
                return StageAudioProof(
                    JOINED_SAMPLES, joined.add(stage, start=song.start, end=song.end)
                )

            return verify

        return prepare


def _shape(audio: AlbumAudio) -> tuple[int, int, int, int]:
    return audio.sample_rate, audio.channels, audio.bits_per_sample, audio.total_samples


def _entry_id(run_id: str, number: int) -> str:
    return hashlib.sha256(f"{run_id}:{number}".encode("ascii")).hexdigest()[:32]


def undo_split(
    transactions: FormatConversionTransactions,
    entries: Sequence[JournalEntry],
    undo: Callable[[JournalEntry], None],
) -> None:
    """Call ``undo`` for each song, the last one first, with the big file read only once."""

    songs = sorted(entries, key=lambda entry: entry.started_at, reverse=True)
    if not songs:
        return
    big, original = Path(songs[0].scope), songs[0].started["source_bytes"]
    try:
        with transactions.holding(big, (int(original["size"]), str(original["sha256"]))):
            for entry in songs:
                undo(entry)
        return
    except (Changed, FileNotFoundError):
        pass
    # The big file is somewhere else or has other tags now: each Undo looks for it by itself.
    for entry in songs:
        undo(entry)


__all__ = [
    "CHANGED",
    "STOPPED",
    "AlbumSplitter",
    "AlbumToSplit",
    "SongToWrite",
    "undo_split",
]
