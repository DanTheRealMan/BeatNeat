"""One song of a sound check: what the person sees of it, and what the write needs.

``row`` is the answer of ``library.sound.rows``; ``work`` is kept beside it for the write. The
key of the work (``change``) goes to the page and comes back with the person's choice, so that
only what they saw is written.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

from pydantic import TypeAdapter

from beatneat.application.format_conversion_preview import ConversionPreviewItem
from beatneat.application.mutation_plan import CompanionMove
from beatneat.application.sound_choice import PlannedSong, lufs_of
from beatneat.application.sound_readings import Reading
from beatneat.application.sound_sizes import PACKED, larger, lossy_kbps, packed_bytes, plain_bytes
from beatneat.domain.chapters import ChapterPreview, lost_count, lost_text
from beatneat.domain.format_conversion import (
    ConversionAudioPlan,
    ConversionTarget,
)
from beatneat.domain.sound_chain import (
    STEP_NAMES,
    TONES,
    ChannelsStep,
    CutStep,
    LimiterStep,
    LoudnessStep,
    RangeStep,
    RumbleStep,
    SaveStep,
    SoundStep,
    ToneStep,
)
from beatneat.domain.sound_plan import SongPlan, SoundProof, SourceSound

type SoundStatus = Literal["ready", "copy", "unneeded", "held", "refused"]
STATUSES: Final[tuple[SoundStatus, ...]] = ("ready", "copy", "unneeded", "held", "refused")
# The statuses of a song that a confirmed write takes.
WRITTEN: Final[frozenset[str]] = frozenset({"ready", "copy"})

FORMAT_NAMES: Final[Mapping[ConversionTarget, str]] = {
    ConversionTarget.FLAC: "FLAC",
    ConversionTarget.ALAC: "ALAC",
    ConversionTarget.WAV: "WAV",
    ConversionTarget.AIFF: "AIFF",
    ConversionTarget.MP3: "MP3",
    ConversionTarget.AAC: "AAC",
    ConversionTarget.OPUS: "Opus",
    ConversionTarget.OGG_VORBIS: "Ogg Vorbis",
}
_CODEC_NAMES: Final[Mapping[str, str]] = {
    "flac": "FLAC",
    "alac": "ALAC",
    "mp3": "MP3",
    "aac": "AAC",
    "opus": "Opus",
    "vorbis": "Ogg Vorbis",
    "ape": "Monkey's Audio",
    "wavpack": "WavPack",
    "wmav2": "WMA",
    "shorten": "Shorten",
}
_TONE_NAMES: Final[Mapping[str, str]] = {
    "less_bass": "Less bass",
    "warmer": "Warmer",
    "clearer": "Clearer",
}


@dataclass(frozen=True, slots=True)
class SoundWork:
    """What a confirmed write does with one song. ``plan`` is None for a copy as it is, and
    ``sound`` is what the song itself holds.

    ``album`` names the songs that are staged before the first of them is published, and
    ``together`` says that they are only written as a whole. ``disc`` and ``number`` tell which
    song plays before which."""

    item: ConversionPreviewItem
    sound: SourceSound
    plan: SongPlan | None
    album: str | None = None
    together: bool = False
    disc: int = 1
    number: int | None = None
    album_copies: tuple[CompanionMove, ...] = ()

    def key(self) -> str:
        return hashlib.sha256(WORK.dump_json(self)).hexdigest()[:24]


WORK: Final[TypeAdapter[SoundWork]] = TypeAdapter(SoundWork)


def format_name(sound: SourceSound) -> str:
    codec = sound.codec.casefold()
    return _CODEC_NAMES.get(codec) or ("PCM" if codec.startswith("pcm_") else codec.upper())


def before_of(reading: Reading) -> dict[str, Any]:
    """The song as it is. What nobody measured is None."""

    sound, plain = reading.sound, reading.plain
    return {
        "format": format_name(sound),
        "lossless": sound.audio.lossless,
        "bitrate_kbps": sound.bitrate_kbps or _kbps(reading.size_bytes, sound.seconds),
        "sample_rate_hz": sound.audio.sample_rate_hz,
        "bits": sound.audio.sample_bits,
        "channels": sound.audio.channels,
        "seconds": round(sound.seconds, 3),
        "loudness_lufs": _rounded(lufs_of(plain)),
        "true_peak_dbtp": _peak(None if plain is None else plain.true_peak_dbtp),
        "range_lu": _rounded(None if plain is None else plain.range_lu),
        "size_bytes": reading.size_bytes,
    }


def after_of(reading: Reading, planned: PlannedSong, chapters: ChapterPreview) -> dict[str, Any]:
    """The new file as it is expected: its size and bitrate are estimates.

    ``bits`` are those the file holds: FLAC has 16 or 24, a lossy file none. ``sample_rate_hz``
    is the rate at which it plays, which is 48 kHz for every Opus file."""

    plan = planned.plan
    if plan is None:
        return before_of(reading)
    audio = plan.audio
    seconds = plan.output_samples / audio.sample_rate_hz
    size = expected_bytes(plan, reading.size_bytes, chapters)
    return {
        "format": FORMAT_NAMES[audio.target],
        "estimated": not audio.target.lossless,
        "lossless": audio.target.lossless,
        "bitrate_kbps": _kbps(size - chapters.picture_bytes, seconds),
        "sample_rate_hz": audio.decoded_sample_rate_hz,
        "bits": file_bits(audio),
        "channels": audio.channels,
        "seconds": round(seconds, 3),
        "loudness_lufs": _rounded(planned.loudness_lufs),
        "true_peak_dbtp": _peak(planned.true_peak_dbtp),
        "range_lu": _rounded(planned.range_lu),
        "size_bytes": size,
    }


def measured_values(proof: SoundProof, album_reduction: float) -> dict[str, float | None]:
    """Only the accepted decode belongs in the result, never an abandoned first try."""
    return {
        "loudness_lufs": _rounded(lufs_of(proof.measure)),
        "true_peak_dbtp": _peak(proof.measure.true_peak_dbtp),
        "range_lu": _rounded(proof.measure.range_lu),
        "attenuation_db": round(proof.attenuation_db + album_reduction, 2),
    }


def expected_bytes(plan: SongPlan, source_bytes: int, chapters: ChapterPreview) -> int:
    """About how large the new file of a song gets."""

    source_audio = max(0, source_bytes - chapters.source_picture_bytes)
    return _audio_bytes(plan, source_audio) + chapters.picture_bytes


def _audio_bytes(plan: SongPlan, source_bytes: int) -> int:
    audio, source = plan.audio, plan.source
    seconds = plan.output_samples / audio.sample_rate_hz
    if not audio.target.lossless:
        return round(seconds * lossy_kbps(audio) * 125)
    bits = audio.encoded_sample_bits or audio.pcm_sample_bits or 16
    rate, channels = source.audio.sample_rate_hz, source.audio.channels
    whole = plain_bytes(source.seconds, rate, channels, source.audio.sample_bits or bits)
    own = PACKED[audio.target]
    if own == 1:
        beside = source_bytes - whole if source.codec.startswith("pcm_") else 0
        # The tags and pictures beside the samples go along.
        return round(
            plain_bytes(seconds, audio.sample_rate_hz, audio.channels, bits) + max(0.0, beside)
        )
    packed = source.audio.lossless and not source.codec.startswith("pcm_") and source_bytes
    holds = audio.pcm_sample_bits or bits
    was = source.audio.sample_bits or holds
    before = source_bytes * larger(source.codec, audio.target) if packed else whole * own
    shares = plan.keep.length / source.samples * audio.channels / channels
    return round(
        packed_bytes(
            before * shares,
            seconds=seconds,
            channels=audio.channels,
            rates=(rate, audio.sample_rate_hz),
            bits=(was, holds),
            louder_db=plan.gain_db + plan.headroom_db,
        )
    )


def step_rows(plan: SongPlan | None) -> list[dict[str, str]]:
    if plan is None:
        return []
    return [
        {"step": step.step.value, "name": STEP_NAMES[step.step], "detail": detail_of(step, plan)}
        for step in plan.steps
    ]


def detail_of(step: SoundStep, plan: SongPlan) -> str:
    """What a step does to this song, in a few words."""

    if isinstance(step, CutStep):
        rate = plan.source.audio.sample_rate_hz
        ends = (
            (plan.keep.start / rate, "at the start"),
            ((plan.source.samples - plan.keep.end) / rate, "at the end"),
        )
        return ", ".join(f"{seconds:.1f} s {where}" for seconds, where in ends if seconds)
    if isinstance(step, ChannelsStep):
        return "Mono" if plan.audio.channels == 1 else "Stereo"
    if isinstance(step, RumbleStep):
        return f"Below {step.below_hz} Hz"
    if isinstance(step, ToneStep):
        preset = next((name for name, bands in TONES.items() if bands == step.bands), None)
        return _TONE_NAMES.get(preset or "") or ", ".join(
            f"{band.gain_db:+g} dB at {band.hz:g} Hz" for band in step.bands
        )
    if isinstance(step, RangeStep):
        return f"{step.ratio}:1"
    if isinstance(step, LoudnessStep):
        return f"{plan.gain_db:+.1f} dB"
    if isinstance(step, LimiterStep):
        return f"At most {step.ceiling_dbtp} dBTP"
    return saved_as(plan.audio)


def saved_as(audio: ConversionAudioPlan) -> str:
    parts = [FORMAT_NAMES[audio.target]]
    if not audio.target.lossless:
        parts.append(f"about {lossy_kbps(audio)} kbps")
    elif bits := file_bits(audio):
        parts.append(f"{bits} bit")
    parts.append(f"{audio.decoded_sample_rate_hz / 1000:g} kHz")
    return ", ".join(parts)


def file_bits(audio: ConversionAudioPlan) -> int | None:
    """The bits of a sample in the new file. A lossy file has no fixed number of them."""

    return (audio.encoded_sample_bits or audio.pcm_sample_bits) if audio.target.lossless else None


def opus_rate_note(plan: SongPlan) -> str | None:
    """What becomes of the highest sample rate a person chose in an Opus file, which has only a
    few rates and always plays at 48 kHz."""

    save, audio = plan.find(SaveStep), plan.audio
    most = None if save is None else save.sample_rate_cap_hz
    if most is None or audio.target is not ConversionTarget.OPUS:
        return None
    wanted, taken = min(most, plan.source.audio.sample_rate_hz), audio.sample_rate_hz
    if audio.decoded_sample_rate_hz <= most:
        return None
    if taken == wanted:
        return f"Opus keeps the tones of {taken / 1000:g} kHz and plays at 48 kHz."
    plays = "" if taken == audio.decoded_sample_rate_hz else ", and plays at 48 kHz"
    return f"Opus has no {wanted / 1000:g} kHz; it takes {taken / 1000:g} kHz{plays}."


def notes_of(plan: SongPlan, item: ConversionPreviewItem, extra: Sequence[str]) -> list[str]:
    """The sentences a person should read before they say yes."""

    notes = list(extra)
    source, audio = plan.source.audio, plan.audio
    if audio.target.lossless and not source.lossless:
        notes.append(
            "Made from a lossy file: it doesn't get better, only larger, and it is marked so."
        )
    elif not audio.target.lossless and not source.lossless:
        notes.append("A lossy file is encoded once more, which loses a little.")
    if (rate_note := opus_rate_note(plan)) is not None:
        notes.append(rate_note)
    if plan.headroom_db:
        notes.append(f"Made {-plan.headroom_db:.1f} dB quieter, so that the new file doesn't clip.")
    lost = {name: lost_count(name) for name in item.unmapped_fields}
    notes += [lost_text(count) for count in lost.values() if count is not None]
    if names := [name for name, count in lost.items() if count is None]:
        notes.append(f"These tags can't go along: {', '.join(names)}.")
    return notes


def _kbps(size: int, seconds: float) -> int | None:
    return round(size / seconds / 125) if seconds > 0 else None


def _rounded(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


def _peak(value: float | None) -> float | None:
    """A peak in dBTP. Pure silence has none."""

    return None if value is None or value == float("-inf") else round(value, 1)


__all__ = [
    "FORMAT_NAMES",
    "STATUSES",
    "WORK",
    "WRITTEN",
    "SoundStatus",
    "SoundWork",
    "after_of",
    "before_of",
    "detail_of",
    "expected_bytes",
    "file_bits",
    "format_name",
    "measured_values",
    "notes_of",
    "opus_rate_note",
    "saved_as",
    "step_rows",
]
