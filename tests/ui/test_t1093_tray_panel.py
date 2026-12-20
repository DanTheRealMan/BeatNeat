"""Open the panel using a fake shell and observations only. No services or real files."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QObject, QRect, QSize, Qt, Signal
from PySide6.QtWidgets import QPushButton, QSystemTrayIcon

from beatneat.application.service_control import (
    Instance,
    Observation,
    Snapshot,
    View,
    Work,
    present,
)
from beatneat.ui.tray import Presenter


def working():
    return present(
        Observation(
            Instance(77, 90, "1" * 32, "a" * 64, 19541, "menu"),
            Snapshot(1, writer="server", work=Work(1, 2, 3, "Reading", 1240, 8600, 710)),
        )
    )


class Shell(QObject):
    activated = Signal(object)
    messageClicked = Signal()

    def setContextMenu(self, menu):
        self.menu = menu

    def geometry(self):
        return QRect(700, 795, 16, 16)

    def setIcon(self, icon):
        pass

    def setToolTip(self, text):
        pass

    def showMessage(self, *args):
        pass

    def hide(self):
        pass


class Control:
    def __init__(self):
        self.observed = working()
        self.commands = []
        self.reads = 0

    def with_panel_facts(self, view):
        self.reads += 1
        return view

    def refresh(self):
        return self.observed

    def perform(self, command, choice):
        self.commands.append((command, choice))
        return View("stopping")


@pytest.fixture
def opened(qtbot):
    shell = Shell()
    control = Control()
    status = Presenter(control, tray=shell, open_program=lambda _: None, quit_app=lambda: None)
    try:
        assert shell.menu is status.menu
        shell.activated.emit(QSystemTrayIcon.ActivationReason.Context)
        assert status.panel is None
        status.show_status()
        qtbot.waitUntil(lambda: not status.pending)
        qtbot.addWidget(status.panel)
        yield status, control
    finally:
        status.finish()


def test_trigger_opens_a_single_panel_and_keeps_native_menu(qtbot, opened, monkeypatch):
    import sys

    status, control = opened
    panel = status.panel
    assert panel.isVisible() and not status.menu.isVisible()
    assert panel.job.text() == "Reading" and panel.count.text() == "1,240 of 8,600"
    assert panel.progress.value() == 14 and panel.progress.isVisible()
    assert "12 min" in panel.estimate.text() and "%" not in panel.estimate.text()
    assert panel.summary.text() == "1 job runs, 2 wait, 3 paused"
    assert status.timer.interval() == 1000
    assert panel.stop.isVisible() and not panel.start.isVisible() and not panel.review.isVisible()
    for button in panel.findChildren(QPushButton):
        if button.isVisible():
            assert button.accessibleName() and min(button.width(), button.height()) >= 24
    qtbot.keyClick(panel, Qt.Key.Key_Escape)
    assert not panel.isVisible() and not control.commands
    if sys.platform == "darwin":
        status.menu.panel.trigger()
    else:
        status.tray.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
    assert panel is status.panel and panel.isVisible()
    assert status.tray.menu is status.menu and not status.menu.isVisible()


@pytest.mark.parametrize(
    "choice, command", [("pause", "pause_stop"), ("after", "stop"), ("cancel", None)]
)
def test_busy_stop_requires_an_explicit_choice(qtbot, opened, choice, command):
    status, control = opened
    panel = status.panel
    panel.stop.click()
    assert panel.question.isVisible() and not control.commands
    getattr(panel, choice).click()
    qtbot.waitUntil(lambda: not status.pending)
    assert not panel.question.isVisible()
    assert control.commands == ([(command, working())] if command else [])


def test_live_progress_does_not_move_focus_or_transfer_permission(qtbot, opened):
    status, control = opened
    panel = status.panel
    panel.stop.click()
    panel.pause.setFocus()
    observed = working().observation
    progress = replace(observed.status, sequence=2, work=replace(observed.status.work, done=3000))
    status.display(present(replace(observed, status=progress)))
    assert panel.question.isVisible() and panel.focusWidget() is panel.pause
    assert panel.progress.value() == 34
    other = replace(observed.instance, generation="2" * 32)
    status.display(present(replace(observed, instance=other)))
    assert not panel.question.isVisible()
    panel.pause.click()
    assert not control.commands and not status.pending


@pytest.mark.parametrize("state", ["unreachable", "occupied", "stopped", "down"])
def test_missing_peer_clears_work_and_command_choices(opened, state):
    status, control = opened
    panel = status.panel
    panel.stop.click()
    status.display(View(state))
    assert not panel.question.isVisible() and not panel.progress.isVisible()
    assert not panel.stop.isVisible() and not panel.review.isVisible()
    assert panel.start.isVisible() == (state in {"down", "stopped"})
    assert "waiting" not in panel.summary.text() and not control.commands


def test_summary_only_on_open_and_explicit_check(qtbot, opened):
    status, control = opened
    assert control.reads == 1
    status.refresh()
    qtbot.waitUntil(lambda: not status.pending)
    assert control.reads == 1
    status.panel.more.click()
    assert status.menu.refresh in status.panel._popup.actions()
    status.panel._popup.close()
    status.menu.refresh.trigger()
    qtbot.waitUntil(lambda: not status.pending)
    assert control.reads == 2
    status.panel.hide()
    status.menu.refresh.trigger()
    qtbot.waitUntil(lambda: not status.pending)
    assert control.reads == 2


def test_summary_is_cached_for_this_instance_only(opened):
    from beatneat.application.service_control import PanelFacts

    status, _ = opened
    panel = status.panel
    observed = working().observation
    status.display(replace(working(), facts=PanelFacts(1771545600, 4096, 4 * 1024**3)))
    assert "2026" in panel.backup.text() and "4.0 GB" in panel.space.text()
    status.display(working())
    assert "2026" in panel.backup.text()
    status.display(present(replace(observed, instance=replace(observed.instance, birth=3))))
    assert "2026" not in panel.backup.text() and not panel.space.isVisible()
    status.display(present(replace(observed, status=Snapshot(update=True))))
    assert panel.update_note.isVisible() and not panel.stop.isVisible()
    status.display(View("unreachable"))
    assert not panel.update_note.isVisible() and not panel.storage.isVisible()


def test_unconfigured_mirror_hidden_and_watched_copy_uses_existing_permissions(opened):
    status, _ = opened
    panel = status.panel
    assert not panel.mirror.isVisible()
    status.menu.mirror_menu.menuAction().setVisible(True)
    status.menu.mirror_line.setText("MusicBrainz · Search is still warming up")
    status.menu.mirror_start.setVisible(False)
    status.menu.mirror_stop.setVisible(False)
    status.display(working())
    assert panel.mirror.isVisible() and "warming up" in panel.mirror_line.text()
    assert "Only watching" in panel.mirror_line.text()
    status.menu.mirror_menu.menuAction().setVisible(False)
    status.display(working())
    assert not panel.mirror.isVisible()


def test_unknown_count_and_scheduler_ownership(opened):
    status, _ = opened
    observed = working().observation
    status.display(
        present(
            replace(
                observed,
                instance=replace(observed.instance, origin="scheduler"),
                status=Snapshot(work=Work(1, job="Scanning"), writer="window"),
            )
        )
    )
    panel = status.panel
    assert panel.job.text() == "Scanning" and not panel.progress.isVisible()
    assert "Task Scheduler" in panel.server_line.text()
    assert "window" in panel.server_line.text()
    assert not panel.stop.isVisible()


@pytest.mark.parametrize("area", [QRect(-1440, 0, 1440, 900), QRect(200, -380, 420, 320)])
@pytest.mark.parametrize("edge", ["left", "top", "right", "bottom"])
def test_places_panel_inside_each_available_screen_edge(area, edge):
    from beatneat.ui.tray_panel import panel_rect

    icon = QRect(0, 0, 20, 20)
    icon.moveCenter(area.center())
    getattr(icon, f"move{edge.title()}")(getattr(area, edge)())
    rect = panel_rect(icon, area, QSize(392, 480))
    assert area.contains(rect)
    assert rect.width() == 392
    if area.height() >= 480:
        assert not rect.intersects(icon)


def _controlled(*, paused=False, run="1", writer=False):
    from time import time

    from beatneat.application.service_control import Job

    job = Job(run * 32, 1, paused, not paused, paused, "files", writer)
    work = Work(int(not paused), 2, int(paused), "Checking files", 1037, 6000, 360, job)
    obs = working().observation
    return present(replace(obs, since=int(time()), status=replace(obs.status, work=work)))


@pytest.mark.parametrize("paused", [False, True])
def test_only_the_displayed_segment_offers_choices(qtbot, opened, paused):
    status, control = opened
    panel = status.panel
    assert not panel.job_action.isVisible() and not panel.job_cancel.isVisible()
    shown = _controlled(paused=paused)
    status.display(shown)
    assert panel.job_action.text() == ("Continue" if paused else "Pause")
    assert panel.job_cancel.isVisible() and panel.stop.isVisible()
    assert (
        "Up since" in panel.server_line.text()
        and "It may change your library." in panel.server_line.text()
    )
    assert panel.review.text() == "Review in browser"
    assert panel.badge.x() < 190
    panel.job_action.click()
    qtbot.waitUntil(lambda: not status.pending)
    assert control.commands == [("continue_job" if paused else "pause_job", shown)]


def test_cancel_describes_the_finished_work_and_rejects_a_lookalike(qtbot, opened, monkeypatch):
    from beatneat.ui import job_choices

    status, control = opened
    panel = status.panel
    shown = _controlled()
    status.display(shown)
    questions = []

    def answer(parent, question):
        questions.append(question)
        if len(questions) == 2:
            status.display(_controlled(run="2"))
        return len(questions) > 1

    monkeypatch.setattr(job_choices, "ask_cancel", answer)
    panel.job_cancel.click()
    assert not control.commands and not status.pending
    assert "1,037 files" in questions[0].detail and "Checking files" in questions[0].title
    panel.job_cancel.click()
    assert not control.commands and not status.pending
    writing = _controlled(writer=True)
    status.display(writing)
    panel.job_cancel.click()
    qtbot.waitUntil(lambda: not status.pending)
    assert "already written" in questions[-1].detail
    assert control.commands == [("cancel_job", writing)]


def test_backups_opens_the_desktop_without_an_operation(qtbot, opened):
    from beatneat.application.service_control import PanelFacts

    status, control = opened
    opened_pages = []
    status._open = opened_pages.append
    status.display(replace(working(), facts=PanelFacts(None, 32, 123)))
    assert status.panel.backups.text() == "Open backups"
    status.panel.backups.click()
    qtbot.waitUntil(lambda: not status.pending)
    assert opened_pages == ["backups"] and not control.commands


def test_mouse_and_keyboard_focus_and_closed_timer(qtbot, opened):
    status, _ = opened
    panel = status.panel
    panel.hide()
    assert status.timer.interval() == 2000
    status.tray.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
    qtbot.waitUntil(lambda: not status.pending)
    assert panel.focusWidget() is not panel.more
    qtbot.keyClick(panel, Qt.Key.Key_Tab)
    assert panel.focusWidget() is panel.more
    panel.hide()
    status.show_status()
    assert panel.focusWidget() is panel.more


@pytest.mark.parametrize("edge", ["top", "left", "right", "bottom"])
def test_overflow_icon_anchors_to_the_taskbar_not_the_flyout(edge):
    from beatneat.ui.tray_panel import panel_rect

    screen = QRect(-1280, 0, 1280, 900)
    area = screen.adjusted(
        48 if edge == "left" else 0,
        48 if edge == "top" else 0,
        -48 if edge == "right" else 0,
        -48 if edge == "bottom" else 0,
    )
    icon = QRect(-90, 696, 20, 20)
    rect = panel_rect(icon, area, QSize(392, 520), screen)
    assert area.contains(rect)
    assert abs(getattr(rect, edge)() - getattr(area, edge)()) == 12


def test_large_text_keeps_every_choice_reachable_on_a_small_screen(qtbot, opened, monkeypatch):
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication

    status, _ = opened
    panel = status.panel
    large = QFont(QApplication.font())
    large.setPointSize(20)
    monkeypatch.setattr(QApplication, "font", lambda: large)
    panel._theme()
    status.display(_controlled())
    panel.stop.click()
    panel.resize(392, 510)
    qtbot.waitUntil(lambda: panel.middle.verticalScrollBar().maximum() > 0)
    assert panel.job.font().pointSizeF() >= 20
    assert panel.more.width() >= panel.more.fontMetrics().horizontalAdvance(panel.more.text())
    assert panel.server_name.width() >= panel.server_name.fontMetrics().horizontalAdvance(
        "BeatNeat"
    )
    for button in (panel.job_cancel, panel.stop, panel.pause, panel.desktop):
        assert button.width() >= button.fontMetrics().horizontalAdvance(button.text())
    qtbot.waitUntil(panel.isActiveWindow)
    panel.stop.setFocus(Qt.FocusReason.TabFocusReason)
    qtbot.waitUntil(lambda: panel.middle.verticalScrollBar().value() > 0)
    assert panel.middle.rect().contains(panel.stop.mapTo(panel.middle, panel.stop.rect().center()))


def test_job_and_storage_each_keep_choices_next_to_their_text(qtbot, opened):
    from beatneat.application.service_control import PanelFacts

    status, _ = opened
    panel = status.panel
    status.display(replace(_controlled(), facts=PanelFacts(1771545600, 200, 4 * 1024**3)))
    qtbot.waitUntil(lambda: panel.backups.isVisible())
    assert panel.backups.geometry().left() > panel.backup.geometry().right()
    assert panel.backups.geometry().right() >= panel.storage.width() - 20
    assert panel.job_action.geometry().left() > panel.estimate.geometry().right()
    assert panel.job_cancel.geometry().center().y() == pytest.approx(
        panel.estimate.geometry().center().y(), abs=1
    )
    assert panel.badge.width() == panel.badge.sizeHint().width()
    for label in (panel.backup, panel.space):
        assert label.heightForWidth(label.width()) <= label.fontMetrics().height() + 2


def test_first_open_and_theme_change_keep_identical_badge_insets(qtbot, opened, monkeypatch):
    from PySide6.QtGui import QGuiApplication

    status, _ = opened
    panel = status.panel
    status.display(_controlled())
    qtbot.waitUntil(panel.badge.isVisible)
    widths = []
    for scheme in (Qt.ColorScheme.Light, Qt.ColorScheme.Dark):
        monkeypatch.setattr(
            type(QGuiApplication.styleHints()), "colorScheme", lambda _self, value=scheme: value
        )
        panel._theme()
        panel.body.layout().activate()
        widths.append(panel.badge.sizeHint().width())
    assert widths[0] == widths[1]
    assert 8 <= widths[1] - panel.badge.fontMetrics().horizontalAdvance(panel.badge.text()) <= 16


def test_waiting_names_fit_one_line_and_have_accessible_full_text(qtbot, opened):
    from beatneat.application.service_control import Waiting

    status, _ = opened
    panel = status.panel
    seen = _controlled().observation
    waiting = (
        Waiting("Writing covers", 310, "files"),
        Waiting("Reading new files for the complete library", None, "files"),
    )
    work = replace(seen.status.work, upcoming=waiting)
    status.display(present(replace(seen, status=replace(seen.status, work=work))))
    qtbot.waitUntil(lambda: panel.next_jobs.text().endswith("…"))
    assert not panel.next_jobs.wordWrap() and panel.next_jobs.isVisible()
    assert panel.next_jobs.text().startswith("Then: Writing covers (310 files)")
    assert panel.next_jobs.accessibleName().endswith("the complete library")
    status.display(working())
    assert not panel.next_jobs.isVisible()


@pytest.mark.parametrize(
    "ready,search,label", [(True, True, "Ready"), (True, False, "Starting"), (False, False, "Off")]
)
def test_mirror_badge_and_permission_follow_verified_menu(opened, ready, search, label):
    from types import SimpleNamespace

    from beatneat.application.local_mirror import Health

    status, _ = opened
    panel = status.panel
    mirror = SimpleNamespace(
        saved=SimpleNamespace(target=True),
        health=Health(ready, search, 1),
        allowed=True,
        summary=lambda: "MusicBrainz · Local copy",
    )
    status.menu.show_mirror(mirror)
    status.display(working())
    assert panel.copy_badge.text() == label
    assert panel.copy_action.text() == ("Stop" if ready else "Start")
    assert panel.copy_action.isEnabled() == (not ready)
    assert panel.copy_action.isVisible() == (not ready)
    status.display(View("stopped"))
    status.menu.show_mirror(mirror)
    panel.update_view(status.view)
    assert panel.copy_action.isEnabled()
    calls = []
    status.menu.dispatch = lambda action, _view: calls.append(action)
    panel.copy_action.click()
    assert calls == ["mirror-stop" if ready else "mirror-start"]
    mirror.allowed = False
    status.menu.show_mirror(mirror)
    status.display(working())
    assert not panel.copy_action.isVisible()
    permission = next(
        item
        for item in status.menu.mirror_menu.actions()
        if item.text() == "Allow BeatNeat to start and stop it…"
    )
    assert permission.isVisible() and permission.isEnabled()
    permission.trigger()
    assert calls[-1] == "mirror-config"
    mirror.allowed = True
    status.menu.show_mirror(mirror)
    assert permission.text() == "MusicBrainz settings…"


def test_no_reply_explains_safe_update_steps_without_server_controls(opened):
    status, _ = opened
    status.display(View("unreachable"))
    panel = status.panel
    words = (panel.server_line.text() + " " + panel.summary.text()).lower()
    assert "close this icon" in words and "restart" in words
    assert not panel.start.isVisible() and not panel.stop.isVisible()
