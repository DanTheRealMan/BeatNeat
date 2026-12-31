"""Sound and playback information for synthetic leveling previews."""

from types import SimpleNamespace

import pytest

from beatneat.application.mutation_plan import PathIdentity
from beatneat.audio.loudness import LoudnessMeasurement
from beatneat.automation.audio_leveling_operations import MeasuredLevel, _preview_one
from beatneat.automation.audio_leveling_writes import _LevelingWriter
from beatneat.domain.audio_leveling import LevelingMethod, LevelingMode, LevelingOptions
from beatneat.domain.loudness import R128_ALBUM_GAIN, R128_TRACK_GAIN, TRACK_GAIN


def _track(tmp_path, tags=()):
    source = tmp_path / "Track.mp3"
    return MeasuredLevel(
        source=source,
        status="measured",
        identity=PathIdentity(source, 1, 1, "a" * 64),
        loudness=LoudnessMeasurement(((-19260, 1),), 0.2),
        existing_tags=tags,
    )


@pytest.mark.parametrize("tags", [(), (TRACK_GAIN,)])
def test_no_whole_step_explains_the_difference_and_offers_to_clear(tmp_path, tags):
    options = LevelingOptions(method=LevelingMethod.MP3, missing_only=False)
    item = _preview_one(
        _track(tmp_path, tags), options, None, SimpleNamespace(backup_directory=None), files=False
    )
    assert item.status == ("ready" if tags else "skipped")
    assert "1.26" in item.reason
    if tags:
        assert item.mp3_steps == 0 and "Remove" in item.reason


def test_both_uses_the_reviewed_opus_tags_after_encoding(tmp_path):
    from beatneat.automation.audio_leveling_operations import LevelingItem

    options = LevelingOptions(
        mode=LevelingMode.BOTH, method=LevelingMethod.REENCODE, target_lufs=-23
    )
    path = tmp_path / "Song.opus"
    writer = object.__new__(_LevelingWriter)
    writer.binding = SimpleNamespace(options=options)
    writer.result_loudness = {path: LoudnessMeasurement(((-24000, 1),), 0.1)}
    writer.transaction = SimpleNamespace(retag_prepared=lambda stage, prepare: prepare)
    writer._tag_stage = lambda item, tags, clear: dict(tags.items)
    item = LevelingItem(source=path, target=path, native_r128=True)
    (tags,) = writer._tag_result_group([None], [item])
    assert R128_TRACK_GAIN in tags and R128_ALBUM_GAIN in tags
    assert TRACK_GAIN not in tags


def test_quiet_blocks_can_enter_after_gain():
    from beatneat.audio.loudness import R128Meter
    from beatneat.audio.quality_analysis import _Run
    from beatneat.automation.audio_leveling_operations import _gain
    from beatneat.domain.audio_leveling import LevelingOptions

    meter = R128Meter(False)
    for i in range(200):
        meter.feed(f"frame:{i} pts:1\nlavfi.r128.M={-57 if i < 20 else -71.4}\n".encode())
    run = _Run(returncode=0)
    run.tail = ["Peak level dB: -54.00"]
    data = meter.result(run)
    assert len(data.blocks) == 2
    assert data.integrated_lufs == pytest.approx(-57)
    planned = _gain(LevelingOptions(), data)
    assert data.after_gain(planned.gain_db) == pytest.approx(-18, abs=0.011)


def test_both_playback_peaks_use_this_track(tmp_path):
    from beatneat.automation.audio_leveling_operations import _gain

    options = LevelingOptions(mode=LevelingMode.BOTH)
    album = LoudnessMeasurement(((-10000, 1),), 0.7)
    item = _preview_one(
        _track(tmp_path),
        options,
        (_gain(options, album), album, "a" * 64),
        SimpleNamespace(backup_directory=None),
        files=False,
    )
    assert item.track_peak_dbtp == pytest.approx(-13.9794 + item.track_gain_db, abs=0.001)
    assert item.album_peak_dbtp == pytest.approx(-13.9794 + item.album_gain_db, abs=0.001)


def test_activity_names_the_playback_tags():
    from beatneat.application.activity_feed import _conversion_track

    entry = SimpleNamespace(
        state="COMMITTED",
        scope="Song.opus",
        message="The verified conversion is ready.",
        started={"write_kind": "audio_leveling"},
        outcome={"verification": "identical_pcm"},
    )
    assert "playback tags" in str(_conversion_track(entry, frozenset()))


def test_written_row_shows_measured_peak_instead_of_estimate(tmp_path):
    from beatneat.automation.audio_leveling_operations import LevelingItem
    from beatneat.domain.audio_leveling import GainMethod
    from beatneat.ui.leveling_workbench import LevelingWorkbench, _Reading

    item = LevelingItem(
        source=tmp_path / "Song.mp3",
        status="ready",
        true_peak_dbtp=-1,
        gain_method=GainMethod.MP3_FRAME_GAIN,
        applied_gain_db=1.5,
    )
    reading = _Reading(item, LevelingOptions(method=LevelingMethod.MP3))
    row = LevelingWorkbench._written_row(
        reading.with_result({"outcome": {"output_true_peak_dbtp": -1.14}})
    )
    assert row.sort[3] == -1.14
