"""The one cut proposed for a file, from its silence and from another song at its edges (0.9.1)."""

from __future__ import annotations

from typing import Any

import pytest

from beatneat.domain.edge_silence import EdgeQuiet, EdgeSilence
from beatneat.domain.trim_evidence import EdgeEvidence, RecordingVerdict
from beatneat.domain.trim_plan import (
    FileEdges,
    SilenceChoices,
    SilenceFacts,
    TrimPlan,
    plan_trim,
    silence_worth_reading,
)

_RATE = 44_100
_TOTAL = 200 * _RATE
_NONE = EdgeQuiet()


def _digital(seconds: float, clicks: int = 0) -> EdgeQuiet:
    return EdgeQuiet(digital=EdgeSilence(seconds, "digital", -150.0, clicks))


def _near(seconds: float, floor: float = -65.0, clicks: int = 0) -> EdgeQuiet:
    return EdgeQuiet(near=EdgeSilence(seconds, "near", floor, clicks))


def _plan(
    start: EdgeQuiet = _NONE,
    end: EdgeQuiet = _NONE,
    *,
    total: int = _TOTAL,
    choices: SilenceChoices | None = None,
    facts: SilenceFacts | None = None,
) -> object:
    return plan_trim(
        FileEdges(_RATE, total, start, end),
        choices or SilenceChoices(),
        facts or SilenceFacts(),
    )


def test_silence_at_both_ends_becomes_one_cut_that_keeps_the_lead_in() -> None:
    found = _plan(_digital(4.0), _digital(6.0))
    assert isinstance(found, TrimPlan)
    assert (found.keep_from, found.keep_to) == (round(3.5 * _RATE), _TOTAL - round(5.5 * _RATE))
    assert (found.start_reason, found.end_reason, found.confidence) == (
        "silence",
        "silence",
        "sure",
    )
    assert found.reasons == (
        "4.0 s of digital silence before the first sound.",
        "6.0 s of digital silence after the last sound.",
    )


def test_the_last_part_frame_is_counted_with_the_silence() -> None:
    total = _TOTAL + 400
    found = _plan(end=_digital(5.0), total=total)
    assert isinstance(found, TrimPlan)
    # 0.5 s stay after the last sound, whatever the length is.
    last_sound = total - total % 441 - 5 * _RATE
    assert found.keep_to == last_sound + round(0.5 * _RATE)


def test_less_silence_than_the_setting_is_nothing() -> None:
    assert _plan(_digital(2.9), _near(1.0)) is None
    assert _plan(_digital(2.9), choices=SilenceChoices(least_seconds=2.0)) is not None


def test_a_louder_floor_than_the_setting_is_not_silence() -> None:
    assert _plan(end=_near(8.0, floor=-55.0)) is None
    found = _plan(end=_near(8.0, floor=-55.0), choices=SilenceChoices(level_db=-50.0))
    assert isinstance(found, TrimPlan)
    assert found.confidence == "likely"
    assert "its noise is at -55 dB" in found.reasons[0]


def test_clicks_and_very_long_pauses_are_to_be_checked() -> None:
    found = _plan(end=_near(8.0, clicks=2))
    assert isinstance(found, TrimPlan)
    assert found.confidence == "check"
    found = _plan(_digital(25.0))
    assert isinstance(found, TrimPlan)
    assert found.confidence == "check"
    assert "can be deliberate" in found.reasons[-1]


@pytest.mark.parametrize(
    ("facts", "held"),
    [
        (SilenceFacts(named_pause=True), "silence_belongs"),
        (SilenceFacts(movement=True), "between_movements"),
        (SilenceFacts(continuous_album=True), "continuous_album"),
    ],
)
def test_silence_that_belongs_to_the_music_stays(facts: SilenceFacts, held: str) -> None:
    quiet = _digital(9.0)
    assert _plan(quiet, quiet, facts=facts) == held
    assert not silence_worth_reading(quiet, quiet, SilenceChoices(), facts)


def test_a_nearly_silent_track_is_never_reduced_to_a_moment() -> None:
    assert _plan(_digital(5.0), _digital(5.0), total=round(10.2 * _RATE)) == "silence_belongs"


# -- with another song -----------------------------------------------------------------------------


def _radio(
    start: EdgeEvidence | None = None,
    end: EdgeEvidence | None = None,
    quiet: tuple[EdgeQuiet, EdgeQuiet] = (_NONE, _NONE),
    **verdict: Any,
) -> TrimPlan:
    nothing = EdgeEvidence(0.0)
    found = plan_trim(
        FileEdges(_RATE, _TOTAL, *quiet),
        SilenceChoices(),
        SilenceFacts(),
        recording=RecordingVerdict(
            cut_start=start is not None,
            cut_end=end is not None,
            reasons=("Another song.",),
            **verdict,
        ),
        evidence=(start or nothing, end or nothing),
    )
    assert isinstance(found, TrimPlan)
    return found


def test_the_cut_lies_in_the_pause_with_the_lead_in_when_there_is_room() -> None:
    found = _radio(EdgeEvidence(12.0, other_ends_seconds=10.0, pause_seconds=2.0))
    assert found.keep_from == round(11.5 * _RATE)
    assert (found.start_reason, found.confidence) == ("previous_song", "check")
    # A short pause: right after the other song's last sound.
    found = _radio(EdgeEvidence(12.0, other_ends_seconds=11.8, pause_seconds=0.2))
    assert found.keep_from == round(11.82 * _RATE)
    # No pause at all: where the song begins.
    found = _radio(EdgeEvidence(12.0, other_ends_seconds=12.0))
    assert found.keep_from == 12 * _RATE


def test_where_songs_overlap_the_cut_is_where_the_other_one_has_gone() -> None:
    found = _radio(EdgeEvidence(12.0, other_ends_seconds=12.0, overlap_seconds=2.5))
    assert found.keep_from == round(14.5 * _RATE)
    assert (found.overlap_start_seconds, found.overlap_end_seconds) == (2.5, 0.0)


def test_the_next_song_is_cut_from_the_end() -> None:
    found = _radio(end=EdgeEvidence(8.0, other_ends_seconds=6.0, pause_seconds=2.0))
    assert (found.keep_from, found.keep_to) == (0, _TOTAL - round(7.5 * _RATE))
    assert (found.start_reason, found.end_reason) == (None, "next_song")


def test_another_song_and_certain_silence_are_one_proposal_to_check() -> None:
    found = _radio(
        EdgeEvidence(12.0, other_ends_seconds=12.0),
        quiet=(_digital(5.0), _digital(6.0)),
        offer="compare",
    )
    assert (found.start_reason, found.end_reason) == ("previous_song", "silence")
    assert found.keep_from == 12 * _RATE
    assert (found.confidence, found.offer) == ("check", "compare")
    assert len(found.reasons) == 2


def test_silence_beside_a_recording_that_is_left_alone_is_a_trim() -> None:
    found = _radio(quiet=(_digital(5.0), _NONE), held="longer_version")
    assert (found.offer, found.start_reason, found.confidence) == ("trim", "silence", "sure")


def test_two_copies_to_compare_need_no_cut() -> None:
    found = _radio(quiet=(_NONE, _digital(9.0)), offer="compare")
    assert (found.offer, found.confidence, found.reasons) == (
        "compare",
        "check",
        ("Another song.",),
    )
    assert (found.keep_from, found.keep_to) == (0, _TOTAL)
    assert (found.start_reason, found.end_reason) == (None, None)
