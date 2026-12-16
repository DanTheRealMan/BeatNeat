"""0.8.62: a short message in the corner for a new failure in Needs you.

Away from Home, a new failure also shows a short message for a few seconds in the
corner, with Open; new warnings and notices only change the Needs you button; screen readers
still announce each new item.

* A new failure shows exactly one message: the failure icon, its title, Open and Dismiss, in the
  lower-right corner, without taking the focus.
* A warning or a notice shows none (the button says "· 1 new").
* A burst of failures shows one message, "3 new failures", whose Open opens the list.
* Open opens the Needs you list at that failure.
* The message goes by itself, and its clock stops while the pointer is over it.
* What was there at start (before the messages are armed, or in the first rows that carry the
  checks) shows none.

Everything is synthetic: made-up notices and checks. The checks count messages and follow the
hub's own signals; the only waits are ``qtbot.waitUntil`` with generous timeouts.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QEnterEvent
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import needs_you_messages
from beatneat.ui.appearance import apply_appearance
from beatneat.ui.home_dashboard import StatusRow
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.needs_you import FailureItem, NeedsYouHub, banner_item, check_item
from beatneat.ui.needs_you_messages import (
    FAILURE_MESSAGE_LIFETIME_MS,
    OPEN_LABEL,
    FailureMessages,
)
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.shell_banners import Banner, BannerAction, BannerArea, BannerSpec
from beatneat.ui.toast import CompletionMessage, Toast, ToastHost

_WAIT_MS = 15_000

BACKUP = StatusRow(
    "Database backup",
    "No backup on record.",
    "Missing",
    "attention",
    destination="profile",
    need="No database backup on record",
    action="Create backup…",
)
PLEX_DOWN = StatusRow(
    "Plex",
    "The server did not answer.",
    "Not reachable",
    "attention",
    destination="plex",
    need="Plex is not answering",
    action="Open Plex settings…",
    failing=True,
)
RECOVERY_DOWN = StatusRow(
    "Recovery folder",
    "The folder cannot be reached.",
    "Not reachable",
    "attention",
    destination="recovery",
    need="The recovery folder cannot be reached",
    action="Open Settings…",
    failing=True,
)
DATABASE = StatusRow("Database", "11.4 GB", "Healthy", "ok")


def _flush(qtbot: Any, ms: int = 30) -> None:
    QCoreApplication.processEvents()
    qtbot.wait(ms)


def _failure(key: str, title: str, *, state: str = "", actions: int = 1) -> BannerSpec:
    return BannerSpec(
        key=key,
        tone="danger",
        title=title,
        text="Nothing was written. Try again when the server answers.",
        actions=tuple(
            BannerAction(f"Try again {index}", lambda: None, name=f"{key}Action{index}")
            for index in range(actions)
        ),
        state=state,
    )


def _box(widget: QWidget, origin: QWidget) -> QRect:
    return QRect(widget.mapTo(origin, QPoint(0, 0)), widget.size())


@dataclass
class Shell:
    """A window's parts: a page with its title row, the notices, the hub and the messages."""

    root: QWidget
    page: QWidget
    area: BannerArea
    hub: NeedsYouHub
    host: ToastHost
    messages: FailureMessages
    reported: list[tuple[FailureItem, ...]]

    def failure_toasts(self) -> list[Toast]:
        return [toast for toast in self.host.toasts if toast.message.tone == "danger"]


@pytest.fixture
def shell(qtbot: Any) -> Iterator[Shell]:
    root = QWidget()
    qtbot.addWidget(root)
    column = QVBoxLayout(root)
    page = QWidget(root)
    page.setObjectName("libraryPage")
    row = QHBoxLayout(page)
    title = QLabel("Library", page)
    title.setObjectName("libraryTitle")
    row.addWidget(title)
    row.addStretch(1)
    column.addWidget(page)
    column.addStretch(1)
    area = BannerArea(root)
    hub = NeedsYouHub(root, area)
    hub.scan(page)
    host = ToastHost(root)
    messages = FailureMessages(hub, host, root)
    reported: list[tuple[FailureItem, ...]] = []
    hub.failures_appeared.connect(reported.append)
    root.resize(1366, 768)
    root.show()
    qtbot.waitExposed(root)
    try:
        yield Shell(root, page, area, hub, host, messages, reported)
    finally:
        messages.shutdown()
        hub.shutdown()
        area.shutdown()


