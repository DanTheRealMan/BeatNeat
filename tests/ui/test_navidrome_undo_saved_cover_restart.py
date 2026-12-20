"""Restarting must preserve Undo of tags whose saved cover still needs undoing."""

from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_navidrome_moves import _WAIT_MS
from tests.ui.test_navidrome_moves import _with_navidrome as _desktop_server
from tests.ui.test_v08x_activity_workspace import _open_activity
from tests.ui.test_v08xo_plex_after_writes import _accept, _window
from tests.unit.automation.test_move_after_tags import _music, _with_navidrome
from tests.unit.automation.test_v0861_repair_on_apply import _second_track
from tests.unit.automation.test_v0865_saved_cover_server_writes import (
    _apply,
    _approve_with_cover,
)
from tests.unit.automation.test_v0865_saved_cover_server_writes import (
    seeded as seeded,
)
from tests.unit.automation.test_v0865_saved_cover_server_writes import (
    service as service,
)

from beatneat.automation.service import AutomationService
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import _load_restart_safe_undo


@pytest.mark.parametrize("bulk", [False, True])
def test_apply_stays_available_while_its_saved_cover_awaits_undo(
    service: AutomationService, seeded: Any, monkeypatch: pytest.MonkeyPatch, bulk: bool
) -> None:
    _approve_with_cover(service, seeded)
    paths = {seeded.source_path: seeded.candidate_id}
    if bulk:
        second, candidate = _second_track(service, seeded, "Second.mp3", "Second Title")
        paths[second] = candidate
    server = _with_navidrome(service, _music(service))
    before = {path: path.read_bytes() for path in paths}
    if bulk:
        selections = [
            {"path": str(path), "candidate_id": candidate} for path, candidate in paths.items()
        ]
        preview = service.preview_bulk_review_apply(selections)
        applied = service.execute_bulk_review_apply(
            selections, confirmation_id=preview["confirmation_id"]
        )
    else:
        applied = _apply(service, seeded)
    assert len(applied["saved_covers"]["embedded"]) == 1
    assert len(applied["navidrome_moves"]["moves"]) == len(paths)
    assert service.media_server_operations.navidrome.scan_now()["status"] == "proven"
    operation = "review.bulk_undo" if bulk else "review.undo"
    arguments = {"operation_id": applied["operation_id"]}
    initial = _load_restart_safe_undo(service.session_factory)
    initial_receipt = initial.bulk_receipt if bulk else initial.file_receipt
    assert initial_receipt is not None and initial_receipt.operation_id == applied["operation_id"]
    original = service.undo_filename_rename

    def disconnect(*args: Any, **kwargs: Any) -> object:
        result = original(*args, **kwargs)
        server.away = True
        return result

    monkeypatch.setattr(service, "undo_filename_rename", disconnect)
    with pytest.raises(ValueError, match="Undo the rest when Navidrome answers"):
        service.invoke(operation, arguments)
    assert all(path.read_bytes() != data for path, data in before.items())

    with closing(AutomationService.open(seeded.app_paths)) as resumed:
        same = _with_navidrome(resumed, server.music)
        same.songs, same.scans, same.now = server.songs, server.scans, server.now
        cover_id = applied["saved_covers"]["embedded"][0]["operation_id"]
        store = ArtworkTransactionEventStore(resumed.session_factory)
        event = store.committed_apply(cover_id)
        assert event is not None
        for path in (seeded.source_path, Path(event.payload["backup_path"])):
            # Even a same-length substitution invalidates the entire Undo.
            original_bytes = path.read_bytes()
            changed = original_bytes[:-1] + bytes([original_bytes[-1] ^ 1])
            path.write_bytes(changed)
            stale = _load_restart_safe_undo(resumed.session_factory)
            assert (stale.bulk_receipt if bulk else stale.file_receipt) is None
            assert path.read_bytes() == changed and not store.undo_heads(cover_id)
            path.write_bytes(original_bytes)
        restored = _load_restart_safe_undo(resumed.session_factory)
        receipt = restored.bulk_receipt if bulk else restored.file_receipt
        # The exact operation still works through the service after this restart.
        resumed.invoke(operation, arguments)
        assert {path: path.read_bytes() for path in paths} == before
        assert receipt is not None and receipt.operation_id == applied["operation_id"]


def test_activity_undo_of_a_moved_batch_also_restores_the_cover(
    qtbot: Any, service: AutomationService, seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _approve_with_cover(service, seeded)
    second, candidate = _second_track(service, seeded, "Second.mp3", "Second Title")
    selections = [
        {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
        {"path": str(second), "candidate_id": candidate},
    ]
    before = {path: path.read_bytes() for path in (seeded.source_path, second)}
    original = _with_navidrome(service, _music(service))
    preview = service.preview_bulk_review_apply(selections)
    applied = service.execute_bulk_review_apply(
        selections, confirmation_id=preview["confirmation_id"]
    )
    assert len(applied["saved_covers"]["embedded"]) == 1
    assert len(applied["navidrome_moves"]["moves"]) == 2
    server = _desktop_server(monkeypatch, original.music)
    server.songs, server.scans, server.now = original.songs, original.scans, original.now
    _accept(monkeypatch)
    factory = create_session_factory(create_database(seeded.app_paths.database_path))
    window = _window(qtbot, seeded, factory)
    problems: list[str] = []
    monkeypatch.setattr(
        window,
        "_show_operation_failure",
        lambda title, message, **_kwargs: problems.append(f"{title}: {message}"),
    )
    try:
        _open_activity(window)
        workspace = window.activity_workspace
        entry = next(e for e in workspace.entries if applied["operation_id"] in e.operation_ids)
        button = workspace.row(entry.key).action_button
        assert button is not None and button.objectName() == "activityUndoButton"
        receipt = window._last_bulk_file_receipt
        assert receipt is not None
        moved = [Path(change["target"]) for change in applied["navidrome_moves"]["moves"]]
        written = [path.read_bytes() for path in moved]
        with qtbot.capture_exceptions():
            window.review_apply_controller._undo_bulk_receipt(
                replace(receipt, member_receipts=receipt.member_receipts[::-1])
            )
            qtbot.waitUntil(
                lambda: window.review_apply_controller.mutation_job.thread is None,
                timeout=_WAIT_MS,
            )
        assert len(problems) == 1 and "does not match" in problems[0]
        assert [path.read_bytes() for path in moved] == written
        problems.clear()
        _open_activity(window)
        button = workspace.row(entry.key).action_button
        assert button is not None
        with qtbot.capture_exceptions():
            button.click()
            qtbot.waitUntil(
                lambda: window.review_apply_controller.mutation_job.thread is None,
                timeout=_WAIT_MS,
            )
        assert problems == []
        assert {path: path.read_bytes() for path in before} == before
        assert window._last_artwork_receipt is None
    finally:
        window.close()
