"""Make the new file of one song: its sound, the proof of it, and its tags (0.9.11).

The write gives each song a verified copy of the original and a hidden place for the new file.
Nothing here touches another file. A file that is too loud is made once more, 1 to 3 dB quieter;
the songs of an album that share a gain are made again together, so the caller decides for them.
"""

from __future__ import annotations

import hashlib
import shutil
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Final

from beatneat.application.sound_choice import lufs_of
from beatneat.application.sound_marks import mark_file, mark_tags
from beatneat.application.sound_readings import cut_chapters
from beatneat.application.sound_rows import SoundWork
from beatneat.audio.chapters import carry_chapters
from beatneat.audio.format_conversion_tags import read_conversion_tags, write_conversion_tags
from beatneat.audio.loudness import LoudnessMeasurement, combine_loudness
from beatneat.audio.whole_tags import carry_whole_tags, loudness_of, set_loudness
from beatneat.db.inventory_scope import normalize_path
from beatneat.domain.chapters import (
    CUT_UNREADABLE,
    UNREADABLE,
    cut_texts,
    lost_count,
    lost_text,
)
from beatneat.domain.loudness import (
    ALBUM_GAIN,
    ALBUM_MEMBERSHIP,
    ALBUM_PEAK,
    LoudnessTags,
    gain_text,
)
from beatneat.domain.sound_chain import SoundMark, StepKind
from beatneat.domain.sound_plan import (
    ALONE,
    Context,
    RecipeNote,
    SongPlan,
    SoundCancelled,
    SoundEngine,
    SoundEngineError,
    SoundProof,
    SoundRecord,
)
from beatneat.media_reads import read_slot

STOPPED: Final = "The write was stopped before this song was done."
_READ_AT_ONCE: Final = 1 << 20


def too_loud(plan: SongPlan) -> str:
    """Why a song isn't written whose second try is above its limit too."""

    limit = plan.peak_limit_dbtp or 0.0
    return (
        f"The new file goes above {limit:g} dB, also when it is made {-plan.headroom_db:.1f} dB "
        "quieter."
    )


class SongStopped(ValueError):
    """The person stopped the write while this song was made. It can be made later."""


@dataclass(frozen=True, slots=True)
class AlbumLoudness:
    """The loudness of a whole new album, for the tags of each of its songs."""

    lufs: float
    peak: float
    membership: str

    @classmethod
    def of(cls, proofs: Sequence[SoundProof], targets: Sequence[Path]) -> AlbumLoudness | None:
        """None: the album is too quiet to have a loudness."""

        whole = combine_loudness(
            LoudnessMeasurement(proof.measure.blocks, proof.measure.true_peak) for proof in proofs
        )
        if not whole.blocks:
            return None
        named = "\n".join(sorted(normalize_path(target) for target in targets))
        membership = hashlib.sha256(named.encode()).hexdigest()
        return cls(whole.integrated_lufs, whole.peak, membership)


