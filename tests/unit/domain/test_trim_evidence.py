"""When another song at an edge may be proposed, and everything that must be left alone (0.9.1)."""

from __future__ import annotations

from dataclasses import fields, replace

import pytest

from beatneat.domain.trim_evidence import (
    HELD_TEXT,
    AlbumJoins,
    EdgeEvidence,
    HeldReason,
    RecordingFacts,
    RecordingVerdict,
    SoundChange,
    TrackEdges,
    album_joins,
    judge_recording,
    movement_of_a_work,
    names_live,
    names_medley,
    names_pause,
    recorders_shift,
    same_shift,
)

_OTHER = SoundChange(8.0, 0.1)
_SAME = SoundChange(2.0, 0.9)
# Twelve seconds of another song, a pause, then this one, which stops twelve seconds early.
_PREVIOUS = EdgeEvidence(
    12.0,
    heard_seconds=11.0,
    other_ends_seconds=11.6,
    pause_seconds=0.4,
    abrupt=True,
    copy_natural=True,
    speech=0.0,
    noise=0.1,
    change=_OTHER,
)
_CUT_SHORT = EdgeEvidence(-9.0, abrupt=True, copy_natural=True)
_NOTHING = EdgeEvidence(0.0)
_TWO_FILES = RecordingFacts(
    file_seconds=203.0, recording_seconds=200.0 - 4.0, copy_seconds=199.0, has_copy=True
)
# The same two files, and three more songs of the folder that were cut late by as much.
_FOLDER = replace(_TWO_FILES, same_shift=3)


def test_another_song_is_a_question_and_has_no_other_confidence() -> None:
    """There is nothing a verdict could say "Sure" or "Likely" with."""

    assert "confidence" not in {field.name for field in fields(RecordingVerdict)}
    found = judge_recording(_PREVIOUS, _CUT_SHORT, _TWO_FILES)
    assert (found.held, found.cut_start, found.cut_end) == (None, True, False)
    # The two copies are compared first.
    assert found.offer == "compare"
    # What is measured is said as it is, and what it can mean only as a possibility.
    assert found.reasons[:4] == (
        "Lined up with another copy, that copy begins 12.0 s into this file.",
        "The file starts in the middle of sound.",
        "0.4 s of silence lies between the two parts.",
        "The two parts sound different (another sound, other notes), so the first may be another "
        "song.",
    )
    assert found.reasons[4].endswith("before that copy ends, as a recorder that cuts late does.")


@pytest.mark.parametrize(
    "start",
    [
        pytest.param(_PREVIOUS, id="another sound and a break"),
        pytest.param(replace(_PREVIOUS, change=SoundChange(4.5, 0.4)), id="only a break"),
        pytest.param(replace(_PREVIOUS, pause_seconds=0.0), id="only another sound"),
    ],
)
def test_the_folder_speaks_for_a_recording(start: EdgeEvidence) -> None:
    found = judge_recording(start, _CUT_SHORT, _FOLDER)
    assert (found.held, found.offer, found.cut_start) == (None, "compare", True)
    assert "3 other songs of its folder differ from their copies in the same way." in found.reasons
    # As long as its recording, it is not cut at all.
    facts = replace(_FOLDER, file_seconds=200.0, recording_seconds=None, copy_seconds=199.0)
    found = judge_recording(start, _CUT_SHORT, facts)
    assert (found.held, found.cut_start) == (None, False)
    assert found.reasons[1] == "The file is as long as the other copy, so nothing is cut."
    assert "can't tell which of the two is complete" in found.reasons[0]


def test_the_other_end_works_the_same_way() -> None:
    found = judge_recording(_CUT_SHORT, _PREVIOUS, _TWO_FILES)
    assert (found.held, found.cut_start, found.cut_end) == (None, False, True)
    assert "goes on for 12.0 s after that copy ends" in found.reasons[0]


