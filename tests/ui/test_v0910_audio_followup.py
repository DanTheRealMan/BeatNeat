"""The follow-up actions of the audio pages."""

from types import SimpleNamespace
from typing import Any

from PySide6.QtWidgets import QWidget
from tests.ui.test_v0910q_backup_compare import Service, finding

from beatneat.ui import audio_trim_words, backup_compare_tool, loudness_spread, measuring_parts
from beatneat.ui import write_confirmation as wc


def test_tall_question_stays_inside_its_window(qtbot: Any) -> None:
    window = QWidget()
    qtbot.addWidget(window)
    window.resize(1100, 500)
    window.show()
    rows = tuple(wc.ChangeRow(str(i), "Key", "", "C") for i in range(40))
    dialog = wc.StructuredWriteDialog(
        wc.WriteConfirmationSpec("Songs", "Changes", rows, ()), window
    )
    qtbot.addWidget(dialog)
    assert dialog._wanted_size(window)[1] < window.height()


def test_every_restored_album_member_is_rechecked() -> None:
    tool = backup_compare_tool.BackupCompareTool()
    items = [finding(i, f"Song {i}.flac", back=True) for i in range(3)]
    service = Service(items)
    rows = tool.audit(service, lambda *a: None, lambda: False).rows
    plan = service.preview_recovery_restore(operation_ids=["op0", "op1", "op2"], retry_refused=True)
    plan["album_companion_count"] = 2
    chosen = tool.preview(SimpleNamespace(preview_recovery_restore=lambda **kw: plan), rows[:1])
    assert set(chosen.context["removals"]) == {row.key for row in rows}


def test_bands_include_the_outer_values() -> None:
    assert loudness_spread.chart_label(0) == "Below -23 LUFS"
    assert loudness_spread.chart_label(17) == "-7 LUFS and louder"


def test_trim_undo_names_the_count() -> None:
    assert audio_trim_words.undo_title(7) == "Undo 7 trims?"


def test_album_offers_completions(qtbot: Any) -> None:
    scope = measuring_parts.MeasureScope()
    qtbot.addWidget(scope)
    assert scope.album.completer() is not None


def test_backup_names_folder_before_compare() -> None:
    tool = backup_compare_tool.BackupCompareTool()
    service = SimpleNamespace(
        _settings=lambda: SimpleNamespace(genre_restore_mirror_roots=["D:/Library=E:/Copies"])
    )
    assert "Copies" in tool.coverage(service, {})


def test_mp3_padding_is_not_damage(tmp_path: Any) -> None:
    import shutil
    import subprocess

    import pytest

    from beatneat.audio import tempo_signal

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not tempo_signal.analysis_available():
        pytest.skip("Needs FFmpeg and the numeric runtime.")
    path = tmp_path / "Clean.mp3"
    subprocess.run(
        [ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=frequency=330:duration=14", str(path)],
        check=True,
    )
    measured = tempo_signal.analyse_file(path, ffmpeg=ffmpeg, duration_seconds=14.054)
    assert measured.decoder_windows and not measured.decoder_note
