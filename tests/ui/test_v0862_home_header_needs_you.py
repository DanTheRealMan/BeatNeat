"""0.8.62: Home's header in one row, and Needs you in the other workspaces' title rows.

Keep the Home header compact, wrap its text and show the Needs you button on other pages.

* Home's status line sits beside its title and "Updated …" beside Refresh: the header is one
  row (the controls go under the title only when Home is narrow), shorter than the two rows it
  replaced at every window size and Text size, with nothing clipped or overlapping.
* Home has no Needs you badge (beside its title or its card's heading).
* Every other workspace's title row has a Needs you button: the count, the most serious level
  (icon and words, never colour alone), hidden when nothing needs the user. It opens a list with
  every notice (the banners that stacked over the pages, each with its actions and Dismiss) and
  Configuration and health's needs, each with its button.

Everything is synthetic: temporary databases and made-up notices. Geometry is checked against
the widgets' own size hints, so the checks hold on any font, platform and machine load.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.recovery_attention import RecoveryAttention, RecoveryAttentionReport
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.action_availability import WriterOffer
from beatneat.ui.appearance import apply_appearance
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.home_dashboard import StatusRow
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.needs_you import (
    LEVEL_ICONS,
    NeedsYouButton,
    NeedsYouHub,
    needs_you_text,
    summarize,
)
from beatneat.ui.plex_sync_controller import REMOVAL_RESCAN_BANNER_KEY, SYNCHRONIZE_NOW_LABEL
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.shell_banners import BannerArea, BannerSpec
from beatneat.ui.writer_lease_controller import SERVER_RESTART_FAILED_KEY

BACKUP = StatusRow(
    "Database backup",
    "No backup on record.",
    "Missing",
    "attention",
    destination="profile",
    need="No database backup on record",
    why="A backup puts the database back as it was.",
    action="Create backup…",
)
PLEX_DOWN = StatusRow(
    "Plex",
    "The server did not answer.",
    "Not reachable",
    "attention",
    destination="plex",
    need="Plex is not answering",
    failing=True,
)
DATABASE = StatusRow("Database", "11.4 GB", "Healthy", "ok")


def _flush(qtbot: Any, ms: int = 30) -> None:
    QCoreApplication.processEvents()
    qtbot.wait(ms)


@pytest.fixture
def window(
    qtbot: Any, qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[MainWindow]:
    # No background reads: the needs come from the notices each test shows (and the rows it
    # hands over), never from a status read that lands at its own time.
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    register_bundled_fonts()
    stylesheet = qapp.styleSheet()
    apply_appearance(qapp, "light", "medium")
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    shown = MainWindow(
        factory,
        user_settings=UserSettings(
            automation_token_file=str(tmp_path / "automation-api-token.txt"),
            automation_playback_token_file=str(tmp_path / "automation-api-playback-token.txt"),
        ),
    )
    qtbot.addWidget(shown)
    shown.resize(1366, 768)
    shown.show()
    qtbot.waitExposed(shown)
    _flush(qtbot, 100)
    try:
        yield shown
    finally:
        shown.close()
        qapp.setStyleSheet(stylesheet)


def _open(window: MainWindow, workspace: Workspace, qtbot: Any) -> QWidget:
    window.navigation.setCurrentRow(int(workspace))
    _flush(qtbot)
    page = window.workspace_stack.currentWidget()
    assert page is not None
    return page


def _button(window: MainWindow, workspace: Workspace, qtbot: Any) -> NeedsYouButton:
    page = _open(window, workspace, qtbot)
    button = window.needs_you.button_in(page)
    assert button is not None, f"{workspace.name} has no Needs you button"
    return button


def _box(widget: QWidget, origin: QWidget) -> QRect:
    return QRect(widget.mapTo(origin, QPoint(0, 0)), widget.size())


def _recovery_report() -> RecoveryAttentionReport:
    return RecoveryAttentionReport(
        items=(
            RecoveryAttention(
                category="file",
                operation_id="op-1",
                transaction_kind="file_apply",
                event_type="intent",
                stage="intent",
                severity="attention",
                occurred_at=datetime(2026, 11, 28, tzinfo=UTC),
                path="D:/Music/Artist/Album/01 - Song.mp3",
                detail="Interrupted",
            ),
        )
    )


# -- Home's header ----------------------------------------------------------------------------


@pytest.mark.parametrize("size", ["medium", "large"])
@pytest.mark.parametrize("theme", ["light", "midnight"])
def test_homes_header_is_one_row_shorter_than_the_two_it_replaced(
    window: MainWindow, qapp: QApplication, qtbot: Any, size: str, theme: str
) -> None:
    apply_appearance(qapp, theme, size)
    home = window.home_workspace
    content = home.findChild(QWidget, "homeContent")
    assert content is not None
    title = home.findChild(QLabel, "homeTitle")
    status = home.status_label
    note = home.updated_label
    note.setText("Updated 5 min ago")
    refresh = home.findChild(QPushButton, "homeRefreshButton")
    tour = home.tour_button
    controls = home.header_controls
    assert title is not None and refresh is not None
    for width, height in ((1366, 768), (1920, 1080), (2560, 1440)):
        window.resize(width, height)
        _flush(qtbot, 120)
        qtbot.waitUntil(lambda: not home.header_stacked, timeout=3000)
        header = home.header_height()
        # One row: the title, the status line and the controls share it.
        title_box, status_box = _box(title, content), _box(status, content)
        controls_box = _box(controls, content)
        assert status_box.top() < title_box.bottom() and status_box.left() > title_box.right()
        assert controls_box.left() > status_box.right()
        assert controls_box.top() < title_box.bottom()
        assert header <= max(title_box.height(), status_box.height(), controls_box.height()) + 2
        # Shorter than the two rows it replaced: the title row, Home's spacing, then the
        # status line and "Updated …" under it.
        two_rows = (
            max(title.sizeHint().height(), controls.sizeHint().height())
            + home._content_layout.spacing()
            + max(status.fontMetrics().height(), note.sizeHint().height())
        )
        assert header < two_rows, (width, size, theme, header, two_rows)
        # "Updated …" sits beside Refresh, before Take the tour.
        note_box, refresh_box = _box(note, content), _box(refresh, content)
        assert note_box.right() <= refresh_box.left()
        assert abs(note_box.center().y() - refresh_box.center().y()) <= 2
        assert refresh_box.right() <= _box(tour, content).left()
        _assert_fits(home, content, (title, status, note, refresh, tour, controls))


def _assert_fits(home: QWidget, content: QWidget, widgets: tuple[QWidget, ...]) -> None:
    """Nothing clipped (each widget at least its minimum, a wrapped label its full height) and
    nothing overlapping, inside Home's margins."""

    margins = home._content_layout.contentsMargins()  # type: ignore[attr-defined]
    boxes = []
    for widget in widgets:
        assert widget.isVisible(), widget.objectName()
        box = _box(widget, content)
        assert widget.width() >= widget.minimumSizeHint().width() - 1, widget.objectName()
        if isinstance(widget, QLabel) and widget.wordWrap():
            assert widget.height() >= widget.heightForWidth(widget.width()) - 1
        assert box.right() <= content.width() - margins.right() + 1, widget.objectName()
        boxes.append((widget, box))
    for index, (widget, box) in enumerate(boxes):
        for other, other_box in boxes[index + 1 :]:
            if widget.isAncestorOf(other) or other.isAncestorOf(widget):
                continue
            assert not box.intersects(other_box), (widget.objectName(), other.objectName())


