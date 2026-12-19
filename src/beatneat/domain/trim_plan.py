"""From what was measured at a file's edges to the one cut that is proposed (0.9.1).

:func:`plan_trim` joins the two kinds of finding, silence (``domain/edge_silence``) and another
song (``domain/trim_evidence``), into at most one proposal per file: where the kept part begins
and ends, how certain that is and why, in plain words. A radio recording that also ends in
silence gets both cuts in one proposal. Only silence can be Sure or Likely: a proposal with another
song in it is always "Check it yourself".

Silence that belongs to the music stays: a track that is silent throughout or whose name says so,
the pause between two movements of one work, and every track of an album that plays on from one
track to the next. Another song at an edge wins over silence at the same edge.

Positions are samples of the audio a gapless decoder plays, as ``domain/audio_trim`` wants them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from beatneat.domain.audio_trim import TrimReason
from beatneat.domain.edge_silence import (
    FRAMES_A_SECOND,
    Doubt,
    EdgeQuiet,
    EdgeSilence,
    frame_place,
    whole_frames,
)
from beatneat.domain.trim_evidence import (
    EdgeEvidence,
    HeldReason,
    RecordingVerdict,
    TrimConfidence,
    TrimOffer,
)

# Silence this long before the music can be a deliberate pause (the track before a hidden one).
LONG_PAUSE_SECONDS: Final = 20.0
# A track with less sound than this is silence on purpose.
MINIMUM_KEPT_SECONDS: Final = 5.0
# What is left between the last sound of the other song and the cut.
_AFTER_OTHER_SECONDS: Final = 0.02
_ORDER: Final = ("sure", "likely", "check")


@dataclass(frozen=True, slots=True)
class SilenceChoices:
    """The three settings: the shortest silence to report, the lead-in kept, the loudest floor."""

    least_seconds: float = 3.0
    keep_seconds: float = 0.5
    level_db: float = -60.0


@dataclass(frozen=True, slots=True)
class FileEdges:
    """One file's exact measurement: its length and the quiet stretch at each end."""

    sample_rate: int
    total_samples: int
    start: EdgeQuiet
    end: EdgeQuiet


@dataclass(frozen=True, slots=True)
class SilenceFacts:
    """What the file's name and album say about its silence."""

    named_pause: bool = False
    movement: bool = False
    continuous_album: bool = False


@dataclass(frozen=True, slots=True)
class TrimPlan:
    """The proposal for one file. Without a cut it only asks to ``compare`` two copies."""

    keep_from: int
    keep_to: int
    start_reason: TrimReason | None
    end_reason: TrimReason | None
    confidence: TrimConfidence
    offer: TrimOffer
    reasons: tuple[str, ...]
    overlap_start_seconds: float = 0.0
    overlap_end_seconds: float = 0.0


def silence_worth_reading(
    start: EdgeQuiet, end: EdgeQuiet, choices: SilenceChoices, facts: SilenceFacts
) -> bool:
    """Whether the quick look at the edges calls for the exact measurement."""

    return _silence_held(facts) is None and any(
        silence is not None and silence.seconds >= choices.least_seconds
        for silence in (start.silence(choices.level_db), end.silence(choices.level_db))
    )


