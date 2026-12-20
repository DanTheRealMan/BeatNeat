"""0.8.65 verification, the desktop's side (bus 0166, H1, H2, H4 and M3).

* Approve N as is goes through the automation server when it holds writing (a run), and the
  rows leave Review as Up to date;
* the approval records a cover still downloading as pending, and only that picture is saved;
* a late picture for a track applied meanwhile waits for Write them now, never written at once;
* a cover Settings' Cover field write policy keeps out waits with the reason on the status line,
  never a failed-transaction warning;
* a cover already in its file whose record was lost is recorded at the next look, not written again.

The server is the part's own stand-in (``test_v0865_saved_cover_server_desktop._server``).
Invented names only.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QPushButton
from tests.ui.test_main_window import _ONE_PIXEL_PNG
from tests.ui.test_v0865_review_approve_as_is_owner import _AS_THEY_ARE, _confirmed, _songs
from tests.ui.test_v0865_review_approve_as_is_owner import _window as _as_is_window
from tests.ui.test_v0865_review_saved_covers import (
    _IMAGE,
    _choose_cover,
    _embedded,
    _library,
    _picture,
    _select,
    _state,
    _window,
)
from tests.ui.test_v0865_saved_cover_server_desktop import _server
from tests.ui.test_v0865_verify_approvals_probes import _an_owed_cover

from beatneat.application import saved_cover_writes
from beatneat.application.saved_cover_writes import owed_saved_covers
from beatneat.application.saved_covers import SavedAfterApproval
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.ui import approval_cover_saves
from beatneat.ui.approval_cover_saves import (
    NOT_SAVED_ON_SERVER,
    SAVED_AFTER_ALL,
    SAVED_OWED,
)


def test_approve_several_as_is_runs_on_the_server_when_it_holds_writing(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, songs = _songs(tmp_path, _AS_THEY_ARE)
    window = _as_is_window(qtbot, session_factory, tmp_path)
    writer = _server(monkeypatch, window, session_factory, tmp_path)
    # The server reads the settings the desktop saved (the window here keeps file names).
    writer.service.update_settings({"path_update_mode": "keep_current"})
    runs: list[tuple[str, dict[str, Any]]] = []

    def run_operation(operation: str, arguments: Any, **_controls: Any) -> dict[str, Any]:
        # As a completed server run answers (the run itself is the server's).
        runs.append((operation, dict(arguments)))
        return writer.service.invoke(operation, dict(arguments))

    writer.run_operation = run_operation  # type: ignore[attr-defined]
    window.review_page.review_table.selectAll()
    approve = window.findChild(QPushButton, "approveProposalButton")
    assert approve.text() == "Approve 3 as is"

    approve.click()

    qtbot.waitUntil(lambda: window.review_page.review_model.rowCount() == 0, timeout=10_000)
    assert [operation for operation, _arguments in runs] == ["review.approve_as_is"]
    assert len(runs[0][1]["selections"]) == 3
    status = window.review_page.review_action_status
    assert "Take over writing" not in status.text() + status.toolTip()
    assert status.text().startswith("Approved 3 tracks as they are")
    assert all(_confirmed(session_factory, record) for _song, record in songs.values())


def test_a_read_only_desktops_approval_records_the_cover_still_downloading_as_pending(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, (song,) = _library(tmp_path, ("one",), same_tags=False)

    class _Covers:
        def fetch_full_resolution(self, _discovery: object, _candidate: object) -> Any:
            return _picture()

    window = _window(
        qtbot, session_factory, tmp_path, online=True, artwork_service_factory=lambda _s: _Covers()
    )
    writer = _server(monkeypatch, window, session_factory, tmp_path)
    _select(window, (0,))
    _choose_cover(window, loaded=False)

    window.findChild(QPushButton, "approveProposalButton").click()

    qtbot.waitUntil(lambda: _state(window, song) == "Approved · Cover", timeout=10_000)
    approval = writer.calls[0][1]
    assert approval["pending_cover_url"] == _IMAGE.image_url


def test_a_late_picture_for_a_track_applied_meanwhile_waits_for_write_them_now(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, (song,) = _library(tmp_path, ("one",), same_tags=False)

    class _Covers:
        def fetch_full_resolution(self, _discovery: object, _candidate: object) -> Any:
            return _picture()

    window = _window(
        qtbot, session_factory, tmp_path, online=True, artwork_service_factory=lambda _s: _Covers()
    )
    # The track's tags were applied while its picture downloaded (the save says so).
    monkeypatch.setattr(
        approval_cover_saves,
        "save_cover_after_approval",
        lambda _session, **_arguments: SavedAfterApproval("0" * 32, applied=True),
    )
    written: list[object] = []
    monkeypatch.setattr(window.artwork_apply_controller, "write_owed_saved_covers", written.append)
    _select(window, (0,))
    _choose_cover(window, loaded=False)

    window.findChild(QPushButton, "approveProposalButton").click()

    qtbot.waitUntil(
        lambda: window.review_page.review_action_status.text() == SAVED_OWED, timeout=10_000
    )
    assert written == []  # before, it was written at once, with no confirmation
    assert _embedded(song) != _ONE_PIXEL_PNG


def test_a_cover_the_field_policy_keeps_out_waits_and_says_why(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, target = _an_owed_cover(qtbot, monkeypatch, tmp_path)
    window = _window(qtbot, session_factory, tmp_path)
    window._user_settings = window._user_settings.model_copy(
        update={"field_policy_cover": "never_change", "backup_directory": str(tmp_path / "b")}
    )
    problems: list[tuple[str, str]] = []
    monkeypatch.setattr(
        window, "_show_operation_warning", lambda title, text: problems.append((title, text))
    )
    with session_factory() as session:
        owed = owed_saved_covers(session)
    assert len(owed) == 1

    window.artwork_apply_controller.write_owed_saved_covers(owed)  # Write them now

    status = window.review_page.cover_art_metadata_status
    qtbot.waitUntil(lambda: status.text().startswith("Cover waiting:"), timeout=20_000)
    assert "Cover is set to Never change in Settings" in status.text()
    assert problems == []
    assert _embedded(target) != _ONE_PIXEL_PNG


def test_the_next_look_records_a_cover_already_written_and_writes_nothing(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The window wrote the cover and could not record it. Its next look at the waiting covers
    (a start, or taking over writing) finds that write and settles the cover."""

    session_factory, target = _an_owed_cover(qtbot, monkeypatch, tmp_path)
    window = _window(qtbot, session_factory, tmp_path)
    window._user_settings = window._user_settings.model_copy(
        update={"backup_directory": str(tmp_path / "b")}
    )
    with session_factory() as session:
        owed = owed_saved_covers(session)
    assert len(owed) == 1

    def lose_settlement(*_arguments: object, **_keywords: object) -> bool:
        raise OSError("an invented busy database")

    with monkeypatch.context() as simulation:
        simulation.setattr(saved_cover_writes, "settle_embedded", lose_settlement)
        window.artwork_apply_controller.write_owed_saved_covers(owed)  # Write them now
        qtbot.waitUntil(
            lambda: _embedded(target) == _ONE_PIXEL_PNG and window._artwork_mutation_thread is None,
            timeout=20_000,
        )
    with session_factory() as session:
        assert len(owed_saved_covers(session)) == 1  # in the file, and still listed as waiting
    events = ArtworkTransactionEventStore(session_factory)
    written, data = events.list_recent(), target.read_bytes()

    window.artwork_apply_controller.resume_confirmed_cover_writes()

    def settled() -> bool:
        with session_factory() as session:
            return not owed_saved_covers(session)

    qtbot.waitUntil(settled, timeout=20_000)
    assert events.list_recent() == written and target.read_bytes() == data