def test_a_new_failure_shows_exactly_one_message_in_the_corner(shell: Shell, qtbot: Any) -> None:
    shell.messages.arm()
    outside = QApplication.focusWidget()

    shell.area.show_banner(_failure("plex-sync", "Plex sync failed"))
    qtbot.waitUntil(lambda: len(shell.failure_toasts()) == 1, timeout=_WAIT_MS)
    _flush(qtbot)

    assert len(shell.host.toasts) == 1
    toast = shell.failure_toasts()[0]
    assert shell.messages.toast is toast
    assert toast.message.title == "Plex sync failed"
    assert toast.title_label.text() == "Plex sync failed"
    assert toast.message.detail == "It stays in Needs you until you deal with it."
    assert toast.property("tone") == "danger"
    assert toast.message.lifetime_ms == FAILURE_MESSAGE_LIFETIME_MS
    # The failure icon beside the words (icon and words, never colour alone).
    assert toast.icon is not None and toast.icon.key == "cross"
    assert toast.icon.accessibleName() == "Failed"
    assert toast.accessibleName() == "New failure: Plex sync failed"
    # Open and Dismiss; no Undo (nothing here changes files, so nothing is amber).
    assert toast.view_button is not None and toast.view_button.text() == OPEN_LABEL
    assert toast.view_button.accessibleName() == "Open: Plex sync failed"
    assert toast.undo_button is None
    assert toast.dismiss_button.accessibleName() == "Dismiss message"
    # It takes no focus.
    focused = QApplication.focusWidget()
    assert focused is outside or focused is None or not toast.isAncestorOf(focused)
    # Bottom right, inside the window.
    box = _box(toast, shell.root)
    assert shell.root.rect().contains(box)
    assert box.right() > shell.root.width() - 100
    assert box.bottom() > shell.root.height() - 100
    # The notice announced itself; the message did not say it again.
    assert toast.message.announced_elsewhere
    assert shell.reported == [(FailureItem(banner_item("plex-sync"), "Plex sync failed", True),)]
    # The button shows the failure and counts it as new, as before.
    button = shell.hub.button_in(shell.page)
    assert button is not None and button.level == "failed"
    assert button.full_text == "1 needs you · 1 new"
    # The same failure updated in place (the same state) is not new.
    shell.area.show_banner(_failure("plex-sync", "Plex sync failed"))
    _flush(qtbot)
    assert len(shell.host.toasts) == 1 and len(shell.reported) == 1


def test_warnings_and_notices_show_no_message(shell: Shell, qtbot: Any) -> None:
    shell.messages.arm()
    shell.hub.set_rows((DATABASE,))

    shell.area.show_banner(BannerSpec(key="refused", tone="warning", title="Change refused"))
    shell.area.show_banner(BannerSpec(key="crash", tone="info", title="A crash report"))
    shell.area.show_banner(BannerSpec(key="note", tone="neutral", title="Plex updates waiting"))
    shell.hub.set_rows((DATABASE, BACKUP))  # a check that needs you, not a failure
    _flush(qtbot)

    assert shell.host.toasts == ()
    assert shell.messages.toast is None
    assert shell.reported == []
    button = shell.hub.button_in(shell.page)
    assert button is not None and button.level == "attention"
    # The button only, as before (it counts the rows it was handed, and the warning as new).
    assert button.full_text == "1 needs you · 1 new"


