"""0.8.65 review: a desktop that doesn't hold writing keeps the cover chosen in Review.

The automation server holds writing and the desktop's Review is
read-only. Before, Approve refused a chosen cover there ("The chosen cover preview belongs to
this desktop session"), so the cover was lost. Now the desktop keeps the picture in the
reviewed-cover store beside the database, and the server records it with the approval
(``review.approve``'s ``cover``), or after it when the picture arrives later
(``review.saved_covers.save``). Activity's Write them now asks the server to write owed covers.

The server here is an ``AutomationService`` on the same database, called as the desktop calls
the real one (``writer.call(operation, arguments)``). Invented names only.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QPushButton
from tests.ui.test_main_window import _ONE_PIXEL_PNG
from tests.ui.test_v0865_review_saved_covers import (
    _choose_cover,
    _cover_decisions,
    _embedded,
    _library,
    _picture,
    _select,
    _state,
    _window,
)

from beatneat.automation.desktop_server import DesktopServerUnavailable
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.ui import activity_wiring
from beatneat.ui.main_window import MainWindow


class _Writer:
    """The automation server as the desktop's writer lease reaches it."""

    def __init__(self, service: AutomationService) -> None:
        self.service = service
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.timeouts: list[float | None] = []

    def call(
        self, operation: str, arguments: Any, *, timeout: float | None = None
    ) -> dict[str, Any]:
        self.calls.append((operation, dict(arguments)))
        self.timeouts.append(timeout)
        return self.service.invoke(operation, dict(arguments))


def _server(
    monkeypatch: pytest.MonkeyPatch, window: MainWindow, session_factory: Any, tmp_path: Path
) -> _Writer:
    service = AutomationService(
        paths=AppPaths(
            data_dir=tmp_path,
            cache_dir=tmp_path / "cache",
            log_dir=tmp_path / "logs",
            database_path=tmp_path / "inventory.sqlite3",
        ),
        engine=session_factory.kw["bind"],
        session_factory=session_factory,
    )
    writer = _Writer(service)
    lease = window.writer_lease_controller
    monkeypatch.setattr(lease, "tool_server_connected", lambda: True)
    monkeypatch.setattr(lease, "connect_tool_server", lambda **_kwargs: writer)
    return writer


def test_a_read_only_desktop_sends_its_chosen_cover_with_the_approval(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, (song,) = _library(tmp_path, ("one",), same_tags=False)
    window = _window(qtbot, session_factory, tmp_path)
    writer = _server(monkeypatch, window, session_factory, tmp_path)
    _select(window, (0,))
    _choose_cover(window)  # its full picture is loaded

    assert window.review_approvals_controller.selected_approval_server_blocker(1) is None
    window.findChild(QPushButton, "approveProposalButton").click()

    qtbot.waitUntil(lambda: _state(window, song) == "Approved · Cover", timeout=10_000)
    (approval,) = [
        arguments for operation, arguments in writer.calls if operation == "review.approve"
    ]
    assert approval["cover"]["sha256"] == hashlib.sha256(_ONE_PIXEL_PNG).hexdigest()
    (decision,) = _cover_decisions(session_factory, song)
    assert decision.status == "active"


def test_a_read_only_desktop_saves_a_late_picture_through_the_server(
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
    _choose_cover(window, loaded=False)  # only its preview is loaded

    window.findChild(QPushButton, "approveProposalButton").click()

    qtbot.waitUntil(lambda: _state(window, song) == "Approved · Cover", timeout=10_000)
    operations = [operation for operation, _arguments in writer.calls]
    assert operations == ["review.approve", "review.saved_covers.save"]
    assert "cover" not in writer.calls[0][1]  # the tags went at once, without the picture
    (decision,) = _cover_decisions(session_factory, song)
    assert decision.status == "active"


@pytest.mark.parametrize("lose_response", (False, True))
def test_write_them_now_asks_the_server_when_it_holds_writing(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, lose_response: bool
) -> None:
    session_factory, (song,) = _library(tmp_path, ("one",), same_tags=False)
    window = _window(qtbot, session_factory, tmp_path)
    writer = _server(monkeypatch, window, session_factory, tmp_path)
    service = writer.service
    # The server approved the cover and applied the tags with embedding off: the cover is owed.
    _select(window, (0,))
    _choose_cover(window)
    window.findChild(QPushButton, "approveProposalButton").click()
    qtbot.waitUntil(lambda: _state(window, song) == "Approved · Cover", timeout=10_000)
    candidate_id = writer.calls[0][1]["candidate_id"]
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
    target = Path(applied["target_path"])
    assert _embedded(target) != _ONE_PIXEL_PNG
    local: list[object] = []
    monkeypatch.setattr(window.artwork_apply_controller, "write_owed_saved_covers", local.append)
    monkeypatch.setattr(activity_wiring, "confirm_write", lambda _parent, _spec, **_options: True)
    controller = window.activity_controller
    controller.refresh()
    assert window.activity_workspace.saved_covers_banner.isVisibleTo(window.activity_workspace)

    if lose_response:
        call = writer.call

        def drop_response(operation, arguments, *, timeout=None):
            result = call(operation, arguments, timeout=timeout)
            if operation == "review.saved_covers.execute":
                raise DesktopServerUnavailable("Response lost.")
            return result

        monkeypatch.setattr(writer, "call", drop_response)

    window.activity_workspace.write_saved_covers_button.click()

    qtbot.waitUntil(lambda: _embedded(target) == _ONE_PIXEL_PNG, timeout=20_000)
    qtbot.waitUntil(lambda: not controller._covers_runner.busy)
    operations = [operation for operation, _arguments in writer.calls]
    assert operations[-2:] == ["review.saved_covers.preview", "review.saved_covers.execute"]
    assert operations.count("review.saved_covers.execute") == 1
    assert writer.timeouts[-2:] == [900.0, 900.0]
    assert writer.calls[-1][1].keys() == {"confirmation_id"}
    assert local == []  # the read-only desktop never writes them itself
    if lose_response:
        assert "Could not confirm which covers were written" in (
            window.activity_workspace.status_label.text()
        )
    # 0.8.65: the server's write is known at once, not after the next start. 0.9.10: the cover is
    # a step of its song's Apply, and the Undo of that row takes both back.
    receipt = window._last_artwork_receipt
    assert receipt is not None
    controller.refresh()  # Activity is not the page shown here
    # (This test's Apply went to the server past the window, so it reads the receipt first.)
    window._restore_restart_safe_undo_in_background()
    qtbot.waitUntil(lambda: not window._undo_restore_runner.busy)
    (row,) = controller.workspace._entries
    assert row.related_steps == (("artwork", receipt.operation_id),)
    assert row.undo_operation_id == applied["operation_id"] and controller.can_undo(row)
    service.undo_review_apply(applied["operation_id"])
    assert song.exists() and not target.exists() and _embedded(song) != _ONE_PIXEL_PNG
