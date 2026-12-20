"""The menu works with no real tray, no server and no library."""

from __future__ import annotations

from dataclasses import replace
from threading import Event, get_ident

import pytest
from PySide6.QtCore import QObject, QSize, Signal


def _observed(**changes):
    from beatneat.application.service_control import Instance, Observation, Snapshot, present

    return present(
        Observation(Instance(77, 90, "1" * 32, "a" * 64, 19541, "menu"), Snapshot(1, **changes))
    )


def test_open_menu_keeps_live_progress_and_the_keyboard_selection_on_screen(qtbot, qapp):
    from beatneat.application.service_control import Work
    from beatneat.ui.tray import Menu

    menu = Menu(dispatch=lambda *_: None)
    qtbot.addWidget(menu)
    menu.update_view(_observed())
    area = qapp.primaryScreen().availableGeometry()
    menu.popup(area.bottomRight())
    qtbot.waitUntil(menu.isVisible)
    menu.setActiveAction(menu.refresh)
    before = menu.frameGeometry()
    try:
        for done, total in ((350, 6000), (99999, 300000)):
            job = Work(1, 0, 0, "Verifying a manifest", done, total, 60)
            menu.update_view(_observed(work=job))
            qapp.processEvents()
            frame = menu.frameGeometry()
            assert frame.height() > before.height()
            assert area.contains(frame), (area, before, frame)
            assert menu.isVisible() and menu.activeAction() == menu.refresh
            visible = [action.text() for action in menu.details if action.isVisible()]
            assert f"Verifying a manifest: {done:,} of {total:,}" in ": ".join(visible)
    finally:
        menu.hide()


def test_narrow_menu_can_show_the_entire_count_on_an_extra_row(qtbot, qapp, monkeypatch):
    from PySide6.QtGui import QScreen

    from beatneat.application.service_control import Work
    from beatneat.ui.tray import Menu

    menu = Menu(dispatch=lambda *_: None)
    qtbot.addWidget(menu)
    menu.update_view(_observed())
    area = qapp.primaryScreen().availableGeometry()
    menu.popup(area.topLeft())
    qtbot.waitUntil(menu.isVisible)
    area.setWidth(menu.frameGeometry().width())
    monkeypatch.setattr(QScreen, "availableGeometry", lambda _: area)
    try:
        job = Work(1, 0, 0, "Verifying a manifest", 123456, 300000, 60)
        menu.update_view(_observed(work=job))
        qapp.processEvents()
        assert menu.details[1].text() == "Verifying a manifest"
        assert menu.details[2].text() == "123,456 of 300,000"
        assert menu.frameGeometry().width() <= area.width()
    finally:
        menu.hide()


def test_menu_shows_the_count_and_safe_stop_choices_on_the_same_selection(qtbot):
    from beatneat.application.service_control import Work
    from beatneat.ui.tray import Menu

    picked = []
    menu = Menu(dispatch=lambda action, view: picked.append((action, view)))
    qtbot.addWidget(menu)
    working = _observed(writer="window", work=Work(1, 2, 1, "Finding duplicates", 1240, 8600, 90))
    menu.update_view(working)
    names = [action.text() for action in menu.actions() if action.isVisible()]
    assert "Finding duplicates: 1,240 of 8,600" in names
    assert "The window makes the changes" in names
    assert any("14%" in name and "left" in name for name in names)
    assert any("2 waiting" in name and "1 paused" in name for name in names)
    assert menu.stop.isEnabled() and menu.restart.isEnabled() and not menu.start.isVisible()
    assert not menu.review.isEnabled()
    assert not any("Stop now" in name or "drain" in name for name in names)
    menu.choose_stop = lambda _restart: "pause_stop"
    menu.stop.trigger()
    assert picked == [("pause_stop", working)]
    station = _observed(writer="server", review_port=19312)
    menu.update_view(station)
    menu.stop.trigger()
    assert picked[-1] == ("stop", station)
    assert menu.review.isEnabled()


@pytest.mark.parametrize("state", ["stopped", "down", "unreachable", "occupied", "starting"])
def test_start_is_only_offered_after_exit_and_never_on_a_busy_address(qtbot, state):
    from beatneat.application.service_control import View
    from beatneat.ui.tray import Menu

    menu = Menu(dispatch=lambda *_: None)
    qtbot.addWidget(menu)
    menu.update_view(View(state))
    assert menu.start.isEnabled() == (state in {"stopped", "down"})
    assert not menu.stop.isEnabled() and not menu.restart.isEnabled()


