"""Media servers > JRiver: a repair that stopped, on its page (0.9.9).

JRiver may stop between emptying a playlist and filling it. The page then names the playlist above
the list and offers Continue first, then Undo; the question before Undo names it too.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel, QPushButton, QWidget
from tests.ui.test_v099h_gone_folders import _ways
from tests.ui.test_v099h_media_servers import CONFIRMATION, _message, _Service
from tests.ui.test_v099h_server_fixes import JOURNAL, REPAIR, _served
from tests.ui.tool_pages import idle

from beatneat.ui import review_messages as words
from beatneat.ui.media_servers_page import JRIVER_PLACES
from beatneat.ui.tool_run import ToolRunPage

EXECUTE = "media_servers.jriver.playlists.repair.execute"
UNDO = "media_servers.jriver.playlists.repair.undo"
STARTED = datetime(2026, 3, 14, 12, 0, tzinfo=UTC).isoformat()


def _playlist(name: str, state: str, *, undo: bool) -> dict[str, Any]:
    return {"n": 0, "name": name, "changes": 2, "state": state, "undo": undo}


def _repair(
    *playlists: dict[str, Any], state: str = "STOPPED", goes_on: bool = True, **more: Any
) -> dict[str, Any]:
    return {
        "operation_id": REPAIR,
        "started_at": STARTED,
        "follow_ups": [{"follow_up_id": "b" * 32, "state": state}],
        "playlists": list(playlists),
        "continue": {"operation": EXECUTE, "confirmation_id": CONFIRMATION} if goes_on else None,
        **more,
    }


STOPPED = _repair(
    _playlist("Road trip", "ENTRY_APPLIED", undo=True),
    _playlist("Rainy day", "cut_off", undo=True),
    _playlist("Untouched", "waiting", undo=False),
)
DONE = _repair(_playlist("Road trip", "ENTRY_APPLIED", undo=True), state="COMPLETED", goes_on=False)


class _Runs:
    """The jobs that Activity has, for the window and for the server alike."""

    def __init__(self, *runs: dict[str, Any]) -> None:
        self.runs = [
            {"operation": EXECUTE, "arguments": {"confirmation_id": CONFIRMATION}, **run}
            for run in runs
        ]
        self.resumed: list[str] = []
        self.states: list[dict[str, Any]] = [{"status": "running"}]

    def listed(self, _service: Any, *, operation: str, status: str, limit: int = 50) -> Any:
        assert operation == EXECUTE
        return {"runs": [run for run in self.runs if run["status"] in status.split(",")]}

    def resume(self, _service: Any, run_id: str, *, arguments: Any = None) -> dict[str, Any]:
        assert arguments is None
        self.resumed.append(run_id)
        return {"run_id": "f" * 32}

    def look(self, _service: Any, run_id: str, *, items_limit: int = 0) -> dict[str, Any]:
        del items_limit
        assert run_id
        return self.states.pop(0) if len(self.states) > 1 else self.states[0]


@pytest.fixture
def runs(monkeypatch: pytest.MonkeyPatch) -> _Runs:
    found = _Runs()
    monkeypatch.setattr("beatneat.ui.server_job_watch._POLL_MS", 10)
    for name, method in (
        ("list_operation_runs", found.listed),
        ("resume_operation_run", found.resume),
        ("get_operation_run", found.look),
    ):
        monkeypatch.setattr(
            _Service, name, lambda self, *a, _do=method, **k: _do(self, *a, **k), raising=False
        )
    return found


def _open(qtbot: Any, *repairs: dict[str, Any], **answers: Any) -> tuple[ToolRunPage, Any, list]:
    """The page after a check, in a window that writes itself."""

    found = {"repairs": list(repairs)}
    page, local, _server, specs = _served(
        qtbot, JRIVER_PLACES, **{JOURNAL: lambda _arguments: found, **answers}
    )
    page._write_service_factory = lambda: local
    page.audit_button.click()
    idle(qtbot, page, lambda: bool(page.rows))
    return page, local, specs


def _panel(page: ToolRunPage) -> QWidget:
    (panel,) = page.findChildren(QWidget, "jriverStoppedRepair")
    return panel


def _said(page: ToolRunPage) -> list[str]:
    (label,) = page.findChildren(QLabel, "jriverStoppedText")
    return str(label.text()).splitlines()


def _buttons(page: ToolRunPage) -> list[str]:
    """The panel's buttons in view, in their order."""

    panel = _panel(page)
    shown = [button for button in panel.findChildren(QPushButton) if button.isVisibleTo(page)]
    return [button.objectName() for button in sorted(shown, key=lambda item: item.x())]