def test_a_burst_of_failures_shows_one_message_that_opens_the_list(
    shell: Shell, qtbot: Any
) -> None:
    shell.messages.arm()

    shell.area.show_banner(_failure("write", "Write failed"))
    shell.area.show_banner(_failure("embed", "Cover embed failed"))
    shell.area.show_banner(_failure("rename", "Rename failed"))
    qtbot.waitUntil(lambda: len(shell.reported) == 3, timeout=_WAIT_MS)
    _flush(qtbot)

    assert len(shell.failure_toasts()) == 1 and len(shell.host.toasts) == 1
    toast = shell.failure_toasts()[0]
    assert toast.message.title == "3 new failures"
    assert toast.title_label.text() == "3 new failures"
    assert toast.message.detail == "They stay in Needs you until you deal with them."
    assert toast.accessibleName() == "3 new failures"
    assert [item.title for item in shell.messages.items] == [
        "Write failed",
        "Cover embed failed",
        "Rename failed",
    ]
    # A failure that happens again (shown again with a new state) is not a fourth.
    shell.area.show_banner(_failure("write", "Write failed", state="again"))
    _flush(qtbot)
    assert len(shell.host.toasts) == 1 and toast.message.title == "3 new failures"

    assert toast.view_button is not None
    toast.view_button.click()
    qtbot.waitUntil(lambda: shell.hub.is_open, timeout=_WAIT_MS)
    qtbot.waitUntil(lambda: shell.messages.toast is None, timeout=_WAIT_MS)

    # The list opens at its most serious item: the newest failure's first button.
    newest = shell.hub.panel.banners()[0]
    assert newest.key == "write"
    focused = QApplication.focusWidget()
    assert focused is newest.action_buttons()[0]
    assert shell.host.toasts == ()


def test_open_opens_the_list_at_that_failure(shell: Shell, qtbot: Any) -> None:
    # Before the messages are armed: a failed notice, and the checks' first read with Plex down.
    shell.area.show_banner(_failure("write", "Write failed"))
    shell.hub.set_rows((DATABASE, PLEX_DOWN))
    shell.messages.arm()
    _flush(qtbot)
    assert shell.host.toasts == ()

    # A check that starts failing now (it has no notice of its own).
    shell.hub.set_rows((DATABASE, PLEX_DOWN, RECOVERY_DOWN))
    qtbot.waitUntil(lambda: len(shell.failure_toasts()) == 1, timeout=_WAIT_MS)
    toast = shell.failure_toasts()[0]
    assert toast.message.title == "The recovery folder cannot be reached"
    # The hub reports every failure (the messages decide); a check announces nothing itself,
    # so the message announces it ("Failed: …").
    assert shell.reported == [
        (FailureItem(banner_item("write"), "Write failed", announced=True),),
        (FailureItem(check_item(RECOVERY_DOWN), "The recovery folder cannot be reached"),),
    ]

    assert toast.view_button is not None
    toast.view_button.click()
    qtbot.waitUntil(lambda: shell.hub.is_open, timeout=_WAIT_MS)
    # Not the most serious first (the failed notice): the failure the message named.
    rows = {row.fact.label: row for row in shell.hub.panel.need_rows() if row.fact is not None}
    target = rows["Recovery folder"]
    qtbot.waitUntil(lambda: QApplication.focusWidget() is target.focus_target(), timeout=_WAIT_MS)
    assert target.focus_target() is target.fix_button
    assert shell.hub.panel.item_widget(check_item(RECOVERY_DOWN)) is target
    assert isinstance(shell.hub.panel.item_widget(banner_item("write")), Banner)
    qtbot.waitUntil(lambda: shell.messages.toast is None, timeout=_WAIT_MS)