def test_taskbar_colors_shapes_and_eight_work_steps(qapp):
    from beatneat.ui.tray import badge

    def rendered(state, dark, step=0, writing=False, size=16):
        # These coordinates refer to the artwork's physical pixels at each size.
        icon = badge(state, writing, dark=dark, step=step, monochrome=False)
        image = icon.pixmap(QSize(size, size), 1.0).toImage()
        assert image.size() == QSize(size, size)
        return image

    for dark in (True, False):
        for size in (16, 20, 24, 32):

            def colors(state, dark=dark, size=size):
                image = rendered(state, dark, size=size)
                return {image.pixelColor(x, y).name() for x in range(size) for y in range(size)}

            assert ("#ee7b73" if dark else "#b8352b") in colors("down")
            assert ("#aab4ff" if dark else "#3644c4") in colors("attention")
            assert ("#f2f4f8" if dark else "#171a22") in colors("update")
            assert ("#232938" if dark else "#ffffff") in colors("stopped")
            assert "#b7a6ff" in colors("ready")
        for step in range(1, 9):
            image = rendered("working", dark, step)
            assert image == rendered("working", dark, step, True)
            assert image != rendered("working", dark, step - 1)
            assert image.pixelColor(2 * step - 1, 14).name() == ("#f2f4f8" if dark else "#171a22")


def test_presenter_tracks_taskbar_and_prioritizes_work_over_update(qtbot, monkeypatch):
    from beatneat.application.service_control import Work
    from beatneat.ui import tray

    fake = FakeTray()
    presenter = tray.Presenter(
        FakeControl(), tray=fake, open_program=lambda _: None, quit_app=lambda: None
    )
    monkeypatch.setattr(tray, "taskbar_dark", lambda: True)
    try:

        def compare(status, key, step=0, dark=True):
            presenter.display(status)
            assert (
                fake.icon.pixmap(16, 16).toImage()
                == tray.badge(key, False, dark=dark, step=step).pixmap(16, 16).toImage()
            )

        work = Work(1, 0, 0, "Reading", 1240, 8600)
        compare(_observed(work=work, update=True), "working", 1)
        compare(_observed(work=work, update=True, stopping=True), "stopping")
        compare(_observed(work=work, attention=True, stopping=True), "attention")
        monkeypatch.setattr(tray, "taskbar_dark", lambda: False)
        compare(_observed(update=True), "update", dark=False)
    finally:
        presenter.finish()


def test_menu_does_not_offer_unconfigured_services(qtbot, tmp_path):
    from beatneat.application.local_mirror import Adapter, Mirror, Store
    from beatneat.ui.tray import Menu

    menu = Menu(dispatch=lambda *_: None)
    qtbot.addWidget(menu)
    menu.update_view(_observed())
    menu.show_mirror(Mirror(Store(tmp_path / "no-copy", "test"), Adapter()))
    assert not menu.mirror_menu.menuAction().isVisible()
    assert not menu.review.isVisible()
    menu.update_view(_observed(review_port=19312, starting="Opening"))
    assert menu.review.isVisible() and not menu.review.isEnabled()
    menu.update_view(_observed(review_port=19312))
    assert menu.review.isVisible() and menu.review.isEnabled()
    menu.update_view(_observed())
    assert not menu.review.isVisible()


def test_check_again_picks_up_local_copy_changes_without_background_polling(qtbot, tmp_path):
    from beatneat.application.local_mirror import Adapter, Health, Mirror, Store, Target
    from beatneat.ui.tray import Presenter

    control = FakeControl()
    control.release.set()
    tray = FakeTray()
    probes = []

    def check(target):
        probes.append(target)
        return Health(False, False, None)

    mirror = Mirror(Store(tmp_path / "copy.json", "test"), Adapter(), check)
    presenter = Presenter(
        control, tray=tray, open_program=lambda _: None, quit_app=lambda: None, mirror=mirror
    )
    try:
        presenter.start()
        qtbot.waitUntil(lambda: not presenter.pending)
        action = presenter.menu.mirror_menu.menuAction()
        assert not action.isVisible()
        target = Target("http://localhost:5100")
        mirror.store.save(target)
        presenter.menu.refresh.trigger()
        qtbot.waitUntil(lambda: not presenter.pending)
        assert action.isVisible() and probes == [target]
        presenter.refresh()
        qtbot.waitUntil(lambda: not presenter.pending)
        assert probes == [target]
        mirror.store.clear()
        presenter.menu.refresh.trigger()
        qtbot.waitUntil(lambda: not presenter.pending)
        assert not action.isVisible()
    finally:
        presenter.finish()


