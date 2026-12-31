"""0.8.65 fourth verification (head 02e084302): the window's Undo before its cover is written.

The window applied a song's tags; its cover still waits (the song was being read). The read
ends and Undo is pressed before the cover's turn comes. The song must end byte for byte as it
was before the Apply, and the waiting cover must not be written into the restored file. If the
window holds the Undo back instead, it must say why, change nothing, and a later Undo must
still restore the song. Invented names only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.ui import test_verify_0865_plex_apply_probes as probes
from tests.ui.undo_support import undo_ended

from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.ui import review_apply_controller

_WAIT_MS = 60_000


def test_undo_before_the_waiting_cover_is_written_restores_the_song_and_writes_no_cover(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    window = probes._apply_with_a_cover_that_has_to_wait(
        qtbot, monkeypatch, tmp_path, "undo-before-cover"
    )
    try:
        receipt = window._last_file_receipt
        assert receipt is not None
        original = receipt.backup_path.read_bytes()
        applied = receipt.target_path.read_bytes()
        problems: list[str] = []
        monkeypatch.setattr(
            window,
            "_show_operation_failure",
            lambda title, text, **_rest: problems.append(f"{title}: {text}"),
        )
        monkeypatch.setattr(
            review_apply_controller, "confirm_write", lambda _window, _spec, **_options: True
        )
        controller = window.review_apply_controller
        job = controller.mutation_job
        store = FileTransactionEventStore(window._session_factory)

        # The read that held the cover ends; Undo is pressed before the cover's turn comes.
        window._library_processing_thread = None
        window.library_processing_controller._library_processing_current_path = None
        controller.undo_last_file_changes()
        qtbot.waitUntil(lambda: undo_ended(controller), timeout=_WAIT_MS)
        said = window.review_page.review_action_status.text()
        # The waiting cover gets its turn (or turns) now.
        qtbot.wait(4_000)
        qtbot.waitUntil(lambda: window._artwork_mutation_thread is None, timeout=_WAIT_MS)
        qtbot.waitUntil(lambda: job.thread is None, timeout=_WAIT_MS)

        if store.undo_heads(receipt.operation_id):
            # The Undo ran: the song is back, and the cover that waited was not written into it.
            assert receipt.source_path.read_bytes() == original, problems
            assert window._last_artwork_receipt is None
            qtbot.wait(4_000)
            assert receipt.source_path.read_bytes() == original
        else:
            # The Undo was held back: it said why ("A confirmed cover is waiting to be written"
            # on this head), claimed no Undo, and the song is as the Apply left it or holds its
            # cover; a later Undo restores it.
            assert said and "undone" not in said.lower(), said
            assert problems == []
            assert receipt.target_path.read_bytes() == applied or (
                window._last_artwork_receipt is not None
            )

            def free() -> bool:
                return (
                    window._blocking_job_key(
                        ignore_identification=True, ignore_cover_discovery=True
                    )
                    is None
                )

            qtbot.waitUntil(free, timeout=_WAIT_MS)
            controller.undo_last_file_changes()
            qtbot.waitUntil(lambda: undo_ended(controller), timeout=_WAIT_MS)
            assert receipt.source_path.read_bytes() == original, (
                window.review_page.review_action_status.text(),
                problems,
            )
    finally:
        window.close()
