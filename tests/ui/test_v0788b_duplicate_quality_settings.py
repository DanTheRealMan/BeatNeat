"""Desktop for 0.7.88 part B: the detailed duplicate-quality model and the audio-quality analysis
(Settings > Library: "Duplicate quality: ..." and "Audio analysis: ..."): saved, reloaded, a bad
factor list refused, in the settings reference with their informationals, found by the Settings
search; and Library > Duplicates naming each copy's quality profile and why a copy lost."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QSpinBox,
)

from beatneat.application.settings_profile import V0788B_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.duplicate_details import group_details_text
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_details import SETTING_DETAILS

# field -> (widget type, object name, row label, a changed value)
_ROWS: dict[str, tuple[type, str, str, object]] = {
    "duplicate_copies_quality_model": (
        QComboBox,
        "duplicateQualityModelComboBox",
        "Duplicate quality: model",
        "basic",
    ),
    "duplicate_copies_quality_factors": (
        QLineEdit,
        "duplicateQualityFactorsEdit",
        "Duplicate quality: factors",
        ["bitrate", "integrity", "level"],
    ),
    "duplicate_copies_quality_bitrate_band_percent": (
        QSpinBox,
        "duplicateQualityBitrateBandSpinBox",
        "Duplicate quality: bit rate tie band",
        15,
    ),
    "duplicate_copies_quality_vbr_preference": (
        QComboBox,
        "duplicateQualityVbrPreferenceComboBox",
        "Duplicate quality: VBR preference",
        "tie_only",
    ),
    "duplicate_copies_quality_vbr_credit_percent": (
        QSpinBox,
        "duplicateQualityVbrCreditSpinBox",
        "Duplicate quality: VBR credit",
        40,
    ),
    "duplicate_copies_quality_codec_equivalence": (
        QLineEdit,
        "duplicateQualityCodecEquivalenceEdit",
        "Duplicate quality: codec equivalence",
        {"mp3": 100, "mp2": 70, "aac": 150, "vorbis": 130, "opus": 160, "wma": 100},
    ),
    "duplicate_copies_transcode_sensitivity": (
        QComboBox,
        "duplicateTranscodeSensitivityComboBox",
        "Duplicate quality: transcode sensitivity",
        "conservative",
    ),
    "duplicate_copies_quality_clipping_per_minute": (
        QDoubleSpinBox,
        "duplicateQualityClippingSpinBox",
        "Duplicate quality: clipping",
        120.0,
    ),
    "duplicate_copies_quality_quiet_margin_lu": (
        QDoubleSpinBox,
        "duplicateQualityQuietMarginSpinBox",
        "Duplicate quality: quiet rip margin",
        8.0,
    ),
    "duplicate_copies_quality_dr_margin_db": (
        QDoubleSpinBox,
        "duplicateQualityDrMarginSpinBox",
        "Duplicate quality: dynamic range margin",
        2.0,
    ),
    "duplicate_copies_analysis_enabled": (
        QCheckBox,
        "audioAnalysisEnabledCheckBox",
        "Audio analysis: decode",
        False,
    ),
    "duplicate_copies_analysis_seconds": (
        QSpinBox,
        "audioAnalysisSecondsSpinBox",
        "Audio analysis: seconds analysed",
        90,
    ),
    "duplicate_copies_analysis_workers": (
        QSpinBox,
        "audioAnalysisWorkersSpinBox",
        "Audio analysis: files at once",
        5,
    ),
    "duplicate_copies_analysis_on_preview": (
        QComboBox,
        "audioAnalysisOnPreviewComboBox",
        "Audio analysis: in previews",
        "decode",
    ),
    "duplicate_copies_analysis_preview_max_files": (
        QSpinBox,
        "audioAnalysisPreviewMaxFilesSpinBox",
        "Audio analysis: decodes per preview",
        64,
    ),
    "duplicate_copies_analysis_skip_folders": (
        QPlainTextEdit,
        "audioAnalysisSkipFoldersEdit",
        "Audio analysis: skip folders",
        ["Audio Books", "Podcasts"],
    ),
}
_TEXT = {
    "duplicate_copies_quality_factors": "Bitrate, integrity; level",
    "duplicate_copies_quality_codec_equivalence": "aac=150",
    "duplicate_copies_analysis_skip_folders": "Audio Books\n Podcasts \npodcasts",
}


def _window(qtbot: Any, tmp_path: Path) -> tuple[MainWindow, Any]:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    return window, session_factory


def _label(widget: Any) -> str | None:
    parent = widget.parentWidget()
    while parent is not None:
        layout = parent.layout()
        if isinstance(layout, QFormLayout):
            label = layout.labelForField(widget)
            return label.text() if isinstance(label, QLabel) else None
        parent = parent.parentWidget()
    return None


def test_the_settings_have_a_reference_and_details() -> None:
    assert set(_ROWS) == set(V0788B_PROFILE_FIELDS)
    for field, (_kind, object_name, label, _changed) in _ROWS.items():
        reference = SETTINGS_BY_FIELD[field]
        assert (reference.tab, reference.control, reference.label) == (
            "library",
            object_name,
            label,
        )
        assert SETTING_DETAILS[field].decides
    assert SETTING_DETAILS["duplicate_copies_quality_model"].option_values() == {
        "detailed",
        "basic",
    }
    for field in (
        "duplicate_copies_quality_model",
        "duplicate_copies_quality_vbr_preference",
        "duplicate_copies_transcode_sensitivity",
    ):
        assert len(SETTING_DETAILS[field].example) >= 120, field


def test_the_rows_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    defaults = UserSettings()
    for field, (kind, object_name, label, changed) in _ROWS.items():
        control = window.findChild(kind, object_name)
        assert control is not None, object_name
        assert _label(control) == label and control.accessibleName()
        if isinstance(control, QComboBox):
            assert control.currentData() == getattr(defaults, field)
            recommended = [
                control.itemData(index)
                for index in range(control.count())
                if "Recommended" in control.itemText(index)
            ]
            assert recommended == [getattr(defaults, field)]
            control.setCurrentIndex(control.findData(changed))
        elif isinstance(control, QCheckBox):
            assert control.isChecked() is getattr(defaults, field)
            control.setChecked(bool(changed))
        elif isinstance(control, QLineEdit):
            control.setText(_TEXT[field])
        elif isinstance(control, QPlainTextEdit):
            control.setPlainText(_TEXT[field])
        elif isinstance(control, QDoubleSpinBox):
            assert control.value() == getattr(defaults, field)
            control.setValue(float(changed))  # type: ignore[arg-type]
        else:
            assert control.value() == getattr(defaults, field)
            control.setValue(int(changed))  # type: ignore[call-overload]

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    for field, (_kind, _name, _label_text, changed) in _ROWS.items():
        assert getattr(saved, field) == changed, field
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    values = reloaded.settings_controls.duplicate_quality_settings.values()
    assert {field: values[field] for field in _ROWS} == {
        field: changed for field, (_k, _n, _l, changed) in _ROWS.items()
    }


def test_a_bad_factor_list_is_refused_and_nothing_is_saved(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    factors = window.findChild(QLineEdit, "duplicateQualityFactorsEdit")
    assert factors is not None
    factors.setText("bitrate, loudness")
    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert saved.duplicate_copies_quality_factors == UserSettings().duplicate_copies_quality_factors


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "transcode",
            "Duplicates · Advanced  \N{RIGHTWARDS ARROW}  Duplicate quality: transcode sensitivity",
        ),
        (
            "VBR",
            "Duplicates · Advanced  \N{RIGHTWARDS ARROW}  Duplicate quality: VBR preference",
        ),
        ("ffmpeg", "Duplicates · Advanced  \N{RIGHTWARDS ARROW}  Audio analysis: decode"),
        (
            "dynamic range",
            "Duplicates · Advanced  \N{RIGHTWARDS ARROW}  Duplicate quality: dynamic range margin",
        ),
    ],
)
def test_the_settings_search_finds_them(qtbot: Any, tmp_path: Path, query: str, entry: str) -> None:
    window, _factory = _window(qtbot, tmp_path)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None
    search.setText(query)
    assert entry in [results.item(index).text() for index in range(results.count())]


def test_the_duplicates_details_name_each_copys_quality_and_why_it_lost() -> None:
    item = {
        "status": "copies",
        "group_id": "dup-1",
        "status_message": "Proven copies.",
        "proof_kind": "same_fingerprint",
        "kept_because": "Kept MP3 LAME 3.99.5 -V 0 VBR 245 kbps; removed MP3 CBR 256 kbps.",
        "quality_model": "detailed",
        "members": [
            {
                "path": r"M:\Music\a\v0.mp3",
                "kept": True,
                "format": "mp3",
                "bitrate_kbps": 245,
                "duration_seconds": 200.0,
                "integrity": "pass",
                "tag_status": "none",
                "size_bytes": 7_000_000,
                "quality": {"summary": "MP3 LAME 3.99.5 -V 0 VBR 245 kbps", "analysed": True},
            },
            {
                "path": r"M:\Music\b\cbr.mp3",
                "kept": False,
                "format": "mp3",
                "bitrate_kbps": 256,
                "duration_seconds": 200.0,
                "integrity": "pass",
                "tag_status": "none",
                "size_bytes": 7_500_000,
                "decided_by": "integrity",
                "quality": {"summary": "MP3 CBR 256 kbps, 30 decoder error(s)", "analysed": True},
                "quality_reason": "the kept copy has fewer decoder errors",
            },
        ],
    }
    text = group_details_text(item)
    assert "Quality model: detailed (the copies' audio-quality profiles)" in text
    assert "quality: MP3 LAME 3.99.5 -V 0 VBR 245 kbps (analysed)" in text
    assert "removed because the kept copy has fewer decoder errors" in text
