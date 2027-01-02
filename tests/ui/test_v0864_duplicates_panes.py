"""Duplicates geometry for the Keep and Remove panes.

On the Duplicates screen the Keep and Remove panes use all
the vertical space below the drag bar that separates them from the groups list (each scrolls
inside itself when longer), the buttons above the groups share one row (the least-used go into
the row's More actions when it is too narrow), and the top of the screen has less empty space
(the tabs and the status line in the title row, the toolbar one gap under it). Follow-ups: the
row's overflow is "More actions" in the title row's icon style, and the groups list shows
"Title · Artist" on one line at every Row height. Driven against a fake automation service with
a saved comparison of synthetic groups.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QLabel,
    QPushButton,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
)
from tests.duplicate_group_fixtures import Copy, audited
from tests.ui.lazy_pages import build_page
from tests.ui.test_v08xl_duplicates_refresh import FakeService, _member, _settle

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.action_icons import ICON_KEY_PROPERTY, ICON_SIZE_PROPERTY
from beatneat.ui.appearance import apply_appearance
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.duplicate_why import why_view
from beatneat.ui.duplicates_controller import PLANNING_NOTE
from beatneat.ui.duplicates_workspace import (
    GROUP_ARTIST_SEPARATOR,
    GROUP_DETAIL_ROLE,
    DuplicatesWorkspace,
    group_row_text,
)
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.overflow_toolbar import KEEP, OverflowToolbar
from beatneat.ui.theme import SPACE, table_row_height

SONGS = ("Afterglow", "Lanterns", "Paper Moons", "Undertow", "Small Hours", "Signal Fires")


def _two_copies(index: int, title: str) -> dict[str, Any]:
    kept = f"C:/Music/Neon Atlas/{title}/01 - {title}.mp3"
    other = f"C:/Music/Various Artists/Summer Drive Hits Vol. {index}/Neon Atlas - {title}.mp3"
    return {
        "group_id": f"dup-{index:020d}",
        "status": "copies",
        "proof_kind": "identical_audio",
        "pattern": "folder_fit",
        "members": [
            _member(kept, kept=True, title=title, bitrate_kbps=320),
            _member(
                other,
                kept=False,
                title=title,
                album=f"Summer Drive Hits Vol. {index}",
                album_artist="Various Artists",
            ),
        ],
        "kept_path": kept,
        "kept_by": "ranking",
        "kept_because": "The copies' audio ranks equal; this copy has a folder that fits its tags.",
        "remove_paths": [other],
        "bytes_freed": 6_100_000,
        "removable": True,
        "not_removable": [],
        "album_rule": None,
        "album_cluster_id": None,
    }


class SavedComparison(FakeService):
    """A saved comparison with one removable pattern, as the persistent Compare lists it."""

    def audit_duplicate_copies(self, **options: Any) -> dict[str, Any]:
        page = super().audit_duplicate_copies(**options)
        return {
            **page,
            "compared": True,
            "compared_at": "2026-12-03T10:00:00+00:00",
            "comparison_id": "synthetic-comparison",
            "matching": len(self.groups),
            "summary": {
                "patterns": [
                    {
                        "id": "folder_fit",
                        "label": "Folder fits its album",
                        "rule": "The kept copy's folder fits its tags better.",
                        "groups": len(self.groups),
                        "removable_groups": len(self.groups),
                        "bytes_freed": 6_100_000 * len(self.groups),
                    }
                ]
            },
        }


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> Iterator[MainWindow]:
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(backup_directory=str(tmp_path / "recovery")),
    )
    qtbot.addWidget(window)
    build_page(window, Workspace.DUPLICATES)
    service = SavedComparison([_two_copies(index, title) for index, title in enumerate(SONGS)])
    controller = window.duplicates_controller
    controller._hooks = dataclasses.replace(
        controller._hooks, service_factory=lambda: service, persistent_compare=True
    )
    window.resize(1700, 900)
    window.show()
    qtbot.waitExposed(window)
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    workspace = window.duplicates_workspace
    _settle(qtbot, lambda: workspace.group_model.rowCount() == len(SONGS))
    # The selected group's removal is planned after a short pause (its note says so meanwhile).
    _settle(
        qtbot,
        lambda: (
            any(name == "preview" for name, _options in service.calls)
            and not controller.busy()
            and len(workspace.comparison.cards) == 2
            and workspace.comparison.note_label.text() != PLANNING_NOTE
        ),
    )
    yield window
    window.close()


def _relaid(qtbot: Any) -> None:
    """Let the resizes and the deferred relayouts (zero-interval timers) run."""

    for _ in range(4):
        QApplication.processEvents()
        qtbot.wait(10)


def _top(widget: QWidget, ancestor: QWidget) -> int:
    return widget.mapTo(ancestor, QPoint(0, 0)).y()


def _bottom(widget: QWidget, ancestor: QWidget) -> int:
    return _top(widget, ancestor) + widget.height()


def _assert_panes_fill(workspace: DuplicatesWorkspace) -> None:
    splitter = workspace.copies_splitter
    assert splitter.orientation() == Qt.Orientation.Horizontal
    assert splitter.count() == 3
    panes = [splitter.widget(index) for index in range(splitter.count())]
    for pane in panes:
        assert pane.isVisible()
        assert abs(pane.height() - splitter.height()) <= 2
        assert pane.maximumHeight() > 10_000
    assert panes[0] is workspace.group_splitter
    assert workspace.group_list.isVisibleTo(panes[0])
    assert workspace.comparison.copy_table.isVisibleTo(panes[0])
    assert workspace.comparison.isVisibleTo(panes[1])
    assert panes[2] is workspace.comparison.reasons_scroll
    comparison = workspace.comparison
    assert not comparison.byte_result_label.isVisible()
    viewport = comparison.cards_scroll.viewport()
    visible = [card for card in comparison.cards if card.isVisible()]
    if len(visible) == 1:
        assert abs(comparison.grid.width() - viewport.width()) <= 4
        assert visible[0].width() >= comparison.grid.width() - 36
        assert comparison.grid.height() >= visible[0].height()


@pytest.mark.parametrize("width", [1366, 1920])
def test_three_panes_fill_the_height_at_both_desktop_widths(
    window: MainWindow, qtbot: Any, width: int
) -> None:
    workspace = window.duplicates_workspace
    window.resize(width, 768)
    _relaid(qtbot)
    _assert_panes_fill(workspace)
    short = workspace.copies_splitter.height()
    window.resize(width, 1080)
    _relaid(qtbot)
    _assert_panes_fill(workspace)
    assert workspace.copies_splitter.height() >= short + 300
    splitter = workspace.group_splitter
    groups_before, copies_before = splitter.sizes()
    splitter.setSizes((groups_before - 50, copies_before + 50))
    _relaid(qtbot)
    assert splitter.sizes()[0] < groups_before
    assert splitter.sizes()[1] > copies_before
    _assert_panes_fill(workspace)


def test_each_pane_scrolls_inside_itself_when_its_details_are_longer(
    window: MainWindow, qtbot: Any
) -> None:
    workspace = window.duplicates_workspace
    comparison = workspace.comparison
    window.resize(1366, 768)
    _relaid(qtbot)
    _assert_panes_fill(workspace)
    card = comparison.grid.shown[-1]
    comparison.grid.columns[1][1].setText("Long list of facts. " * 100)
    comparison.why.lead.set_words("Long explanation of the suggested copy. " * 100)
    comparison.why.lead.show()
    for pane in (comparison.cards_scroll, comparison.reasons_scroll):
        assert pane.maximumHeight() > 10_000
        _settle(qtbot, lambda pane=pane: pane.verticalScrollBar().maximum() > 0)
    assert card.remove_check.isVisible() and card.play_button.isVisible()
    assert _bottom(card.play_button, card) <= card.height()
    assert comparison.copy_table.maximumHeight() > 10_000
    assert comparison.copy_table.verticalScrollBar() is not None


def test_step_through_gives_the_panes_the_whole_height_too(window: MainWindow, qtbot: Any) -> None:
    workspace = window.duplicates_workspace
    window.duplicates_controller.start_step()
    _relaid(qtbot)
    assert not workspace.groups_panel.isVisible()
    assert workspace.comparison.cards_scroll.isVisible()
    assert workspace.comparison.reasons_scroll.height() == workspace.copies_splitter.height()
    window.duplicates_controller.step_action("back")
    _relaid(qtbot)
    _assert_panes_fill(workspace)


@pytest.mark.parametrize("width", [1366, 1920])
def test_the_buttons_above_the_groups_share_one_row_under_the_title_row(
    window: MainWindow, qtbot: Any, width: int
) -> None:
    workspace = window.duplicates_workspace
    patterns = workspace.patterns
    for row in (0, 1):  # All waiting, then the removable pattern (pilot and Remove too)
        patterns.rail.setCurrentRow(row)
        _settle(qtbot, lambda: not window.duplicates_controller.busy())
        window.resize(width, 900)
        _relaid(qtbot)
        bar = patterns.action_bar
        assert bar.isVisible()
        offered = [control for control in bar.controls if not control.isHidden()]
        shown = [control for control in offered if control.isVisible()]
        assert patterns.step in shown and patterns.search in shown
        if row == 1:
            assert patterns.remove in shown and patterns.pilot in offered
        # Every control is on the row or in its More, and the row is one control high.
        assert set(shown) | set(bar.overflowed) == set(offered)
        assert not bar.more_button.isVisible() and workspace.more_button.isVisible()
        workspace.more_menu.aboutToShow.emit()
        names = {action.objectName() for action in workspace.more_menu.actions()}
        assert "duplicatesLookAlikesAction" in names
        for control in bar.overflowed:
            if isinstance(control, QLabel) and not control.text():
                continue
            suffix = "MenuNote" if isinstance(control, QLabel) else "MenuAction"
            assert control.objectName() + suffix in names
        centres = {
            control.mapTo(workspace, QPoint(0, control.height() // 2)).y() for control in shown
        }
        assert max(centres) - min(centres) <= 2, centres
        assert bar.height() < 2 * min(control.height() for control in shown)
    title_more = workspace.more_button
    assert title_more.text() == "More" and title_more.accessibleName() == "More duplicate tools"
    assert title_more.property(ICON_KEY_PROPERTY) is not None
    assert title_more.property(ICON_SIZE_PROPERTY) is not None
    assert not title_more.icon().isNull()
    # The toolbar sits one gap under the title row (All waiting has no rule line above it).
    patterns.rail.setCurrentRow(0)
    _settle(qtbot, lambda: not window.duplicates_controller.busy())
    _relaid(qtbot)
    title = workspace.findChild(QLabel, "duplicatesTitle")
    assert title is not None
    title_row_bottom = max(
        _bottom(widget, workspace) for widget in (title, workspace.tabs, workspace.header_text)
    )
    gap = _top(patterns.action_bar, workspace) - title_row_bottom
    assert 0 <= gap <= SPACE[3] + 1, gap
    # The tabs, the summary and the status line are in the title row.
    for widget in (workspace.tabs, workspace.summary_label, workspace.status_label):
        assert _bottom(widget, workspace) <= title_row_bottom
    assert workspace.layout().contentsMargins().top() == SPACE[4]


def test_the_least_used_controls_go_into_more_first(qtbot: Any) -> None:
    bar = OverflowToolbar(object_name="testOverflow", accessible_name="Test controls")
    qtbot.addWidget(bar)
    # By default the overflow is the words "More" (2A: no icon fits it).
    assert bar.more_button.text() == "More"
    assert bar.more_button.accessibleName() == "More test controls"
    step = QPushButton("Step through", bar)
    step.setObjectName("testStep")
    samples = QPushButton("Play 5 samples", bar)
    samples.setObjectName("testSamples")
    chip = QPushButton("Lossless involved", bar)
    chip.setObjectName("testChip")
    chip.setCheckable(True)
    note = QLabel("No Plex facts saved", bar)
    note.setObjectName("testNote")
    read = QPushButton("Read Plex ratings, plays and playlists", bar)
    read.setObjectName("testRead")
    pilot = QCheckBox("Start with a pilot", bar)
    pilot.setObjectName("testPilot")
    remove = QPushButton("Remove groups", bar)
    remove.setObjectName("testRemove")
    remove.setProperty("kind", "remove")
    bar.add(samples, 20)
    bar.add(step, KEEP)
    bar.add(chip, 30)
    bar.add(note, 10, group="plex")
    bar.add(read, 10, group="plex")
    bar.add_stretch()
    bar.add(pilot, 70)
    bar.add(remove, KEEP)
    full = bar.sizeHint().width()
    bar.resize(full + 40, 40)
    bar.show()
    _relaid(qtbot)
    assert bar.overflowed == () and not bar.more_button.isVisible()

    # A little short: the Plex facts' label and button leave together, nothing else.
    bar.resize(full - 20, 40)
    _relaid(qtbot)
    assert bar.overflowed == (note, read)
    assert bar.more_button.isVisible()
    # Narrower: Play samples, then the chip; Step through and Remove always stay.
    keep_width = sum(widget.sizeHint().width() for widget in (step, pilot, remove, bar.more_button))
    bar.resize(keep_width + 4 * SPACE[2] + 8, 40)
    _relaid(qtbot)
    assert bar.overflowed == (samples, chip, note, read)
    assert step.isVisible() and remove.isVisible() and pilot.isVisible()
    # The application's own hidden flag stays its own.
    assert not samples.isHidden() and not samples.isVisible()

    # The menu offers each control with its current words and state.
    bar.more_menu.aboutToShow.emit()
    actions = {action.objectName(): action for action in bar.more_menu.actions()}
    assert actions["testNoteMenuNote"].text() == "No Plex facts saved"
    assert not actions["testNoteMenuNote"].isEnabled()
    toggle = actions["testChipMenuAction"]
    assert toggle.isCheckable() and not toggle.isChecked()
    toggle.trigger()
    assert chip.isChecked()
    clicked: list[bool] = []
    samples.clicked.connect(lambda: clicked.append(True))
    actions["testSamplesMenuAction"].trigger()
    assert clicked == [True]
    bar.more_menu.aboutToShow.emit()
    chip_entry = next(a for a in bar.more_menu.actions() if a.objectName() == "testChipMenuAction")
    assert chip_entry.isChecked()

    # A control the application hides is neither on the row nor in More.
    note.hide()
    read.hide()
    samples.hide()
    _relaid(qtbot)
    assert bar.overflowed == (chip,)
    # With room again every shown control is back on the row and More goes.
    bar.resize(full + 40, 40)
    _relaid(qtbot)
    assert chip.isVisible() and bar.overflowed == () and not bar.more_button.isVisible()
    assert not samples.isVisible() and not note.isVisible()


def _distance(left: QColor, right: QColor) -> int:
    return (
        abs(left.red() - right.red())
        + abs(left.green() - right.green())
        + abs(left.blue() - right.blue())
    )


@pytest.mark.parametrize(
    ("font_size", "row_height"),
    [
        ("medium", "compact"),
        ("medium", "standard"),
        ("medium", "comfortable"),
        ("medium", "spacious"),
        ("small", "compact"),
        ("large", "compact"),
    ],
)
def test_the_groups_list_shows_each_songs_artist_beside_its_title(
    window: MainWindow, qtbot: Any, font_size: str, row_height: str
) -> None:
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    sheet = application.styleSheet()
    register_bundled_fonts()  # the app's own font, so the widths are the real ones
    try:
        apply_appearance(application, "midnight", font_size)
        window.settings_form.apply_display_scale(font_size, row_height)
        window.resize(1366, 768)
        _relaid(qtbot)
        view = window.duplicates_workspace.group_list
        delegate = view.itemDelegateForColumn(0)
        assert isinstance(delegate, QStyledItemDelegate) and hasattr(delegate, "row_text")
        image = view.viewport().grab().toImage()
        ratio = image.devicePixelRatio()
        tokens = theme_tokens(view)
        text, secondary = QColor(tokens["text"]), QColor(tokens["text2"])
        model = view.model()
        titles = [str(model.index(row, 0).data()) for row in range(model.rowCount())]
        assert sorted(titles) == sorted(SONGS)
        painted = 0
        for row, title in enumerate(titles):
            index = model.index(row, 0)
            cell = view.visualRect(index)
            # The row is the Row height setting's, and holds one line of text.
            assert cell.height() == table_row_height(font_size, row_height)
            option = QStyleOptionViewItem()
            option.initFrom(view)
            option.rect = cell
            option.font = view.font()
            option.widget = view
            laid = delegate.row_text(option, index)
            assert index.data(GROUP_DETAIL_ROLE) == "Neon Atlas"
            # At Medium text the whole artist fits beside these titles at 1366 px; at other
            # sizes it may be shortened, but it shows.
            assert laid.title == title, (font_size, row_height, laid)
            if font_size == "medium":
                assert laid.artist == "Neon Atlas", (row_height, laid)
            else:
                assert laid.artist.rstrip("…") and "Neon Atlas".startswith(
                    laid.artist.rstrip("…")
                ), (font_size, laid)
            metrics = QFontMetrics(view.font())
            assert metrics.height() <= laid.artist_rect.height() <= cell.height()
            drawn = metrics.horizontalAdvance(f"{GROUP_ARTIST_SEPARATOR}{laid.artist}")
            assert cell.contains(laid.title_rect) and cell.contains(laid.artist_rect)
            assert laid.artist_rect.left() >= laid.title_rect.right()
            assert laid.artist_rect.width() >= drawn
            if not view.viewport().rect().contains(cell):
                continue  # scrolled out of view at this window height
            painted += 1
            # The artist is painted there, in the secondary text colour (not the title's).
            background = image.pixelColor(
                round((cell.left() + 2) * ratio), round(cell.center().y() * ratio)
            )
            ink: list[QColor] = []
            for x in range(laid.artist_rect.left(), laid.artist_rect.left() + drawn):
                for y in range(laid.artist_rect.top(), laid.artist_rect.bottom() + 1):
                    colour = image.pixelColor(round(x * ratio), round(y * ratio))
                    if _distance(colour, background) > 90:
                        ink.append(colour)
            assert len(ink) >= 20, (font_size, row_height, title, len(ink))
            strongest = max(ink, key=lambda colour: _distance(colour, background))
            assert _distance(strongest, secondary) < _distance(strongest, text)
        assert painted >= 3, painted
    finally:
        application.setStyleSheet(sheet)


def test_a_narrow_groups_list_shortens_the_artist_first(qapp: QApplication) -> None:
    font = qapp.font()
    strong = QFont(font)
    strong.setWeight(QFont.Weight.DemiBold)
    bold, plain = QFontMetrics(strong), QFontMetrics(font)
    title, artist = "Paper Moons", "The Neon Atlas Orchestra"
    title_width = bold.horizontalAdvance(title)
    full = title_width + plain.horizontalAdvance(f"{GROUP_ARTIST_SEPARATOR}{artist}")

    def laid(width: int) -> tuple[str, str]:
        row = group_row_text(font, QRect(10, 0, width, 24), title, artist)
        assert row.title_rect.width() + row.artist_rect.width() == width
        return row.title, row.artist

    assert laid(full + 5) == (title, artist)
    # Narrower: the artist is shortened, the title stays whole.
    shown_title, shown_artist = laid(full - plain.horizontalAdvance("Orchestra"))
    assert shown_title == title
    assert shown_artist.endswith("…") and artist.startswith(shown_artist[:-1])
    # No room for even the artist's first letter: it goes, and the title is whole while it fits.
    assert laid(title_width + plain.horizontalAdvance(GROUP_ARTIST_SEPARATOR)) == (title, "")
    shown_title, shown_artist = laid(title_width - 10)
    assert shown_artist == "" and shown_title.endswith("…")


def test_every_step_scrolls_with_why_without_a_height_cap(window: MainWindow, qtbot: Any) -> None:
    comparison = window.duplicates_workspace.comparison
    copies = [Copy(f"Neon Atlas/Afterglow/{n:02d} - Afterglow.mp3", kbps=64 * n) for n in (5, 3, 1)]
    comparison.why.show_view(why_view(audited(copies)))
    comparison.why.set_steps_open(True)
    _relaid(qtbot)
    (table,) = [table for table in comparison.why.steps_tables if table.isVisible()]
    steps = table.accessibleDescription()
    assert "Decides" in steps and "Copy protection" in steps and "Shorter path" in steps
    # The table shows all of its steps; the pane scrolls, never the table.
    assert table.maximumHeight() > 10_000
    assert not table.verticalScrollBar().isVisible() and table.verticalScrollBar().maximum() == 0
    assert comparison.reasons_scroll.verticalScrollBar().maximum() > 0


def test_dividers_columns_sort_and_page_size_survive_reopen(window: MainWindow, qtbot: Any) -> None:
    workspace = window.duplicates_workspace
    horizontal, vertical = workspace.copies_splitter, workspace.group_splitter
    horizontal.moveSplitter(horizontal.sizes()[0] - 34, 1)
    horizontal.moveSplitter(sum(horizontal.sizes()[:2]) + 52, 2)
    vertical.moveSplitter(vertical.sizes()[0] - 58, 1)
    header = workspace.group_list.horizontalHeader()
    header.moveSection(header.visualIndex(6), header.visualIndex(1))
    workspace.group_list.setColumnWidth(6, 92)
    workspace.group_list.sortByColumn(6, Qt.SortOrder.DescendingOrder)
    picker = workspace.findChild(QComboBox, "pageControlsRowsPerPage")
    assert picker is not None
    picker.setCurrentIndex(picker.findData(25))
    _settle(qtbot, lambda: not window.duplicates_controller.busy())
    columns = workspace.findChild(QPushButton, "duplicateGroupColumns")
    menu = columns.menu()
    menu.aboutToShow.emit()
    next(action for action in menu.actions() if action.text() == "Removes").trigger()
    assert not workspace.group_list.isColumnHidden(3)
    old_horizontal = horizontal.sizes()
    old_vertical = vertical.sizes()
    old_order = [header.logicalIndex(index) for index in range(header.count())]
    hooks = window.duplicates_controller._hooks
    window.close()

    reopened = MainWindow(window._session_factory, user_settings=window._user_settings)
    qtbot.addWidget(reopened)
    build_page(reopened, Workspace.DUPLICATES)
    reopened.duplicates_controller._hooks = hooks
    reopened.resize(1700, 900)
    reopened.show()
    reopened.navigation.setCurrentRow(Workspace.DUPLICATES)
    _settle(qtbot, lambda: reopened.duplicates_workspace.group_model.rowCount() == len(SONGS))
    restored = reopened.duplicates_workspace
    _relaid(qtbot)
    for actual, expected in (
        (restored.copies_splitter.sizes(), old_horizontal),
        (restored.group_splitter.sizes(), old_vertical),
    ):
        assert all(
            abs(new / sum(actual) - old / sum(expected)) < 0.02
            for new, old in zip(actual, expected, strict=True)
        ), (actual, expected)
    assert not restored.group_list.isColumnHidden(3)
    header = restored.group_list.horizontalHeader()
    assert [header.logicalIndex(index) for index in range(header.count())] == old_order
    assert restored.group_list.columnWidth(6) == 92
    assert header.sortIndicatorSection() == 6
    assert header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
    restored_picker = restored.findChild(QComboBox, "pageControlsRowsPerPage")
    assert restored_picker is not None and restored_picker.currentData() == 25
    reopened.close()


def test_the_pattern_dropdown_uses_the_existing_filter(window: MainWindow, qtbot: Any) -> None:
    patterns = window.duplicates_workspace.patterns
    patterns.pattern_menu.aboutToShow.emit()
    folder_fit = next(
        action
        for action in patterns.pattern_menu.actions()
        if action.text().startswith("Folder fits its album")
    )
    folder_fit.trigger()
    _settle(qtbot, lambda: not window.duplicates_controller.busy())
    assert window.duplicates_controller._pattern == "folder_fit"
    assert "Folder fits its album" in patterns.pattern_button.text()
    assert patterns.pattern_button.isVisible() and not patterns.rail.isVisible()


@pytest.mark.parametrize("count", [2, 3])
def test_small_groups_keep_the_selected_copy_visible_and_the_copy_list(
    window: MainWindow, qtbot: Any, count: int
) -> None:
    comparison = window.duplicates_workspace.comparison
    settings = window._user_settings
    if count == 3:
        view = comparison.view
        assert view is not None
        third = dataclasses.replace(
            view.copies[-1], path="C:/Music/Third copy.mp3", file="Third copy.mp3"
        )
        comparison.show_group(dataclasses.replace(view, copies=(*view.copies, third)))
    window.resize(1366, 768)
    _relaid(qtbot)
    assert len(comparison.cards) == count < settings.duplicate_copies_compact_threshold
    assert comparison._compact_threshold == settings.duplicate_copies_compact_threshold
    assert comparison.copy_table.isVisible()
    assert comparison.copy_table.rowCount() == count
    viewport = comparison.cards_scroll.viewport()
    first, last = comparison.cards[0], comparison.cards[-1]
    comparison.copy_table.selectRow(count - 1)
    _relaid(qtbot)
    assert last.isVisible()
    assert comparison.grid.right.path == last.copy.path
    if comparison.width() >= 398:
        assert first.isVisible() and comparison.grid.left.path == first.copy.path
        assert first.geometry().right() < last.geometry().left()
    else:
        assert comparison.grid.left is None and first.isHidden()
    assert last.accessibleDescription() == "Selected copy"
    assert comparison.cards_scroll.verticalScrollBar().value() == 0
    assert 0 <= _top(last, viewport) < viewport.height()


def test_paired_copies_follow_copy_order_when_tabbing(window: MainWindow, qtbot: Any) -> None:
    comparison = window.duplicates_workspace.comparison
    first, second = (card.play_button for card in comparison.cards)
    assert first.isVisible() and second.isVisible()
    first.setFocus()
    qtbot.waitUntil(first.hasFocus)
    for _ in range(16):
        active = QApplication.focusWidget()
        assert active is not None
        qtbot.keyClick(active, Qt.Key.Key_Tab)
        if second.hasFocus():
            break
    assert second.hasFocus()


def test_a_copy_folder_width_survives_a_window_resize(window: MainWindow, qtbot: Any) -> None:
    copy_list = window.duplicates_workspace.comparison.copy_table
    _relaid(qtbot)
    folder = 4
    header = copy_list.horizontalHeader()
    assert header.length() == copy_list.viewport().width()

    preferred = copy_list.columnWidth(folder) + 30
    copy_list.setColumnWidth(folder, preferred)
    window.resize(window.width() + 120, window.height())
    _relaid(qtbot)
    assert copy_list.columnWidth(folder) == preferred


def test_changing_the_compact_threshold_keeps_the_selected_copy(
    window: MainWindow, qtbot: Any
) -> None:
    comparison = window.duplicates_workspace.comparison
    comparison.copy_table.selectRow(0)
    comparison.set_compact_threshold(2)
    assert comparison.copy_table.isVisible()
    assert [card for card in comparison.cards if card.isVisible()] == [comparison.cards[0]]
    comparison.copy_table.selectRow(1)
    assert [card for card in comparison.cards if card.isVisible()] == [comparison.cards[1]]

    comparison.set_compact_threshold(3)
    _relaid(qtbot)
    assert comparison.copy_table.isVisible()
    assert all(card.isVisible() for card in comparison.cards)
    assert comparison.cards[0].copy.keep
    assert comparison.copy_table.currentRow() == 1
    assert comparison.cards[1].accessibleDescription() == "Selected copy"
    assert comparison.grid.left.path == comparison.cards[0].copy.path
    assert comparison.grid.right.path == comparison.cards[1].copy.path