def test_a_long_status_line_wraps_beside_the_title_and_a_narrow_home_stacks(
    window: MainWindow, qtbot: Any
) -> None:
    home = window.home_workspace
    content = home.findChild(QWidget, "homeContent")
    title = home.findChild(QLabel, "homeTitle")
    assert content is not None and title is not None
    home.status_label.setText(
        "123,456 tracks · 12,345 albums · 4,567 artists · last scan yesterday 9:40 PM · "
        "1,234 in intake inbox · 1.23 TB on disk"
    )
    window.resize(1366, 768)
    _flush(qtbot, 150)
    assert not home.header_stacked
    widgets = (title, home.status_label, home.header_controls)
    _assert_fits(home, content, widgets)
    # Narrow: the controls go under the title; still nothing clipped or overlapping. (0.9.13:
    # a small window's menu gets narrow by itself, which leaves Home enough room for one row.)
    window.main_menu.set_choice("wide")
    window.resize(820, 768)
    qtbot.waitUntil(lambda: home.header_stacked, timeout=3000)
    _flush(qtbot, 150)
    assert _box(home.header_controls, content).top() >= _box(title, content).bottom()
    _assert_fits(home, content, widgets)
    window.resize(1366, 768)
    qtbot.waitUntil(lambda: not home.header_stacked, timeout=3000)


