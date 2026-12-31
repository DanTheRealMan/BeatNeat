"""What the audio pages show for a known choice."""

from typing import Any

from beatneat.audio import tempo_signal
from beatneat.ui import audio_trim_words, leveling_choices, mood_map, mood_songs
from beatneat.ui.wrapping_check_box import WrappingCheckBox


def test_suggestion_counts_and_dot_agree_even_when_bands_disagree() -> None:
    song = mood_songs.MoodSong(
        "One.flac",
        "One",
        "",
        "",
        "suggested",
        mood_songs.Axis("Low", 0.99, None),
        mood_songs.Axis("Positive", 0.99, None, True),
        "Upbeat",
        0.98,
    )
    songs = mood_songs.MoodSongs([song])
    assert songs.corners["Upbeat"] == {0}
    assert songs.places[0][1] > 0.5


def test_map_names_leave_the_dots_clear(qtbot: Any) -> None:
    widget = mood_map.MoodMap()
    qtbot.addWidget(widget)
    widget.resize(560, 280)
    assert all(not widget._area().intersects(box) for box in widget._label_areas().values())


def test_no_short_single_key() -> None:
    for seconds in (2, 2.9, 9.99, 10):
        evidence = tempo_signal._WindowEvidence(
            "measured", key=tempo_signal._Key("C major", 1), seconds=seconds
        )
        result = tempo_signal._vote([evidence], planned=1)
        assert (result.initial_key is None) == (seconds < 10)
        assert result.key_agreements == int(seconds >= 10)


def test_lossy_warning_can_wrap_and_lossless_names_flac(qtbot: Any) -> None:
    widget = leveling_choices.LevelingChoices()
    qtbot.addWidget(widget)
    assert isinstance(widget.lossy_box, WrappingCheckBox)
    assert "FLAC" in widget.lossless_note.text()


def test_trim_counts_only_successful_reads() -> None:
    assert "130 files read" in audio_trim_words.looked(
        "completed", {"read": 136, "unreadable": 6}, ""
    )


def test_new_album_membership_name_keeps_reading_the_old_one() -> None:
    from beatneat.audio.loudness_tags import _name_from_key
    from beatneat.domain.loudness import ALBUM_MEMBERSHIP

    assert ALBUM_MEMBERSHIP == "BEATNEAT_REPLAYGAIN_ALBUM_MEMBERSHIP"
    assert _name_from_key("ID3:TXXX:MP3_CLEANER_REPLAYGAIN_ALBUM_MEMBERSHIP") == ALBUM_MEMBERSHIP


def test_a_saved_short_reading_cannot_reoffer_the_old_key() -> None:
    from beatneat.automation.tempo_key_review import _suggested
    from beatneat.config import UserSettings

    reading = {
        "status": "measured",
        "initial_key": "C major",
        "windows_read": 1,
        "analysed_seconds": 2.6,
    }
    assert "initial_key" not in _suggested(reading, UserSettings())


def test_short_reading_explains_the_missing_key_in_details() -> None:
    from beatneat.automation.tempo_key_review import TempoKeyReading
    from beatneat.ui.tempo_key_workbench import _key_words

    reading = TempoKeyReading(1, "Song", "blank", "measured", too_short=True)
    assert _key_words(reading) == "Too short to tell"


def test_confirm_as_measured_does_not_promise_a_conflicting_suggestion(qtbot: Any) -> None:
    from beatneat.ui.mood_pane import MoodPane

    song = mood_songs.MoodSong(
        "One.flac",
        "One",
        "",
        "",
        "suggested",
        mood_songs.Axis("Low", 0.99, None),
        mood_songs.Axis("Positive", 0.99, None, True),
        "Upbeat",
        0.98,
        review_id="one",
    )
    songs = mood_songs.MoodSongs([song])
    pane = MoodPane()
    qtbot.addWidget(pane)
    pane.show_pick(mood_songs.MoodPick(songs, songs.corners["Upbeat"]), "Upbeat")
    assert pane.confirm_pick_button.isEnabled()
    assert "Upbeat" not in pane.confirm_pick_button.text()
