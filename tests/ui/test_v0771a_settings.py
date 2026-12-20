"""Desktop for 0.7.71 (part A): the logic decisions made selectable, saved, reloaded, in the
settings reference with their verbose informationals and found by the Settings search.

Settings > Artwork: the Discogs single search's six choices and a pre-1970 single's store
graphic; Settings > Library: stale and pending reviewer decisions, live and remix sources, the
album-folder size; Settings > Integrations: the album containers a sync split."""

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
    QSpinBox,
    QWidget,
)

from beatneat.application.settings_profile import V0771A_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.logic_settings import SETTING_DETAILS
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_info import setting_help_text

# field -> (group attribute, control attribute, tab, a non-default value)
_CONTROLS: dict[str, tuple[str, str, str, Any]] = {
    "artwork_discogs_single_requests": ("discogs_single_search_settings", "requests", "artwork", 5),
    "artwork_discogs_single_eps": ("discogs_single_search_settings", "eps", "artwork", "never"),
    "artwork_discogs_single_offer_reissues": (
        "discogs_single_search_settings",
        "reissues",
        "artwork",
        True,
    ),
    "artwork_discogs_single_offer_undated": (
        "discogs_single_search_settings",
        "undated",
        "artwork",
        False,
    ),
    "artwork_discogs_single_year_window": (
        "discogs_single_search_settings",
        "year_window",
        "artwork",
        0,
    ),
    "artwork_discogs_single_countries": (
        "discogs_single_search_settings",
        "countries",
        "artwork",
        "UK, Ireland",
    ),
    "full_auto_store_graphic_cover": ("store_graphic_settings", "store_graphic", "artwork", "hold"),
    "reviewer_decision_stale_route": (
        "reviewer_decision_settings",
        "stale_route",
        "library",
        "hold",
    ),
    "reviewer_decision_pending_attention": (
        "reviewer_decision_settings",
        "pending_attention",
        "library",
        True,
    ),
    "full_auto_keep_live_remix_sources": (
        "full_auto_settle_settings",
        "live_remix",
        "library",
        False,
    ),
    "full_auto_album_folder_min_tracks": (
        "full_auto_settle_settings",
        "album_folder",
        "library",
        6,
    ),
    "plex_merge_sync_album_splits": (
        "plex_split_merge_settings",
        "merge_splits",
        "integrations",
        False,
    ),
}


def _window(qtbot: Any, tmp_path: Path) -> tuple[MainWindow, Any]:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    return window, session_factory


def _control(window: MainWindow, field: str) -> QWidget:
    group, attribute, _tab, _value = _CONTROLS[field]
    return getattr(getattr(window.settings_controls, group), attribute)  # type: ignore[no-any-return]


def _value(control: QWidget) -> Any:
    if isinstance(control, QCheckBox):
        return control.isChecked()
    if isinstance(control, QSpinBox):
        return control.value()
    if isinstance(control, QComboBox):
        return control.currentData()
    assert isinstance(control, QLineEdit)
    return control.text()


def _set(control: QWidget, value: Any) -> None:
    if isinstance(control, QCheckBox):
        control.setChecked(value)
    elif isinstance(control, QSpinBox):
        control.setValue(value)
    elif isinstance(control, QComboBox):
        control.setCurrentIndex(control.findData(value))
    else:
        assert isinstance(control, QLineEdit)
        control.setText(value)


def _form_label(widget: QWidget) -> str | None:
    parent = widget.parentWidget()
    while parent is not None:
        layout = parent.layout()
        if isinstance(layout, QFormLayout):
            label = layout.labelForField(widget)
            if isinstance(label, QLabel):
                return label.text()
        parent = parent.parentWidget()
    return None


def test_every_part_a_setting_has_a_control() -> None:
    assert set(_CONTROLS) == set(V0771A_PROFILE_FIELDS) == set(SETTING_DETAILS)


def test_the_controls_show_the_defaults_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    defaults = UserSettings()
    for field, (_group, _attribute, tab, value) in _CONTROLS.items():
        control = _control(window, field)
        reference = SETTINGS_BY_FIELD[field]
        assert _value(control) == getattr(defaults, field), field
        assert (reference.tab, reference.control) == (tab, control.objectName())
        assert _form_label(control) == reference.label
        assert reference.governs.strip()
        # The verbose informational is the control's tooltip.
        assert setting_help_text(control) == SETTING_DETAILS[field]
        assert SETTING_DETAILS[field].startswith("What it decides:")
        assert len(SETTING_DETAILS[field]) > 300
        assert control.accessibleName()
        _set(control, value)

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    for field, (*_rest, value) in _CONTROLS.items():
        assert getattr(saved, field) == value, field
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    for field, (*_rest, value) in _CONTROLS.items():
        assert _value(_control(reloaded, field)) == value, field


def test_an_invalid_country_list_is_not_saved(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    window.settings_controls.discogs_single_search_settings.countries.setText("US, us")

    window.save_settings()

    with session_factory() as session:
        assert UserSettingsRepository(session).load().artwork_discogs_single_countries == "US, UK"


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        ("shellac", "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Discogs searches per single"),
        (
            "store graphic",
            "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Store graphics of pre-1970 singles",
        ),
        (
            "pressing country",
            "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Preferred pressing countries",
        ),
        (
            "bootleg",
            "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Reissues in the single search",
        ),
        ("stale decision", "Automation · Advanced  \N{RIGHTWARDS ARROW}  Stale decisions"),
        ("pending decision", "Automation · Advanced  \N{RIGHTWARDS ARROW}  Pending decisions"),
        ("remix", "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Live and remix sources"),
        (
            "album split",
            "Plex and media servers · Advanced  \N{RIGHTWARDS ARROW}  Album containers a "
            "sync split",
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
