"""Desktop: Settings > Library > Lossless conversion (0.7.42).

0.8.62: the old Convert to FLAC window (no menu opened it since 0.8.44; WAV and SHN files convert
through Format conversion's preset) is gone, and its tests with it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QWidget,
)

from beatneat.audio.lossless_codec import FfmpegAvailability
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.lossless_conversion_settings import LosslessConversionSettingsGroup
from beatneat.ui.main_window import MainWindow


def _available(executable: str) -> FfmpegAvailability:
    return FfmpegAvailability(True, f"C:/ffmpeg/{executable}.exe", "C:/ffmpeg/ffprobe.exe", "ok")


def test_settings_group_defaults_values_and_ffmpeg_status(qtbot: Any) -> None:
    host = QWidget()
    qtbot.addWidget(host)
    form = QFormLayout(host)
    seen: list[str] = []

    def availability(executable: str) -> FfmpegAvailability:
        seen.append(executable)
        if executable == "missing":
            return FfmpegAvailability(
                False, None, None, "ffmpeg executable 'missing' was not found"
            )
        if executable == "broken":
            raise RuntimeError("boom")
        return _available(executable)

    group = LosslessConversionSettingsGroup(UserSettings(), availability=availability)
    group.add_rows(form)

    assert group.enabled.isChecked() and group.replace_originals.isChecked()
    assert group.compression_level.value() == 8
    # 0.8.26: the path can wrap at each folder (a zero-width space after the separator); the
    # tooltip keeps it whole.
    assert group.status.text() == "Available — C:/\u200bffmpeg/\u200bffmpeg.exe"
    assert group.status.toolTip() == "Available — C:/ffmpeg/ffmpeg.exe"
    assert form.rowCount() == 14
    assert group.enabled.accessibleName() and group.status.accessibleName()
    assert group.wav_riff_info.accessibleName() and group.wav_processing.accessibleName()
    # 0.8.62: the Matroska rows; the .mka names are off by default.
    assert group.matroska_ffmpeg_names.isChecked()
    assert group.matroska_ffmpeg_names.accessibleName()
    assert not group.matroska_rename_to_mka.isChecked()
    assert group.matroska_rename_to_mka.accessibleName()
    assert "browser" in group.matroska_rename_to_mka.toolTip()
    group.enabled.setChecked(False)
    assert not group.replace_originals.isEnabled() and not group.compression_level.isEnabled()
    group.ffmpeg_executable.setText("missing")
    group.refresh_availability()
    assert group.status.text().startswith("Blocked — ffmpeg executable 'missing' was not found")
    group.ffmpeg_executable.setText("broken")
    group.refresh_availability()
    assert "could not be determined" in group.status.text()
    group.ffmpeg_executable.setText(" ")
    group.compression_level.setValue(5)
    assert group.values() == {
        "lossless_conversion_enabled": False,
        "lossless_conversion_replace_originals": True,
        "conversion_workers": 8,
        "conversion_location": "beside",
        "conversion_export_by_album": False,
        "conversion_cover_max_dimension": 0,
        "wav_processing": "convert_to_flac",
        "wav_riff_info_tags": True,
        "wav_riff_info_text": "windows_compatible",
        "matroska_ffmpeg_names": True,
        "matroska_rename_to_mka": False,
        "flac_compression_level": 5,
        "ffmpeg_executable": "ffmpeg",
    }
    group.wav_riff_info.setChecked(False)
    group.wav_processing.setCurrentIndex(group.wav_processing.findData("tag_in_place"))
    assert group.values()["wav_riff_info_tags"] is False
    assert group.values()["wav_processing"] == "tag_in_place"
    assert not group.wav_riff_info_text.isEnabled()
    group.wav_riff_info.setChecked(True)
    group.wav_riff_info_text.setCurrentIndex(group.wav_riff_info_text.findData("utf8"))
    assert group.wav_riff_info_text.isEnabled()
    assert group.values()["wav_riff_info_text"] == "utf8"
    group.set_values(UserSettings(matroska_ffmpeg_names=False))
    assert group.values()["matroska_ffmpeg_names"] is False
    group.set_values(UserSettings(matroska_rename_to_mka=True))
    assert group.values()["matroska_rename_to_mka"] is True
    group.set_values(UserSettings(wav_riff_info_tags=False, wav_processing="tag_in_place"))
    assert not group.wav_riff_info.isChecked()
    assert group.wav_processing.currentData() == "tag_in_place"
    group.set_values(UserSettings(lossless_conversion_replace_originals=False))
    assert group.enabled.isChecked() and not group.replace_originals.isChecked()


def test_main_window_saves_and_reloads_the_conversion_settings(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("beatneat.ui.lossless_conversion_settings._ffmpeg_availability", _available)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    assert window.findChild(QCheckBox, "losslessConversionEnabledCheckBox").isChecked()
    window.findChild(QCheckBox, "losslessReplaceOriginalsCheckBox").setChecked(False)
    window.findChild(QSpinBox, "flacCompressionLevelSpinBox").setValue(6)
    window.findChild(QLineEdit, "ffmpegExecutableEdit").setText(r"D:\ffmpeg\bin\ffmpeg.exe")
    window.findChild(QPushButton, "saveSettingsButton").click()
    assert window.findChild(QLabel, "settingsSaveStatus").text() == "Settings saved just now"

    reopened = MainWindow(session_factory)
    qtbot.addWidget(reopened)
    assert not reopened.findChild(QCheckBox, "losslessReplaceOriginalsCheckBox").isChecked()
    assert reopened.findChild(QSpinBox, "flacCompressionLevelSpinBox").value() == 6
    assert reopened.findChild(QLineEdit, "ffmpegExecutableEdit").text() == (
        r"D:\ffmpeg\bin\ffmpeg.exe"
    )
    assert reopened.findChild(QLabel, "ffmpegStatusLabel").text().startswith("Available — ")
    button = reopened.findChild(QPushButton, "convertLosslessButton")
    assert button is not None and button.accessibleName()
