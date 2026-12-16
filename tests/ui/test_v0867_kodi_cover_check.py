"""A Kodi cover check can be cancelled where it was started."""

from __future__ import annotations

from pathlib import Path
from threading import Event
from typing import Any

import pytest
from pytestqt.qtbot import QtBot
from tests.ui.test_kodi_album_cover_tool import DEVICE, _item, _tool
from tests.ui.test_kodi_settings_ui import _window

from beatneat.ui import kodi_settings, tool_run


class _Checking:
    def __init__(self) -> None:
        self.resume = Event()
        self.cancelled = False

    def check_kodi_album_covers(self, device: str, *, progress, is_cancelled) -> dict[str, Any]:
        assert device == DEVICE["device"]
        progress(1, 3, "Checking folders")
        assert self.resume.wait(15)
        self.cancelled = is_cancelled()
        return {"items": [_item(1)], "count": 1, "total": 3, "cancelled": self.cancelled}


def test_tools_shows_folder_counts_and_cancels_before_the_next_folder(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _Checking()
    monkeypatch.setattr(tool_run, "ask_cancel", lambda *_: True)
    page = tool_run.ToolRunPage(lambda: service)
    qtbot.addWidget(page)
    page.open_tool(_tool(), last_audit=None)
    page.set_filter_values(DEVICE)
    page.show()
    page.audit()
    try:
        qtbot.waitUntil(lambda: "1 of 3" in page.progress_label.text() or not page.busy)
        assert page.cancel_button.isVisible()
        assert "1 of 3" in page.progress_label.text()
        page.cancel_button.click()
    finally:
        service.resume.set()
        qtbot.waitUntil(lambda: not page.busy and not page.filling)
    assert service.cancelled
    assert "Cancelled" in page.note_label.text() and "1 of 3" in page.note_label.text()
    assert len(page.rows) == 1 and not page.checked_rows()
    page.shutdown()


def test_settings_can_cancel_a_cover_check_without_changing_devices(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _Checking()
    window = _window(qtbot, tmp_path)
    group = window.settings_controls.media_server_settings
    controls = group.kodi
    group.kodi_devices.add_button.click()
    group.kodi_devices.name.setText("Den")
    monkeypatch.setattr(controls, "_ready", lambda: service)
    controls.cover_check.click()
    try:
        qtbot.waitUntil(lambda: "1 of 3" in controls.status.text() or not controls._runner.busy)
        assert "1 of 3" in controls.status.text()
        assert "Cancel" in controls.cover_check.accessibleName()
        monkeypatch.setattr(kodi_settings, "ask_cancel", lambda *_: False)
        controls.cover_check.click()
        assert controls.cover_check.isEnabled() and controls._runner.busy
        monkeypatch.setattr(kodi_settings, "ask_cancel", lambda *_: True)
        controls.cover_check.click()
        assert not controls.cover_check.isEnabled()
    finally:
        service.resume.set()
        qtbot.waitUntil(lambda: not controls._runner.busy)
    assert service.cancelled
    assert "Cancelled" in controls.status.text()
    assert controls.cover_check.isEnabled() and controls.cover_check.text() == "Check saved covers"
