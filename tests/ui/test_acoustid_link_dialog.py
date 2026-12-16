"""Exercise desktop AcoustID approval with an in-memory service and a fake browser."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from threading import Event, get_ident
from typing import Any

import pytest
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QLabel, QPushButton, QWidget

from beatneat.ui.acoustid_link_dialog import AcoustIdLinkDialog


class _LinkService:
    def __init__(self) -> None:
        self.starts = 0
        self.closed = 0
        self.polls: list[str] = []
        self.worker_threads: list[int] = []
        self.poll_result = {"status": "approved", "message": "AcoustID account connected."}
        self.poll_entered = Event()
        self.poll_release = Event()
        self.poll_release.set()
        self.poll_finished = Event()

    def start_acoustid_link(
        self, *, is_cancelled: Callable[[], bool] | None = None
    ) -> dict[str, Any]:
        assert is_cancelled is not None and not is_cancelled()
        self.worker_threads.append(get_ident())
        self.starts += 1
        code = f"TEST-CODE-{self.starts}"
        return {
            "status": "pending",
            "code": code,
            "url": f"https://acoustid.org/link?code={code}",
            "link_id": f"link-{self.starts}",
            "seconds_left": 30,
            "poll_after": 0.05,
        }

    def poll_acoustid_link(self, link_id: str) -> dict[str, Any]:
        self.worker_threads.append(get_ident())
        self.polls.append(link_id)
        self.poll_entered.set()
        assert self.poll_release.wait(8)
        self.poll_finished.set()
        return {"link_id": link_id, **self.poll_result}

    def close_acoustid_link(self) -> None:
        self.closed += 1


@pytest.fixture
def browser(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    opened: list[str] = []

    def open_url(url: Any) -> bool:
        opened.append(url.toString())
        return True

    monkeypatch.setattr(QDesktopServices, "openUrl", open_url)
    return opened


@pytest.fixture
def link_window(qtbot: Any) -> Iterator[QWidget]:
    window = QWidget()
    qtbot.addWidget(window)
    window.show()
    yield window
    for dialog in window.findChildren(AcoustIdLinkDialog):
        dialog.close()


def _open(window: QWidget, service: _LinkService) -> AcoustIdLinkDialog:
    dialog = AcoustIdLinkDialog(window, service)
    dialog.open()
    dialog.begin()
    return dialog


def _label(dialog: AcoustIdLinkDialog, name: str) -> QLabel:
    label = dialog.findChild(QLabel, name)
    assert label is not None
    return label


def _button(dialog: AcoustIdLinkDialog, name: str) -> QPushButton:
    button = dialog.findChild(QPushButton, name)
    assert button is not None
    return button


def test_opens_approval_page_copies_code_and_polls_off_the_gui_thread(
    qtbot: Any, link_window: QWidget, monkeypatch: pytest.MonkeyPatch, browser: list[str]
) -> None:
    copied: list[str] = []

    class Clipboard:
        setText = staticmethod(copied.append)

    monkeypatch.setattr(QGuiApplication, "clipboard", Clipboard)
    service = _LinkService()
    service.poll_release.clear()
    dialog = _open(link_window, service)
    try:
        qtbot.waitUntil(service.poll_entered.is_set)
        assert browser == ["https://acoustid.org/link?code=TEST-CODE-1"]
        assert _label(dialog, "acoustidAccountLinkCode").text() == "TEST-CODE-1"
        assert _label(dialog, "acoustidAccountLinkTime").text().startswith("Code expires in 0:")
        _button(dialog, "copyAcoustidLinkCodeButton").click()
        assert copied == ["TEST-CODE-1"]
        assert all(worker != get_ident() for worker in service.worker_threads)

        with qtbot.waitSignal(dialog.approved):
            service.poll_release.set()
        assert service.polls == ["link-1"]
        assert _label(dialog, "acoustidAccountLinkCode").text() == ""
        assert _label(dialog, "acoustidAccountLinkStatus").text() == service.poll_result["message"]
        assert _button(dialog, "cancelAcoustidLinkButton").text() == "Close"
        dialog.close()
        assert service.closed == 1
    finally:
        service.poll_release.set()


def test_expiry_offers_a_new_code_in_the_same_dialog(
    qtbot: Any, link_window: QWidget, browser: list[str]
) -> None:
    service = _LinkService()
    service.poll_result = {"status": "expired", "message": "This approval code has expired."}
    dialog = _open(link_window, service)
    retry = _button(dialog, "retryAcoustidLinkButton")
    qtbot.waitUntil(retry.isVisible)
    assert retry.text() == "Get a new code"
    assert not _button(dialog, "copyAcoustidLinkCodeButton").isVisible()
    assert _label(dialog, "acoustidAccountLinkStatus").text() == service.poll_result["message"]
    retry.click()
    qtbot.waitUntil(lambda: len(browser) == 2)
    assert browser[1].endswith("code=TEST-CODE-2")
    assert service.starts == 2
    assert service.closed == 0
    _button(dialog, "cancelAcoustidLinkButton").click()
    assert service.closed == 1


def test_cancel_drops_a_late_approval(qtbot: Any, link_window: QWidget, browser: list[str]) -> None:
    service = _LinkService()
    service.poll_release.clear()
    dialog = _open(link_window, service)
    approvals: list[bool] = []
    dialog.approved.connect(lambda: approvals.append(True))
    try:
        qtbot.waitUntil(service.poll_entered.is_set)
        with qtbot.waitSignal(dialog.finished):
            _button(dialog, "cancelAcoustidLinkButton").click()
        assert service.closed == 1
        assert not service.poll_finished.is_set()
    finally:
        service.poll_release.set()
    qtbot.waitUntil(service.poll_finished.is_set)
    assert approvals == []
    assert len(browser) == 1


def test_unexpected_exception_and_untrusted_url_stay_out_of_the_dialog(
    qtbot: Any, link_window: QWidget, browser: list[str]
) -> None:
    class FailingService(_LinkService):
        def start_acoustid_link(self, **kwargs: Any) -> dict[str, Any]:
            result = super().start_acoustid_link(**kwargs)
            if self.starts == 1:
                raise RuntimeError("synthetic exception payload")
            return {**result, "url": "https://example.invalid/link"}

    dialog = _open(link_window, FailingService())
    status = _label(dialog, "acoustidAccountLinkStatus")
    retry = _button(dialog, "retryAcoustidLinkButton")
    qtbot.waitUntil(retry.isVisible)
    assert status.text() == "Could not connect to AcoustID. Try again."
    retry.click()
    qtbot.waitUntil(retry.isVisible)
    assert status.text() == "Could not connect to AcoustID. Try again."
    assert _label(dialog, "acoustidAccountLinkUrl").text() == ""
    assert browser == []


@pytest.mark.parametrize(
    "address",
    [
        "https://acoustid.org/link?code=OTHER",
        "https://acoustid.org/link?code=TEST-CODE-1&next=another",
        "https://acoustid.org/other",
    ],
)
def test_only_the_approval_url_for_this_code_may_open(
    link_window: QWidget, browser: list[str], address: str
) -> None:
    service = _LinkService()
    dialog = AcoustIdLinkDialog(link_window, service)
    dialog._result(
        "start", {**service.start_acoustid_link(is_cancelled=lambda: False), "url": address}
    )
    assert browser == []
    assert _label(dialog, "acoustidAccountLinkUrl").text() == ""


def test_ignore_a_late_approval_for_an_earlier_code(
    link_window: QWidget, browser: list[str]
) -> None:
    service = _LinkService()
    dialog = AcoustIdLinkDialog(link_window, service)
    approvals: list[bool] = []
    dialog.approved.connect(lambda: approvals.append(True))
    dialog._result("start", service.start_acoustid_link(is_cancelled=lambda: False))
    dialog._result("poll", {"link_id": "earlier", "status": "approved"})
    assert approvals == []
    assert _label(dialog, "acoustidAccountLinkCode").text() == "TEST-CODE-1"