def test_fallback_has_the_status_mark_heading_primary_action_and_progress(qtbot):
    from beatneat.application.service_control import View, Work
    from beatneat.ui.tray import Presenter

    presenter = Presenter(
        FakeControl(), tray=None, open_program=lambda _: None, quit_app=lambda: None
    )
    window = presenter.window
    qtbot.addWidget(window)
    try:
        presenter.display(_observed(work=Work(1, 0, 0, "Reading", 1240, 8600)))
        window.show()
        qtbot.waitUntil(window.isVisible)
        assert window.styleSheet() and window.heading.text() == "Server working"
        assert not window.mark.pixmap().isNull()
        assert window.progress.isVisible() and window.progress.value() == 14
        assert [b.defaultAction() for b in window.buttons if b.property("kind") == "primary"] == [
            presenter.menu.desktop
        ]
        assert len({b.width() for b in window.buttons if b.isVisible()}) == 1
        presenter.display(View("stopped"))
        assert window.progress.isHidden() and window.heading.text() == "Server stopped"
        assert [b.defaultAction() for b in window.buttons if b.property("kind") == "primary"] == [
            presenter.menu.start
        ]
    finally:
        presenter.finish()


def test_shapes_are_distinct_even_in_a_monochrome_menu_bar(qapp):
    from beatneat.ui.tray import badge

    states = ["ready", "working", "update", "starting", "stopping", "attention", "down", "stopped"]
    for size in (16, 32):
        icons = [
            badge(state, False, monochrome=True).pixmap(size, size).toImage() for state in states
        ]
        assert all(not image.isNull() for image in icons)
        assert all(first != other for i, first in enumerate(icons) for other in icons[i + 1 :])


class FakeTray(QObject):
    activated = Signal(object)
    messageClicked = Signal()

    def __init__(self):
        super().__init__()
        self.tips = []
        self.notes = []

    def setContextMenu(self, menu):
        self.menu = menu

    def setIcon(self, icon):
        self.icon = icon

    def setToolTip(self, tip):
        self.tips.append(tip)

    def showMessage(self, title, text, *_args):
        self.notes.append((title, text))

    def show(self):
        self.visible = True

    def hide(self):
        self.visible = False


class FakeControl:
    def __init__(self):
        self.release = Event()
        self.workers = []
        self.commands = []

    def refresh(self):
        self.workers.append(get_ident())
        self.release.wait(3)
        return _observed(writer="server")

    def perform(self, command, previous):
        self.commands.append(command)
        return replace(previous, state="stopping")


def test_one_background_read_quiet_mode_and_no_repeated_notices(qtbot):
    from beatneat.application.service_control import View
    from beatneat.ui.tray import Presenter

    control = FakeControl()
    fake = FakeTray()
    presenter = Presenter(control, tray=fake, open_program=lambda _: None, quit_app=lambda: None)
    try:
        presenter.start()
        qtbot.waitUntil(lambda: len(control.workers) == 1)
        presenter.refresh()
        presenter.refresh()
        assert len(control.workers) == 1
        control.release.set()
        qtbot.waitUntil(lambda: presenter.view.state == "ready" and not presenter.pending)
        assert all(worker != get_ident() for worker in control.workers)
        assert presenter.timer.interval() == 60000
        presenter.display(View("down"))
        presenter.display(View("down"))
        assert len(fake.notes) == 1
        presenter.display(_observed(writer="server"))
        assert len(fake.notes) == 2
        presenter.menu.quiet.setChecked(True)
        presenter.display(View("down"))
        assert len(fake.notes) == 2
    finally:
        control.release.set()
        presenter.close()
    assert not fake.visible and not control.commands
    assert not presenter.timer.isActive()