def test_home_has_no_needs_you_badge_and_its_tab_order_reads_the_header(
    window: MainWindow, qtbot: Any
) -> None:
    window.banners.problem("Apply refused before any write", "The file changed after preview.")
    home = window.home_workspace
    _open(window, Workspace.HOME, qtbot)
    assert home.findChild(QLabel, "homeHealthBadge") is None
    assert window.needs_you.button_in(home) is None
    assert not hasattr(home, "health_badge")
    # The notice is still on Home, in Configuration and health.
    assert any(
        row.fact is not None and row.fact.label == "Apply refused before any write"
        for row in home.configuration_panel.need_rows()
    )
    # Tab walks the header's controls in reading order.
    trend = home.findChild(QPushButton, "homeTrend7Button")
    refresh = home.findChild(QPushButton, "homeRefreshButton")
    assert trend is not None and refresh is not None
    order = [trend]
    widget: QWidget = trend
    for _step in range(6):
        widget = widget.nextInFocusChain()
        if widget in (refresh, home.tour_button):
            order.append(widget)
    assert order == [trend, refresh, home.tour_button]
    assert home.status_label.accessibleName() == "Library status"


# -- the summary ------------------------------------------------------------------------------


def test_the_summary_counts_like_homes_card_with_level_icon_and_words() -> None:
    notice = StatusRow("Crash report", "", "Notice", "neutral", banner="crash-report")
    assert summarize(()).level == "none" and summarize(()).text == ""
    only_notice = summarize((DATABASE, notice))
    assert (only_notice.level, only_notice.text) == ("notice", "1 notice")
    assert "for your information" in only_notice.accessible_name
    one = summarize((BACKUP, DATABASE, notice))
    assert (one.level, one.text, one.needs, one.notices) == ("attention", "1 needs you", 1, 1)
    failed = summarize((BACKUP, PLEX_DOWN), unseen=2)
    assert failed.level == "failed" and failed.text == "2 need you · 2 new"
    assert failed.accessible_name == "Needs you: 2 items, 1 failed, 2 new"
    assert failed.tooltip.splitlines()[:3] == [
        "2 need you (1 failed)",
        "• Plex is not answering",
        "• No database backup on record",
    ]
    assert needs_you_text(1) == "1 needs you" and needs_you_text(1200) == "1,200 need you"
    # Each level has its own icon shape (never colour alone).
    assert len(set(LEVEL_ICONS.values())) == 3


# -- the title rows -----------------------------------------------------------------------------

