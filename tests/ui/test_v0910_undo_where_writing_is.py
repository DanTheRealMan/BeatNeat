"""0.9.10: Undo in Activity of a window that can't write. The background server takes the change
back when it holds writing. Otherwise the reason comes before any question.

Synthetic rows; the service behind them is a fake.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from beatneat.application.activity_feed import (
    CONVERSION_UNDO_OPERATION,
    LEVELING_UNDO_OPERATION,
    ActivityChunk,
    ActivityEntry,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.writer_lease import LeaseHolder
from beatneat.ui import activity_wiring
from beatneat.ui.main_window import MainWindow

CHANGE = "c" * 32
READ_ONLY = "This window is read-only."
HOLDER = LeaseHolder("automation API server", 4321, "synthetic-fixture")
# These asked first, and the write was refused after the answer.
ASKED_FIRST = (
    "artwork.artist_images.undo",
    "library.artist_names.unify.undo",
    "library.comment_frames.repair.undo",
    "library.convert_lossless.undo",
    "library.credits.repair.undo",
    "library.genres.repair.undo",
    "library.playlists.catch_up.undo",
    "library.release_ids.repair.undo",
)


class Desk:
    """A window, what it asks and says, and where its Undo runs."""

    def __init__(self, qtbot: Any, window: MainWindow, patch: pytest.MonkeyPatch) -> None:
        self.qtbot, self.window, self.patch = qtbot, window, patch
        self.activity, self.lease = window.activity_controller, window.writer_lease_controller
        self.asked: list[str] = []
        self.switch: list[str] = []
        self.here: list[tuple[str, dict[str, Any]]] = []
        self.server: list[tuple[str, dict[str, Any], dict[str, Any]]] = []

        def ask(_window: Any, spec: Any, *_args: Any, **_options: Any) -> bool:
            self.asked.append(spec.title)
            return True

        def review(_window: Any, spec: Any, *_args: Any, **_options: Any) -> bool:
            ask(_window, spec)
            return False  # Navidrome is not written now

        patch.setattr(activity_wiring, "confirm_write", ask)
        patch.setattr(activity_wiring, "confirm_apply_undo", review)
        patch.setattr(window, "_create_ui_automation_service", lambda: self)
        patch.setattr(window, "_show_operation_warning", lambda *_given: None)
        patch.setattr(self.lease, "tool_server_holder", lambda: None)
        patch.setattr(self.lease, "review_request_blocker", lambda: None)

    def server_writes(self) -> None:
        self.patch.setattr(self.lease, "tool_server_holder", lambda: HOLDER)
        self.patch.setattr(self.lease, "tool_server_connected", lambda: True)
        self.patch.setattr(self.lease, "connect_tool_server", lambda **_options: self)

    def nobody_writes(self) -> None:
        self.patch.setattr(self.lease, "unrouted_tool_reason", lambda *_action: READ_ONLY)
        self.patch.setattr(
            self.lease, "ask_to_write", lambda action, retry=None: self.switch.append(action)
        )

    def invoke(self, operation: str, arguments: dict[str, Any], **_options: Any) -> dict[str, Any]:
        self.here.append((operation, dict(arguments)))
        return {"state": "UNDONE", "message": ""}

    def run_operation(
        self, operation: str, arguments: dict[str, Any], **options: Any
    ) -> dict[str, Any]:
        self.server.append((operation, dict(arguments), options))
        return {"state": "UNDONE", "message": ""}

    def close(self) -> None:
        return

    def finish(self) -> None:
        self.qtbot.waitUntil(lambda: not self.activity.busy)

    def notice(self) -> str:
        return str(self.window.activity_workspace.status_label.text())


@pytest.fixture
def desk(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Desk]:
    engine = create_database(tmp_path / "library.sqlite3")
    window = MainWindow(create_session_factory(engine))
    qtbot.addWidget(window)
    yield Desk(qtbot, window, monkeypatch)
    window.close()
    engine.dispose()


def _entry(operation: str | None, **facts: Any) -> ActivityEntry:
    now = datetime.now(UTC)
    values: dict[str, Any] = {
        "key": f"change:{operation}",
        "kind": "tool",
        "filters": ("tools", "file_changes"),
        "title": "Changed 3 songs",
        "detail": "",
        "at": now,
        "first_at": now,
        "journal": "operations",
        "operation_ids": (CHANGE,),
        "count": 3,
        "writes_files": True,
        "source": "synthetic",
        "undo_operation": operation,
        "undo_operation_id": CHANGE if operation else None,
    }
    return ActivityEntry(**{**values, **facts})


def test_the_server_takes_every_change_back(desk: Desk) -> None:
    desk.server_writes()
    for operation in ASKED_FIRST:
        desk.activity.undo(_entry(operation))
        desk.finish()
    assert [(operation, given) for operation, given, _options in desk.server] == [
        (operation, {"operation_id": CHANGE}) for operation in ASKED_FIRST
    ]
    assert desk.here == [] and len(desk.asked) == len(ASKED_FIRST)


def test_a_window_that_cant_write_says_why_and_asks_nothing(desk: Desk) -> None:
    desk.nobody_writes()
    for operation in ASKED_FIRST:
        entry = _entry(operation)
        blocker = desk.activity.undo_state().entry_blocker
        assert blocker is not None and blocker(entry) == READ_ONLY
        desk.activity.undo(entry)
        assert desk.notice() == READ_ONLY
    assert desk.switch == ["undo this change"] * len(ASKED_FIRST)
    assert (desk.asked, desk.here, desk.server) == ([], [], [])


PARTS = {
    "leveling": ActivityChunk(CHANGE, 1, LEVELING_UNDO_OPERATION, title="01 Song.flac"),
    "conversion": ActivityChunk(CHANGE, 1, CONVERSION_UNDO_OPERATION, title="01 Song.flac"),
    "review": ActivityChunk(CHANGE, 3),
}


@pytest.mark.parametrize("part", PARTS)
def test_a_part_of_a_change_goes_where_writing_is(desk: Desk, part: str) -> None:
    chunk, entry = PARTS[part], _entry(None)
    desk.server_writes()
    desk.activity.undo_chunk(entry, chunk)
    desk.finish()
    [(operation, arguments, options)] = desk.server
    assert (operation, arguments) == (chunk.undo_operation, {"operation_id": CHANGE})
    # A Review change is known to the server by its request, so a lost answer is asked for again.
    assert options.get("identified_review", False) is (part == "review")
    assert desk.here == [] and len(desk.asked) == 1


@pytest.mark.parametrize("part", PARTS)
def test_a_part_of_a_change_says_why_it_cant_go_back_now(desk: Desk, part: str) -> None:
    desk.nobody_writes()
    desk.activity.undo_chunk(_entry(None), PARTS[part])
    assert desk.notice() == READ_ONLY and desk.switch == ["undo this change"]
    assert (desk.asked, desk.here, desk.server) == ([], [], [])


def test_an_old_server_is_named_before_the_question(desk: Desk) -> None:
    desk.server_writes()
    desk.patch.setattr(desk.lease, "review_request_blocker", lambda: "Restart the server first.")
    desk.activity.undo_chunk(_entry(None), PARTS["review"])
    assert desk.notice() == "Restart the server first."
    assert (desk.asked, desk.here, desk.server) == ([], [], [])


@pytest.mark.parametrize("part", PARTS)
def test_a_part_of_a_change_goes_back_here_when_this_window_writes(desk: Desk, part: str) -> None:
    desk.activity.undo_chunk(_entry(None), PARTS[part])
    desk.finish()
    assert desk.here == [(PARTS[part].undo_operation, {"operation_id": CHANGE})]
    assert desk.server == [] and len(desk.asked) == 1
