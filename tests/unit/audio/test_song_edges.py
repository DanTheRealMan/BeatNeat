"""Another song at the edge of a recording, against a clean copy and without one (0.9.1).

Every song here is made up (``tests/trim_songs``). A finding that cuts music which belongs to the
song is the one mistake that matters, so most of these files must be left alone.
"""

from __future__ import annotations

import wave
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from tests.trim_songs import (
    MP3_KINDS,
    RATE,
    broadcast,
    crossfaded,
    crowd,
    faded,
    faster,
    ffmpeg,
    hiss,
    joined,
    silence,
    song,
    write_song,
)

from beatneat.audio.edge_audio import read_whole
from beatneat.audio.song_edges import EdgeComparison, compare_edges, heard, pause_change
from beatneat.domain.edge_silence import quiet_pauses
from beatneat.domain.trim_evidence import (
    EdgeEvidence,
    RecordingFacts,
    RecordingVerdict,
    judge_recording,
)

np = pytest.importorskip("numpy")
pytestmark = pytest.mark.usefixtures("trim_song_cache")

if TYPE_CHECKING:
    from tests.trim_songs import Audio

_LENGTH = 100.0
_LEAD = 0.2


def _clean(seed: int = 11) -> Audio:
    """A finished song as a disc has it: a moment of silence, the music, and a fade-out."""

    return joined(silence(_LEAD), faded(song(seed, _LENGTH - _LEAD), end=5.0))


def _cut(audio: Audio, start: float, end: float | None = None) -> Audio:
    return audio[round(start * RATE) : None if end is None else round(end * RATE)]


def _compare(
    tmp_path: Path, file: Audio, copy: Audio, extra_start: float, extra_end: float, kind: str
) -> EdgeComparison | None:
    tool = ffmpeg()
    one = read_whole(write_song(tmp_path / "File.mp3", file, *MP3_KINDS[kind]), ffmpeg=tool)
    two = read_whole(write_song(tmp_path / "Copy.flac", copy), ffmpeg=tool)
    return compare_edges(one, two, extra_start=extra_start, extra_end=extra_end)


def _verdict(found: EdgeComparison | None, file: Audio, **facts: object) -> RecordingVerdict:
    assert found is not None
    known: dict[str, object] = {
        "file_seconds": len(file) / RATE,
        "copy_seconds": _LENGTH,
        "has_copy": True,
        "clean_copies": 1,
        **facts,
    }
    return judge_recording(found.start, found.end, RecordingFacts(**known))  # type: ignore[arg-type]


@pytest.mark.parametrize("kind", sorted(MP3_KINDS))
def test_the_previous_songs_end_is_found_to_the_hundredth(tmp_path: Path, kind: str) -> None:
    before = _cut(_clean(21), 85)
    file = joined(before[: -round(1.2 * RATE)], silence(0.4), _cut(_clean(), 0, 93))
    extra = len(before) / RATE - 1.2 + 0.4 + _LEAD
    found = _compare(tmp_path, file, _clean(), extra + 0.3, -7.2, kind)
    assert found is not None and found.match > 0.85
    assert found.start.extra_seconds == pytest.approx(extra, abs=0.06)
    assert found.start.pause_seconds == pytest.approx(0.4 + _LEAD, abs=0.1)
    assert found.end.extra_seconds < -4
    verdict = _verdict(found, file)
    assert (verdict.held, verdict.cut_start, verdict.cut_end) == (None, True, False)
    assert any("begins" in reason for reason in verdict.reasons)


@pytest.mark.parametrize("phase", [0.0, 0.0025, 0.005, 0.0075])
def test_the_pause_is_found_wherever_the_songs_first_note_falls(
    tmp_path: Path, phase: float
) -> None:
    """The note's own beginning can reach into the hundredth before it."""

    before = _cut(song(41, 100), 88.4 - phase)
    file = joined(before, silence(0.4), _cut(_clean(), 0, 88))
    found = _compare(tmp_path, file, _clean(), 12.0, -12.0, "cbr128")
    assert found is not None
    assert found.start.pause_seconds == pytest.approx(0.4 + _LEAD, abs=0.1)
    assert found.start.other_ends_seconds == pytest.approx(11.6 + phase, abs=0.05)


_OWN = 9.0


def _edge(tmp_path: Path, file: Audio, seed: int, kind: str = "cbr128") -> EdgeEvidence:
    found = _compare(tmp_path, file, _clean(seed), _OWN, -8.0, kind)
    assert found is not None
    return found.start


