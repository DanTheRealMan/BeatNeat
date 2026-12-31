"""The Review line describes the current queue, including when Undo overtakes a scan."""

from __future__ import annotations

from pathlib import Path
from threading import Event
from typing import Any

import pytest
from tests.ui.test_navidrome_moves import _WAIT_MS, _open
from tests.ui.test_v08xo_plex_after_writes import _apply_review

from beatneat.ui import navidrome_moves


@pytest.mark.parametrize("started", [False, True])
def test_undo_withdraws_its_waiting_move_and_ignores_a_late_result(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, started: bool
) -> None:
    seeded, window, _server = _open(qtbot, monkeypatch, tmp_path, "navidrome-move-undo")
    original = seeded.source_path.read_bytes()
    controller = window.review_apply_controller
    moves = controller.navidrome_moves
    moves._timer.setInterval(_WAIT_MS)
    entered, release = Event(), Event()
    cancelled: list[bool] = []

    def waiting(*_args: Any, **options: Any) -> dict[str, Any]:
        entered.set()
        assert release.wait(_WAIT_MS / 1000)
        cancelled.append(options["is_cancelled"]())
        return {
            "moves": [],
            "reasons": [],
            "left_count": 1,
            "message": "New tags written to 1 song. Its file wasn't moved.",
        }

    monkeypatch.setattr(navidrome_moves, "move_after_tags", waiting)
    announced: list[str] = []
    with qtbot.capture_exceptions():
        _apply_review(qtbot, window)
        assert seeded.source_path.read_bytes() != original
        try:
            if started:
                moves._start_next()
                qtbot.waitUntil(entered.is_set, timeout=_WAIT_MS)
            controller.undo_last_file_changes()
            qtbot.waitUntil(lambda: not controller._last_change.busy, timeout=_WAIT_MS)
            qtbot.waitUntil(lambda: controller.mutation_job.thread is None, timeout=_WAIT_MS)
            assert seeded.source_path.read_bytes() == original
            status = window.review_page.review_action_status
            after_undo = status.text()
            monkeypatch.setattr(
                window.shell, "announce", lambda title, *_a, **_kw: announced.append(title)
            )
            if not started:
                moves._start_next()
        finally:
            release.set()
            qtbot.waitUntil(lambda: moves.job.thread is None, timeout=_WAIT_MS)
        assert status.text() == after_undo
        assert not announced
        assert cancelled == ([True] if started else [])
    window.close()


def test_another_apply_counts_all_waiting_files_and_undo_keeps_the_earlier_one(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, window, _server = _open(qtbot, monkeypatch, tmp_path, "navidrome-move-count")
    controller = window.review_apply_controller
    moves = controller.navidrome_moves
    moves._timer.setInterval(_WAIT_MS)
    earlier = seeded.source_path.with_name("Earlier.mp3")
    moves.queue({earlier: earlier.with_name("New name.mp3")}, "earlier-operation", "leave")
    status = window.review_page.review_action_status
    with qtbot.capture_exceptions():
        _apply_review(qtbot, window)
        assert "2 files waiting for Navidrome" in status.text()
        controller.undo_last_file_changes()
        qtbot.waitUntil(lambda: not controller._last_change.busy, timeout=_WAIT_MS)
        qtbot.waitUntil(lambda: controller.mutation_job.thread is None, timeout=_WAIT_MS)
        assert "1 file waiting for Navidrome" in status.text()
        assert [item.operation_id for item in moves._waiting] == ["earlier-operation"]
    moves.shutdown()
    window.close()