def plan_trim(
    edges: FileEdges,
    choices: SilenceChoices,
    silence: SilenceFacts,
    *,
    recording: RecordingVerdict | None = None,
    evidence: tuple[EdgeEvidence, EdgeEvidence] | None = None,
) -> TrimPlan | HeldReason | None:
    """The one proposal for a file, why it is left alone, or None when there is nothing at its
    edges."""

    rate, total = edges.sample_rate, edges.total_samples
    other_song = recording if recording is not None and recording.held is None else None
    if other_song is not None and not (other_song.cut_start or other_song.cut_end):
        return TrimPlan(0, total, None, None, "check", other_song.offer, other_song.reasons)
    starts: tuple[int, TrimReason] | None = None
    ends: tuple[int, TrimReason] | None = None
    found: list[TrimConfidence] = []
    reasons: list[str] = []
    overlaps = [0.0, 0.0]
    if other_song is not None and evidence is not None:
        if other_song.cut_start:
            starts = _song_place(evidence[0], rate, choices.keep_seconds), "previous_song"
            overlaps[0] = evidence[0].overlap_seconds
        if other_song.cut_end:
            ends = total - _song_place(evidence[1], rate, choices.keep_seconds), "next_song"
            overlaps[1] = evidence[1].overlap_seconds
        found.append("check")
        reasons.extend(other_song.reasons)
    held: HeldReason | None = None
    if recording is not None and recording.held != "unclear":
        held = recording.held
    quiet = [
        kept if kept is not None and kept.seconds >= choices.least_seconds else None
        for kept in (
            edges.start.silence(choices.level_db),
            edges.end.silence(choices.level_db),
        )
    ]
    if (starts is None and quiet[0] is not None) or (ends is None and quiet[1] is not None):
        kept_silent = _silence_held(silence)
        if kept_silent is not None:
            held = kept_silent
        else:
            first, last = quiet
            if starts is None and first is not None:
                sound = frame_place(round(first.seconds * FRAMES_A_SECOND), rate)
                starts = max(0, sound - round(choices.keep_seconds * rate)), "silence"
                confidence, words = _silence_words(first, at_start=True)
                found.append(confidence)
                reasons.extend(words)
            if ends is None and last is not None:
                # The frames count from the start: what is left after the last one is silent too.
                frames = whole_frames(total, rate) - round(last.seconds * FRAMES_A_SECOND)
                ends = frame_place(frames, rate) + round(choices.keep_seconds * rate), "silence"
                confidence, words = _silence_words(last, at_start=False)
                found.append(confidence)
                reasons.extend(words)
    keep_from = min(total, max(0, starts[0])) if starts else 0
    keep_to = min(total, max(0, ends[0])) if ends else total
    if keep_from == 0:
        starts = None
    if keep_to == total:
        ends = None
    if not (starts or ends):
        return held
    if keep_to - keep_from < MINIMUM_KEPT_SECONDS * rate:
        # Nothing but a moment would stay: a silent or nearly silent track.
        return "silence_belongs"
    why = (starts[1] if starts else None, ends[1] if ends else None)
    cut_off = not {"previous_song", "next_song"}.isdisjoint(why)
    return TrimPlan(
        keep_from,
        keep_to,
        *why,
        max(found, key=_ORDER.index),
        other_song.offer if other_song is not None and cut_off else "trim",
        tuple(reasons),
        round(overlaps[0], 2),
        round(overlaps[1], 2),
    )


def _silence_held(facts: SilenceFacts) -> HeldReason | None:
    if facts.named_pause:
        return "silence_belongs"
    if facts.movement:
        return "between_movements"
    if facts.continuous_album:
        return "continuous_album"
    return None


def _song_place(edge: EdgeEvidence, rate: int, keep_seconds: float) -> int:
    """The samples from the edge to the cut: after the other song's last sound, with the chosen
    lead-in where there is room, and after the last moment it can still be heard."""

    if edge.overlap_seconds > 0:
        return round((edge.extra_seconds + edge.overlap_seconds) * rate)
    place = max(edge.other_ends_seconds + _AFTER_OTHER_SECONDS, edge.extra_seconds - keep_seconds)
    return round(min(place, edge.extra_seconds) * rate)


_DOUBTS: Final[dict[Doubt, str]] = {
    "tone": "There is a trace of a tone in it, which can be music.",
    "hum": "There is a low hum in it.",
    "unheard": "It is too long to be listened to in full.",
}


def _silence_words(
    silence: EdgeSilence, *, at_start: bool
) -> tuple[TrimConfidence, tuple[str, ...]]:
    kind = (
        "digital silence"
        if silence.kind == "digital"
        else f"near silence (its noise is at {silence.floor_db:.0f} dB)"
    )
    where = "before the first sound" if at_start else "after the last sound"
    words = [f"{silence.seconds:.1f} s of {kind} {where}."]
    confidence: TrimConfidence = "sure" if silence.certain else "likely"
    if silence.clicks:
        noise = "One click" if silence.clicks == 1 else f"{silence.clicks} clicks"
        words.append(f"{noise} in the silence left out of account.")
        confidence = "check"
    if silence.doubt is not None:
        words.append(_DOUBTS[silence.doubt])
        confidence = "check"
    if at_start and silence.seconds >= LONG_PAUSE_SECONDS:
        words.append("A pause this long before the music can be deliberate.")
        confidence = "check"
    return confidence, tuple(words)


__all__ = [
    "LONG_PAUSE_SECONDS",
    "MINIMUM_KEPT_SECONDS",
    "FileEdges",
    "SilenceChoices",
    "SilenceFacts",
    "TrimPlan",
    "plan_trim",
    "silence_worth_reading",
]
