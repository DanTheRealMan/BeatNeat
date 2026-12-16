"""Desktop for 0.7.69 (part B): Settings > Library's Full Auto rules (reviewed covers: keep the
bytes, retry alone; Various Artists originals; compilation albums; singles as albums) and Settings
> Artwork > Cover editions, saved, reloaded, in the settings reference and found by the Settings
search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QFormLayout, QLabel, QLineEdit, QListWidget

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow

# (field, attribute on the group, object name, form row, settings tab)
CONTROLS = [
    (
        "full_auto_reviewed_cover_store",
        "cover_store",
        "fullAutoReviewedCoverStoreCheckBox",
        "Reviewed covers: keep the bytes",
        "library",
    ),
    (
        "full_auto_reviewed_cover_retry",
        "cover_retry",
        "fullAutoReviewedCoverRetryCheckBox",
        "Reviewed covers: retry alone",
        "library",
    ),
    (
        "full_auto_verify_va_originals",
        "va_originals",
        "fullAutoVerifyVaOriginalsCheckBox",
        "Various Artists originals",
        "library",
    ),
    (
        "full_auto_hold_compilation_albums",
        "compilation_albums",
        "fullAutoHoldCompilationAlbumsCheckBox",
        "Compilation albums",
        "library",
    ),
    (
        "full_auto_single_album_proof",
        "single_proof",
        "fullAutoSingleAlbumProofCheckBox",
        "Singles as albums",
        "library",
    ),
    (
        "artwork_edition_ranking",
        "edition_ranking",
        "artworkEditionRankingCheckBox",
        "Cover editions",
        "artwork",
    ),
]


def _control(window: MainWindow, attribute: str) -> Any:
    if attribute == "edition_ranking":
        return window.settings_controls.artwork_edition_settings.edition_ranking
    return getattr(window.settings_controls.full_auto_quality_settings, attribute)


def test_the_settings_are_on_by_default_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    defaults = UserSettings()
    for field, attribute, object_name, row, _tab in CONTROLS:
        control = _control(window, attribute)
        assert control.objectName() == object_name
        assert control.isChecked() and getattr(defaults, field) is True
        assert control.accessibleName() and control.toolTip().startswith("On by default.")
        assert _form_label(window, control) == row
        control.setChecked(False)
    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert [getattr(saved, field) for field, *_rest in CONTROLS] == [False] * len(CONTROLS)

    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert not any(_control(reloaded, attribute).isChecked() for _f, attribute, *_ in CONTROLS)


@pytest.mark.parametrize(("field", "attribute", "object_name", "row", "tab"), CONTROLS)
def test_the_settings_reference_names_each_control(
    field: str, attribute: str, object_name: str, row: str, tab: str
) -> None:
    reference = SETTINGS_BY_FIELD[field]
    assert (reference.tab, reference.control, reference.default) == (tab, object_name, "On")
    assert reference.governs.strip()


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "reviewed cover store",
            "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Reviewed covers: keep the bytes",
        ),
        (
            "cover retry",
            "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Reviewed covers: retry alone",
        ),
        (
            "verified correct as is",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Various Artists originals",
        ),
        ("chart compilation", "Albums and releases  \N{RIGHTWARDS ARROW}  Compilation albums"),
        (
            "single as album",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Singles as albums",
        ),
        ("edition ranking", "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Cover editions"),
        ("hype sticker", "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Cover editions"),
    ],
)
def test_the_settings_search_finds_them(qtbot: Any, tmp_path: Path, query: str, entry: str) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None

    search.setText(query)

    assert results.count() >= 1
    assert results.item(0).text() == entry


def _form_label(window: MainWindow, widget: Any) -> str:
    for form in window.settings_workspace.forms():
        layout = form.layout()
        if isinstance(layout, QFormLayout):
            label = layout.labelForField(widget)
            if isinstance(label, QLabel):
                return label.text()
    raise AssertionError("no form row for the control")