@pytest.mark.parametrize(
    "start",
    [
        pytest.param(replace(_PREVIOUS, change=SoundChange(4.5, 0.4)), id="only a break"),
        pytest.param(replace(_PREVIOUS, pause_seconds=0.0), id="only another sound"),
    ],
)
@pytest.mark.parametrize("facts", [_TWO_FILES, replace(_TWO_FILES, same_shift=1)])
def test_two_files_alone_need_a_break_and_another_sound(
    start: EdgeEvidence, facts: RecordingFacts
) -> None:
    assert judge_recording(start, _CUT_SHORT, facts).held == "longer_version"


def test_the_folder_says_nothing_beside_a_copy_of_the_wrong_length() -> None:
    crossfade = replace(_PREVIOUS, pause_seconds=0.0)
    facts = replace(_FOLDER, file_seconds=200.0, recording_seconds=201.0, copy_seconds=190.0)
    assert judge_recording(crossfade, _CUT_SHORT, facts).held == "longer_version"
    assert judge_recording(_PREVIOUS, _CUT_SHORT, facts).held == "length_matches"


@pytest.mark.parametrize("facts", [_TWO_FILES, _FOLDER])
@pytest.mark.parametrize("last", [_NOTHING, _PREVIOUS, replace(_CUT_SHORT, abrupt=False)])
def test_a_longer_start_or_end_than_the_copy_has_is_no_evidence(
    facts: RecordingFacts, last: EdgeEvidence
) -> None:
    """An extended mix or an album version has that too."""

    facts = replace(facts, file_seconds=220.0)
    intro = replace(_PREVIOUS, pause_seconds=0.0)
    ending = replace(last, pause_seconds=0.0)
    for start, end in ((intro, ending), (ending, intro)):
        assert judge_recording(start, end, facts).held == "longer_version"
    # With a break and a sound of its own it is a question.
    found = judge_recording(_PREVIOUS, last, facts)
    assert (found.held, found.offer) == (None, "compare")


@pytest.mark.parametrize("end", [_NOTHING, replace(_NOTHING, abrupt=True), _PREVIOUS])
def test_without_another_copy_there_is_nothing_to_compare(end: EdgeEvidence) -> None:
    facts = RecordingFacts(file_seconds=212.0, recording_seconds=200.0, bit_rate_kbps=128)
    found = judge_recording(_PREVIOUS, end, facts)
    assert (found.held, found.offer) == (None, "trim")
    # And more has to speak for it.
    few = replace(_PREVIOUS, pause_seconds=0.0, change=SoundChange(4.5, 0.4))
    facts = RecordingFacts(file_seconds=212.0)
    assert judge_recording(few, _NOTHING, facts).held == "unclear"


def test_the_mark_of_a_recorder_is_a_shift_between_natural_edges() -> None:
    assert recorders_shift(_PREVIOUS, _CUT_SHORT) == 12.0
    assert recorders_shift(_CUT_SHORT, _PREVIOUS) == -12.0
    for start, end in (
        (_PREVIOUS, _NOTHING),
        (_PREVIOUS, _PREVIOUS),
        (_PREVIOUS, replace(_CUT_SHORT, extra_seconds=-3.0)),
        (_PREVIOUS, replace(_CUT_SHORT, extra_seconds=-30.0)),
        (_PREVIOUS, replace(_CUT_SHORT, abrupt=False)),
        (_PREVIOUS, replace(_CUT_SHORT, copy_natural=False)),
        (replace(_PREVIOUS, copy_natural=False), _CUT_SHORT),
        (replace(_PREVIOUS, abrupt=False), _CUT_SHORT),
        (replace(_PREVIOUS, pause_seconds=0.0, change=_SAME), _CUT_SHORT),
    ):
        assert recorders_shift(start, end) is None
    assert same_shift(16.3, 14.2) and same_shift(-6.0, -8.5) and same_shift(40.0, 31.0)
    assert not same_shift(16.0, 9.0) and not same_shift(12.0, -12.0)


