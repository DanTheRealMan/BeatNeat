"""A missing reading must not hide a known one."""

from beatneat.ui.sound_calls import SoundFacts
from beatneat.ui.sound_picture import picture_lines


def test_after_only_and_before_only_have_one_marker_each():
    lines = picture_lines(SoundFacts(true_peak_dbtp=-1), SoundFacts(loudness_lufs=-15, seconds=3))
    assert len(lines) == 3
    level, peak, length = lines
    assert level.at_now is None and length.at_now is None
    assert "-15" in level.spoken and level.at_after is not None
    assert peak.at_now is not None and peak.at_after is None
    assert "known" in peak.after.lower()


def test_written_row_replaces_lossy_estimates_with_decoded_values():
    from beatneat.ui.sound_calls import read_row
    from beatneat.ui.sound_steps import _saved_song

    row = read_row(
        {
            "path": "song.wav",
            "status": "ready",
            "after": {
                "loudness_lufs": -5.9,
                "true_peak_dbtp": -1.6,
                "lossless": False,
                "estimated": True,
            },
        }
    )
    assert row.after.estimated
    saved = _saved_song(
        row,
        {
            "measured": {
                "loudness_lufs": -8.5,
                "true_peak_dbtp": -1.2,
                "range_lu": None,
                "attenuation_db": 1.32,
            }
        },
    )
    assert not saved.after.estimated
    assert (saved.after.loudness_lufs, saved.after.true_peak_dbtp) == (-8.5, -1.2)
    assert saved.attenuation_db == 1.32
