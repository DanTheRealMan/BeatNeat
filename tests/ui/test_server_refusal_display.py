"""Only an advisory from the user's own failed server can replace the fallback text."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QWidget
from tests.ui.test_t1088_tray import FakeTray
from tests.unit.automation.test_server_library_refusal import (
    PORT,
    refused,  # noqa: F401
    status_control,
)
from tests.unit.db.test_newer_library import NOTICE

from beatneat.automation import desktop_server
from beatneat.automation.browser_review import broker
from beatneat.config import UserSettings
from beatneat.ui import tray, tray_panel
from beatneat.ui.browser_review_launch import UNAVAILABLE, BrowserReviewLauncher


def test_status_icon_menu_tooltip_and_panel_keep_the_full_explanation(
    refused,  # noqa: F811
    qtbot,
    monkeypatch,
):
    control = status_control(monkeypatch)
    icon = FakeTray()
    presenter = tray.Presenter(control, tray=icon, open_program=pytest.fail, quit_app=lambda: None)
    try:
        view = control.refresh()
        presenter.display(view)
        assert NOTICE in tray.lines(view)
        wrapped = tray.lines(view, split_progress=True)[1:]
        assert len(wrapped) > 1 and " ".join(wrapped) == NOTICE
        assert icon.tips[-1] == NOTICE
        assert icon.notes == [("BeatNeat", NOTICE)]
        assert NOTICE in tray_panel._details(view)
        panel = tray_panel.TrayPanel(icon.menu)
        qtbot.addWidget(panel)
        panel.open_at(QRect(700, 540, 24, 24))
        qtbot.waitExposed(panel)
        assert panel.summary.text() == NOTICE
        assert panel.summary.height() >= panel.summary.heightForWidth(panel.summary.width())
        panel.close()
        assert not icon.menu.review.isVisible()
        assert icon.menu.start.isVisible()
        assert NOTICE not in tray.lines(status_control(monkeypatch, PORT + 1).refresh())
    finally:
        presenter.close()
        presenter.finish()


def test_browser_review_launcher_explains_refusal_without_echoing_server_errors(
    refused,  # noqa: F811
    qtbot,
    monkeypatch,
):
    parent = QWidget()
    qtbot.addWidget(parent)
    messages = []
    launcher = BrowserReviewLauncher(parent, UserSettings, messages.append, open_url=pytest.fail)
    published = SimpleNamespace(endpoint=("127.0.0.1", PORT), access="test-key")
    monkeypatch.setattr(desktop_server, "read_publication", lambda _: published)

    def disconnected(*_args, **_kwargs):
        raise desktop_server.DesktopServerDisconnected("private address")

    monkeypatch.setattr(broker, "launch_from", disconnected)
    assert launcher.open_review()
    qtbot.waitUntil(lambda: not launcher.busy)
    assert messages[-1].detail == NOTICE
    published.endpoint = ("127.0.0.1", PORT + 1)
    assert launcher.open_review()
    qtbot.waitUntil(lambda: not launcher.busy)
    assert messages[-1].detail == UNAVAILABLE