_PAGES = (
    Workspace.LIBRARY,
    Workspace.REVIEW,
    Workspace.DUPLICATES,
    Workspace.TOOLS,
    Workspace.ACTIVITY,
    Workspace.ANALYTICS,
    Workspace.SETTINGS,
    Workspace.DOCUMENTATION,
)
_TITLES = {
    Workspace.LIBRARY: "libraryTitle",
    Workspace.REVIEW: "reviewTitle",
    Workspace.DUPLICATES: "duplicatesTitle",
    Workspace.TOOLS: "toolsTitle",
    Workspace.ACTIVITY: "activityTitle",
    Workspace.ANALYTICS: "analyticsTitle",
    Workspace.SETTINGS: "settingsTitle",
    Workspace.DOCUMENTATION: "documentationTitle",
}


def test_every_other_workspace_has_the_button_in_its_title_row(
    window: MainWindow, qtbot: Any
) -> None:
    hub = window.needs_you
    for workspace in _PAGES:
        button = _button(window, workspace, qtbot)
        assert button.isHidden()  # nothing needs the user yet
        page = window.workspace_stack.currentWidget()
        title = page.findChild(QLabel, _TITLES[workspace])
        assert title is not None
        # In the title's row: on the title's line, right of it.
        title_box, button_box = _box(title, page), _box(button, page)
        window.banners.problem("Plex sync failed", "The server did not answer.")
        _flush(qtbot)
        assert button.isVisible(), workspace.name
        button_box = _box(button, page)
        assert button_box.left() > title_box.right(), workspace.name
        assert button_box.top() < title_box.bottom() and button_box.bottom() > title_box.top()
        assert button.full_text == "1 needs you · 1 new"
        assert button.property("needsLevel") == "failed"
        window.banners.area.remove("problem:Plex sync failed")
        _flush(qtbot)
        assert button.isHidden()
    # Activity's journal has its own title row and button.
    window.navigation_controller.go_to_workspace(Workspace.ACTIVITY)
    window.activity_workspace.show_journal()
    _flush(qtbot)
    journal = window.activity_workspace.pages.currentWidget()
    assert journal is not None and hub.button_in(journal) is not None
    assert len({id(button) for button in hub.buttons()}) == len(hub.buttons())


def test_the_buttons_count_and_level_follow_the_notices_on_several_pages(
    window: MainWindow, qtbot: Any
) -> None:
    banners = window.banners
    banners.crash_report()  # information only
    library = _button(window, Workspace.LIBRARY, qtbot)
    assert (library.full_text, library.property("needsLevel")) == ("1 notice", "notice")
    assert library.icon().isNull() is False
    banners.problem("Apply refused before any write", "The file changed after preview.")
    settings = _button(window, Workspace.SETTINGS, qtbot)
    for button in (library, settings):
        assert button.full_text == "1 needs you · 1 new"
        assert button.property("needsLevel") == "attention"
        assert "1 notice" in button.accessibleName()
    banners.cache_space(3.0, alert=True)  # below the danger share: a failure
    review = _button(window, Workspace.REVIEW, qtbot)
    for button in (library, settings, review):
        assert button.full_text == "2 need you · 2 new"
        assert button.property("needsLevel") == "failed"
        assert "1 failed" in button.accessibleName()
    window.needs_you.open_panel(review)
    window.needs_you.close_panel()
    assert review.full_text == "2 need you"
    # The count is Home's: its card lists the same two needs.
    _open(window, Workspace.HOME, qtbot)
    titles = {
        row.fact.label
        for row in window.home_workspace.configuration_panel.need_rows()
        if row.fact is not None
    }
    assert {"Apply refused before any write", "The cache volume is nearly full"} <= titles


# -- every notice in the list, with its actions -------------------------------------------------


class _Writer:
    state = "read_only"
    holder: str | None = "background server (process 4242)"
    recovery_error: str | None = None


