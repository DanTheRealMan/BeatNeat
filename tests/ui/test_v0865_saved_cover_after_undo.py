"""0.8.65: what the desktop says about a saved cover once its Apply is undone.

The cover stays saved for the song and nothing writes it; it is used only if a new approval
chooses it. Review's row, the cover's status line and Activity's message say so, also for a
confirmed cover that was still waiting. Invented names only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_main_window import _ONE_PIXEL_PNG
from tests.ui.test_v0865_review_saved_covers import _embedded, _row_of, _select, _state, _window
from tests.ui.test_v0865_verify_approvals_probes import _an_owed_cover
from tests.ui.test_verify_0865_plex_apply_probes import _apply_with_a_cover_that_has_to_wait

from beatneat.application.saved_cover_writes import owed_saved_covers
from beatneat.application.saved_covers import kept_after_undo_sentence
from beatneat.audio.media import read_media_embedded_front_cover


def _undo(window: Any, operation_id: str) -> dict[str, Any]:
    service = window._create_ui_automation_service()
    try:
        return dict(service.invoke("review.undo", {"operation_id": operation_id}))
    finally:
        service.close()


def test_the_row_and_the_status_line_say_the_cover_is_kept(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, target = _an_owed_cover(qtbot, monkeypatch, tmp_path)
    with session_factory() as session:
        (owed,) = owed_saved_covers(session)
    window = _window(qtbot, session_factory, tmp_path)
    assert _state(window, target) == "Applied · Cover waiting"

    undone = _undo(window, str(owed.apply_operation_id))
    song = tmp_path / "library" / "one.mp3"  # back under the name it had before the Apply
    assert song.is_file() and not target.exists()
    window.review_queue_controller.reload_review_queue(changed_paths=(song, target))

    qtbot.waitUntil(
        lambda: (
            window.review_page.review_model.rowCount() == 1
            and window.review_page.review_model.item(0, 0).text() == song.name
        ),
        timeout=10_000,
    )
    row = window.review_queue_controller.review_item_at_row(_row_of(window, song))
    assert row.apply_undone and row.undone_at is not None
    undone_at = f"{row.undone_at.astimezone():%H:%M}"
    assert _state(window, song) == f"Undone at {undone_at} · Cover kept"
    _select(window, (_row_of(window, song),))
    status = window.review_page.cover_art_metadata_status
    qtbot.waitUntil(lambda: status.text() == kept_after_undo_sentence(), timeout=10_000)
    assert window.review_selection.artwork_candidate is None
    assert not row.saved_cover
    assert _embedded(song) != _ONE_PIXEL_PNG

    announced: list[tuple[str, str]] = []
    monkeypatch.setattr(
        window.shell, "announce", lambda title, detail, **_rest: announced.append((title, detail))
    )
    window.activity_controller._on_tool_undone("review.undo", undone)
    assert announced[0][1].endswith(kept_after_undo_sentence())


def test_a_confirmed_cover_whose_apply_was_undone_while_it_waited_is_not_a_failure(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    window = _apply_with_a_cover_that_has_to_wait(qtbot, monkeypatch, tmp_path, "cover-undone")
    receipt = window._last_file_receipt
    assert receipt is not None
    problems: list[str] = []
    monkeypatch.setattr(
        window, "_show_operation_warning", lambda title, text: problems.append(f"{title}: {text}")
    )
    _undo(window, receipt.operation_id)
    before = receipt.source_path.read_bytes()

    window._library_processing_thread = None
    window.library_processing_controller._library_processing_current_path = None

    status = window.review_page.cover_art_metadata_status
    words = f"This Apply was undone, so its cover was not written. {kept_after_undo_sentence()}"
    try:
        qtbot.waitUntil(lambda: status.text() == words, timeout=30_000)
        assert problems == []
        assert receipt.source_path.read_bytes() == before
        cover = read_media_embedded_front_cover(receipt.source_path)
        assert cover is None or cover.data != (tmp_path / "Cover.png").read_bytes()
    finally:
        window.close()
