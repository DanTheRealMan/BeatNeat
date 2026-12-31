"""The connected desktop explains which writer applies the confirmed changes."""

from __future__ import annotations

from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot
from tests.ui.test_v0828x_read_only_review import _FakeLease, _read_only_sandbox, _window

from beatneat.automation.desktop_server import DesktopServerUnavailable


def test_apply_explains_the_connected_writer_and_resets_on_disconnect(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _factory = _window(qtbot, tmp_path, _FakeLease(held=False), count=2)
    page = window.review_page
    bar = window.review_workspace.apply_bar
    home = window.shell.home_cards
    selection = window.review_selection_controller
    lease = window.writer_lease_controller
    page.review_table.selectAll()
    qtbot.waitUntil(lambda: not selection.selection_pending, timeout=15000)
    # The counters stand in for an approved pair. This test never invokes a write.
    monkeypatch.setattr(selection, "approved_count", lambda spans: spans.count)
    monkeypatch.setattr(window.review_queue_controller, "_review_pending_counts", {"approved": 2})

    def hints() -> tuple[str, ...]:
        selection.update_file_write_actions()
        hold, note = home.apply_state()
        assert not hold
        buttons = (bar.apply_button, page.apply_file_changes_button, page.bulk_apply_button)
        assert all(button.isEnabled() for button in buttons)
        return (bar.detail_label.text(), note, *(button.toolTip() for button in buttons))

    disconnected = hints()
    assert all("keep reading" in text and "Take over writing" not in text for text in disconnected)
    monkeypatch.setattr(lease, "tool_server_connected", lambda: True)
    assert all("The background server applies the changes you confirm." in text for text in hints())
    update = "Update the background server to use this Review action."
    monkeypatch.setattr(lease, "review_request_blocker", lambda: update)
    assert all(update in text for text in hints())
    monkeypatch.setattr(lease, "tool_server_connected", lambda: False)
    assert hints() == disconnected
    monkeypatch.setattr(lease, "review_read_only_hint", lambda _verb: "")
    # Local writing still needs its recovery folder after the writer hands over.
    selection.update_file_write_actions()
    assert "recovery folder" in bar.detail_label.text()
    assert not bar.apply_button.isEnabled()
    window._user_settings = window._user_settings.model_copy(
        update={"backup_directory": str(tmp_path / "Recovery")}
    )
    assert all("background server" not in text and "Take over" not in text for text in hints())
    window.close()


def test_a_local_writer_that_goes_offline_reports_the_failed_preview(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _read_only_sandbox(qtbot, tmp_path, "offline", approve_first=True) as sandbox:
        window = sandbox.window
        content = sandbox.source.read_bytes()
        calls: list[object] = []

        def unreachable(*, expected_holder: object) -> None:
            calls.append(expected_holder)
            raise DesktopServerUnavailable("The background server is offline.")

        monkeypatch.setattr(window.writer_lease_controller, "connect_tool_server", unreachable)
        for count, action in enumerate(
            (
                window.review_apply_controller.apply_review_selection,
                window.review_queue_controller.apply_approved_from_bar,
                window.review_approvals_controller.approve_all_proposals,
            ),
            start=1,
        ):
            action()
            # The bar defers its single-row click until the exact selection is shown.
            qtbot.waitUntil(
                lambda n=count: len(calls) >= n and not window.review_apply_controller.busy(),
                timeout=15000,
            )
            assert len(calls) == count and calls[-1] is not None
            assert "server is offline" in window.review_page.review_action_status.text()
            assert "Running on" not in window.review_page.review_action_status.text()
            assert window.review_apply_controller.preflight_job.thread is None
            assert sandbox.source.read_bytes() == content
