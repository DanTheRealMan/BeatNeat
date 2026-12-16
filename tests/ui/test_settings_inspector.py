"""Editing in the Settings details panel uses the same unsaved draft."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QFormLayout, QLabel, QLineEdit, QScrollArea, QWidget

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.appearance import apply_appearance
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.setting_info import SettingInfoButton
from beatneat.ui.settings_marks import ChipRow
from beatneat.ui.settings_workspace import section_form_name
from beatneat.ui.theme import THEME_TOKENS


def test_details_sheet_uses_the_actual_editor_and_preserves_the_draft(
    qtbot: Any, tmp_path: Path
) -> None:
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "settings.sqlite3")),
        user_settings=UserSettings(naming_template="{artist}/{disc_track} - {title}.mp3"),
    )
    qtbot.addWidget(window)
    window.resize(1366, 768)
    window.show()
    qtbot.waitExposed(window)
    QApplication.setActiveWindow(window)
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    workspace = window.settings_workspace
    editor = workspace.open_field("naming_template")
    assert isinstance(editor, QLineEdit) and editor.isEnabled()
    original = editor.parentWidget()
    assert original is not None and isinstance(original.layout(), QFormLayout)
    original_text = editor.text()
    info = workspace.findChild(SettingInfoButton, "namingTemplateEditInfoButton")
    assert info is not None
    summary = info.parentWidget().findChild(QLabel, "settingsRowSummary")
    assert summary is not None and summary.isVisible()
    assert 0 < len(summary.accessibleName()) <= 90
    info.click()
    panel = workspace.findChild(QWidget, "settingsInspector")
    assert panel is not None and panel.isVisible() and panel.isAncestorOf(editor)
    assert workspace._body.indexOf(panel) < 0
    window.resize(1920, 1080)
    qtbot.waitUntil(lambda: workspace._body.indexOf(panel) >= 0)
    window.resize(1366, 768)
    qtbot.waitUntil(lambda: workspace._body.indexOf(panel) < 0)
    preview = panel.findChild(QWidget, "settingsInspectorLiveExample")
    assert preview is not None and preview.isVisible()

    editor.setText("{artist}/{title}.mp3")
    window.settings_change_tracker.refresh()
    assert any(change.field == "naming_template" for change in workspace.pending_changes)

    assert QApplication.focusWidget() is editor
    qtbot.keyClick(editor, Qt.Key.Key_Escape)
    assert not panel.isVisible()
    assert editor.parentWidget() is original and editor.text() == "{artist}/{title}.mp3"
    assert QApplication.focusWidget() is info

    workspace.discard_button.click()
    assert editor.text() == original_text
    assert not workspace.save_bar.isVisible()


def test_the_machine_local_badge_appears_on_the_setting_row(qtbot: Any, tmp_path: Path) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "settings.sqlite3")))
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    workspace = window.settings_workspace
    editor = workspace.open_field("default_library_location")
    assert editor is not None
    qtbot.waitUntil(
        lambda: (
            workspace.findChild(SettingInfoButton, "defaultLibraryLocationEditInfoButton")
            is not None
        )
    )
    button = workspace.findChild(SettingInfoButton, "defaultLibraryLocationEditInfoButton")
    assert button is not None
    # 0.8.60: the badges are chips; Machine-local reads "This computer only".
    badges = button.parentWidget().findChild(ChipRow, "settingsRowChips")
    assert badges is not None and badges.isVisible()
    assert badges.texts() == ("This computer only",)
    assert badges.accessibleName() == "This computer only"
    summary = button.parentWidget().findChild(QLabel, "settingsRowSummary")
    assert summary is not None and summary.isVisible()
    QApplication.processEvents()
    assert summary.geometry().bottom() < badges.geometry().top()
    assert summary.text().startswith("Set the starting")
    assert badges.mapToGlobal(QPoint(badges.width(), 0)).x() <= editor.mapToGlobal(QPoint()).x()


@pytest.mark.parametrize("theme", ["light", "midnight"])
def test_file_changing_setting_has_a_compact_write_badge(
    qtbot: Any, qapp: QApplication, tmp_path: Path, theme: str
) -> None:
    previous_style = qapp.styleSheet()
    apply_appearance(qapp, theme, "large")
    try:
        window = MainWindow(create_session_factory(create_database(tmp_path / "settings.sqlite3")))
        qtbot.addWidget(window)
        window.resize(1366, 768)
        window.show()
        window.navigation.setCurrentRow(Workspace.SETTINGS)
        workspace = window.settings_workspace
        workspace.open_field("path_update_mode")
        info = next(
            button
            for button in workspace.install_info_buttons("names")
            if button.references[0].field == "path_update_mode"
        )
        row = info.parentWidget()
        assert row is not None
        # 0.8.60: the write chip, the only amber one, painted from the theme's tokens.
        badge = row.findChild(ChipRow, "settingsRowChips")
        assert badge is not None and badge.texts() == ("Changes files",)
        assert badge.kinds() == ("files",)
        qtbot.waitUntil(lambda: badge.isVisible() and 0 < badge.width() < row.width())
        tokens = THEME_TOKENS[theme]
        fill, border, ink = badge.colours("files")
        assert ink == QColor(tokens["write_text"])
        assert fill == QColor(tokens["write_soft"]) == border
    finally:
        qapp.setStyleSheet(previous_style)


def test_a_long_section_scrolls_to_its_last_editor(qtbot: Any, tmp_path: Path) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "settings.sqlite3")))
    qtbot.addWidget(window)
    window.resize(1366, 768)
    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    workspace = window.settings_workspace
    page = workspace.open_group("albums")
    assert page is not None
    workspace.advanced_toggle("albums", "soundtracks").setChecked(True)
    form_widget = page.findChild(QWidget, section_form_name("albums", "soundtracks", advanced=True))
    assert form_widget is not None
    form = form_widget.layout()
    assert isinstance(form, QFormLayout)
    last = QLineEdit()
    for row in range(form.rowCount(), 44):
        form.addRow(f"Example preference {row + 1}", QLineEdit())
    form.addRow("Last example preference", last)
    QApplication.processEvents()
    scroll = workspace.group_stack.currentWidget()
    assert isinstance(scroll, QScrollArea) and form.rowCount() >= 45
    scroll.ensureWidgetVisible(last)
    last.setFocus(Qt.FocusReason.TabFocusReason)
    assert scroll.horizontalScrollBar().maximum() == 0
    assert scroll.verticalScrollBar().value() > 0
    assert scroll.viewport().rect().contains(last.mapTo(scroll.viewport(), last.rect().center()))
