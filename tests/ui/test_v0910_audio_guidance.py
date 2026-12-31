"""Decisions that were unclear with no backup folder or no fingerprints."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from beatneat.application.duplicate_service import LookAlikeCoverage
from beatneat.application.look_alikes import CheckedScope
from beatneat.audio.quality_analysis import MEASUREMENT_DECODER_UNAVAILABLE
from beatneat.automation.duplicate_copy_operations import REFUSAL_MESSAGES
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import review_messages as words
from beatneat.ui.audio_trim_words import looked
from beatneat.ui.backup_compare_tool import BackupCompareTool
from beatneat.ui.duplicate_refusals import display_reasons
from beatneat.ui.format_conversion_files import plan_row
from beatneat.ui.look_alikes_page import LookAlikesPage
from beatneat.ui.measuring_page import _run_error


@pytest.mark.parametrize(
    "reason",
    [
        MEASUREMENT_DECODER_UNAVAILABLE,
        "Choose a working FFmpeg executable before measuring tempo and key.",
        "Choose working FFmpeg and FFprobe executables in Settings.",
    ],
)
def test_a_stopped_measurement_names_the_setting(reason: str) -> None:
    status = "failed" if "FFprobe" in reason else "paused"
    message = _run_error({"status": status, "error": {"message": reason}})
    assert "Formats and conversion" in message
    if status == "paused":
        assert "Continue" in message
    else:
        assert "FFprobe" in message
    custom = reason + " Another problem."
    assert _run_error({"error": {"message": custom}}) == custom


def test_trim_names_the_setting_when_no_song_could_be_read() -> None:
    error = "Set the ffmpeg executable in Settings to look for songs to trim."
    assert "Formats and conversion" in looked("failed", {}, error)
    assert looked("failed", {}, error + " More.") == error + " More."


def test_only_offer_continue_for_a_failed_run_that_can_resume() -> None:
    message = "Choose a working FFmpeg executable before measuring tempo and key."
    run = {"status": "failed", "error": {"message": message}}
    assert "Continue" not in _run_error(run)
    assert "Continue" in _run_error({**run, "controls": {"resume": True}})


@pytest.mark.parametrize(
    "why",
    [
        "ffmpeg executable 'reader' was not found; WAV and SHN conversion to FLAC is disabled.",
        "ffprobe was not found next to reader or on PATH; "
        "WAV and SHN conversion to FLAC is disabled.",
    ],
)
def test_an_mp3_conversion_never_blames_wav_and_shn(why: str) -> None:
    item = {"source": "Low tide.mp3", "status": "unavailable", "reason": why}
    row = plan_row(item)
    assert row.state == "left" and "WAV and SHN" not in row.why
    assert "reader" in row.why and "Formats and conversion" in row.why
    assert plan_row(item | {"reason": why + " More."}).why == why + " More."


def test_a_local_removal_can_also_need_a_folder_for_undo() -> None:
    why = display_reasons["backup_directory_required"]
    assert why == REFUSAL_MESSAGES["backup_directory_required"]
    assert "network share" not in why
    assert "Undo" in why and "Recovery folder" in why


def test_the_glitch_option_explains_which_mp3s_qualify() -> None:
    note = words.DECODE_CHOICE_STREAM_NOTE()
    assert "full decode" in note and "still need" in note


def test_compare_names_the_setting_and_how_to_enter_a_pair() -> None:
    from types import SimpleNamespace

    service = SimpleNamespace(_settings=lambda: SimpleNamespace(genre_restore_mirror_roots=[]))
    text = BackupCompareTool().coverage(service, {})
    assert "mirror folders" in text and "=" in text and "Settings" in text


def test_look_alikes_explains_why_check_is_off_and_how_to_start(qtbot: Any, tmp_path: Path) -> None:
    engine = create_database(tmp_path / "songs.sqlite3")
    page = LookAlikesPage(
        create_session_factory(engine), writing=lambda: False, running=lambda: False, duration=str
    )
    qtbot.addWidget(page)
    page.refresh()
    # 0.9.10: it opens with every fingerprinted track, so it can start at once.
    assert page.cards.value() == "all" and page.summary.check_button.isEnabled()
    page.cards.set_value("folder")
    page.refresh()
    assert not page.summary.check_button.isEnabled()
    assert words.LOOK_ALIKES_FOLDER_EMPTY() in page.summary.note_label.text()
    page.cards.set_value("all")
    page.check_started()
    page.show_checked([], CheckedScope(datetime.now(UTC), LookAlikeCoverage(3, {"waiting": 3})))
    assert words.LOOK_ALIKES_NONE_READ() == page.summary.headline_label.text()
    assert "Fingerprint selected files" in page.bar.why_label.text()
    page.set_stale()
    assert words.LOOK_ALIKES_NONE_READ() == page.summary.headline_label.text()
    page.check_started()
    page.show_checked([], CheckedScope(datetime.now(UTC), LookAlikeCoverage(3)))
    assert "no copies" in page.bar.why_label.text()
    assert not page.bar.apply_button.isEnabled()
    engine.dispose()
