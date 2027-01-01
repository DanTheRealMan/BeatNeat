"""Lay a song and its new file beside each other, to be heard in turn.

The new file is really decoded, as a player does it. Both come to one sample rate and to one or
two channels, sample for sample at the same place, and are measured there. Then one ffmpeg run
writes them into the small file that :class:`beatneat.domain.sound_sample.SoundSample` describes.
Nothing here touches the song or its folder.
"""

from __future__ import annotations

import math
from array import array
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final

from beatneat.audio.format_conversion_codec import BIT_EXACT
from beatneat.audio.format_conversion_verification import run_in_of
from beatneat.audio.lossless_codec import LOCAL_AUDIO_INPUT_OPTIONS
from beatneat.audio.sound_engine import (
    GLOBAL_OPTIONS,
    FfmpegSoundEngine,
    in_plain_words,
    require_absolute,
    require_clean,
    time_limit,
)
from beatneat.audio.sound_filters import (
    COUNTED,
    SoundGraph,
    louder,
    ordinary_names,
    part_of,
    resampled,
    whole_file,
)
from beatneat.audio.sound_levels import gain_for, lufs_of
from beatneat.audio.speaker_layouts import mixed_down
from beatneat.domain.sound_plan import (
    Cancelled,
    Resampler,
    SampleRange,
    SongPlan,
    SoundEngineError,
    SoundMeasure,
    resampled_length,
)
from beatneat.domain.sound_sample import (
    GAP_SECONDS,
    LEVELS_A_SECOND,
    SILENT_DB,
    SoundSample,
    samples_of,
)

# Enough for everything a person can hear, and what most sound cards play at.
LISTENING_RATE_HZ: Final = 48_000


@dataclass(frozen=True, slots=True)
class _Together:
    """What both come to, so that they can be taken from each other sample by sample."""

    rate: int
    channels: int
    resampler: Resampler
    samples: int
    # Of the song. Its new file has its channels in the same order.
    speakers: tuple[str, ...]

    def fitted(self, graph: SoundGraph, channels: int) -> SoundGraph:
        """The same work for the song and for the new file: what is equal stays equal."""

        work = ["aformat=sample_fmts=dblp"]
        if channels == 1 and self.channels == 2:
            work.append("pan=stereo|c0=c0|c1=c0")  # one channel plays from both loudspeakers
        elif channels != self.channels:
            work.append(mixed_down(self.speakers, channels, self.channels))
        elif names := ordinary_names(self.speakers):
            work.append(names)  # those behind or at the side are heard from the front
        if graph.sample_rate_hz != self.rate:
            work.append(resampled(self.rate, self.resampler))
        work += [f"apad=whole_len={self.samples}", f"atrim=end_sample={self.samples}"]
        chains = (*graph.chains[:-1], graph.chains[-1].removesuffix("[out]"))
        fitted = f"{chains[-1]},{','.join(work)},{COUNTED}[out]"
        return SoundGraph(graph.pieces, (*chains[:-1], fitted), self.samples, self.rate)


