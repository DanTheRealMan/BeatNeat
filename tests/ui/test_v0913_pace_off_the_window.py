"""0.9.13: how long a track took in earlier runs is read where the tracks are counted, never on
the window's thread. With many runs in the history that read held the window for 0.2 to 0.4 s,
at the end of a count: in whatever page was open by then."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v0833b_responsive_shell import _window

from beatneat.application.duplicate_service import LookAlikeCoverage
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.research_page import NEW


@pytest.fixture
def readers(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[threading.Thread]]:
    """The threads that read each pace."""

    seen: dict[str, list[threading.Thread]] = {}

    def read(_store: object, profile: str, **_options: object) -> float:
        seen.setdefault(profile, []).append(threading.current_thread())
        return 30.0

    monkeypatch.setattr(WorkflowActivityEventStore, "historical_seconds_per_item", read)
    return seen


def test_research_reads_the_pace_with_its_count(
    qtbot: Any, tmp_path: Path, readers: dict[str, list[threading.Thread]]
) -> None:
    window = _window(qtbot, tmp_path)
    window.show()
    window.navigation_controller.go_to_workspace(Workspace.RESEARCH)
    given: list[dict[str, Any]] = []
    page = window.research_workspace
    show = page.set_scope
    page.set_scope = lambda *args, **options: (given.append(options), show(*args, **options))
    window.identification_controller.choose_research_scope(NEW)
    qtbot.waitUntil(lambda: any("seconds_each" in options for options in given))
    answer = next(options for options in given if "seconds_each" in options)
    assert (answer["seconds_each"], answer["print_seconds"]) == (30.0, 30.0)
    assert set(readers) == {"identify", "fingerprint"}
    assert threading.main_thread() not in [*readers["identify"], *readers["fingerprint"]]


def test_duplicates_read_the_pace_with_their_count(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    readers: dict[str, list[threading.Thread]],
) -> None:
    window = _window(qtbot, tmp_path)
    window.show()
    window.navigation_controller.go_to_workspace(Workspace.DUPLICATES)
    controller = window.look_alikes_controller

    class Service:
        def fingerprint_coverage(self) -> LookAlikeCoverage:
            return LookAlikeCoverage(15, {"waiting": 11})

    monkeypatch.setattr(controller, "_service", Service)
    given: list[tuple[Any, Any]] = []
    monkeypatch.setattr(
        window.duplicates_workspace, "set_missing_prints", lambda *both: given.append(both)
    )
    controller._count_missing()
    qtbot.waitUntil(lambda: any(waiting == 11 for waiting, _seconds in given))
    assert given[-1] == (11, 30.0)
    assert readers["fingerprint"]
    assert threading.main_thread() not in readers["fingerprint"]