@pytest.mark.parametrize("seed", [41, 42, 43])
@pytest.mark.parametrize("sent", [False, True], ids=["as it is", "from a station"])
def test_at_a_hard_switch_nothing_overlaps_and_the_songs_first_note_stays(
    tmp_path: Path, seed: int, sent: bool
) -> None:
    file = joined(song(seed + 100, _OWN), _cut(_clean(seed), _LEAD, 92))
    found = _edge(tmp_path, broadcast(file) if sent else file, seed)
    assert found.extra_seconds == pytest.approx(_OWN, abs=0.03)
    assert found.overlap_seconds == 0.0
    assert found.pause_seconds < 0.1


@pytest.mark.parametrize("seed", [41, 42, 43])
@pytest.mark.parametrize("sent", [False, True], ids=["as it is", "from a station"])
def test_under_a_crossfade_the_cut_waits_until_the_other_song_has_nearly_gone(
    tmp_path: Path, seed: int, sent: bool
) -> None:
    file = crossfaded(song(seed + 100, _OWN + 2), _cut(_clean(seed), _LEAD, 92), 3.0)
    found = _edge(tmp_path, broadcast(file) if sent else file, seed)
    assert found.extra_seconds == pytest.approx(_OWN - 1, abs=0.03)
    # Once it is far under this song it is not heard any more: the cut does not wait for it. What
    # a station does to the sound hides it sooner; then the cut lies on the other song's side.
    assert (0.5 if sent else 1.5) <= found.overlap_seconds <= 3.0


@pytest.mark.parametrize("seed", [41, 42])
def test_hiss_and_an_offset_hide_no_break(tmp_path: Path, seed: int) -> None:
    file = joined(song(seed + 100, _OWN - 0.4), silence(0.4), _cut(_clean(seed), 0, 92))
    for changed in (file + hiss(seed, len(file) / RATE, -48), file * 0.9 + 0.02):
        found = _edge(tmp_path, changed, seed)
        assert found.pause_seconds == pytest.approx(0.4 + _LEAD, abs=0.1)
        assert found.other_ends_seconds == pytest.approx(_OWN - 0.4, abs=0.05)


@pytest.mark.parametrize("intro_db", [0.0, -46.0], ids=["opposite phase", "very quiet"])
def test_the_songs_own_intro_is_heard_however_it_is_made(tmp_path: Path, intro_db: float) -> None:
    """Two channels that cancel each other, and an intro at about -62 dBFS."""

    turned = intro_db == 0.0
    intro = song(341, 6) * 0.4 * 10 ** (intro_db / 20)
    rest, before = song(41, 94), song(141, 12)
    sides = [joined(intro, rest), joined(-intro if turned else intro, rest)]
    clean = [joined(silence(0.2), faded(side, end=4)) for side in sides]
    file = [joined(before, silence(0.3), side[: 80 * RATE]) for side in sides]
    one = read_whole(_stereo(tmp_path / "File.wav", *file), ffmpeg=ffmpeg())
    two = read_whole(_stereo(tmp_path / "Clean.wav", *clean), ffmpeg=ffmpeg())
    found = compare_edges(one, two, extra_start=12.1, extra_end=-20.0)
    assert found is not None
    assert found.start.extra_seconds == pytest.approx(12.3, abs=0.05)
    assert found.start.pause_seconds == pytest.approx(0.3, abs=0.1)


def _stereo(path: Path, left: Audio, right: Audio) -> Path:
    values = np.round(np.stack((left, right), axis=1) * 32_767).astype("<i2")
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(2)
        stream.setsampwidth(2)
        stream.setframerate(RATE)
        stream.writeframes(values.tobytes())
    return path


def test_a_station_that_changes_the_sound_and_the_speed_is_still_lined_up(tmp_path: Path) -> None:
    before = _cut(song(31, 100), 88)
    file = broadcast(faster(joined(before, silence(0.3), _cut(_clean(), 0, 92)), 0.004))
    extra = (12.3 + _LEAD) / 1.004
    found = _compare(tmp_path, file, _clean(), 12.0, -8.0, "cbr128")
    assert found is not None
    # It is lined up some seconds into the song, where the other speed has moved it a little.
    assert found.start.extra_seconds == pytest.approx(extra, abs=0.1)
    assert _verdict(found, file).held is None