def test_a_start_that_waits_for_the_person_says_why_even_when_quiet(qtbot):
    """After an update the window asks about a backup first. The server stays off until then."""

    from beatneat.application.service_control import StartWaitsError, View
    from beatneat.installer.native_backup import OPEN_DESKTOP
    from beatneat.ui.tray import Presenter

    class Waiting(FakeControl):
        def refresh(self):
            return View("stopped")

        def perform(self, command, previous):
            self.commands.append(command)
            raise StartWaitsError(OPEN_DESKTOP)

    control, fake = Waiting(), FakeTray()
    presenter = Presenter(control, tray=fake, open_program=lambda _: None, quit_app=lambda: None)
    presenter.menu.quiet.setChecked(True)
    try:
        presenter.start(start_server=True)
        qtbot.waitUntil(lambda: bool(control.commands) and not presenter.pending)
        assert control.commands == ["start"] and presenter.view.state == "stopped"
        assert [note[1] for note in fake.notes] == [OPEN_DESKTOP]
        # The Windows notification clipped the end of the former 152-character text.
        assert len(OPEN_DESKTOP) <= 100
        assert "Open BeatNeat first" in OPEN_DESKTOP
        assert "backup" in OPEN_DESKTOP and "server" in OPEN_DESKTOP
    finally:
        presenter.close()


@pytest.mark.parametrize("command", ["stop", "restart"])
def test_channel_closing_before_expected_exit_needs_no_warning_or_recovery(qtbot, command):
    from unittest.mock import Mock

    from beatneat.application.service_control import ServiceControl
    from beatneat.ui.tray import Presenter

    server = Mock()
    ready = _observed(writer="server").observation
    server.read.return_value = ready
    server.command.return_value = replace(
        ready, status=replace(ready.status, stopping=True), stop_id="2" * 32
    )
    control = ServiceControl(server)
    tray = FakeTray()
    presenter = Presenter(control, tray=tray, open_program=lambda _: None, quit_app=lambda: None)
    try:
        presenter.display(control.refresh())
        presenter.display(control.perform(command, presenter.view))
        server.read.return_value = None
        server.exited.return_value = False
        presenter.display(control.refresh())
        assert presenter.view.state == "unreachable"
        assert presenter.timer.interval() == 2000
        menu = presenter.menu
        assert not any(a.isEnabled() for a in (menu.start, menu.stop, menu.restart, menu.keep))
        server.launch.assert_not_called()
        server.exited.return_value = True
        server.port_free.return_value = True
        presenter.display(control.refresh())
        if command == "stop":
            assert presenter.view.state == "stopped"
            presenter.display(control.perform("start", presenter.view))
        assert presenter.view.state == "starting"
        server.launch.assert_called_once_with()
        server.read.return_value = replace(
            ready, instance=replace(ready.instance, generation="3" * 32)
        )
        presenter.display(control.refresh())
        assert presenter.view.state == "ready"
        assert tray.notes == []
    finally:
        presenter.finish()


def test_only_the_first_missed_check_after_an_acknowledged_stop_is_quiet(qtbot):
    from beatneat.application.service_control import View, present
    from beatneat.ui.tray import Presenter

    tray = FakeTray()
    presenter = Presenter(
        FakeControl(), tray=tray, open_program=lambda _: None, quit_app=lambda: None
    )
    stopping = _observed(stopping=True)
    acknowledged = present(replace(stopping.observation, stop_id="2" * 32, exiting=True))
    try:
        presenter.display(acknowledged)
        presenter.display(View("unreachable"))
        assert tray.notes == []
        presenter.display(View("unreachable"))
        presenter.display(View("unreachable"))
        assert tray.notes == [("BeatNeat", "Can't reach the server")]
        presenter.display(_observed())
        assert tray.notes[-1] == ("BeatNeat", "The server is running again.")
        presenter.display(acknowledged)
        presenter.display(View("down"))
        assert tray.notes[-1] == ("BeatNeat", "The server stopped unexpectedly")
        presenter.display(stopping)
        presenter.display(View("unreachable"))
        assert tray.notes[-1] == ("BeatNeat", "Can't reach the server")
        tray.notes.clear()
        presenter.display(acknowledged)
        presenter.display(View("unreachable"), failed=True)
        assert tray.notes == [("BeatNeat", "Can't reach the server")]
    finally:
        presenter.finish()


def test_no_tray_provides_the_same_keyboard_actions_and_ignores_late_callbacks(qtbot):
    from beatneat.ui.tray import Presenter

    control = FakeControl()
    presenter = Presenter(control, tray=None, open_program=lambda _: None, quit_app=lambda: None)
    try:
        presenter.start()
        window = presenter.window
        qtbot.addWidget(window)
        assert window.isVisible() and window.windowTitle() == "BeatNeat status"
        assert all(b.isVisible() == b.defaultAction().isVisible() for b in window.buttons)
        assert all(button.height() >= 24 and button.accessibleName() for button in window.buttons)
        qtbot.waitUntil(lambda: len(control.workers) == 1)
        presenter.close()
        control.release.set()
        qtbot.wait(50)
        assert presenter.view.state != "ready"
        assert not presenter.timer.isActive()
    finally:
        control.release.set()
        presenter.close()


