"""Test helpers: a measuring tool on its own, against a made-up service (0.9.10).

``FakeRuns`` answers like the automation service for one measurement, one write and Undo. A test
moves its runs by hand (``finish``, ``advance``), so nothing depends on how fast a job is.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import SimpleNamespace
from typing import Any

from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSpinBox,
    QComboBox,
    QHeaderView,
    QLineEdit,
    QScrollArea,
    QWidget,
)
from tests.ui.tool_pages import spoken

from beatneat.application.tool_states import read_tool_states
from beatneat.db.ui_state_repository import ToolAuditRepository
from beatneat.ui.measuring_page import MeasureCount
from beatneat.ui.tools_list import row_facts

# A count and a measurement always say how many songs of the scope no measurement opens.
_NONE_LEFT_OUT = {"out_of_reach_count": 0, "gone_count": 0}
WAIT_MS = 30_000  # the first scan of a test run starts its worker processes


class FakeRuns:
    """Operation runs that move only when the test says so."""

    def __init__(self, *, total: int = 0) -> None:
        self.total = total
        self.operation_runs = SimpleNamespace(background=False)
        self.runs: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.answers: dict[str, Callable[[dict[str, Any]], Any]] = {}
        # The result a run of this operation ends with, and whether it ends at once.
        self.results: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {}
        self.at_once: set[str] = set()
        self.may_write = True
        self.answering = True
        # The answers to these are lost after they were done.
        self.loses: set[str] = set()

    def derived_writes_allowed(self) -> bool:
        return self.may_write

    def invoke(self, operation: str, arguments: Mapping[str, Any] | None = None) -> Any:
        self.calls.append((operation, dict(arguments or {})))
        answer = self.answers[operation](dict(arguments or {}))
        if operation.endswith(".plan"):
            answer = _NONE_LEFT_OUT | answer
        if operation in self.loses:
            raise OSError("no answer in time")
        return answer

    def called(self, operation: str) -> list[dict[str, Any]]:
        return [arguments for name, arguments in self.calls if name == operation]

    # Runs -------------------------------------------------------------------------------------

    def submit_operation_run(
        self, operation: str, arguments: Mapping[str, Any] | None = None, *, transport: str = ""
    ) -> dict[str, Any]:
        assert transport == "desktop" and self.operation_runs.background
        self.calls.append((operation, dict(arguments or {})))
        run_id = f"run-{len(self.runs) + 1}"
        self.runs[run_id] = {
            "run_id": run_id,
            "operation": operation,
            "arguments": dict(arguments or {}),
            "status": "running",
            "control": None,
            "controls": {"pause": True, "cancel": True, "resume": False},
            "progress": {"done": 0, "total": self.total, "percent": 0},
        }
        if operation in self.at_once:
            self.finish(run_id)
        if operation in self.loses:
            raise OSError("no answer in time")
        return dict(self.runs[run_id])

    def get_operation_run(self, run_id: str, **_options: Any) -> dict[str, Any]:
        if not self.answering:
            raise OSError("no connection")
        return dict(self.runs[run_id])

    def pause_operation_run(self, run_id: str) -> dict[str, Any]:
        self.runs[run_id] |= {
            "status": "paused",
            "controls": {"pause": False, "cancel": True, "resume": True},
        }
        return dict(self.runs[run_id])

    def cancel_operation_run(self, run_id: str) -> dict[str, Any]:
        self.calls.append(("cancel", {"run_id": run_id}))
        self.runs[run_id] |= {"status": "cancelled", "controls": {}}
        return dict(self.runs[run_id])

    def resume_operation_run(self, run_id: str, **_options: Any) -> dict[str, Any]:
        self.calls.append(("resume", {"run_id": run_id}))
        self.runs[run_id] |= {
            "status": "running",
            "controls": {"pause": True, "cancel": True, "resume": False},
        }
        return dict(self.runs[run_id])

    def list_operation_runs(
        self, *, operation: str, status: str | None = None, limit: int = 50
    ) -> dict[str, Any]:
        found = [
            run
            for run in reversed(self.runs.values())
            if run["operation"] == operation and status in {None, run["status"]}
        ]
        return {"runs": [dict(run) for run in found[:limit]]}

    # What the test does -------------------------------------------------------------------------

    @property
    def last(self) -> str:
        return list(self.runs)[-1]

    def advance(self, done: int, run_id: str = "") -> None:
        self.runs[run_id or self.last]["progress"] = {
            "done": done,
            "total": self.total,
            "percent": 100 * done / max(1, self.total),
        }

    def finish(self, run_id: str = "", status: str = "completed", **more: Any) -> None:
        run = self.runs[run_id or self.last]
        result = self.results.get(run["operation"], lambda _arguments: {})(run["arguments"])
        if "potential_count" in result:
            result = _NONE_LEFT_OUT | result
        run |= {"status": status, "controls": {}, "result": result, **more}


def click_measure(page: Any) -> None:
    """Click Measure on a page of the window, as if three tracks had been counted."""

    page._runner.discard()
    page._counted = MeasureCount(3, "3 of 3 tracks can be measured.")
    page._problem = ""
    page._update()
    page.summary.check_button.click()


def _inside(part: QWidget) -> list[QWidget]:
    return [part, *part.findChildren(QWidget)]


def walk(qtbot: Any, page: Any, state: str) -> list[str]:
    """Tab down the page and back, narrow and wide. Every field, list and button has a name."""

    from tests.ui.test_v099_keyboard import _down_the_page  # it walks a measuring page itself

    kinds = (QAbstractButton, QAbstractItemView, QAbstractSpinBox, QComboBox, QLineEdit)
    names: list[str] = []
    for width in (760, 1900):
        page.resize(width, 800)
        settle(qtbot, page)
        qtbot.wait(20)
        stops = _down_the_page(qtbot, page, f"{state}, {width}")
        names = [stop.objectName() for stop in stops]
        body = (page.settings_card, page.summary, page.group_chips, page.table)
        places = [at for stop in stops for at, part in enumerate(body) if stop in _inside(part)]
        assert places == sorted(places), f"{state}, {width}: Tab jumps: {names}"
        parts = [part for kind in (*kinds, QScrollArea) for part in page.findChildren(kind)]
        silent = [
            part.objectName() or type(part).__name__
            for part in parts
            if part.isVisible() and not isinstance(part, QHeaderView) and not spoken(part)
        ]
        assert silent == [], f"{state}: no name for a screen reader: {silent}"
    return names


def settle(qtbot: Any, page: Any, check: Callable[[], bool] = lambda: True) -> None:
    """Wait until the page asks nothing any more and ``check`` holds."""

    readers = [page._reader]
    if hasattr(page, "_fills_reader"):  # until then an Undo has the number of the made-up run
        readers.append(page._fills_reader)
    qtbot.waitUntil(
        lambda: (
            not page._runner.busy
            and not any(reader.busy for reader in readers)
            and not page._count_timer.isActive()
            and not page._reread_timer.isActive()
            and check()
        ),
        timeout=WAIT_MS,
    )


def tick(page: Any, *names: str) -> None:
    """Tick exactly the tracks whose path ends with these names."""

    page.model.set_ticks(row.key for row in page.ready_rows if row.key.endswith(names))


def stays_a_fact(qtbot: Any, page: Any, service: Any, scope: str, measure: Any) -> None:
    """Measure a part or everything: the list of tools says when it last ran, and nothing more.

    A measurement finds no fault, so it saves no result that could say "OK" or "to fix"."""

    def saved() -> tuple[Any, Any]:
        with service.session_factory() as session:
            kept = ToolAuditRepository(session).load_all()
        return kept, row_facts(page.key, read_tool_states(service.session_factory).get(page.key))

    before, facts = saved()
    assert facts.badge is None
    page.tracks.choose(scope)
    settle(qtbot, page)
    measure(qtbot, page, service)
    after, facts = saved()
    assert after == before and page.key not in after
    assert facts.badge is not None and facts.badge.style == "fact"
    assert facts.badge.text.startswith("Last run")
    assert not (facts.never or facts.checked or facts.attention)


def listed(page: Any) -> list[tuple[str, ...]]:
    """The listed cells, as they read."""

    columns = range(len(page.model.columns))
    return [tuple(row.text(column) for column in columns) for row in page.model.rows]
