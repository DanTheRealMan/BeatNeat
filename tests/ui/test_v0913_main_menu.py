"""The main menu in its boxes: what a row shows, both forms, and the box that says a problem."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QSize, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QVBoxLayout, QWidget

from beatneat.application.settings_presets import changed_from_profile
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.appearance import appearance_stylesheet
from beatneat.ui.documentation_rendering import ICON_DIRECTORY, navigation_icon
from beatneat.ui.home_dashboard import StatusRow
from beatneat.ui.main_menu import MainMenu
from beatneat.ui.main_window import MainWindow
from beatneat.ui.menu_notice import MenuNotice, menu_notice
from beatneat.ui.navigation_map import NAV_BOXES, NAV_ENTRIES, Workspace
from beatneat.ui.needs_you import summarize
from beatneat.ui.theme import THEME_TOKENS

VISIBLE = [entry.workspace for entry in NAV_ENTRIES if not entry.hidden]


class Frame(QWidget):
    """A window with only the menu in it."""

    def __init__(self, choice: str, theme: str, text: str) -> None:
        super().__init__()
        self.setStyleSheet(appearance_stylesheet(theme, text))
        row = QVBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.menu = MainMenu(navigation_icon, choice=choice)
        row.addWidget(self.menu, 0, Qt.AlignmentFlag.AlignLeft)
        row.setStretch(0, 1)
        self.menu.setSizePolicy(
            self.menu.sizePolicy().horizontalPolicy(), self.menu.sizePolicy().Policy.Expanding
        )
        self.menu.follow(self)


@pytest.fixture
def frame(qtbot: Any) -> Iterator[Callable[..., Frame]]:
    made: list[Frame] = []

    def make(
        width: int = 1440,
        height: int = 790,
        *,
        choice: str = "fit_window",
        theme: str = "midnight",
        text: str = "medium",
    ) -> Frame:
        found = Frame(choice, theme, text)
        qtbot.addWidget(found)
        found.resize(width, height)
        found.show()
        QApplication.processEvents()
        made.append(found)
        return found

    yield make
    for found in made:
        found.close()


def _settle() -> None:
    for _turn in range(4):
        QApplication.processEvents()


def _rect(menu: MainMenu, workspace: Workspace) -> Any:
    return menu.list.visualItemRect(menu.list.item(workspace))


def _pixel(image: QImage, point: QPoint) -> str:
    return image.pixelColor(point).name().upper()


def _token(theme: str, name: str) -> str:
    return QColor(THEME_TOKENS[theme][name]).name().upper()


# -- the boxes -----------------------------------------------------------------------------------


@pytest.mark.parametrize("choice", ["wide", "narrow"])
def test_each_group_has_a_box_and_the_last_one_stands_at_the_bottom(
    frame: Callable[..., Frame], choice: str
) -> None:
    menu = frame(choice=choice).menu
    sizes = menu.list.sizes
    boxes = menu.list.box_rects()
    assert len(boxes) == len(NAV_BOXES) == 4
    for box, rows in zip(boxes, NAV_BOXES, strict=True):
        shown = [_rect(menu, row) for row in rows if row in VISIBLE]
        assert {rect.size() for rect in shown} == {QSize(shown[0].width(), sizes.row)}
        assert all(box.contains(rect) for rect in shown)
    assert boxes[1].top() - boxes[0].bottom() - 1 == sizes.gap
    assert boxes[2].top() - boxes[1].bottom() - 1 == sizes.gap
    assert boxes[3].top() - boxes[2].bottom() - 1 > sizes.gap
    assert boxes[3].bottom() == menu.list.viewport().height() - 1
    assert not menu.list.verticalScrollBar().isVisible()


def test_a_click_between_the_boxes_opens_nothing(frame: Callable[..., Frame]) -> None:
    menu = frame().menu
    menu.list.setCurrentRow(Workspace.LIBRARY)
    boxes = menu.list.box_rects()
    between = QPoint(boxes[0].center().x(), boxes[0].bottom() + 4)
    assert not menu.list.indexAt(between).isValid()
    QTest.mouseClick(menu.list.viewport(), Qt.MouseButton.LeftButton, pos=between)
    empty = QPoint(boxes[2].center().x(), (boxes[2].bottom() + boxes[3].top()) // 2)
    QTest.mouseClick(menu.list.viewport(), Qt.MouseButton.LeftButton, pos=empty)
    assert menu.list.currentRow() == Workspace.LIBRARY
    for workspace in VISIBLE:
        assert menu.list.indexAt(_rect(menu, workspace).center()).row() == workspace


def test_a_hidden_duplicates_row_leaves_no_hole(frame: Callable[..., Frame]) -> None:
    menu = frame().menu
    menu.list.item(Workspace.DUPLICATES).setHidden(True)
    _settle()
    review, tools = _rect(menu, Workspace.REVIEW), _rect(menu, Workspace.TOOLS)
    assert tools.top() - review.bottom() - 1 == menu.list.sizes.between


# -- chosen, pointed at, keyboard ----------------------------------------------------------------


@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_the_open_page_is_filled_and_only_the_keyboard_has_an_outline(
    frame: Callable[..., Frame], theme: str
) -> None:
    shown = frame(theme=theme)
    menu = shown.menu
    menu.list.setCurrentRow(Workspace.LIBRARY)
    _settle()
    row = _rect(menu, Workspace.LIBRARY)
    inside = QPoint(row.right() - 20, row.center().y())
    outside = QPoint(row.center().x(), row.top() - 2)
    image = menu.list.viewport().grab().toImage()
    assert _pixel(image, inside) == _token(theme, "accent")
    assert _pixel(image, outside) == _token(theme, "raised")
    other = _rect(menu, Workspace.TOOLS)
    assert _pixel(image, QPoint(other.right() - 20, other.center().y())) == _token(theme, "raised")

    # The keyboard's focus that the opening window gives by itself shows no outline.
    shown.activateWindow()
    menu.list.clearFocus()
    menu.list.setFocus(Qt.FocusReason.TabFocusReason)
    if not menu.list.hasFocus():
        pytest.skip("this platform gives a test window no focus")
    _settle()
    image = menu.list.viewport().grab().toImage()
    assert menu.list.outlined
    assert _pixel(image, outside) == _token(theme, "focus")
    assert _pixel(image, inside) == _token(theme, "accent")
    # A pixel of the box shows between the fill and the outline: two different things.
    assert _pixel(image, QPoint(row.center().x(), row.top() - 1)) != _token(theme, "accent")

    QTest.mouseClick(menu.list.viewport(), Qt.MouseButton.LeftButton, pos=other.center())
    assert not menu.list.outlined
    QTest.keyClick(menu.list, Qt.Key.Key_Down)
    assert menu.list.outlined and menu.list.currentRow() == Workspace.ACTIVITY


def test_daylight_has_light_pictures_and_midnight_keeps_the_dark_ones(
    frame: Callable[..., Frame],
) -> None:
    for entry in NAV_ENTRIES:
        if not entry.hidden:
            light = (ICON_DIRECTORY / f"{entry.icon}-light.svg").read_text(encoding="utf-8")
            dark = (ICON_DIRECTORY / f"{entry.icon}.svg").read_text(encoding="utf-8")
            assert "#172633" in dark and "#172633" not in light
    corner = QPoint(5, 12)
    for theme, dark in (("midnight", True), ("light", False)):
        menu = frame(theme=theme).menu
        row = _rect(menu, Workspace.HOME)
        image = menu.list.viewport().grab().toImage()
        at = QPoint(row.left() + menu.list.sizes.cell, row.top() + 6) + corner
        assert (image.pixelColor(at).lightnessF() < 0.5) is dark


# -- numbers -------------------------------------------------------------------------------------


@pytest.mark.parametrize("choice", ["wide", "narrow"])
def test_no_number_moves_the_page(frame: Callable[..., Frame], choice: str) -> None:
    menu = frame(choice=choice).menu
    menu.list.setCurrentRow(Workspace.HOME)
    widths = set()
    for count in (0, 9, 148, 1_204, 12_480, 312_480):
        menu.rail.set_count(Workspace.REVIEW, count)
        menu.rail.set_duplicate_counts(count, 0)
        _settle()
        widths.add(menu.width())
        for workspace in (Workspace.REVIEW, Workspace.DUPLICATES):
            overlay = menu.rail.overlays[workspace]
            chip = overlay.chip
            assert chip.isVisible() == bool(count)
            if not count:
                continue
            assert overlay.rect().contains(chip.geometry())
            exact = f"{count:,}"
            assert chip.text() == (exact if choice == "wide" or count < 1000 else "999+")
            item = menu.list.item(workspace)
            assert exact in item.toolTip()
            assert exact in item.data(Qt.ItemDataRole.AccessibleTextRole)
    assert len(widths) == 1
    assert widths == {204 if choice == "wide" else 76}


def test_a_number_never_covers_a_name(frame: Callable[..., Frame]) -> None:
    for text in ("small", "medium", "large"):
        menu = frame(text=text).menu
        menu.rail.set_count(Workspace.REVIEW, 312_480)
        menu.rail.set_duplicate_counts(312_480, 0)
        _settle()
        metrics = menu.list.fontMetrics()
        for workspace in (Workspace.REVIEW, Workspace.DUPLICATES):
            overlay = menu.rail.overlays[workspace]
            name = metrics.horizontalAdvance(menu.rail.entry(workspace).label)
            assert name + 4 <= overlay.chip.x(), (text, workspace)


# -- the narrow form -----------------------------------------------------------------------------


def test_the_narrow_menu_keeps_names_and_marks(frame: Callable[..., Frame]) -> None:
    from beatneat.ui.menu_list import MENU_NAME_ROLE

    menu = frame(choice="narrow").menu
    names = [menu.list.item(row).data(MENU_NAME_ROLE) for row in VISIBLE]
    assert names == [
        "Home",
        "Library",
        "Review",
        "Duplicates",
        "Tools",
        "Activity",
        "Analytics",
        "Settings",
        "Docs",
    ]
    assert menu.button.text() == ""
    assert menu.button.accessibleName() == "Expand workspace menu"
    menu.show_notice(MenuNotice("failed", 2, "Backup failed", "", "Backup failed, 2 need you"))
    menu.show_jobs(1, 0.42)
    _settle()
    home, activity = menu.rail.overlays[Workspace.HOME], menu.rail.overlays[Workspace.ACTIVITY]
    assert home.mark.isVisible() and home.mark.state == "failed" and home.mark.count == 2
    assert activity.mark.isVisible() and activity.mark.share == 0.42
    for overlay in (home, activity):
        assert overlay.rect().contains(overlay.mark.geometry())
    assert not menu.notice.isVisible()
    spoken = menu.list.item(Workspace.HOME).data(Qt.ItemDataRole.AccessibleTextRole)
    assert spoken == "Home, Backup failed, 2 need you"
    assert menu.list.item(Workspace.HOME).toolTip().startswith("Home\n")
    spoken = menu.list.item(Workspace.ACTIVITY).data(Qt.ItemDataRole.AccessibleTextRole)
    assert spoken == "Activity, 1 job running"
    menu.show_jobs(0, None)
    menu.show_notice(MenuNotice())
    assert not home.mark.isVisible() and not activity.mark.isVisible()
    spoken = menu.list.item(Workspace.ACTIVITY).data(Qt.ItemDataRole.AccessibleTextRole)
    assert spoken == "Activity"


def test_the_form_follows_the_window_without_flicker(frame: Callable[..., Frame]) -> None:
    shown = frame(1200)
    menu = shown.menu
    assert not menu.narrow and menu.width() == 204
    seen = []
    for width in (1199, 1201, 1199, 1223, 1224, 1201, 1200, 1080):
        shown.resize(width, 700)
        _settle()
        seen.append(menu.narrow)
    assert seen == [True, True, True, True, False, False, False, True]
    menu.set_choice("wide")
    assert not menu.narrow
    menu.set_choice("narrow")
    shown.resize(2000, 900)
    _settle()
    assert menu.narrow


def test_the_button_changes_the_same_choice(frame: Callable[..., Frame]) -> None:
    shown = frame(1440)
    menu = shown.menu
    chosen: list[str] = []
    menu.form_chosen.connect(chosen.append)
    menu.button.click()
    assert menu.narrow and menu.button.text() == ""
    menu.button.click()
    assert not menu.narrow and menu.button.text() == "Collapse menu"
    shown.resize(1080, 700)
    _settle()
    assert menu.narrow
    menu.button.click()
    assert not menu.narrow
    menu.button.click()
    assert menu.narrow
    assert chosen == ["narrow", "fit_window", "wide", "fit_window"]


# -- the box that says a problem -----------------------------------------------------------------


def _row(label: str, need: str, **more: Any) -> StatusRow:
    return StatusRow(label, more.pop("detail", ""), "", "attention", need=need, **more)


FAILED = _row(
    "Database backup failed",
    "Database backup failed",
    detail="The folder has too little free space.",
    failing=True,
    banner="problem:backup",
)
DISK = _row("Disk space", "Disk space is low")
READS = _row("Writing", "This window is read-only", banner="writer")


def _notice(*rows: StatusRow, **more: str) -> MenuNotice:
    return menu_notice(rows, summarize(rows), **more)


def test_the_words_are_those_of_needs_you() -> None:
    fine = StatusRow("Database", "10 MB", "Available", "ok")
    assert _notice(fine) == MenuNotice()
    failed = _notice(fine, DISK, FAILED, last_copy="Last copy 3 days old")
    assert (failed.state, failed.count) == ("failed", 2)
    assert (failed.title, failed.detail) == ("Database backup failed", "Last copy 3 days old")
    assert failed.spoken == "Database backup failed, 2 need you"
    assert "Disk space is low" in failed.tooltip
    # One failure of another kind says why; with more to do, how many.
    other = _row("Plex sync failed", "Plex sync failed", detail="No answer.", failing=True)
    assert _notice(other).detail == "No answer."
    assert _notice(other, DISK).detail == "2 need you"
    waiting = _notice(DISK, _row("Database backup", "Database backup is overdue"))
    assert (waiting.state, waiting.title) == ("attention", "2 need you")
    assert waiting.detail == "Disk space, Database backup"
    assert _notice(DISK).detail == "Disk space is low"


def test_read_only_shows_only_while_nothing_else_needs_you() -> None:
    quiet = _notice(READS, writer="Another window is writing")
    assert (quiet.state, quiet.title) == ("read_only", "Read-only")
    assert quiet.detail == "Another window is writing"
    assert quiet.spoken == "this window is read-only"
    both = _notice(READS, DISK, writer="Another window is writing")
    assert (both.state, both.count) == ("attention", 2)


def test_the_wide_menu_says_it_in_a_box_that_opens_something(frame: Callable[..., Frame]) -> None:
    menu = frame().menu
    clicks: list[bool] = []
    menu.notice_clicked.connect(lambda: clicks.append(True))
    assert not menu.notice.isVisible()
    menu.show_notice(_notice(DISK, FAILED, last_copy="Last copy 3 days old"))
    _settle()
    box = menu.notice
    assert box.isVisible() and not box.short
    assert menu.rail.overlays[Workspace.HOME].mark.isHidden()
    assert box.accessibleName() == "Database backup failed. Last copy 3 days old"
    assert box.geometry().top() - menu.list.geometry().bottom() - 1 == menu.list.sizes.side
    assert box.geometry().bottom() < menu.button.geometry().top()
    QTest.mouseClick(box, Qt.MouseButton.LeftButton)
    QTest.keyClick(box, Qt.Key.Key_Space)
    assert clicks == [True, True]
    menu.show_notice(MenuNotice())
    _settle()
    assert not box.isVisible()


def test_a_low_menu_shortens_the_box_before_it_scrolls(frame: Callable[..., Frame]) -> None:
    shown = frame(1440, 592)
    menu = shown.menu
    menu.show_notice(_notice(DISK, FAILED, last_copy="Last copy 3 days old"))
    _settle()
    # 1080 x 700: everything fits, with the whole box.
    assert not menu.notice.short and not menu.list.verticalScrollBar().isVisible()
    whole = menu.notice.height()
    shown.resize(1440, menu.list.least_height() + whole + menu.button.height() + 6)
    _settle()
    assert menu.notice.short and menu.notice.height() < whole
    assert not menu.list.verticalScrollBar().isVisible()
    shown.resize(1440, 380)
    _settle()
    assert menu.list.verticalScrollBar().isVisible()
    assert menu.button.geometry().bottom() < menu.height()


# -- the real window ------------------------------------------------------------------------------


def _main_window(qtbot: Any, factory: Any, width: int = 1440) -> MainWindow:
    with factory() as session:
        saved = UserSettingsRepository(session).read()
    window = MainWindow(factory, user_settings=saved)
    qtbot.addWidget(window)
    window.resize(width, 900)
    window.show()
    _settle()
    return window


def test_the_choice_survives_a_restart(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = _main_window(qtbot, factory)
    assert not window.main_menu.narrow
    combo = window.findChild(QComboBox, "mainMenuFormComboBox")
    assert combo is not None and combo.currentData() == "fit_window"
    window.navigation_collapse_button.click()
    qtbot.waitUntil(lambda: not window.job_surface_controller.menu_form.busy, timeout=5_000)
    assert window._user_settings.main_menu_form == "narrow" == combo.currentData()
    window.close()
    again = _main_window(qtbot, factory)
    assert again.main_menu.narrow
    # A click on the menu is a matter of taste: it is no change from the starting profile.
    assert "main_menu_form" not in changed_from_profile(again._user_settings)
    # Settings changes the same menu.
    again.settings_form.save_choice("main_menu_form", "wide")
    again.main_menu.set_choice(again._user_settings.main_menu_form)
    assert not again.main_menu.narrow
    again.close()


def test_a_read_only_window_lets_the_server_remember_it(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _main_window(
        qtbot, create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    asked: list[tuple[str, Any]] = []
    holder = object()
    lease = window.writer_lease_controller
    monkeypatch.setattr(lease, "tool_server_holder", lambda: holder)
    monkeypatch.setattr(
        lease,
        "connect_tool_server",
        lambda *, expected_holder: SimpleNamespace(call=lambda *call: asked.append(call)),
    )
    saver = window.job_surface_controller.menu_form
    window.navigation_collapse_button.click()
    window.navigation_collapse_button.click()
    window.navigation_collapse_button.click()
    qtbot.waitUntil(lambda: not saver.busy, timeout=5_000)
    assert asked == [("settings.update", {"changes": {"main_menu_form": "narrow"}})]
    assert window._user_settings.main_menu_form == "narrow"
    # Nobody can save it: the menu keeps its form until the window closes, and asks nothing.
    monkeypatch.setattr(lease, "tool_server_holder", lambda: None)
    monkeypatch.setattr(window.settings_form, "save_choice", lambda *_choice: "read-only")
    window.navigation_collapse_button.click()
    qtbot.waitUntil(lambda: not saver.busy, timeout=5_000)
    assert not window.main_menu.narrow
    assert window._user_settings.main_menu_form == "narrow"
    window.close()


def test_the_box_follows_needs_you_and_opens_home(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui.shell_wiring import ShellWiring

    # Home's own check brings its rows at any time after the click, such as the missing backup.
    monkeypatch.setattr(ShellWiring, "_on_status_read", lambda *_read: None)
    window = _main_window(
        qtbot, create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.needs_you.set_rows((DISK,))
    _settle()
    assert window.main_menu.notice.notice.title == window.needs_you.summary.heading
    window._show_operation_failure("Database backup failed", "No space.", key="problem:backup")
    qtbot.waitUntil(lambda: window.main_menu.notice.notice.state == "failed", timeout=5_000)
    assert window.main_menu.notice.notice.title == "Database backup failed"
    QTest.mouseClick(window.main_menu.notice, Qt.MouseButton.LeftButton)
    assert window.navigation.currentRow() == Workspace.HOME
    window.banners.area.clear()
    window.needs_you.set_rows(())
    _settle()
    assert not window.main_menu.notice.isVisible()
    window.close()


def test_the_ring_follows_the_activity_strip(qtbot: Any) -> None:
    from beatneat.ui.activity_strip import ActivityStripJobs
    from beatneat.ui.home_workspace import RunningJob

    jobs: list[RunningJob] = []
    told: list[tuple[int, Any]] = []
    strip = ActivityStripJobs(lambda: tuple(jobs), open_activity=lambda: None)
    qtbot.addWidget(strip.label)
    strip.timer.stop()
    strip.running_changed.connect(lambda count, share: told.append((count, share)))
    jobs.append(RunningJob("Scan", "Reading files", key="scan", share=0.25))
    strip.refresh()
    strip.refresh()
    jobs[0] = RunningJob("Scan", "Paused", key="scan", running=False)
    strip.refresh()
    assert told == [(1, 0.25), (0, None)]
    strip.shutdown()


# -- languages -----------------------------------------------------------------------------------


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_every_language_fits_at_the_largest_text(
    frame: Callable[..., Frame], language: str
) -> None:
    from PySide6.QtGui import QFontMetrics

    from beatneat.ui import messages_pages as pages
    from beatneat.ui import review_messages as words
    from beatneat.ui.menu_list import MENU_NAME_ROLE, NARROW_NAME, menu_font

    with using_catalog(load_catalog(language)):
        for choice in ("wide", "narrow"):
            menu = frame(1440, 900, choice=choice, text="large").menu
            menu.rail.set_count(Workspace.REVIEW, 312_480)
            _settle()
            narrow = choice == "narrow"
            font = menu_font(menu.list.font(), NARROW_NAME if narrow else 1, strong=True)
            sizes = menu.list.sizes
            for workspace in VISIBLE:
                name = menu.list.item(workspace).data(MENU_NAME_ROLE)
                room = _rect(menu, workspace).width()
                if not narrow:
                    room -= 2 * sizes.cell + sizes.icon + sizes.icon_gap
                assert name and QFontMetrics(font).horizontalAdvance(name) <= room, name
            assert menu.button.sizeHint().width() <= menu.button.width()
            # The longest title of the box shows whole.
            title = pages.BACKUP_FAILED()
            menu.show_notice(MenuNotice("failed", 1, title, words.NAV_COPY_DAYS(n=13)))
            assert narrow or " ".join(menu.notice.title_lines) == title