def _held_save(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, refuse: bool
) -> tuple[Any, threading.Event, threading.Event]:
    """A read-only desktop whose approval's late picture reached the server and waits there:
    ``review.saved_covers.save`` holds until released (``refuse``: the server then refuses)."""

    session_factory, (_song,) = _library(tmp_path, ("one",), same_tags=False)

    class _Covers:
        def fetch_full_resolution(self, _discovery: object, _candidate: object) -> Any:
            return _picture()

    window = _window(
        qtbot, session_factory, tmp_path, online=True, artwork_service_factory=lambda _s: _Covers()
    )
    writer = _server(monkeypatch, window, session_factory, tmp_path)
    reached, release = threading.Event(), threading.Event()
    answer = writer.call

    def call(operation: str, arguments: Any) -> dict[str, Any]:
        if operation == "review.saved_covers.save":
            reached.set()
            release.wait(20)
            if refuse:
                raise RuntimeError("The approval changed.")
        return answer(operation, arguments)

    writer.call = call  # type: ignore[method-assign]
    _select(window, (0,))
    _choose_cover(window, loaded=False)
    window.findChild(QPushButton, "approveProposalButton").click()
    qtbot.waitUntil(reached.is_set, timeout=10_000)
    return window, reached, release


def test_a_cover_save_cancelled_after_it_reached_the_server_says_the_server_saved_it(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    window, _reached, release = _held_save(qtbot, monkeypatch, tmp_path, refuse=False)

    window.approval_cover_saves.cancel_all()
    release.set()

    status = window.review_page.review_action_status
    # Before, it said the cover was not saved, while the server had saved it.
    qtbot.waitUntil(lambda: status.text() == SAVED_AFTER_ALL, timeout=20_000)


def test_a_cover_save_cancelled_after_it_reached_the_server_says_when_it_was_not_saved(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    window, _reached, release = _held_save(qtbot, monkeypatch, tmp_path, refuse=True)

    window.approval_cover_saves.cancel_all()
    release.set()

    status = window.review_page.review_action_status
    qtbot.waitUntil(lambda: status.text() == NOT_SAVED_ON_SERVER, timeout=20_000)
