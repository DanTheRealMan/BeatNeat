"""0.8.65 verification of the approvals and saved-covers fixes (head ae657d6de): desktop probes.

The automation server holds writing and the desktop's Review is
read-only. These probes look at what that desktop does with the two choices (Approve as
is) and with a cover still owed when it starts. The server here is the part's own stand-in
(``test_v0865_saved_cover_server_desktop._server``). Invented names only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QPushButton
from sqlalchemy import event
from tests.ui.test_main_window import _ONE_PIXEL_PNG
from tests.ui.test_v0865_review_approve_as_is import _library as _as_is_library
from tests.ui.test_v0865_review_approve_as_is import _window as _as_is_window
from tests.ui.test_v0865_review_saved_covers import (
    _choose_cover,
    _embedded,
    _library,
    _select,
    _state,
    _window,
)
from tests.ui.test_v0865_saved_cover_server_desktop import _server

from beatneat.db.models import InventoryRecordModel
from beatneat.db.writer_lease import WriterLeaseUnavailableError

_WRITES = ("INSERT", "UPDATE", "DELETE", "REPLACE")


def test_a_read_only_desktop_approves_a_song_as_is_through_the_server(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Approve works with nothing to change, and the song leaves Review
    as Up to date. When the server holds writing, the click must do that
    too, not answer "Take over writing"."""

    session_factory, _song, record_id = _as_is_library(tmp_path)
    window = _as_is_window(qtbot, session_factory, tmp_path)
    _server(monkeypatch, window, session_factory, tmp_path)
    window.review_selection_controller.update_review_decision_actions()
    approve = window.findChild(QPushButton, "approveProposalButton")
    assert approve.isEnabled() and approve.text() == "Approve as is"

    approve.click()

    status = window.review_page.review_action_status
    assert "Take over writing" not in status.text() + status.toolTip()
    qtbot.waitUntil(lambda: window.review_page.review_model.rowCount() == 0, timeout=10_000)
    with session_factory() as session:
        inventory = session.get(InventoryRecordModel, record_id)
        assert inventory is not None and inventory.review_state == "not_ready"


def _an_owed_cover(qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[Any, Path]:
    """One song whose approved tags the server applied with embedding off: its cover is owed."""

    session_factory, (song,) = _library(tmp_path, ("one",), same_tags=False)
    window = _window(qtbot, session_factory, tmp_path)
    writer = _server(monkeypatch, window, session_factory, tmp_path)
    _select(window, (0,))
    _choose_cover(window)
    window.findChild(QPushButton, "approveProposalButton").click()
    qtbot.waitUntil(lambda: _state(window, song) == "Approved · Cover", timeout=10_000)
    candidate_id = writer.calls[0][1]["candidate_id"]
    service = writer.service
    service.update_settings({"backup_directory": str(tmp_path / "backups"), "embed_artwork": False})
    preview = service.preview_review_apply(song, candidate_id)
    applied = service.execute_review_apply(
        song,
        candidate_id,
        confirmation_id=str(preview["confirmation_id"]),
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
    )
    assert applied["saved_covers"]["status"] == "embedding_off"
    service.update_settings({"embed_artwork": True})
    window.close()
    return session_factory, Path(applied["target_path"])


def _watch_catch_up(monkeypatch: pytest.MonkeyPatch, window: Any) -> list[object]:
    """Note when the window's start-up read of the owed covers arrives (before its first look)."""

    controller = window.artwork_apply_controller
    arrived: list[object] = []
    original = controller._owed_saved_covers_read

    def read(*arguments: object) -> None:
        # Whatever the read hands over (its last argument is what it found).
        arrived.append(arguments[-1])
        original(*arguments)

    monkeypatch.setattr(controller, "_owed_saved_covers_read", read)
    return arrived


def _caught_up(window: Any, arrived: list[object]) -> bool:
    """The owed covers were read and everything the window does with them has ended."""

    controller = window.artwork_apply_controller
    return (
        bool(arrived)
        and not controller._saved_cover_timer.isActive()
        and controller.mutation_job.thread is None
        and not controller._saved_cover_paths
    )


def test_a_read_only_desktop_starting_with_an_owed_cover_reports_no_failed_write(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A desktop that doesn't hold writing can't write the owed cover: the server does, at its
    catch-up or on Write them now. Its start must not try the write and then tell the owner
    that a cover transaction failed and may need recovery: nothing failed, the cover waits."""

    session_factory, target = _an_owed_cover(qtbot, monkeypatch, tmp_path)
    restarted = _window(qtbot, session_factory, tmp_path)
    arrived = _watch_catch_up(monkeypatch, restarted)
    monkeypatch.setattr(restarted.writer_lease_controller, "tool_server_connected", lambda: True)
    problems: list[tuple[str, str]] = []
    monkeypatch.setattr(
        restarted, "_show_operation_warning", lambda title, text: problems.append((title, text))
    )

    def read_only(_conn: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        # As the writer lease's guard answers every write of a desktop that doesn't hold it.
        if statement.lstrip()[:8].upper().startswith(_WRITES):
            raise WriterLeaseUnavailableError(
                "Another BeatNeat process holds the database write lease."
            )

    engine = session_factory.kw["bind"]
    event.listen(engine, "before_cursor_execute", read_only)
    try:
        qtbot.waitUntil(lambda: _caught_up(restarted, arrived), timeout=20_000)
    finally:
        event.remove(engine, "before_cursor_execute", read_only)

    assert arrived[0], "the start-up read found no owed cover: the probe's setup is wrong"
    assert _embedded(target) != _ONE_PIXEL_PNG  # the desktop wrote nothing, as it must
    assert problems == [], "the read-only desktop reported a failed cover write at its start"


def test_a_cover_owed_for_a_changed_file_is_not_reported_as_a_failed_transaction_at_start(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A file changed since its Apply keeps its cover owed until it is scanned again: a known,
    waiting state ("Applied · Cover waiting"). Every start of the window must not turn it into
    "Artwork transaction failed ... a committed write requires recovery"."""

    session_factory, target = _an_owed_cover(qtbot, monkeypatch, tmp_path)
    target.write_bytes(target.read_bytes() + b"\x00")  # another program changed the file
    restarted = _window(qtbot, session_factory, tmp_path)
    arrived = _watch_catch_up(monkeypatch, restarted)
    problems: list[tuple[str, str]] = []
    monkeypatch.setattr(
        restarted, "_show_operation_warning", lambda title, text: problems.append((title, text))
    )

    qtbot.waitUntil(lambda: _caught_up(restarted, arrived), timeout=20_000)
    assert arrived[0], "the start-up read found no owed cover: the probe's setup is wrong"

    assert _embedded(target) != _ONE_PIXEL_PNG  # refused, as it must be
    assert not any("recovery" in text or "failed" in title for title, text in problems), problems