def _click(page: ToolRunPage, name: str) -> None:
    (button,) = _panel(page).findChildren(QPushButton, name)
    button.click()


def test_a_stopped_repair_offers_continue_first_and_undo_second(qtbot: Any, runs: _Runs) -> None:
    page, _service, specs = _open(qtbot, STOPPED)
    assert _panel(page).isVisibleTo(page)
    first, second = _said(page)
    assert "stopped before it was done" in first and "26" in first  # "2026" or "26"
    assert second == words.JRIVER_SHORT(names="Rainy day")
    assert _buttons(page) == ["jriverContinue", "jriverUndoStopped"]
    # The question names the empty playlist too, never the one the repair didn't reach.
    _click(page, "jriverUndoStopped")
    idle(qtbot, page, lambda: bool(specs))
    assert [(row.track, row.before) for row in specs[0].rows] == [
        ("Road trip", "2 places repaired"),
        ("Rainy day", words.JRIVER_UNDO_SHORT()),
    ]


@pytest.mark.parametrize("paused", [True, False])
def test_continue_goes_on_with_what_was_confirmed(qtbot: Any, runs: _Runs, paused: bool) -> None:
    if paused:
        runs.runs = [
            {"run_id": "c" * 32, "status": "paused", "arguments": {"confirmation_id": "9" * 64}},
            {
                "run_id": "d" * 32,
                "status": "paused",
                "arguments": {"confirmation_id": CONFIRMATION},
            },
        ]
    journal = {"repairs": [STOPPED]}
    page, service, specs = _open(qtbot, STOPPED, **{JOURNAL: lambda _arguments: journal})
    _click(page, "jriverContinue")
    qtbot.waitUntil(lambda: _message(page) == words.JRIVER_STARTED())
    if paused:
        assert runs.resumed == ["d" * 32] and service.jobs == []
    else:
        arguments = {"confirmation_id": CONFIRMATION, "all_removals": False}
        assert service.jobs == [(EXECUTE, arguments)] and runs.resumed == []
    assert specs == [], "the repair was confirmed already"
    # The page says how it ended, and offers the Undo of the whole repair.
    journal["repairs"] = [DONE]
    runs.states = [
        {"status": "completed", "result": {"status": "completed", "counts": {"repaired": 2}}}
    ]
    qtbot.waitUntil(lambda: _message(page) == "Repaired 2 playlists.")
    idle(qtbot, page)  # the page checks the playlists again; Undo waits for that
    assert _message(page) == "Repaired 2 playlists."
    assert not _panel(page).isVisibleTo(page) and page.undo_button.isEnabled()


def test_the_page_offers_both_when_its_own_repair_stops(qtbot: Any, runs: _Runs) -> None:
    journal: dict[str, Any] = {"repairs": []}
    page, _service, _specs = _open(qtbot, **{JOURNAL: lambda _arguments: journal})
    assert not _panel(page).isVisibleTo(page)
    page.set_checked([row.key for row in page.rows if row.selectable])
    page.apply_button.click()
    qtbot.waitUntil(lambda: _message(page) == words.JRIVER_STARTED())
    journal["repairs"] = [STOPPED]
    reason = 'JRiver holds only a part of "Rainy day" now.'
    runs.states = [{"status": "paused", "result": {"message": reason}}]
    qtbot.waitUntil(lambda: _message(page) == reason)
    assert list(_ways(page)) == [words.SERVERS_OPEN_ACTIVITY()]
    assert _buttons(page) == ["jriverContinue", "jriverUndoStopped"]
    assert page.undo_button.isEnabled()