def _every_notice(window: MainWindow, calls: list[str]) -> dict[str, tuple[str, ...]]:
    """One notice of each kind the window shows; returns key -> its action buttons' words."""

    banners = window.banners
    route = WriterOffer.TAKE_OVER
    window.take_over_writing = lambda: calls.append("take over")  # type: ignore[method-assign]
    banners.follow_writer(_Writer(), route)
    banners.cache_space(8.0, alert=True)
    banners.provider_credentials(
        {"rejected": [{"provider": "discogs", "label": "Discogs", "reason": "Rejected"}]}
    )
    banners.crash_report()
    banners.recovery_attention(
        _recovery_report(), lambda: calls.append("activity"), lambda: calls.append("check")
    )
    banners.takeover_notice(
        "Still read-only",
        "The server did not exit in time.",
        warning=True,
        cancel_drain=lambda: calls.append("cancel drain"),
        cancel_drain_label="Let the server continue",
    )
    banners.coverage_audit(
        {"summary": "3 files are missing.", "next_steps": [{"note": "Scan them?"}]},
        lambda _steps: calls.append("scan"),
    )
    banners.problem("Apply refused before any write", "The file changed after preview.")
    window.show_startup_health_notice("Database restore postponed", "Another writer.")
    window.show_startup_notice("Plex synchronization needs attention", "1 unmatched.", warning=True)
    # Plex not updated after a Recycle Bin move (its own Synchronize now), and the automation
    # server that did not start again (as the writer lease controller shows it).
    window.plex_sync_controller.report_removal_rescan(
        (Path("D:/Music/Artist/Album/01 - Song.mp3"),), {"verified": False, "status": "unavailable"}
    )
    banners.problem(
        "The background server didn't restart",
        "It could not start again.",
        tone="warning",
        key=SERVER_RESTART_FAILED_KEY,
        name="serverRestartFailedBanner",
    )
    return {
        "writer": ("Take over writing…",),
        "cache-space": ("Open cache settings", "Show disk space"),
        "provider-key:discogs": ("Open Discogs settings",),
        "crash-report": ("Show crash report",),
        "transaction-recovery": ("Check and resolve", "Open in Activity"),
        "writer-takeover": ("Let the server continue",),
        "library-coverage": ("Scan these folders", "Show details…"),
        "problem:Apply refused before any write": (),
        "notice:Database restore postponed": (),
        "notice:Plex synchronization needs attention": (),
        REMOVAL_RESCAN_BANNER_KEY: (SYNCHRONIZE_NOW_LABEL,),
        SERVER_RESTART_FAILED_KEY: (),
    }


@pytest.mark.parametrize("workspace", [Workspace.LIBRARY, Workspace.TOOLS])
def test_every_notice_kind_is_in_the_list_with_its_actions_and_dismiss(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch, workspace: Workspace
) -> None:
    calls: list[str] = []
    opened: list[tuple[str, str]] = []
    monkeypatch.setattr(
        window, "_open_documented_setting", lambda group, control: opened.append((group, control))
    )
    expected = _every_notice(window, calls)
    button = _button(window, workspace, qtbot)
    assert button.isVisible() and button.property("needsLevel") == "attention"
    hub = window.needs_you
    hub.open_panel(button)
    _flush(qtbot, 60)
    panel = hub.panel
    assert panel.isVisible() and button.isChecked()
    # Over the workspace only, under the button, never under the rail or the top bar.
    central = window.centralWidget()
    panel_box = _box(panel, central)
    assert panel_box.top() >= _box(button, central).bottom()
    assert panel_box.left() > _box(window.navigation_panel, central).right()
    assert panel_box.bottom() <= _box(window.workspace_column, central).bottom()
    listed = {banner.key: banner for banner in panel.banners()}
    assert set(expected) <= set(listed)
    for key, words in expected.items():
        banner = listed[key]
        assert tuple(b.text() for b in banner.action_buttons()) == words, key
        assert banner.dismiss_button.isVisibleTo(panel), key
    # The most serious first: the warnings before the information notice.
    tones = [banner.tone for banner in panel.banners()]
    assert tones == sorted(tones, key=["danger", "warning", "info", "neutral"].index)
    # Dismiss: the notice goes, the list stays open for the next one.
    listed["notice:Database restore postponed"].dismiss_button.click()
    _flush(qtbot)
    assert panel.isVisible()
    assert "notice:Database restore postponed" not in {b.key for b in panel.banners()}
    # An action closes the list first, then runs.
    actions: list[tuple[str, int, str]] = [
        ("transaction-recovery", 0, "check"),
        ("transaction-recovery", 1, "activity"),
        ("writer", 0, "take over"),
        ("writer-takeover", 0, "cancel drain"),
        ("library-coverage", 0, "scan"),
    ]
    for key, index, call in actions:
        hub.open_panel(button)
        _flush(qtbot)
        banner = window.banners.banner(key)
        assert banner is not None, key
        banner.action_buttons()[index].click()
        _flush(qtbot)
        assert not panel.isVisible(), key
        assert calls[-1] == call
    for key, control in (
        ("cache-space", "cacheTtlDaysComboBox"),
        ("crash-report", "exportCrashReportButton"),
    ):
        hub.open_panel(button)
        _flush(qtbot)
        found = window.banners.banner(key)
        assert found is not None
        found.action_buttons()[0].click()
        assert opened[-1][1] == control
    settings_opened: list[tuple[str, str]] = []
    monkeypatch.setattr(
        window.navigation_controller,
        "setup_open_settings",
        lambda field: settings_opened.append(("settings", field)),
    )
    hub.close_panel()