_TALK = replace(_PREVIOUS, speech=0.9)
_FIVE = replace(_TALK, extra_seconds=5.0)
_LATE = (
    "This file starts with about 12 s of something else and ends about 9 s early. The other copy "
    "is complete."
)


@pytest.mark.parametrize(
    ("start", "facts", "why"),
    [
        pytest.param(_TALK, _TWO_FILES, "speech", id="speech before the song"),
        pytest.param(_TALK, _FOLDER, "speech", id="speech, whatever the folder says"),
        pytest.param(
            _PREVIOUS,
            replace(_TWO_FILES, file_seconds=200.0, recording_seconds=199.0),
            "as long as its recording",
            id="as long as its recording, and alone in its folder",
        ),
    ],
)
def test_a_shifted_file_that_is_not_cut_is_still_shown_beside_its_copy(
    start: EdgeEvidence, facts: RecordingFacts, why: str
) -> None:
    found = judge_recording(start, _CUT_SHORT, facts)
    assert (found.held, found.offer) == (None, "compare")
    assert not (found.cut_start or found.cut_end)
    assert found.reasons[0] == _LATE
    assert why in found.reasons[1] and "nothing is cut" in found.reasons[1]
    # Cut early it is the other way round.
    found = judge_recording(_CUT_SHORT, start, facts)
    assert found.reasons[0] == (
        "This file starts about 9 s late and ends with about 12 s of something else. The other "
        "copy is complete."
    )


@pytest.mark.parametrize(
    ("start", "end", "facts", "held"),
    [
        # A spoken intro that the other copy has not, and nothing missing at the end.
        pytest.param(_TALK, _NOTHING, _TWO_FILES, "spoken_intro", id="a spoken intro"),
        pytest.param(
            _TALK, replace(_NOTHING, abrupt=True), _TWO_FILES, "spoken_intro", id="and a hard end"
        ),
        pytest.param(
            _TALK,
            replace(_CUT_SHORT, extra_seconds=-4.9),
            _TWO_FILES,
            "spoken_intro",
            id="4.9 s short",
        ),
        pytest.param(
            replace(_FIVE, extra_seconds=4.9),
            replace(_CUT_SHORT, extra_seconds=-5.0),
            _TWO_FILES,
            "spoken_intro",
            id="4.9 s late",
        ),
        # Music that only starts earlier may be what the other copy lost.
        pytest.param(
            replace(_PREVIOUS, change=None), _CUT_SHORT, _TWO_FILES, "longer_version", id="music"
        ),
        # A longer version with a hard end lacks something too, but not about as much.
        pytest.param(
            _TALK,
            replace(_CUT_SHORT, extra_seconds=-7.5),
            _TWO_FILES,
            "spoken_intro",
            id="far less",
        ),
        pytest.param(
            _TALK,
            replace(_CUT_SHORT, extra_seconds=-18.5),
            _TWO_FILES,
            "spoken_intro",
            id="far more",
        ),
        pytest.param(
            _TALK, replace(_CUT_SHORT, abrupt=False), _TWO_FILES, "spoken_intro", id="it fades out"
        ),
        pytest.param(
            _TALK,
            _CUT_SHORT,
            replace(_TWO_FILES, other_version=True),
            "other_version",
            id="a version",
        ),
        pytest.param(_TALK, _CUT_SHORT, replace(_TWO_FILES, live=True), "live", id="a live one"),
        pytest.param(
            _TALK,
            _CUT_SHORT,
            replace(_TWO_FILES, file_seconds=200.0, recording_seconds=201.0, copy_seconds=190.0),
            "spoken_intro",
            id="the copy is the odd one",
        ),
    ],
)
def test_without_the_whole_shift_nothing_is_shown(
    start: EdgeEvidence, end: EdgeEvidence, facts: RecordingFacts, held: HeldReason
) -> None:
    found = judge_recording(start, end, facts)
    assert found.held == held


