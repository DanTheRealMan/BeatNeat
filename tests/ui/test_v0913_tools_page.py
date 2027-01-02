"""The Tools landing page in the space left by the desktop navigation."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton
from tests.ui.test_v099c_tools_page import NEVER, NOW, _audit, _OwnWindows
from tests.ui.test_v099c_tools_page import hub as hub

from beatneat.application.library_checkup import CheckupRunOverview
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.tool_catalog import TOOLS_BY_KEY
from beatneat.ui.tool_directory import ToolDirectory
from beatneat.ui.tools_checkup import LibraryCheckup
from beatneat.ui.tools_list_page import ListActions


def test_four_open_groups_flow_without_a_shift_when_findings_open(qtbot, hub):
    hub.show()
    page = hub.page
    covers, audio, songs, plex = page.groups.values()
    assert all(group.open for group in page.groups.values())
    assert {heading.text() for heading in page.findChildren(QLabel, "toolsBlockTitle")} == {
        "Covers",
        "File health",
        "Tempo, key and mood",
        "Plex artists and albums",
    }
    assert page.findChild(QPushButton, "toolsShow").menu()
    assert not page.findChild(QPushButton, "restorationSettings")
    assert (
        page.findChild(QLabel, "toolsTitle")
        .geometry()
        .intersects(page.finder.geometry().adjusted(-page.width(), 0, 0, 0))
    )
    hub.tools.resize(1268, 1100)
    qtbot.waitUntil(lambda: songs.mapTo(page, QPoint()).x() > covers.width())
    assert covers.mapTo(page, QPoint()).y() == songs.mapTo(page, QPoint()).y()
    assert plex.mapTo(page, QPoint()).y() < audio.mapTo(page, QPoint()).y() + audio.height()
    width = covers.width()
    _saved(page, 9)
    page.checkup_panel.toggle.click()
    page.checkup_panel.more.click()
    card = page.checkup_panel.body
    qtbot.waitUntil(lambda: page.scroll_area.verticalScrollBar().maximum() > 0)
    assert covers.width() == width
    assert page.checkup_panel.mapTo(page, QPoint()).y() < card.mapTo(page, QPoint()).y()
    assert card.mapTo(page, QPoint()).y() < covers.mapTo(page, QPoint()).y()
    hub.tools.resize(828, 550)
    qtbot.waitUntil(lambda: songs.mapTo(page, QPoint()).y() > audio.mapTo(page, QPoint()).y())
    assert songs.mapTo(page, QPoint()).x() == covers.mapTo(page, QPoint()).x()
    assert page.scroll_area.horizontalScrollBar().maximum() == 0


def test_parts_and_the_eleven_old_names_go_straight_to_their_destination(hub, qtbot):
    hub.show()
    page = hub.page
    opened = []
    page._actions = replace(
        page._actions, open_tool=opened.append, open_duplicates=lambda: opened.append("duplicates")
    )
    for key in (
        "audio_leveling",
        "audio_trim",
        "lossless",
        "research",
        "musicbrainz_recheck",
        "duplicates",
        "look_alikes",
    ):
        part = page.findChild(QPushButton, f"toolPart_{key}")
        assert part and part.isVisibleTo(page) and part.height() >= 24
        qtbot.keyClick(part, Qt.Key.Key_Return)
        assert opened.pop() == key
    where = page.findChild(QPushButton, "toolsWhere")
    actions = where.menu().actions()
    assert len(actions) == 11
    for action in actions:
        action.trigger()
        assert opened.pop() == action.data()


def test_joined_and_moved_findings_count_once_and_keep_their_original_key(hub, qtbot):
    hub.show(audio_trim=_audit(3), lossless=_audit(2), release_ids=_audit(1))
    page = hub.page
    assert page.chips.count("attention") == 2
    page.chips.buttons["attention"].click()
    assert set(hub.shown()) == {"sound_workshop", "release_ids"}
    assert page._rows["sound_workshop"].facts.attention
    page.finder.setText("Format conversion")
    qtbot.keyClick(page._rows["sound_workshop"], Qt.Key.Key_Escape)
    assert not page.finder.text()


def _directory(qtbot, *, progressive=True):
    checkup = LibraryCheckup(lambda: None, lambda _: None, later=True)
    qtbot.addWidget(checkup)
    opened = []
    actions = ListActions(
        opened.append,
        opened.append,
        lambda: None,
        lambda: None,
        lambda: None,
        lambda: None,
        open_duplicates=lambda: opened.append("duplicates"),
    )
    page = ToolDirectory(
        checkup, actions, plex_enabled=lambda: True, running=lambda: None, progressive=progressive
    )
    qtbot.addWidget(page)
    return page


def _saved(page, count):
    findings = (
        "integrity",
        "folder_art",
        "artist_names",
        "duplicates",
        "backup_compare",
        "genres",
        "content_mismatch",
        "plex_artists",
        "release_ids",
    )
    states = {key: NEVER for key in TOOLS_BY_KEY}
    states.update({key: _audit(i + 1) for i, key in enumerate(findings[:count]) if key in states})
    page.show_states(states, (), NOW)
    page.show_duplicates(6 if count >= 4 else 0, 0)
    page._checkup.show_results(
        states, plex_enabled=True, overview=CheckupRunOverview(300_000, count, NOW, 60, 0)
    )


@pytest.mark.parametrize(
    "width,theme,size,language,count,tools",
    [
        (1080, "midnight", "large", "de", 9, 7),
        (1440, "light", "medium", "en", 4, 3),
        (1920, "midnight", "large", "de", 0, 0),
    ],
)
def test_first_view_then_more_and_no_lost_labels(qtbot, width, theme, size, language, count, tools):
    register_bundled_fonts()
    with using_catalog(load_catalog(language)):
        watcher = _OwnWindows()
        app = QApplication.instance()
        app.installEventFilter(watcher)
        try:
            page = _directory(qtbot)
        finally:
            app.removeEventFilter(watcher)
        assert not watcher.shown
        page.setStyleSheet(stylesheet_for_theme(theme, size))
        page.resize(width - 240, 550)
        _saved(page, count)
        assert page.waiting_groups == 4 and not page._rows
        page.show()
        QApplication.processEvents()
        assert page.waiting_groups
        qtbot.waitUntil(lambda: page.waiting_groups == 0)
        for _ in range(3):
            QApplication.processEvents()
        # Duplicates is a shortcut. Integrity and Files named as another format share a tool.
        assert page.chips.count("attention") == tools
        assert page.scroll_area.horizontalScrollBar().maximum() == 0
        assert len([row for row in page._rows.values() if row.isVisible()]) == 22
        for row in page._rows.values():
            if not row.isVisible():
                continue
            assert row.height() >= 24, row.entry.key
            assert row.height() < 145, row.entry.key
            for label in (row.title, row.purpose, row.status, row.impact):
                if label.isVisible():
                    assert label.width() > 0
                    assert label.height() >= label.heightForWidth(label.width()), (
                        row.entry.key,
                        label.text(),
                        label.size(),
                        label.heightForWidth(label.width()),
                    )
        page.close_page()


def test_tab_order_across_columns_and_escape_priority(qtbot):
    page = _directory(qtbot)
    _saved(page, 4)
    page.resize(1200, 560)
    page.show()
    qtbot.waitUntil(lambda: page.waiting_groups == 0)
    covers, audio, songs, _ = page.groups.values()
    covers.header.setFocus()
    qtbot.waitUntil(covers.header.hasFocus)
    qtbot.keyClick(covers.header, Qt.Key.Key_Down)
    assert page.rows["folder_art"].hasFocus()
    qtbot.keyClick(page.rows["folder_art"], Qt.Key.Key_Up)
    assert covers.header.hasFocus()
    qtbot.keyClick(covers.header, Qt.Key.Key_Return)
    assert not covers.open
    qtbot.keyClick(covers.header, Qt.Key.Key_Tab)
    assert audio.header.hasFocus()
    page.rows["mood"].setFocus()
    qtbot.keyClick(page.rows["mood"], Qt.Key.Key_Tab)
    assert songs.header.hasFocus()
    page.rows["research"].setFocus()
    qtbot.keyClick(page.rows["research"], Qt.Key.Key_Tab)
    first = page.findChild(QPushButton, "toolPart_research")
    assert first.hasFocus()
    qtbot.keyClick(first, Qt.Key.Key_Right)
    assert page.findChild(QPushButton, "toolPart_musicbrainz_recheck").hasFocus()
    page.checkup_panel.toggle.click()
    card = page.checkup_panel.body
    page.finder.setText("cover")
    page.show_menu.setFocus()
    qtbot.keyClick(page.show_menu, Qt.Key.Key_Return)
    menu = page.show_menu.menu()
    assert menu.isVisible()
    qtbot.keyClick(menu, Qt.Key.Key_Escape)
    assert not menu.isVisible() and page.finder.text() == "cover"
    qtbot.keyClick(page.show_menu, Qt.Key.Key_Escape)
    assert not page.finder.text()
    assert card.isVisible()
    qtbot.keyClick(page.finder, Qt.Key.Key_Escape)
    assert not card.isVisible() and page.checkup_panel.toggle.hasFocus()
    assert not covers.open
    page.close_page()


def test_a_shared_row_never_claims_every_part_was_checked(qtbot):
    page = _directory(qtbot, progressive=False)
    page.show_states({"folder_art": _audit(0), "cover_facts": NEVER}, (), NOW)
    assert not page.rows["folder_art"].facts.clear
    page.show_states(
        {"audio_trim": replace(NEVER, run_finished_at=NOW), "sound_workshop": NEVER},
        ("audio_trim",),
        NOW,
    )
    assert "Last used" in page.rows["sound_workshop"].accessibleName()
    page.close_page()