def test_the_list_lists_the_checks_that_need_you_and_opens_where_they_are_fixed(
    window: MainWindow, qtbot: Any
) -> None:
    hub = window.needs_you
    hub.set_rows((DATABASE, BACKUP))
    button = _button(window, Workspace.LIBRARY, qtbot)
    hub.set_rows((DATABASE, BACKUP))  # a page shown re-reads nothing; the rows stay
    assert button.full_text == "1 needs you" and button.property("needsLevel") == "attention"
    hub.open_panel(button)
    _flush(qtbot)
    rows = hub.panel.need_rows()
    assert [row.fact.need for row in rows if row.fact] == ["No database backup on record"]
    assert hub.panel.checks_heading.isVisible() and not hub.panel.notices_heading.isVisible()
    assert QApplication.focusWidget() is rows[0].fix_button
    rows[0].fix_button.click()  # "profile": Settings, as Home's card opens it
    _flush(qtbot)
    assert not hub.panel.isVisible()
    assert window.workspace_stack.currentIndex() == Workspace.SETTINGS
    # Open Home: Home, at Configuration and health.
    settings_button = window.needs_you.button_in(window.workspace_stack.currentWidget())
    assert settings_button is not None
    hub.set_rows((DATABASE, BACKUP))
    hub.open_panel(settings_button)
    assert hub.is_open
    hub.panel.home_button.click()
    _flush(qtbot, 60)
    assert window.workspace_stack.currentIndex() == Workspace.HOME


def test_esc_an_outside_click_and_another_page_close_the_list_and_tab_stays_in_it(
    window: MainWindow, qtbot: Any
) -> None:
    window.banners.problem("Apply refused before any write", "The file changed after preview.")
    window.banners.cache_space(8.0, alert=True)
    hub = window.needs_you
    button = _button(window, Workspace.REVIEW, qtbot)
    button.setFocus()
    qtbot.keyClick(button, Qt.Key.Key_Space)
    _flush(qtbot)
    assert hub.is_open
    chain = hub.panel.focus_chain()
    assert chain[:2] == (hub.panel.home_button, hub.panel.close_button)
    first = QApplication.focusWidget()
    assert first in chain
    for _step in range(len(chain)):
        QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Tab)
        assert QApplication.focusWidget() in chain
    assert QApplication.focusWidget() is first  # round the list and back
    QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Escape)
    _flush(qtbot)
    assert not hub.is_open and not button.isChecked()
    assert QApplication.focusWidget() is button
    assert window.banners.banner("problem:Apply refused before any write") is not None
    # A click outside the list closes it.
    hub.open_panel(button)
    page = window.workspace_stack.currentWidget()
    QTest.mouseClick(page, Qt.MouseButton.LeftButton, pos=QPoint(4, page.height() - 4))
    _flush(qtbot)
    assert not hub.is_open
    # Another page closes it.
    hub.open_panel(button)
    window.navigation.setCurrentRow(int(Workspace.LIBRARY))
    _flush(qtbot)
    assert not hub.is_open