def test_where_the_songs_overlap_the_cut_waits_for_the_other_song_to_go(tmp_path: Path) -> None:
    before = _cut(song(41, 100), 85)
    file = crossfaded(before, _cut(_clean(), 0, 92), 3.0)
    found = _compare(tmp_path, file, _clean(), 12.0, -8.0, "cbr320")
    assert found is not None
    assert found.start.extra_seconds == pytest.approx(12.0 + _LEAD, abs=0.1)
    assert 1.5 <= found.start.overlap_seconds <= 3.5
    # Without a break between the songs the rest of the folder has to speak for it too.
    assert _verdict(found, file).held == "longer_version"
    verdict = _verdict(found, file, same_shift=2)
    assert (verdict.held, verdict.offer) == (None, "compare")
    assert any("overlap" in reason for reason in verdict.reasons)


def test_the_next_song_at_the_end_is_the_same_the_other_way_round(tmp_path: Path) -> None:
    after = _cut(song(51, 100), 0, 9)
    file = joined(_cut(_clean(), 6), silence(0.5), after)
    found = _compare(tmp_path, file, _clean(), -6.0, 9.5, "vbr0")
    assert found is not None
    # The song has ended where its fade-out can no longer be heard.
    assert 9.5 <= found.end.extra_seconds <= 10.2
    assert found.start.extra_seconds == pytest.approx(-6.0 + _LEAD, abs=0.1)
    verdict = _verdict(found, file)
    assert (verdict.held, verdict.cut_start, verdict.cut_end) == (None, False, True)


# -- left alone ------------------------------------------------------------------------------------


def test_the_songs_own_longer_intro_is_left_alone(tmp_path: Path) -> None:
    """An album version beside its radio edit: the extra part is the same band going on."""

    whole = song(61, _LENGTH + 14)
    file = faded(whole, start=0.05, end=5)
    edit = faded(_cut(whole, 14), start=0.05, end=5)
    found = _compare(tmp_path, file, edit, 14.0, 0.0, "cbr128")
    verdict = _verdict(found, file)
    assert verdict.held in {"own_lead", "same_song", "unclear"}


def test_a_lead_in_that_starts_quietly_is_the_songs_own(tmp_path: Path) -> None:
    """Rain, a spoken word or a drone before the music fades in with the record."""

    lead = faded(song(71, 12), start=6.0)
    file = joined(lead, _clean())
    found = _compare(tmp_path, file, _clean(), 12.0, 0.0, "vbr2")
    verdict = _verdict(found, file)
    assert verdict.held == "own_lead"


def test_applause_after_a_live_song_is_left_alone(tmp_path: Path) -> None:
    live = joined(song(81, _LENGTH), crowd(1, 10))
    file = joined(live, crowd(2, 12))
    found = _compare(tmp_path, file, live, 0.0, 12.0, "cbr128")
    assert found is not None
    verdict = _verdict(found, file, copy_seconds=len(live) / RATE)
    assert verdict.held is not None


def test_another_song_altogether_does_not_line_up(tmp_path: Path) -> None:
    found = _compare(tmp_path, song(91, _LENGTH), song(92, _LENGTH), 10.0, 0.0, "cbr320")
    assert found is None


# -- without a clean copy --------------------------------------------------------------------------


def _split(audio: Audio) -> RecordingVerdict:
    """What the finder does at the start of a file that has no copy."""

    from tests.trim_songs import pcm

    from beatneat.audio.edge_audio import levels_of
    from beatneat.domain.trim_evidence import EdgeEvidence

    data = pcm(audio[: 45 * RATE])
    pauses = quiet_pauses(
        levels_of(data, RATE, 2), level_db=-60, minimum_seconds=0.15, after_seconds=2
    )
    assert pauses
    start = pause_change(heard(data, RATE, 2), pauses[0])
    return judge_recording(
        start, EdgeEvidence(0.0, abrupt=True), RecordingFacts(file_seconds=len(audio) / RATE)
    )


def test_another_song_is_heard_without_a_copy_too() -> None:
    file = joined(_cut(_clean(101), 88, 96), silence(0.5), _cut(_clean(102), 0, 90))
    verdict = _split(file)
    assert (verdict.held, verdict.cut_start, verdict.offer) == (None, True, "trim")


def test_a_pause_inside_one_song_is_not_another_song() -> None:
    music = song(111, 90)
    file = joined(music[: 8 * RATE], silence(0.6), music[8 * RATE :])
    assert _split(file).held is not None