class FfmpegListeningEngine(FfmpegSoundEngine):
    """The engine, which can also lay out what it made for listening."""

    def compare(
        self,
        source: Path,
        stage: Path,
        plan: SongPlan,
        target: Path,
        *,
        part: SampleRange,
        made: SampleRange,
        is_cancelled: Cancelled | None = None,
    ) -> SoundSample:
        """Write ``target`` from ``part`` of the song. ``stage`` was made of ``made``, which may
        hold more of the song on both sides; see :func:`with_lead`."""

        with in_plain_words(is_cancelled):
            for path in (source, stage, target):
                require_absolute(path)
            own, new = plan.source.audio, plan.audio
            decoded = self.look(stage)
            whole_part = samples_of(plan, made.length)
            skip = samples_of(plan, part.start - made.start)
            skip += run_in_of(new, whole_part, decoded.samples)
            if (
                decoded.audio.sample_rate_hz != new.decoded_sample_rate_hz
                or decoded.audio.channels != new.channels
                or decoded.samples < whole_part
                or not made.start <= part.start < part.end <= made.end
            ):
                raise SoundEngineError("The new file isn't the one that was made of this song.")
            fast = max(own.sample_rate_hz, new.decoded_sample_rate_hz)
            to = _Together(
                min(fast, LISTENING_RATE_HZ),
                min(max(own.channels, new.channels), 2),
                self.abilities().resampler,
                resampled_length(part.length, own.sample_rate_hz, min(fast, LISTENING_RATE_HZ)),
                own.speakers,
            )
            before = to.fitted(part_of(source, plan, part), own.channels)
            until = min(skip + samples_of(plan, part.length), decoded.samples)
            whole = whole_file(stage, decoded.samples, new.decoded_sample_rate_hz)
            cut = f"[0:a:0]atrim=start_sample={skip}:end_sample={until},{COUNTED}[out]"
            after = to.fitted(replace(whole, chains=(cut,)), new.channels)
            with ThreadPoolExecutor(2) as pool:
                first, second = pool.map(
                    lambda graph: self._measured(graph, to.channels, is_cancelled), (before, after)
                )
            sample = SoundSample(
                target,
                part,
                own.sample_rate_hz,
                to.samples / to.rate,
                first,
                second,
                louder_by(first, second),
                SILENT_DB,
                original_gap_lu=_original_gap(first, second),
            )
            return self._laid_out(sample, before, after, to.channels, is_cancelled)

    def _laid_out(
        self,
        sample: SoundSample,
        before: SoundGraph,
        after: SoundGraph,
        channels: int,
        is_cancelled: Cancelled | None,
    ) -> SoundSample:
        rate, down = before.sample_rate_hz, sample.turned_down
        gap = round(GAP_SECONDS * rate)
        inputs = [piece.path for piece in (*before.pieces, *after.pieces)]
        chains = [chain.replace("[out]", "[before]") for chain in before.chains]
        chains += [
            chain.replace("[0:a:0]", f"[{len(before.pieces)}:a:0]").replace("[out]", "[after]")
            for chain in after.chains
        ]
        # The two that are taken from each other are equally loud, or a louder file would only be
        # heard as its own copy.
        equal = {"before": "[before2]", "after": "[after2]"}
        parts = ["[before1]", "[after1]"]
        chains += ["[before]asplit=2[before1][before2]", "[after]asplit=2[after1][after2]"]
        if down is not None:
            quieter = louder(sample.gain_db(down, equally_loud=True))
            chains.append(f"{equal[down]}{quieter},asplit=2[down1][down2]")
            equal[down] = "[down2]"
            parts.append("[down1]")
        chains.append(
            f"{equal['before']}{_upside_down(channels)}[taken];"
            f"{equal['after']}[taken]amix=inputs=2:normalize=0[apart]"
        )
        parts.append("[apart]")
        names = []
        for place, part in enumerate(parts):
            chains.append(f"{part}apad=pad_len={gap}[part{place}]")
            names.append(f"[part{place}]")
        chains.append(f"{''.join(names)}concat=n={len(names)}:v=0:a=1,asplit=2[file][seen]")

        command = [self._ffmpeg(), *GLOBAL_OPTIONS]
        for path in inputs:
            command += [*LOCAL_AUDIO_INPUT_OPTIONS, "-i", str(path)]
        command += ["-filter_complex_threads", "1", "-filter_complex", ";".join(chains)]
        unread = ("-map_metadata", "-1", "-map_chapters", "-1")
        command += ["-map", "[file]", *unread, "-n", *BIT_EXACT, "-c:a", "pcm_s24le"]
        command += ["-f", "wav", str(sample.path)]
        command += ["-map", "[seen]", *unread, "-c:a", "pcm_s32le", "-f", "s32le", "pipe:1"]
        seen = _Levels(before.samples, gap, channels, rate)
        run = self._runner(
            command, timeout=time_limit(before), on_stdout=seen.feed, is_cancelled=is_cancelled
        )
        require_clean(run, "FFmpeg could not write the sample to listen to.")
        if len(seen.stretches) != len(parts) or seen.rest:
            raise SoundEngineError("The sample to listen to isn't complete.")
        apart = seen.stretches[-1]
        return replace(
            sample,
            difference_peak_db=max(apart),
            before_levels=seen.stretches[0],
            after_levels=seen.stretches[1],
            difference_levels=apart,
        )


def _upside_down(channels: int) -> str:
    """Added to the other sound, it takes away what both have. Some versions of ffmpeg drop the
    sign of a mixing weight, so it is turned here."""

    layout = "mono" if channels == 1 else "stereo"
    return "|".join([f"pan={layout}", *(f"c{place}=-1*c{place}" for place in range(channels))])


def _original_gap(before: SoundMeasure, after: SoundMeasure) -> float | None:
    first, second = lufs_of(before), lufs_of(after)
    return None if first is None or second is None else second - first


def louder_by(before: SoundMeasure, after: SoundMeasure) -> float | None:
    first, second = lufs_of(before), lufs_of(after)
    if first is None or second is None:
        return None
    gap = second - first
    louder = after if gap > 0 else before
    gain = gain_for(louder, min(first, second), -abs(gap))
    if gain is None or gain > 0:
        return None
    return -gain if gap > 0 else gain


class _Levels:
    """The highest peak of every fiftieth of a second, from the samples as they are written."""

    def __init__(self, samples: int, gap: int, channels: int, rate: int) -> None:
        self._whole = (samples + gap) * channels * 4
        self._heard = samples * channels
        self._step = max(1, round(rate / LEVELS_A_SECOND)) * channels
        self.rest = bytearray()
        self.stretches: list[tuple[float, ...]] = []

    def feed(self, chunk: bytes) -> None:
        self.rest += chunk
        while len(self.rest) >= self._whole:
            values = array("i")
            values.frombytes(self.rest[: self._whole])
            del self.rest[: self._whole]
            self.stretches.append(tuple(self._peaks(memoryview(values)[: self._heard])))

    def _peaks(self, values: memoryview[int]) -> Iterator[float]:
        for start in range(0, len(values), self._step):
            block = values[start : start + self._step]
            yield _in_db(max(max(block), -min(block)) / 2**31)


def _in_db(peak: float) -> float:
    return 20 * math.log10(peak) if peak > 0 else SILENT_DB
