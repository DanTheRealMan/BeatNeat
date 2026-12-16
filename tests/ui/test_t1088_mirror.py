"""The local copy needs one explicit grant. Session traffic never polls a manager."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

from beatneat.application.local_mirror import Adapter, Health, Mirror, Store, Target
from beatneat.application.service_control import View
from beatneat.ui.local_mirror import MirrorDialog
from beatneat.ui.tray import Presenter


def _copy(tmp_path: Path):
    events = []
    target = Target("http://localhost:5100", "wsl", "Ubuntu", ("mb.service",))
    store = Store(tmp_path / "target", "alice")

    def helper(tool, args, timeout):
        assert tool == "wsl"
        events.append(args[4])
        return ""

    adapter = Adapter(helper, lambda name: "old-id")
    mirror = Mirror(store, adapter, lambda _: Health(False, False, None))
    return mirror, target, events


def test_no_grant_without_positive_confirmation_and_can_forget(qtbot: Any, tmp_path: Path) -> None:
    mirror, target, events = _copy(tmp_path)
    mirror.store.save(target)
    dialog = MirrorDialog(None, mirror)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.mode.currentData() == "wsl" and not dialog.allow.isChecked()
    dialog.allow.click()
    with patch.object(dialog, "confirm", return_value=False) as refused:
        dialog.save.click()
        qtbot.waitUntil(lambda: refused.called)
        assert not mirror.store.read().allowed
    with patch.object(dialog, "confirm", return_value=True):
        dialog.save.click()
        qtbot.waitUntil(lambda: not dialog.isVisible())
    assert mirror.store.read().allowed and not events
    again = MirrorDialog(None, mirror)
    qtbot.addWidget(again)
    again.show()
    again.forget.click()
    qtbot.waitUntil(lambda: not again.isVisible())
    assert mirror.store.read().target == target and not mirror.store.read().allowed
    assert not events


def test_address_only_cannot_request_control(qtbot: Any, tmp_path: Path) -> None:
    mirror, _, events = _copy(tmp_path)
    dialog = MirrorDialog(None, mirror, url="http://localhost:5100")
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.mode.currentData() == "address" and not dialog.allow.isEnabled()
    dialog.save.click()
    qtbot.waitUntil(lambda: not dialog.isVisible())
    assert mirror.store.read().target == Target("http://localhost:5100") and not events


def test_start_before_server_and_stop_after_proven_exit(qtbot: Any, tmp_path: Path) -> None:
    mirror, target, events = _copy(tmp_path)
    mirror.store.save(target, mirror.adapter.identify(target))

    class Control:
        state = "stopped"

        def refresh(self):
            return View(self.state)

        def perform(self, action, view):
            events.append(f"server-{action}")
            self.state = "starting" if action == "start" else "stopping"
            return View(self.state)

    control = Control()
    presenter = Presenter(
        control, tray=None, open_program=lambda _: None, quit_app=lambda: None, mirror=mirror
    )
    qtbot.addWidget(presenter.window)
    try:
        presenter.start(start_server=True)
        qtbot.waitUntil(lambda: not presenter.pending)
        assert events == ["start", "server-start"]
        presenter.dispatch("stop", View("ready"))
        qtbot.waitUntil(lambda: not presenter.pending)
        assert events[-1] == "server-stop"
        control.state = "unreachable"
        presenter.refresh()
        qtbot.waitUntil(lambda: not presenter.pending)
        assert "stop" not in events
        control.state = "stopped"
        presenter.refresh()
        qtbot.waitUntil(lambda: not presenter.pending)
        assert events == ["start", "server-start", "server-stop", "stop"]
        presenter.refresh()
        qtbot.waitUntil(lambda: not presenter.pending)
        assert events.count("stop") == 1
    finally:
        presenter.close()


def test_forget_between_stop_and_exit_never_stops_a_different_copy(tmp_path: Path) -> None:
    mirror, target, events = _copy(tmp_path)
    mirror.store.save(target, mirror.adapter.identify(target))
    mirror.refresh()
    mirror.stopping()
    mirror.store.forget()
    mirror.follow("stopped")
    assert events == []


def test_server_hint_waits_for_the_mirror_dialog(qtbot: Any, tmp_path: Path) -> None:
    mirror, _, _ = _copy(tmp_path)

    class Control:
        def refresh(self):
            return View("ready")

    presenter = Presenter(
        Control(), tray=None, open_program=lambda _: None, quit_app=lambda: None, mirror=mirror
    )
    qtbot.addWidget(presenter.window)

    def configure(*_args):
        presenter.refresh()
        assert not presenter.pending
        return True

    try:
        with patch("beatneat.ui.local_mirror.configure", configure):
            presenter.dispatch("mirror-config", View("ready"))
        qtbot.waitUntil(lambda: not presenter.pending)
        assert presenter.view.state == "ready"
    finally:
        presenter.finish()