@pytest.mark.parametrize(
    "facts",
    [
        replace(_TWO_FILES, recording_seconds=None),
        replace(_TWO_FILES, recording_seconds=210.0),
        # Several copies of the single beside one album version agree too.
        replace(_TWO_FILES, recording_seconds=None, clean_copies=3),
        # So do the neighbours, when every song of the album has an opening of its own.
        replace(_FOLDER, recording_seconds=None),
    ],
)
def test_a_copy_is_called_complete_only_with_proof(facts: RecordingFacts) -> None:
    """The other copy may be the one that lost its first seconds, and this file the good one."""

    found = judge_recording(_TALK, _CUT_SHORT, facts)
    assert (found.held, found.offer) == (None, "compare")
    assert found.reasons[0] == (
        "This file starts with about 12 s that the other copy doesn't have, and ends about 9 s "
        "earlier. BeatNeat can't tell which of the two is complete."
    )
    found = judge_recording(_CUT_SHORT, _TALK, facts)
    assert found.reasons[0] == (
        "This file starts about 9 s later than the other copy, and goes on for about 12 s after "
        "it. BeatNeat can't tell which of the two is complete."
    )


def test_five_seconds_at_both_ends_are_enough() -> None:
    found = judge_recording(_FIVE, replace(_CUT_SHORT, extra_seconds=-5.0), _TWO_FILES)
    assert (found.held, found.offer) == (None, "compare")


# -- never proposed --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "end", "facts", "held"),
    [
        pytest.param(
            _PREVIOUS, _CUT_SHORT, replace(_TWO_FILES, live=True), "live", id="a live recording"
        ),
        pytest.param(
            replace(_PREVIOUS, noise=0.7), _NOTHING, _TWO_FILES, "live", id="applause at the edge"
        ),
        pytest.param(
            _PREVIOUS, _CUT_SHORT, replace(_TWO_FILES, medley=True), "medley", id="a medley"
        ),
        pytest.param(
            _PREVIOUS,
            _CUT_SHORT,
            replace(_TWO_FILES, continuous_album=True),
            "continuous_album",
            id="an album that plays on",
        ),
        pytest.param(
            _PREVIOUS,
            _NOTHING,
            replace(_TWO_FILES, joined_start=True),
            "continuous_album",
            id="the track before runs into this one",
        ),
        pytest.param(
            replace(_PREVIOUS, abrupt=False), _NOTHING, _TWO_FILES, "own_lead", id="its own lead-in"
        ),
        pytest.param(
            replace(_PREVIOUS, change=_SAME, pause_seconds=0.0),
            _NOTHING,
            _TWO_FILES,
            "same_song",
            id="a longer version of the song",
        ),
        pytest.param(
            _PREVIOUS,
            _CUT_SHORT,
            replace(_TWO_FILES, other_version=True),
            "other_version",
            id="the copy is a radio edit",
        ),
        pytest.param(
            replace(_PREVIOUS, copy_natural=False, pause_seconds=0.0),
            _NOTHING,
            _TWO_FILES,
            "own_lead",
            id="the copy itself was cut there",
        ),
        pytest.param(
            _PREVIOUS,
            _NOTHING,
            replace(_TWO_FILES, other_copy_start=True),
            "other_copy_has_it",
            id="another copy has the same start",
        ),
        pytest.param(
            _PREVIOUS,
            _NOTHING,
            RecordingFacts(file_seconds=200.0, recording_seconds=200.0),
            "length_matches",
            id="as long as its recording",
        ),
        pytest.param(
            replace(_PREVIOUS, extra_seconds=1.5),
            _NOTHING,
            _TWO_FILES,
            "unclear",
            id="a moment only",
        ),
        pytest.param(
            replace(_PREVIOUS, heard_seconds=0.2),
            _NOTHING,
            _TWO_FILES,
            "unclear",
            id="only silence and a click before the song",
        ),
    ],
)
def test_audio_that_can_belong_to_the_song_is_left_alone(
    start: EdgeEvidence, end: EdgeEvidence, facts: RecordingFacts, held: HeldReason
) -> None:
    found = judge_recording(start, end, facts)
    assert found.held == held
    assert HELD_TEXT[held]
    # The same at the other end.
    mirrored = replace(
        facts,
        other_copy_start=facts.other_copy_end,
        other_copy_end=facts.other_copy_start,
        joined_start=facts.joined_end,
        joined_end=facts.joined_start,
    )
    assert judge_recording(end, start, mirrored).held == held