def test_close_drains_a_worker_finishing_as_qt_shuts_down(qtbot):
    from threading import Timer

    from beatneat.ui.tray import Presenter

    control = FakeControl()
    presenter = Presenter(control, tray=None, open_program=lambda _: None, quit_app=lambda: None)
    presenter.start()
    qtbot.waitUntil(lambda: len(control.workers) == 1)
    thread = presenter._pending[0]
    release = Timer(0.05, control.release.set)
    release.start()
    try:
        presenter.close()
        assert not thread.isRunning()
    finally:
        release.join()
        qtbot.wait(20)


def test_resume_schedules_a_single_read_without_intercepting_the_message(qtbot):
    from ctypes import addressof
    from ctypes.wintypes import MSG

    from beatneat.ui.tray import PowerMessages

    hints = []
    messages = PowerMessages(lambda: hints.append("refresh"), lambda: hints.append("theme"))
    native = MSG()
    native.message = 0x218
    for code in (4, 18, 7, 18):
        native.wParam = code
        assert messages.nativeEventFilter(b"windows_generic_MSG", addressof(native)) == (False, 0)
    assert not hints
    qtbot.waitUntil(lambda: hints == ["refresh"])
    for code in (0x1A, 0x31A):
        native.message = code
        assert messages.nativeEventFilter(b"windows_generic_MSG", addressof(native)) == (False, 0)
    qtbot.waitUntil(lambda: hints == ["refresh", "theme"])


def test_close_prompt_cannot_stop_a_new_server_while_the_dialog_is_open(qtbot, monkeypatch):
    from unittest.mock import Mock

    from PySide6.QtWidgets import QMessageBox

    from beatneat.application.service_control import ServiceControl, present
    from beatneat.ui.tray import Presenter

    server = Mock()
    original = _observed(writer="server").observation
    replacement = replace(original, instance=replace(original.instance, generation="b" * 32))
    server.read.return_value = replacement
    server.command.return_value = replace(
        replacement, status=replace(original.status, stopping=True)
    )
    presenter = Presenter(
        ServiceControl(server), tray=FakeTray(), open_program=lambda _: None, quit_app=lambda: None
    )
    qtbot.addWidget(presenter.menu)
    presenter.display(present(original))

    def replace_server(box):
        presenter.display(present(replacement))
        next(button for button in box.buttons() if button.text() == "Stop server and close").click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", replace_server)
    try:
        presenter.menu.close_icon.trigger()
        qtbot.waitUntil(lambda: not presenter.pending)
        server.command.assert_not_called()
        assert not presenter._close_when_stopped
    finally:
        presenter.finish()


def test_musicbrainz_menu_works_without_a_tray_after_refresh(qtbot, tmp_path):
    from PySide6.QtCore import QTimer

    from beatneat.application.local_mirror import Adapter, Health, Mirror, Store, Target
    from beatneat.ui.tray import Presenter

    control = FakeControl()
    control.release.set()
    mirror = Mirror(
        Store(tmp_path / "copy.json", "person"), Adapter(), lambda _: Health(False, False, None)
    )
    mirror.store.save(Target("http://localhost:5100"))
    presenter = Presenter(
        control,
        tray=None,
        open_program=lambda _: None,
        quit_app=lambda: None,
        mirror=mirror,
    )
    qtbot.addWidget(presenter.window)
    try:
        presenter.start()
        qtbot.waitUntil(lambda: not presenter.pending)
        menu = presenter.menu.mirror_menu
        button = next(b for b in presenter.window.buttons if b.text() == menu.title())
        assert button.isEnabled() and button.isVisible()
        seen = []
        menu.aboutToShow.connect(lambda: seen.append("shown"))
        QTimer.singleShot(50, menu.hide)
        button.showMenu()
        assert seen == ["shown"]
        presenter.refresh()
        assert not button.isEnabled()
        qtbot.waitUntil(lambda: not presenter.pending)
        assert button.isEnabled()
    finally:
        presenter.finish()
