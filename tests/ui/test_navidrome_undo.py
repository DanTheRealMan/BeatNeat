"""A fresh, explicit choice in the Undo confirmation for an unreachable Navidrome."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from tests.ui.test_navidrome_moves import _WAIT_MS, _open
from tests.ui.test_v08xo_plex_after_writes import _apply_review

from beatneat.application.metadata_mutation import receipt_from_event
from beatneat.automation.service import AutomationService
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.ui import review_apply_controller
from beatneat.ui.write_confirmation import WriteConfirmationSpec


def test_undo_of_a_genre_does_not_offer_a_plays_warning(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, window, _server = _open(qtbot, monkeypatch, tmp_path, "navidrome-genre-undo")
    with closing(window._create_ui_automation_service()) as service:
        service.update_settings({"tag_editor_enabled": True})
        path = seeded.source_path
        track = {
            "inventory_id": service.get_inventory(path)["id"],
            "path": str(path),
            "actions": [{"action": "set", "field": "genre", "value": "Jazz"}],
        }
        preview = service.invoke("library.tags.preview", {"tracks": [track]})
        written = service.invoke(
            "library.tags.apply", {"confirmation_id": preview["confirmation_id"]}
        )
        store = FileTransactionEventStore(service.session_factory)
        receipt = receipt_from_event(store.load_transaction(written["operation_id"])[-1])
    choices: list[str] = []

    def decline(_window: object, spec: object, **_kwargs: Any) -> bool:
        choices.append(getattr(spec, "optional_choice", ""))
        return False

    monkeypatch.setattr(review_apply_controller, "confirm_write", decline)
    window.review_apply_controller._undo_file_receipt(receipt)
    assert choices == [""]
    window.close()


def test_undo_offers_the_plays_choice_again_after_a_refusal(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, window, server = _open(qtbot, monkeypatch, tmp_path, "navidrome-window-undo")
    controller = window.review_apply_controller
    before = seeded.source_path.read_bytes()
    with qtbot.capture_exceptions():
        _apply_review(qtbot, window)
        qtbot.waitUntil(lambda: not seeded.source_path.exists(), timeout=_WAIT_MS)
        qtbot.waitUntil(lambda: controller.navidrome_moves.job.thread is None, timeout=_WAIT_MS)

    server.away = True
    asked: list[str] = []

    def confirm(_window: object, spec: WriteConfirmationSpec, **kwargs: Any) -> bool:
        assert "Navidrome" in spec.optional_choice and "plays" in spec.optional_choice
        asked.append(spec.optional_choice)
        kwargs["on_choice"](len(asked) == 2)
        return True

    monkeypatch.setattr(review_apply_controller, "confirm_write", confirm)
    with qtbot.capture_exceptions():
        controller.undo_last_file_changes()
        qtbot.waitUntil(lambda: not controller._last_change.busy, timeout=_WAIT_MS)
        qtbot.waitUntil(lambda: controller.mutation_job.thread is None, timeout=_WAIT_MS)
        assert not seeded.source_path.exists()
        assert "Navidrome" in window.review_page.review_action_status.text()
        controller.undo_last_file_changes()
        qtbot.waitUntil(lambda: not controller._last_change.busy, timeout=_WAIT_MS)
        qtbot.waitUntil(lambda: controller.mutation_job.thread is None, timeout=_WAIT_MS)
    assert len(asked) == 2 and seeded.source_path.read_bytes() == before
    window.close()


def test_stop_while_undo_waits_for_the_first_scan_keeps_the_move(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, window, _server = _open(qtbot, monkeypatch, tmp_path, "navidrome-undo-stop")
    controller = window.review_apply_controller
    with qtbot.capture_exceptions():
        _apply_review(qtbot, window)
        qtbot.waitUntil(lambda: not seeded.source_path.exists(), timeout=_WAIT_MS)
        qtbot.waitUntil(lambda: controller.navidrome_moves.job.thread is None, timeout=_WAIT_MS)
    original = AutomationService.require_moves_read_by_navidrome
    entered, release = Event(), Event()

    def wait(self: AutomationService, paths: Any, **kwargs: Any) -> None:
        if kwargs.get("before_undo"):
            kwargs["progress"](0, 1, "Waiting for Navidrome to read the move for 1 song.")
            entered.set()
            assert release.wait(_WAIT_MS / 1000)
        original(self, paths, **kwargs)

    monkeypatch.setattr(AutomationService, "require_moves_read_by_navidrome", wait)
    line = window.review_page.review_progress
    with qtbot.capture_exceptions():
        controller.undo_last_file_changes()
        try:
            qtbot.waitUntil(
                lambda: entered.is_set() and "Waiting for Navidrome" in line.step_text(),
                timeout=_WAIT_MS,
            )
            offered = not line.cancel_button.isHidden() and line.cancel_button.isEnabled()
            line.stop_requested.emit()
        finally:
            release.set()
            qtbot.waitUntil(lambda: controller.mutation_job.thread is None, timeout=_WAIT_MS)
    assert offered and not seeded.source_path.exists()
    assert "Undo cancelled" in window.review_page.review_action_status.text()
    assert window._last_file_receipt is not None
    window.close()