@pytest.mark.parametrize("facts", [_TWO_FILES, RecordingFacts(file_seconds=240.0)])
@pytest.mark.parametrize("pause", [2.0, 4.4, 10.0])
def test_a_hidden_track_stays(facts: RecordingFacts, pause: float) -> None:
    hidden = replace(_PREVIOUS, extra_seconds=34.0, pause_seconds=pause)
    marked = replace(_CUT_SHORT, extra_seconds=-30.0)
    for start in (_NOTHING, replace(_NOTHING, abrupt=True), marked):
        assert judge_recording(start, hidden, facts).held == "hidden_track"


def test_the_length_protects_a_file() -> None:
    """It is shown beside its copy at most, and left alone when only a moment is missing."""

    facts = replace(_FOLDER, file_seconds=200.0, recording_seconds=199.0)
    found = judge_recording(_PREVIOUS, _CUT_SHORT, facts)
    assert (found.held, found.offer) == (None, "compare")
    assert not (found.cut_start or found.cut_end)
    short = replace(_PREVIOUS, extra_seconds=4.0), replace(_CUT_SHORT, extra_seconds=-4.0)
    assert judge_recording(*short, facts).held == "length_matches"


# -- names and albums ------------------------------------------------------------------------------


def test_names_that_say_what_a_track_is() -> None:
    assert names_medley("Summer Medley", None)
    assert names_medley("First / Second / Third")
    assert names_medley(None, "Club Nights (Continuous Mix)")
    assert not names_medley("Remix of a Song", "Greatest Hits", "AC/DC - Song")
    assert names_live("Song (Live at the Hall)", None) and names_live(None, "Unplugged")
    assert not names_live("Live and Let Go", "Alive")
    assert names_pause("[Silence]") and names_pause("Hidden Track")
    assert not names_pause("Song", None)
    assert movement_of_a_work("II. Andante con moto", None)
    assert movement_of_a_work("Anything", "Classical")


def _album(*edges: tuple[float, float]) -> AlbumJoins:
    return album_joins(
        TrackEdges(f"track {number}", 1, number, start, end)
        for number, (start, end) in enumerate(edges, 1)
    )


def test_an_album_whose_tracks_run_into_each_other_is_continuous() -> None:
    found = _album((-90, -20), (-21, -19), (-20, -22), (-21, -90))
    assert found.continuous
    assert found.starts == {"track 2", "track 3", "track 4"}
    assert found.ends == {"track 1", "track 2", "track 3"}


def test_one_segue_protects_only_its_two_tracks() -> None:
    quiet = (-90.0, -90.0)
    found = _album(quiet, (-90, -25), (-24, -90), quiet, quiet, quiet)
    assert not found.continuous
    assert (found.ends, found.starts) == ({"track 2"}, {"track 3"})


def test_two_files_of_one_number_say_nothing_about_their_neighbours() -> None:
    found = album_joins(
        [
            TrackEdges("a", 1, 1, -90, -20),
            TrackEdges("b", 1, 1, -90, -20),
            TrackEdges("c", 1, 2, -20, -20),
            TrackEdges("d", 2, 3, -20, -20),
        ]
    )
    assert found == AlbumJoins()