@dataclass(frozen=True, slots=True)
class SongMaker:
    """Makes new files with one engine. Several songs may be made at the same time."""

    engine: SoundEngine
    reference_lufs: float
    cover_max_dimension: int | None = None
    should_stop: Callable[[], bool] = lambda: False
    recipe: RecipeNote | None = None

    def record(self, work: SoundWork) -> SoundRecord:
        """What the journal keeps of a song: what is done to it, and what it was."""

        if work.plan is not None:
            return self._record_of(work.plan)
        was = work.sound
        return SoundRecord(
            (), SoundMark.KEEPS, was.codec, was.audio.lossless, was.bitrate_kbps, self.recipe
        )

    def _record_of(self, plan: SongPlan) -> SoundRecord:
        same_rate = plan.audio.sample_rate_hz == plan.source.audio.sample_rate_hz
        resampler = None if same_rate else self.engine.abilities().resampler
        return SoundRecord.of(plan, recipe=self.recipe, resampler=resampler)

    def make(
        self, source: Path, stage: Path, plan: SongPlan, context: Context = ALONE
    ) -> SoundProof:
        """Write the sound and prove it. The caller asks the proof whether it is too loud."""

        with _in_plain_words():
            rendered = self.engine.render(
                source, stage, plan, context=context, is_cancelled=self.should_stop
            )
            return self.engine.prove(source, stage, plan, rendered, is_cancelled=self.should_stop)

    def make_alone(
        self, source: Path, stage: Path, plan: SongPlan, context: Context = ALONE
    ) -> SoundProof:
        """One song that shares its gain with no other: with its second try, if it needs it."""

        proof = self.make(source, stage, plan, context)
        if proof.too_loud(plan):
            stage.unlink()
            quieter = plan.quieter(proof.over_db(plan))
            proof = self.make(source, stage, quieter, context)
            if proof.too_loud(quieter):
                raise ValueError(too_loud(quieter))
            proof = replace(proof, attenuation_db=plan.headroom_db - quieter.headroom_db)
        return proof

    def tag(
        self,
        source: Path,
        stage: Path,
        plan: SongPlan,
        proof: SoundProof,
        album: AlbumLoudness | None = None,
    ) -> tuple[str, ...]:
        """Every tag of the song, with loudness tags of the new sound and a note of what was done.
        The old loudness tags never stay on changed sound. Chapter marks move with a cut, and the
        answer says what became of those that could not stay as they were."""

        target, record = plan.audio.target, self._record_of(plan)
        cut = partial(cut_chapters, plan=plan) if plan.does(StepKind.CUT) else None
        if source.suffix.casefold() == stage.suffix.casefold():
            seconds = proof.samples / plan.audio.sample_rate_hz
            values = self._loudness(plan, proof, album, had=bool(loudness_of(source)))
            carry_whole_tags(source, stage, milliseconds=round(seconds * 1_000))
            set_loudness(stage, loudness_of(source) if values is None else values)
            moved = carry_chapters(source, stage, cut)
            mark_file(stage, record)
            return tuple(cut_texts(moved))
        tags = read_conversion_tags(source, target)
        said = [lost_text(count) for count in map(lost_count, tags.unmapped) if count]
        if cut is not None:
            if UNREADABLE in tags.unmapped:
                raise ValueError(CUT_UNREADABLE)
            moved = cut(tags.chapters)
            tags, said = replace(tags, chapters=moved.chapters), [*said, *cut_texts(moved)]
        values = self._loudness(plan, proof, album, had=bool(tags.loudness))
        write_conversion_tags(
            stage,
            mark_tags(tags, record),
            target,
            cover_max_dimension=self.cover_max_dimension or None,
            loudness=None if values is None else {key: (one,) for key, one in values.items()},
        )
        return tuple(said)

    def recheck(self, stage: Path, proof: SoundProof) -> None:
        """The last look at the finished file: with its tags it still holds the proven sound."""

        with _in_plain_words():
            self.engine.recheck(stage, proof, is_cancelled=self.should_stop)

    def _loudness(
        self, plan: SongPlan, proof: SoundProof, album: AlbumLoudness | None, *, had: bool
    ) -> dict[str, str] | None:
        """The loudness tags of the new file. None: the sound is the song's own, and so are they."""

        if proof.method == "identical_pcm":
            return None
        if not (had or plan.does(StepKind.LOUDNESS) or plan.headroom_db):
            return {}
        lufs = lufs_of(proof.measure)
        if lufs is None:
            return {}
        values = LoudnessTags.measured(
            lufs, proof.measure.true_peak, reference_lufs=self.reference_lufs
        ).document()
        if album is not None:
            values[ALBUM_GAIN] = gain_text(self.reference_lufs, album.lufs)
            values[ALBUM_PEAK] = f"{album.peak:.6f}"
            values[ALBUM_MEMBERSHIP] = album.membership
        return LoudnessTags.from_document(values).document()


@read_slot()
def copy_as_it_is(source: Path, stage: Path) -> str:
    """The same file at another place, byte for byte. Gives its SHA-256."""

    digest = hashlib.sha256()
    with source.open("rb") as reader, stage.open("xb") as writer:
        while block := reader.read(_READ_AT_ONCE):
            digest.update(block)
            writer.write(block)
    shutil.copystat(source, stage)
    if sha256_of(stage) != digest.hexdigest():
        raise ValueError("The copy is not the same as the song.")
    return digest.hexdigest()


@read_slot()
def sha256_of(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@contextmanager
def _in_plain_words() -> Iterator[None]:
    """What the engine refuses, as the reason why this one song isn't written."""

    try:
        yield
    except SoundCancelled as error:
        raise SongStopped(STOPPED) from error
    except SoundEngineError as error:
        raise ValueError(str(error)) from error


__all__ = [
    "STOPPED",
    "AlbumLoudness",
    "SongMaker",
    "SongStopped",
    "copy_as_it_is",
    "sha256_of",
    "too_loud",
]
