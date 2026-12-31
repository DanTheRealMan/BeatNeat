"""Desktop for 0.7.87: the duplicates plan's oversized components (Settings > Library), the
Discogs sources of a candidate's artwork discovery and the A-side search (Settings > Artwork),
and library.fingerprint.missing (Settings > Fingerprinting): saved, reloaded, in the settings
reference with their informationals and found by the Settings search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QSpinBox,
)

from beatneat.application.settings_profile import V0787_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import EXAMPLE_HEADING, details_html

# field -> (widget type, object name, row label, tab, a changed value)
_ROWS: dict[str, tuple[type, str, str, str, object]] = {
    "duplicates_batch_oversized": (
        QComboBox,
        "duplicatesBatchOversizedComboBox",
        "Duplicates: larger than a batch",
        "library",
        "refuse",
    ),
    "duplicates_batch_split_groups": (
        QComboBox,
        "duplicatesBatchSplitGroupsComboBox",
        "Duplicates: groups across batches",
        "library",
        "plan_parts",
    ),
    "artwork_candidate_discogs_sources": (
        QComboBox,
        "artworkCandidateDiscogsSourcesComboBox",
        "Candidate covers: Discogs sources",
        "artwork",
        "always",
    ),
    "artwork_a_side_album_search": (
        QCheckBox,
        "artworkASideAlbumSearchCheckBox",
        "Discogs: search the A-side",
        "artwork",
        False,
    ),
    "fingerprint_skip_folders": (
        QPlainTextEdit,
        "fingerprintSkipFoldersEdit",
        "Missing fingerprints: skip folders",
        "fingerprinting",
        ["Audio Books", "Podcasts"],
    ),
    "fingerprint_run_chunk_size": (
        QSpinBox,
        "fingerprintRunChunkSizeSpinBox",
        "Missing fingerprints: files per chunk",
        "fingerprinting",
        512,
    ),
    "fingerprint_run_workers": (
        QSpinBox,
        "fingerprintRunWorkersSpinBox",
        "Missing fingerprints: fpcalc processes",
        "fingerprinting",
        6,
    ),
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


def test_the_settings_have_a_reference_and_details_with_an_example() -> None:
    assert set(_ROWS) == set(V0787_PROFILE_FIELDS)
    for field, (_kind, object_name, label, tab, _changed) in _ROWS.items():
        reference = SETTINGS_BY_FIELD[field]
        assert (reference.tab, reference.control, reference.label) == (tab, object_name, label)
        details = SETTING_DETAILS[field]
        assert len(details.example) >= 120, field
        assert EXAMPLE_HEADING in details_html(reference, details)
    assert SETTING_DETAILS["duplicates_batch_oversized"].option_values() == {
        "split_by_album",
        "refuse",
    }
    assert SETTING_DETAILS["duplicates_batch_split_groups"].option_values() == {
        "refuse",
        "plan_parts",
    }
    assert "whole albums" in SETTING_DETAILS["duplicates_batch_oversized"].default


def test_the_rows_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    defaults = UserSettings()
    for field, (kind, object_name, label, _tab, changed) in _ROWS.items():
        control = window.findChild(kind, object_name)
        assert control is not None, object_name
        assert _label(control) == label
        assert control.accessibleName()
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
        elif isinstance(control, QPlainTextEdit):
            assert control.toPlainText() == ""
            control.setPlainText("Audio Books\n Podcasts \npodcasts")
        else:
            assert control.value() == getattr(defaults, field)
            control.setValue(int(changed))  # type: ignore[call-overload]

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    for field, (_kind, _name, _label_text, _tab, changed) in _ROWS.items():
        assert getattr(saved, field) == changed, field
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    values = {
        **reloaded.settings_controls.planned_batch_settings.values(),
        **reloaded.settings_controls.candidate_artwork_settings.values(),
        **reloaded.settings_controls.fingerprint_run_settings.values(),
    }
    assert {field: values[field] for field in _ROWS} == {
        field: changed for field, (_k, _n, _l, _t, changed) in _ROWS.items()
    }


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "component too large",
            "Automation · Advanced  \N{RIGHTWARDS ARROW}  Duplicates: larger than a batch",
        ),
        (
            "plan parts",
            "Automation · Advanced  \N{RIGHTWARDS ARROW}  Duplicates: groups across batches",
        ),
        (
            "discogs master",
            "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Candidate covers: Discogs sources",
        ),
        ("b-side", "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Discogs: search the A-side"),
        (
            "audio books",
            "Identification and research · Advanced  \N{RIGHTWARDS ARROW}  "
            "Missing fingerprints: skip folders",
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
