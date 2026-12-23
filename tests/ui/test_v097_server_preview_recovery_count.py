"""0.9.7: a preview on the automation server says when it waits for a count of the recovery
folder, instead of a silent wait ("Counting the recovery folder… 120 files so far · 3 folders").

The desktop asks the server's status (``system.activity``, no database read) on a thread of its
own while the preview call is outstanding. These tests use a fake server: no network, no Qt.
"""

from __future__ import annotations

import threading
from typing import Any

import pytest

import beatneat.ui.server_review_apply as server_review_apply
from beatneat.ui.server_review_apply import call_showing_recovery_count, server_recovery_count

_WAIT = 10.0


def _status(*, waiting: int, files: int | None = 120, folders: int = 3) -> dict[str, Any]:
    return {
        "recovery_usage": {
            "folders": [
                {"root": "c:\\other", "waiting_checks": 0, "counted_so_far": None},
                {
                    "root": "d:\\recovery",
                    "waiting_checks": waiting,
                    "counted_so_far": {"folders": folders, "files": files},
                },
            ]
        }
    }


def test_the_count_a_server_check_waits_for_is_read_from_its_status() -> None:
    assert server_recovery_count(_status(waiting=1)) == (120, 3)
    assert server_recovery_count(_status(waiting=0)) is None  # a count nothing waits for
    assert server_recovery_count(_status(waiting=1, files=None)) is None  # no files yet
    assert server_recovery_count({}) is None  # an older server says nothing of it
    assert server_recovery_count({"recovery_usage": {"folders": "?"}}) is None


class _Server:
    """A preview that answers once the desktop has shown the count it waited for."""

    def __init__(self) -> None:
        self.shown = threading.Event()
        self.asked = 0

    def status(self) -> dict[str, Any]:
        self.asked += 1
        return _status(waiting=1)

    def call(self, operation: str, arguments: Any, *, timeout: float) -> dict[str, Any]:
        assert self.shown.wait(_WAIT)
        return {"operation": operation}


def test_a_waiting_preview_shows_the_servers_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server_review_apply, "COUNT_POLL_SECONDS", 0.01)
    server = _Server()
    lines: list[str] = []

    def progress(done: int, total: int, text: str) -> None:
        lines.append(text)
        server.shown.set()

    result = call_showing_recovery_count(
        server,  # type: ignore[arg-type]
        "review.apply.preview",
        {},
        progress,
    )

    assert result == {"operation": "review.apply.preview"}
    assert lines[0] == "Counting the recovery folder… 120 files so far · 3 folders"
    assert len(lines) == 1  # the same count is not shown again


def test_without_progress_nothing_is_asked() -> None:
    server = _Server()
    server.shown.set()

    call_showing_recovery_count(server, "review.apply.preview", {}, None)  # type: ignore[arg-type]

    assert server.asked == 0