def test_a_repair_that_still_runs_is_not_called_stopped(qtbot: Any, runs: _Runs) -> None:
    runs.runs = [{"run_id": "d" * 32, "status": "running", "arguments": {}}]
    page, _service, _specs = _open(qtbot, STOPPED)
    assert not _panel(page).isVisibleTo(page) and not page.undo_button.isVisibleTo(page)


def test_an_older_stopped_repair_comes_before_a_newer_one(qtbot: Any, runs: _Runs) -> None:
    page, _service, _specs = _open(qtbot, {**DONE, "operation_id": "e" * 32}, STOPPED)
    assert _panel(page).isVisibleTo(page) and page._undo_operation == REPAIR


@pytest.mark.parametrize(
    ("result", "said", "stays"),
    [
        ({"status": "already_undone", "undone_count": 0}, words.JRIVER_UNDO_DONE, False),
        ({"status": "undone", "undone_count": 2}, None, False),
        (
            {
                "status": "stopped",
                "undone_count": 1,
                "unfinished": [{"n": 1, "name": "Rainy day", "reason": "Not verified."}],
            },
            words.JRIVER_UNDO_OPEN,
            True,
        ),
    ],
)
def test_undo_says_what_became_of_the_repair(
    qtbot: Any, runs: _Runs, result: dict[str, Any], said: Any, stays: bool
) -> None:
    journal = {"repairs": [STOPPED]}

    def undo(arguments: dict[str, Any]) -> dict[str, Any]:
        assert arguments == {"operation_id": REPAIR}
        left = _repair(
            _playlist("Road trip", "ENTRY_UNDONE", undo=False),
            _playlist("Rainy day", "cut_off", undo=True),
            state="UNDO_STARTED",
            goes_on=False,
        )
        journal["repairs"] = [left] if stays else []
        return {"left_alone": [], **result}

    page, _service, _specs = _open(
        qtbot, STOPPED, **{JOURNAL: lambda _arguments: journal, UNDO: undo}
    )
    _click(page, "jriverUndoStopped")
    text = said() if said is not None else "Rebuilt 2 playlists as they were."
    idle(qtbot, page, lambda: text in _message(page))
    assert "Rebuilt 0" not in _message(page)
    qtbot.waitUntil(lambda: _panel(page).isVisibleTo(page) is stays)
    if stays:
        # An Undo that began is finished by Undo only.
        assert _said(page) == [words.JRIVER_UNDO_OPEN(), words.JRIVER_SHORT(names="Rainy day")]
        assert _buttons(page) == ["jriverUndoStopped"]
        assert page._undo_operation == REPAIR


def test_continue_asks_who_may_write(qtbot: Any, runs: _Runs) -> None:
    page, service, _specs = _open(qtbot, STOPPED)
    asked: list[str] = []

    def blocked(action: str, _retry: Any) -> str:
        asked.append(action)
        return "Another program writes."

    page._page_write_blocker = blocked
    _click(page, "jriverContinue")
    assert asked == ["continue this repair"] and _message(page) == "Another program writes."
    assert service.jobs == [] and runs.resumed == []


def test_continue_says_that_the_page_still_works(
    qtbot: Any, runs: _Runs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The window writes now and the click comes again, but the page has begun something else."""

    page, service, _specs = _open(qtbot, STOPPED)
    monkeypatch.setattr(page, "_tool_busy_reason", lambda: "A check still runs.")
    panel: Any = _panel(page)
    panel._continue()
    assert _message(page) == "A check still runs."
    assert service.jobs == [] and runs.resumed == []