def test_the_message_goes_by_itself_and_waits_while_pointed_at(
    shell: Shell, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(needs_you_messages, "FAILURE_MESSAGE_LIFETIME_MS", 400)
    shell.messages.arm()

    shell.area.show_banner(_failure("write", "Write failed"))
    qtbot.waitUntil(lambda: shell.messages.toast is not None, timeout=_WAIT_MS)
    toast = shell.messages.toast
    assert toast is not None and toast.message.lifetime_ms == 400

    # The pointer over it stops the clock; leaving starts it again. (Offscreen Qt can send a
    # message that appears an Enter of its own, so the pointer leaves first.)
    QApplication.sendEvent(toast, QEvent(QEvent.Type.Leave))
    assert not toast.paused
    point = QPointF(8, 8)
    QApplication.sendEvent(toast, QEnterEvent(point, point, toast.mapToGlobal(point)))
    assert toast.paused
    held = toast.remaining_ms
    assert 0 < held <= 400
    QApplication.sendEvent(toast, QEvent(QEvent.Type.Leave))
    assert not toast.paused

    qtbot.waitUntil(lambda: shell.messages.toast is None, timeout=_WAIT_MS)
    assert shell.host.toasts == ()
    # The failure stays in the list; the message only pointed at it.
    assert shell.area.banner("write") is not None
    assert banner_item("write") in shell.hub.failure_items()


def test_dismiss_takes_the_message_away_and_keeps_the_notice(shell: Shell, qtbot: Any) -> None:
    shell.messages.arm()
    shell.area.show_banner(_failure("write", "Write failed"))
    qtbot.waitUntil(lambda: shell.messages.toast is not None, timeout=_WAIT_MS)
    toast = shell.messages.toast
    assert toast is not None

    toast.dismiss_button.click()
    qtbot.waitUntil(lambda: shell.host.toasts == (), timeout=_WAIT_MS)
    assert shell.messages.toast is None and shell.messages.items == ()
    assert shell.area.banner("write") is not None
    # The next failure shows a message of its own.
    shell.area.show_banner(_failure("embed", "Cover embed failed"))
    qtbot.waitUntil(lambda: len(shell.failure_toasts()) == 1, timeout=_WAIT_MS)
    assert shell.failure_toasts()[0].message.title == "Cover embed failed"


def test_what_was_there_at_start_shows_no_message(shell: Shell, qtbot: Any) -> None:
    assert not shell.messages.armed
    # Start-up: a failed notice and a failing check, before the messages are armed.
    shell.area.show_banner(_failure("recovery", "Read-only: startup recovery failed"))
    shell.hub.set_rows((DATABASE,), checks_read=False)  # the notices only, no checks yet
    _flush(qtbot)
    assert shell.host.toasts == ()

    shell.messages.arm()
    _flush(qtbot)
    assert shell.host.toasts == ()  # arming shows nothing for what was there

    # Home's first read of its checks: a check failing then was there at start.
    shell.hub.set_rows((DATABASE, PLEX_DOWN))
    shell.hub.set_rows((DATABASE, PLEX_DOWN))  # read again: still the same failure
    _flush(qtbot)
    assert shell.host.toasts == ()
    assert shell.reported == [
        (FailureItem(banner_item("recovery"), "Read-only: startup recovery failed", True),)
    ]

    # Plex answers again, then stops again while the window runs: that is new.
    shell.hub.set_rows((DATABASE,))
    _flush(qtbot)
    assert shell.host.toasts == ()
    shell.hub.set_rows((DATABASE, PLEX_DOWN))
    qtbot.waitUntil(lambda: len(shell.failure_toasts()) == 1, timeout=_WAIT_MS)
    assert shell.failure_toasts()[0].message.title == "Plex is not answering"


def test_no_message_while_the_list_is_open_and_opening_it_takes_the_message_away(
    shell: Shell, qtbot: Any
) -> None:
    shell.messages.arm()
    shell.area.show_banner(BannerSpec(key="refused", tone="warning", title="Change refused"))
    shell.hub.open_panel()
    assert shell.hub.is_open

    shell.area.show_banner(_failure("write", "Write failed"))
    _flush(qtbot)
    assert shell.host.toasts == ()  # the list shows it already
    assert len(shell.reported) == 1

    shell.hub.close_panel()
    shell.area.show_banner(_failure("embed", "Cover embed failed"))
    qtbot.waitUntil(lambda: len(shell.failure_toasts()) == 1, timeout=_WAIT_MS)
    button = shell.hub.button_in(shell.page)
    assert button is not None
    button.click()  # the Needs you button opens the list: the message goes
    qtbot.waitUntil(lambda: shell.hub.is_open, timeout=_WAIT_MS)
    qtbot.waitUntil(lambda: shell.host.toasts == (), timeout=_WAIT_MS)


def test_a_failure_dealt_with_leaves_the_message(shell: Shell, qtbot: Any) -> None:
    shell.messages.arm()
    shell.area.show_banner(_failure("write", "Write failed"))
    shell.area.show_banner(_failure("embed", "Cover embed failed"))
    qtbot.waitUntil(lambda: len(shell.messages.items) == 2, timeout=_WAIT_MS)
    toast = shell.messages.toast
    assert toast is not None and toast.message.title == "2 new failures"

    shell.area.remove("write")  # its condition cleared
    _flush(qtbot)
    assert shell.messages.toast is toast and toast.message.title == "Cover embed failed"
    assert [item.key for item in shell.messages.items] == [banner_item("embed")]

    shell.area.dismiss("embed")
    qtbot.waitUntil(lambda: shell.host.toasts == (), timeout=_WAIT_MS)
    assert shell.messages.toast is None


def test_a_notice_that_becomes_a_failure_is_new_once(shell: Shell, qtbot: Any) -> None:
    shell.messages.arm()
    shell.area.show_banner(BannerSpec(key="space", tone="warning", title="Cache nearly full"))
    _flush(qtbot)
    assert shell.reported == []

    # The same notice, now a failure, in place (the same state: not announced again).
    shell.area.show_banner(BannerSpec(key="space", tone="danger", title="Cache nearly full"))
    qtbot.waitUntil(lambda: len(shell.failure_toasts()) == 1, timeout=_WAIT_MS)
    assert shell.reported == [(FailureItem(banner_item("space"), "Cache nearly full"),)]

    # A warning that becomes a failure and is announced at once is reported once.
    shell.area.show_banner(BannerSpec(key="lease", tone="warning", title="Read-only", state="1"))
    shell.area.show_banner(BannerSpec(key="lease", tone="danger", title="Read-only", state="2"))
    _flush(qtbot)
    assert [items[0].key for items in shell.reported] == [
        banner_item("space"),
        banner_item("lease"),
    ]
    assert len(shell.failure_toasts()) == 1
    assert shell.failure_toasts()[0].message.title == "2 new failures"


def test_a_completion_message_keeps_its_own_look_and_clock(shell: Shell, qtbot: Any) -> None:
    shell.messages.arm()
    finished = shell.host.show_message(CompletionMessage("Wrote 3 tracks.", "", undo=lambda: None))
    shell.area.show_banner(_failure("write", "Write failed"))
    qtbot.waitUntil(lambda: len(shell.host.toasts) == 2, timeout=_WAIT_MS)

    # The finished job's message is the dark completion message with its amber Undo, as before.
    assert finished.property("tone") == "neutral" and finished.icon is None
    assert finished.message.lifetime_ms is None and finished.remaining_ms > 6_000
    assert finished.undo_button is not None
    failure = shell.failure_toasts()[0]
    assert failure is shell.host.toasts[-1]  # the newest at the bottom
    assert failure.remaining_ms <= FAILURE_MESSAGE_LIFETIME_MS


# The window --------------------------------------------------------------------------------


@pytest.fixture
def window(
    qtbot: Any, qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[MainWindow]:
    # No background reads: the needs come from the notices each test shows.
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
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


def _failure_toasts(window: MainWindow) -> list[Toast]:
    return [toast for toast in window.toast_host.toasts if toast.message.tone == "danger"]


def _messages(window: MainWindow) -> FailureMessages:
    messages = window.shell.failure_messages
    assert messages is not None
    return messages


def test_the_window_shows_a_new_failure_on_another_page_and_opens_the_list_there(
    window: MainWindow, qtbot: Any
) -> None:
    messages = _messages(window)
    # A window outside the desktop application arms nothing by itself.
    assert not messages.armed
    window.banners.problem("Plex sync failed", "The server did not answer.")
    _flush(qtbot)
    assert _failure_toasts(window) == []

    window.navigation.setCurrentRow(int(Workspace.LIBRARY))
    _flush(qtbot)
    library = window.workspace_stack.currentWidget()
    assert library is not None
    button = window.needs_you.button_in(library)
    assert button is not None and button.isVisible()
    window.shell.arm_failure_messages()
    assert messages.armed

    window.banners.problem("Write failed", "The file changed after preview.")
    qtbot.waitUntil(lambda: len(_failure_toasts(window)) == 1, timeout=_WAIT_MS)
    _flush(qtbot)
    toast = _failure_toasts(window)[0]
    assert toast.message.title == "Write failed"
    assert toast.isVisible()
    assert not toast.isAncestorOf(QApplication.focusWidget() or toast)
    # Bottom right of the window, above the activity strip.
    box = _box(toast, window)
    assert box.right() > window.width() - 100 and box.bottom() < window.height()
    strip = getattr(window.shell, "_strip", None)
    if isinstance(strip, QWidget) and strip.isVisible():
        assert box.bottom() <= _box(strip, window).top()

    assert toast.view_button is not None
    toast.view_button.click()
    qtbot.waitUntil(lambda: window.needs_you.is_open, timeout=_WAIT_MS)
    banner = window.banners.banner("problem:Write failed")
    assert banner is not None
    focused = QApplication.focusWidget()
    assert focused is not None and (focused is banner or banner.isAncestorOf(focused))
    assert button.isChecked()  # under Library's own button
    qtbot.waitUntil(lambda: _failure_toasts(window) == [], timeout=_WAIT_MS)
    window.needs_you.close_panel()


def test_home_shows_the_message_too_and_open_shows_the_list_there(
    window: MainWindow, qtbot: Any
) -> None:
    window.navigation.setCurrentRow(int(Workspace.HOME))
    _flush(qtbot)
    window.shell.arm_failure_messages()

    window.banners.problem("Cover embed failed", "The file could not be read.")
    qtbot.waitUntil(lambda: len(_failure_toasts(window)) == 1, timeout=_WAIT_MS)
    toast = _failure_toasts(window)[0]
    assert toast.view_button is not None
    toast.view_button.click()
    qtbot.waitUntil(lambda: window.needs_you.is_open, timeout=_WAIT_MS)
    assert window.workspace_stack.currentWidget() is window.home_workspace
    assert window.needs_you.panel.isVisible()
    window.needs_you.close_panel()


def test_closing_the_window_stops_the_messages(window: MainWindow, qtbot: Any) -> None:
    messages = _messages(window)
    window.shell.arm_failure_messages()
    window.banners.problem("Write failed", "The file changed after preview.")
    qtbot.waitUntil(lambda: messages.toast is not None, timeout=_WAIT_MS)

    window.close()
    _flush(qtbot)
    assert messages.toast is None and not messages.armed
    assert window.toast_host.toasts == ()


def test_the_desktop_arms_the_messages_once_start_up_settled(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert MainWindow._FAILURE_MESSAGES_DELAY_MS >= 20_000
    monkeypatch.setattr(MainWindow, "_FAILURE_MESSAGES_DELAY_MS", 50)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory, defer_startup_work=True)
    qtbot.addWidget(window)
    messages = _messages(window)
    assert not messages.armed
    try:
        qtbot.waitUntil(lambda: messages.armed, timeout=_WAIT_MS)
    finally:
        window.close()


def test_the_focus_shortcut_reaches_the_failure_message(shell: Shell, qtbot: Any) -> None:
    shell.messages.arm()
    shell.area.show_banner(_failure("write", "Write failed"))
    qtbot.waitUntil(lambda: shell.messages.toast is not None, timeout=_WAIT_MS)
    toast = shell.messages.toast
    assert toast is not None
    assert shell.host.focus_newest()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is toast.view_button, timeout=_WAIT_MS)
    # The focus inside stops the clock until it leaves.
    assert toast.paused
    assert toast.focusPolicy() & Qt.FocusPolicy.TabFocus
