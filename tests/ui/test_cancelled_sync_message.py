"""A late success after Cancel must not announce a verified sync."""

from threading import Event

from pytest import MonkeyPatch
from pytestqt.qtbot import QtBot
from tests.ui import test_v099d_plex_sync

from beatneat.ui.tool_steps import PAGE_DONE

sync_window = test_v099d_plex_sync.opened


def test_cancel_while_the_last_plex_request_is_out(
    sync_window, qtbot: QtBot, monkeypatch: MonkeyPatch
):
    opened = sync_window
    sent, release = Event(), Event()
    send = opened.plex.execute_plex_sync
    notices: list[str] = []

    def slow_answer(*args, **kwargs):
        answer = send(*args, **kwargs)
        sent.set()
        release.wait(8)
        return answer

    monkeypatch.setattr(opened.plex, "execute_plex_sync", slow_answer)
    monkeypatch.setattr(opened.window.shell, "offer_duplicate_plex_refresh", notices.append)
    try:
        opened.page.apply_button.click()
        qtbot.waitUntil(sent.is_set)
        assert opened.controller.sync_job.cancel()
    finally:
        release.set()
    opened.ended()
    assert len(opened.plex.sent) == 1
    assert not notices
    assert "cancel" in opened.page.outcome.message_label.text().lower()
    assert opened.page.steps.current != PAGE_DONE