def test_a_new_warning_counts_as_new_until_the_list_opens(window: MainWindow, qtbot: Any) -> None:
    button = _button(window, Workspace.SETTINGS, qtbot)
    window.banners.problem("Apply refused before any write", "The file changed after preview.")
    _flush(qtbot)
    assert button.full_text == "1 needs you · 1 new"
    window.needs_you.open_panel(button)
    assert button.full_text == "1 needs you"
    window.needs_you.close_panel()
    window.banners.crash_report()  # information is never "new"
    _flush(qtbot)
    assert button.full_text == "1 needs you"
    window.banners.area.dismiss("problem:Apply refused before any write")
    window.banners.area.dismiss("crash-report")
    _flush(qtbot)
    assert button.isHidden() and not window.needs_you.is_open


def test_a_title_alone_in_a_column_gets_a_row_with_the_button(qtbot: Any) -> None:
    host = QWidget()
    qtbot.addWidget(host)
    column = QVBoxLayout(host)
    back = QPushButton("Back to Tools", host)
    column.addWidget(back)
    title = QLabel("A tool", host)
    title.setObjectName("toolRunTitle")
    column.addWidget(title)
    column.addStretch(1)
    area = BannerArea(host)
    hub = NeedsYouHub(host, area)
    try:
        assert hub.scan(host) == 1
        button = hub.button_in(host)
        assert button is not None
        assert hub.scan(host) == 0  # once per page
        host.resize(600, 300)
        host.show()
        qtbot.waitExposed(host)
        # Before Home's rows come, the notices alone are counted.
        area.show_banner(BannerSpec(key="refused", tone="warning", title="Change refused"))
        _flush(qtbot)
        assert button.isVisible() and button.full_text == "1 needs you · 1 new"
        area.remove("refused")
        _flush(qtbot)
        assert button.isHidden()
        hub.set_rows((BACKUP,))
        _flush(qtbot)
        assert button.isVisible() and button.full_text == "1 needs you"
        assert button.text() == "1 needs you" and not button.compact
        # A row too narrow for the words: the icon and the count, the sentence in the tooltip.
        squeeze = QWidget(host)
        row = QHBoxLayout(squeeze)
        row.setContentsMargins(0, 0, 0, 0)
        tight = NeedsYouButton(squeeze)
        row.addWidget(tight)
        tight.show_summary(summarize((BACKUP, PLEX_DOWN)))
        squeeze.show()
        tight.show_summary(summarize((BACKUP, PLEX_DOWN)))  # measured where it is shown
        squeeze.setFixedWidth(tight.minimumSizeHint().width() + 4)
        _flush(qtbot)
        assert tight.compact and tight.text() == ""  # the icon alone
        assert not tight.icon().isNull()
        assert tight.full_text == "2 need you" and tight.toolTip().startswith("2 need you")
        assert tight.accessibleName() == "Needs you: 2 items, 1 failed"
        squeeze.setFixedWidth(tight.sizeHint().width() - 1)  # just short of the sentence
        _flush(qtbot)
        assert tight.compact and tight.text() == "2"  # the icon and the count
        squeeze.setFixedWidth(tight.sizeHint().width() + 20)
        _flush(qtbot)
        assert not tight.compact and tight.text() == "2 need you"
        assert abs(_box(button, host).center().y() - _box(title, host).center().y()) <= 12
        assert _box(button, host).left() > _box(title, host).left()
    finally:
        hub.shutdown()
