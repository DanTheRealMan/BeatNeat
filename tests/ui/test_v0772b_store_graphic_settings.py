"""Desktop for 0.7.72 (part B): the store-graphic hold's choices, the album-change flag, their
settings reference rows, informationals and Settings search, and the Full Auto queue's words.

The requirement: "Hold should hold the whole track. Album changes with old compilation
covers should be flagged." Settings > Artwork > Store graphics of pre-1970 singles gains "Hold
the whole track for review" (the stored "hold") and "Write the tags, hold the cover for review"
(0.7.71's hold); Settings > Artwork > Old cover after an album change is new."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QFormLayout, QLabel, QLineEdit, QListWidget, QWidget

from beatneat.application.settings_profile import V0772B_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.full_auto_panel import FullAutoDecisionPanel
from beatneat.ui.logic_settings import (
    SETTING_DETAILS,
    STORE_GRAPHIC_ALBUM_CHANGE_ROW,
    V0772B_SETTING_DETAILS,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_details import SETTING_DETAILS as VERBOSE_DETAILS
from beatneat.ui.setting_info import setting_help_text


def _window(qtbot: Any, tmp_path: Path) -> tuple[MainWindow, Any]:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    return window, session_factory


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


def test_the_store_graphic_choices_and_the_album_change_row(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    group = window.settings_controls.store_graphic_settings
    choices = [
        (group.store_graphic.itemText(index), group.store_graphic.itemData(index))
        for index in range(group.store_graphic.count())
    ]
    assert choices == [
        ("Keep the current cover", "keep_current"),
        ("Never embed the store graphic", "never_embed"),
        ("Embed the store graphic", "embed"),
        ("Hold the whole track for review", "hold"),
        ("Write the tags, hold the cover for review", "hold_cover"),
    ]
    flag = [
        (group.album_change.itemText(index), group.album_change.itemData(index))
        for index in range(group.album_change.count())
    ]
    assert flag == [
        ("Flag it as the previous album's cover", "flag"),
        ("Report it in the warning only", "report"),
    ]
    # Defaults, the reference rows and the informationals (tooltips).
    assert group.store_graphic.currentData() == UserSettings().full_auto_store_graphic_cover
    assert group.album_change.currentData() == "flag"
    assert set(V0772B_SETTING_DETAILS) == set(V0772B_PROFILE_FIELDS)
    reference = SETTINGS_BY_FIELD["full_auto_store_graphic_album_change"]
    assert (reference.tab, reference.control, reference.label) == (
        "artwork",
        group.album_change.objectName(),
        STORE_GRAPHIC_ALBUM_CHANGE_ROW,
    )
    assert _form_label(group.album_change) == STORE_GRAPHIC_ALBUM_CHANGE_ROW
    assert reference.governs.strip()
    assert SETTINGS_BY_FIELD["full_auto_store_graphic_cover"].governs.strip()
    assert setting_help_text(group.album_change) == V0772B_SETTING_DETAILS[reference.field]
    assert (
        setting_help_text(group.store_graphic) == SETTING_DETAILS["full_auto_store_graphic_cover"]
    )
    assert "Hold the whole track for review" in SETTING_DETAILS["full_auto_store_graphic_cover"]
    assert group.album_change.accessibleName()
    verbose = VERBOSE_DETAILS["full_auto_store_graphic_cover"]
    assert {option.value for option in verbose.options} >= {"hold", "hold_cover"}
    assert "whole track" in " ".join(verbose.texts())
    assert VERBOSE_DETAILS["full_auto_store_graphic_album_change"].option_values() == {
        "flag",
        "report",
    }

    group.store_graphic.setCurrentIndex(group.store_graphic.findData("hold_cover"))
    group.album_change.setCurrentIndex(group.album_change.findData("report"))
    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert (saved.full_auto_store_graphic_cover, saved.full_auto_store_graphic_album_change) == (
        "hold_cover",
        "report",
    )
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert (
        reloaded.settings_controls.store_graphic_settings.store_graphic.currentData()
        == "hold_cover"
    )
    assert reloaded.settings_controls.store_graphic_settings.album_change.currentData() == "report"


def test_the_settings_search_finds_the_album_change_row(qtbot: Any, tmp_path: Path) -> None:
    window, _factory = _window(qtbot, tmp_path)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None

    search.setText("old cover")

    entries = [results.item(index).text() for index in range(results.count())]
    assert (
        f"Covers and art · Advanced  \N{RIGHTWARDS ARROW}  {STORE_GRAPHIC_ALBUM_CHANGE_ROW}"
        in entries
    )


def test_the_queue_names_a_whole_track_hold(qtbot: Any, tmp_path: Path) -> None:
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    path = tmp_path / "Elvis Presley - Heartbreak Hotel.mp3"
    panel.begin((path,))
    message = (
        "The best cover found is a itunes store graphic of a single from before 1970 (a modern "
        "design, not the release's sleeve or label); the whole track is held for a reviewer's "
        "cover: nothing was approved or written (not written: title, album). Choose a cover "
        "(artwork_choices, a cover decision or artwork.cover_only) or decide the track in Review "
        "(full_auto_store_graphic_cover)."
    )
    panel.apply_event(
        {
            "event": "artwork_store_graphic",
            "path": str(path),
            "action": "held",
            "outcome": "store_graphic_cover_held",
            "store_graphic_hold_message": message,
            "message": message,
        }
    )
    assert panel.queue_model.item(0, 2).text() == "Cover Held"
    assert panel.queue_model.item(0, 5).text() == "Attention"
    panel.apply_event(
        {
            "event": "track_completed",
            "path": str(path),
            "outcome": "store_graphic_cover_held",
            "requires_attention": True,
            "message": "Completed automatic decisions for Elvis Presley - Heartbreak Hotel.mp3.",
        }
    )
    assert panel.queue_model.item(0, 2).text() == "Cover Held"
    assert "nothing written" in panel.queue_model.item(0, 3).text()
    panel._select_row(0)
    panel._render_detail(panel.selected_event() or {})
    assert panel.detail_evidence.text().startswith("Whole track held")
    assert message in panel.detail_evidence.toolTip()

    panel.set_finished(
        {
            "count": 1,
            "store_graphic_cover_held_count": 1,
            "items": [
                {
                    "path": str(path),
                    "outcome": "store_graphic_cover_held",
                    "requires_attention": True,
                }
            ],
        }
    )
    assert panel.state_badge.text() == "Attention"
    assert "1 held whole for a cover (store graphic; nothing written)" in (
        panel.summary_label.text()
    )


def test_the_queue_names_a_held_cover_and_a_kept_one(qtbot: Any, tmp_path: Path) -> None:
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    held, kept = tmp_path / "held.mp3", tmp_path / "kept.mp3"
    panel.begin((held, kept))
    panel.apply_event({"event": "artwork_store_graphic", "path": str(held), "action": "cover_held"})
    panel.apply_event(
        {"event": "artwork_store_graphic", "path": str(kept), "action": "kept_reviewed"}
    )
    assert (
        panel.queue_model.item(0, 3).text() == "Store graphic · tags written, cover held for review"
    )
    assert panel.queue_model.item(1, 3).text() == "Store graphic · the reviewer's cover kept"
