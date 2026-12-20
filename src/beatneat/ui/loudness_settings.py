"""Playback loudness and audio leveling choices in Settings > Audio and formats."""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QComboBox, QFormLayout, QSpinBox, QWidget

from beatneat.config import UserSettings
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.wrapping_check_box import WrappingCheckBox

ROWS: Final = {
    "loudness_tags_enabled": ("Allow loudness tag writes", "loudnessTagsEnabledCheckBox"),
    "loudness_tags_reference_lufs": ("Reference loudness", "loudnessTagsReferenceSpinBox"),
    "loudness_tags_album": ("Album gain and peak", "loudnessTagsAlbumCheckBox"),
    "loudness_tags_true_peak": ("True peak", "loudnessTagsTruePeakCheckBox"),
    "loudness_tags_write_mode": ("Existing loudness tags", "loudnessTagsWriteModeComboBox"),
    "audio_leveling_method": ("Leveling method", "audioLevelingMethodComboBox"),
    "audio_leveling_mode": ("Leveling mode", "audioLevelingModeComboBox"),
    "audio_leveling_target_lufs": ("Leveling target loudness", "audioLevelingTargetComboBox"),
    "audio_leveling_missing_only": (
        "Skip tracks with loudness tags",
        "audioLevelingMissingOnlyCheckBox",
    ),
    "audio_leveling_allow_lossy_reencode": (
        "Allow lossy re-encoding",
        "audioLevelingAllowLossyReencodeCheckBox",
    ),
    "audio_leveling_physical_both": (
        "Leveling Both with audio gain",
        "audioLevelingPhysicalBothComboBox",
    ),
    "audio_leveling_aac_gain": (
        "AAC files with lossless gain",
        "audioLevelingAacGainComboBox",
    ),
}


def _combo(*choices: tuple[str, object]) -> QComboBox:
    box = QComboBox()
    for label, value in choices:
        box.addItem(label, value)
    return box


class LoudnessSettingsGroup:
    def __init__(self, settings: UserSettings) -> None:
        self.enabled = WrappingCheckBox("Offer separately confirmed ReplayGain writes")
        self.reference = QSpinBox()
        self.reference.setRange(-30, -10)
        self.reference.setSuffix(" LUFS")
        self.album = WrappingCheckBox("Measure an album as a whole when all tracks are selected")
        self.true_peak = WrappingCheckBox("Measure peaks between samples")
        self.mode = QComboBox()
        self.mode.addItem("Only where missing", "missing")
        self.mode.addItem("Recompute", "recompute")
        self.leveling_method = _combo(
            ("Tags only", "tags"),
            ("Lossless gain for MP3 and AAC", "mp3"),
            ("Re-encode audio", "reencode"),
        )
        self.leveling_mode = _combo(("Track", "track"), ("Album", "album"), ("Both", "both"))
        self.leveling_target = _combo(
            ("-18 LUFS (ReplayGain 2.0)", -18),
            ("-14 LUFS", -14),
            ("-16 LUFS", -16),
            ("-23 LUFS", -23),
        )
        self.leveling_missing_only = WrappingCheckBox("Start with tracks without loudness tags")
        self.leveling_allow_lossy_reencode = WrappingCheckBox(
            "Allow re-encoding lossy files, which can reduce quality"
        )
        self.leveling_physical_both = _combo(
            ("Album gain and playback tags", "album_and_tags"),
            ("Both available for tags only", "tags_only"),
        )
        self.leveling_aac_gain = _combo(
            ("Lossless gain", "lossless_gain"),
            ("Tags only", "tags_only"),
        )
        for name, widget in self.field_widgets().items():
            label, object_name = ROWS[name]
            widget.setObjectName(object_name)
            widget.setAccessibleName(label)
            terms: tuple[str, ...] = ("ReplayGain", "loudness", "volume", "EBU R128", "peak")
            if name.startswith("audio_leveling_"):
                terms += ("audio leveling", "normalize")
            set_search_terms(widget, *terms)
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        for name, widget in self.field_widgets().items():
            form.addRow(ROWS[name][0], widget)

    def set_values(self, settings: UserSettings) -> None:
        self.enabled.setChecked(settings.loudness_tags_enabled)
        self.reference.setValue(settings.loudness_tags_reference_lufs)
        self.album.setChecked(settings.loudness_tags_album)
        self.true_peak.setChecked(settings.loudness_tags_true_peak)
        self.mode.setCurrentIndex(self.mode.findData(settings.loudness_tags_write_mode))
        self.leveling_method.setCurrentIndex(
            self.leveling_method.findData(settings.audio_leveling_method)
        )
        self.leveling_mode.setCurrentIndex(
            self.leveling_mode.findData(settings.audio_leveling_mode)
        )
        self.leveling_target.setCurrentIndex(
            self.leveling_target.findData(settings.audio_leveling_target_lufs)
        )
        self.leveling_missing_only.setChecked(settings.audio_leveling_missing_only)
        self.leveling_allow_lossy_reencode.setChecked(settings.audio_leveling_allow_lossy_reencode)
        self.leveling_physical_both.setCurrentIndex(
            self.leveling_physical_both.findData(settings.audio_leveling_physical_both)
        )
        self.leveling_aac_gain.setCurrentIndex(
            self.leveling_aac_gain.findData(settings.audio_leveling_aac_gain)
        )

    def values(self) -> dict[str, Any]:
        return {
            "loudness_tags_enabled": self.enabled.isChecked(),
            "loudness_tags_reference_lufs": self.reference.value(),
            "loudness_tags_album": self.album.isChecked(),
            "loudness_tags_true_peak": self.true_peak.isChecked(),
            "loudness_tags_write_mode": self.mode.currentData(),
            "audio_leveling_method": self.leveling_method.currentData(),
            "audio_leveling_mode": self.leveling_mode.currentData(),
            "audio_leveling_target_lufs": self.leveling_target.currentData(),
            "audio_leveling_missing_only": self.leveling_missing_only.isChecked(),
            "audio_leveling_allow_lossy_reencode": self.leveling_allow_lossy_reencode.isChecked(),
            "audio_leveling_physical_both": self.leveling_physical_both.currentData(),
            "audio_leveling_aac_gain": self.leveling_aac_gain.currentData(),
        }

    def field_widgets(self) -> dict[str, QWidget]:
        return {
            "loudness_tags_enabled": self.enabled,
            "loudness_tags_reference_lufs": self.reference,
            "loudness_tags_album": self.album,
            "loudness_tags_true_peak": self.true_peak,
            "loudness_tags_write_mode": self.mode,
            "audio_leveling_method": self.leveling_method,
            "audio_leveling_mode": self.leveling_mode,
            "audio_leveling_target_lufs": self.leveling_target,
            "audio_leveling_missing_only": self.leveling_missing_only,
            "audio_leveling_allow_lossy_reencode": self.leveling_allow_lossy_reencode,
            "audio_leveling_physical_both": self.leveling_physical_both,
            "audio_leveling_aac_gain": self.leveling_aac_gain,
        }
