"""0.9.9: the shared tool page when the person ticks in bulk, filters pictures, only reads, or
leaves while a change is planned. Everything is synthetic."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from tests.ui.test_v099a_tool_page import _checked, _LabelTool, _ReadTool, _Service
from tests.ui.tool_pages import audit, idle, open_page

import beatneat.ui.tools_workspace as tools_module
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.ui.tool_inspector import ToolPicturePanel
from beatneat.ui.tool_model import (
    ApplyOutcome,
    AuditOutcome,
    Change,
    PreviewOutcome,
    ToolAction,
    ToolRow,
)
from beatneat.ui.tools_workspace import ToolsCallbacks, ToolsWorkspace
from beatneat.ui.write_confirmation import WriteConfirmationSpec


def _spin(milliseconds: int = 120) -> None:
    """Let the window work, as it does under an open question."""

    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


# -- Tick all ------------------------------------------------------------------------------------


class _DecisionTool(_LabelTool):
    """Every other change waits for the person's decision."""

    key = "example_decisions"
    filters = (_LabelTool.filters[1],)

    def audit(self, service: _Service, progress: Any, is_cancelled: Any, *, query: Any) -> Any:
        service.calls.append("audit")
        rows = tuple(
            ToolRow(
                f"track {number}",
                (f"track {number}", ""),
                "This one may lose sound." if number % 2 else "",
                needs_choice=bool(number % 2),
                change=Change("Best Of", "Paper Moons"),
            )
            for number in range(6)
        )
        return AuditOutcome(rows, "6 to repair", "6 read", 6)


def _ticked(page: Any) -> list[str]:
    return [row.key.removeprefix("track ") for row in page.checked_rows()]


def test_tick_all_leaves_a_change_that_waits_for_a_decision(qtbot: Any) -> None:
    page, _specs = open_page(qtbot, _Service(), _DecisionTool())
    audit(qtbot, page, 6)
    button = page._view.shell.bar.all_button
    assert _ticked(page) == ["0", "2", "4"] and button.text() == "Tick none"
    button.click()
    assert _ticked(page) == [] and button.text() == "Tick all"
    button.click()
    assert _ticked(page) == ["0", "2", "4"]
    # A decision made by hand is kept, and goes with the rest.
    page.set_checked(["track 0", "track 3"])
    assert button.text() == "Tick all"
    button.click()
    assert _ticked(page) == ["0", "2", "3", "4"] and button.text() == "Tick none"
    button.click()
    assert _ticked(page) == []


def test_a_tool_can_let_tick_all_take_its_decisions(qtbot: Any) -> None:
    class Takes(_DecisionTool):
        tick_all_takes_choices = True

    page, _specs = open_page(qtbot, _Service(), Takes())
    audit(qtbot, page, 6)
    button = page._view.shell.bar.all_button
    assert button.text() == "Tick all"
    button.click()
    assert _ticked(page) == ["0", "1", "2", "3", "4", "5"] and button.text() == "Tick none"


class _Pictures(ToolPicturePanel):
    def show_row(self, row: ToolRow | None) -> None:
        pass


class _PictureTool(_DecisionTool):
    key = "example_pictures"

    def build_picture_panel(self, _page: Any) -> ToolPicturePanel:
        return _Pictures()


def test_a_picture_tool_says_which_ticks_a_filter_hides(qtbot: Any) -> None:
    """Its ticks stay valid while a filter hides them: the bar and the question say so."""

    service = _Service()
    page, specs = open_page(qtbot, service, _PictureTool())
    audit(qtbot, page, 6)
    bar = page._view.shell.bar
    assert bar.all_button.isVisible() and bar.all_button.text() == "Tick none"
    bar.all_button.click()
    assert _ticked(page) == [] and bar.all_button.text() == "Tick all"
    assert bar.selection_label.text() == "Nothing chosen"
    bar.all_button.click()
    assert _ticked(page) == ["0", "2", "4"]
    assert "hidden" not in bar.why_label.text()

    page.set_filter_values({"find": "track 0"})
    assert page.table.rowCount() == 1 and bar.selection_label.text() == "3 of 6 chosen"
    assert "2 ticked changes are hidden by the filter. Apply includes them." in (
        bar.why_label.text()
    )
    # Tick none unticks what is listed; what is hidden stays, and is still named.
    page.apply_button.click()
    idle(qtbot, page)
    assert service.calls[1:3] == [
        "preview track 0,track 2,track 4",
        "apply track 0,track 2,track 4",
    ]
    assert specs[0].problems[0] == (
        "2 of these changes are not in the list on the page. A filter hides them there."
    )


def test_a_hidden_tick_of_another_tool_waits_and_is_not_counted(qtbot: Any) -> None:
    service = _Service()
    page, specs = _checked(qtbot, service)
    page.set_filter_values({"find": "0001"})
    assert "hidden" not in page._view.shell.bar.why_label.text()  # type: ignore[union-attr]
    page.apply_button.click()
    idle(qtbot, page)
    assert service.calls[1] == "preview track 0001" and specs[0].problems == ()


# -- a tool that only reads ------------------------------------------------------------------------


class _ReadWithActions(_ReadTool):
    key = "example_reader_actions"
    actions = (
        ToolAction("export", "Export the list…", "Reads.", reads_only=True),
        ToolAction("use", "Use this one", "Reads.", reads_only=True, needs_row=True),
    )

    def run_action(self, service: _Service, key: str, rows: Any, query: Any) -> str:
        service.calls.append(f"action {key} {len(rows)}")
        return "Exported 4 names."


def test_a_tool_that_only_reads_keeps_its_more_menu(qtbot: Any) -> None:
    service = _Service()
    page, _specs = open_page(qtbot, service, _ReadWithActions())
    bar = page._view.shell.bar
    audit(qtbot, page, 5)
    assert bar.isVisible() and page.more_button.isVisible() and page.more_button.isEnabled()
    for widget in (bar.apply_button, bar.all_button, bar.selection_label, bar.undo_button):
        assert not widget.isVisible()
    page.table.selectRow(0)
    page.more_menu.aboutToShow.emit()
    assert [action.isEnabled() for action in page.more_menu.actions()] == [True, True]
    page.run_action("export")
    idle(qtbot, page)
    assert "action export 0" in service.calls
    # A tool that writes has the whole bar again; one that reads and offers nothing has none.
    page.open_tool(_LabelTool(), last_audit=None)
    assert bar.isVisible() and bar.apply_button.isVisible() and bar.selection_label.isVisible()
    page.open_tool(_ReadTool(), last_audit=None)
    assert not bar.isVisible()


# -- leaving while a change is planned ------------------------------------------------------------


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


class _MergeTool(_LabelTool):
    """Its More menu has an action that writes."""

    key = "example_merges"
    name = "Example merges"
    actions = (ToolAction("merge", "Merge…", "Writes.", writes="write"),)

    def run_action(self, service: _Service, key: str, rows: Any, query: Any) -> PreviewOutcome:
        service.calls.append(f"plan {key}")
        service.planning.set()
        service.gate.wait(20)
        spec = WriteConfirmationSpec(title="Merge", summary="", rows=(), steps=("Write.",))
        return PreviewOutcome(spec, 1, "Ready.")

    def apply_action(
        self, service: _Service, key: str, preview: PreviewOutcome, progress: Any
    ) -> ApplyOutcome:
        service.calls.append(f"write {key}")
        return ApplyOutcome("Merged.", "op-merge", 1)


class _OtherTool(_LabelTool):
    key = "example_other"
    name = "Another example"


class _Tools:
    """The Tools page with three made-up tools; it records what each confirmation stood over."""

    def __init__(self, qtbot: Any, factory: SessionFactory) -> None:
        self.service = _Service()
        self.asked: list[tuple[str, str, bool]] = []
        self.meanwhile: Callable[[], None] = lambda: None
        self.answer = True
        self.page = ToolsWorkspace(
            factory,
            lambda: self.service,
            ToolsCallbacks(
                open_dialog=lambda _key: None,
                show_help=lambda _topic: None,
                open_plex_setup=lambda: None,
                wrote=lambda _key: None,
            ),
            plex_enabled=lambda: False,
            defer_reads=lambda: True,
            confirm=self._confirm,
        )
        qtbot.addWidget(self.page)
        self.page.resize(1080, 680)
        self.page.show()

    def _confirm(self, _parent: Any, spec: WriteConfirmationSpec) -> bool:
        run = self.page.run_page
        self.meanwhile()
        _spin()
        assert run.adapter is not None
        self.asked.append((spec.title, run.adapter.name, run.isVisible()))
        return self.answer


@pytest.fixture
def tools(
    qtbot: Any, session_factory: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> Iterator[_Tools]:
    for adapter in (_LabelTool(), _MergeTool(), _OtherTool()):
        monkeypatch.setitem(tools_module.ADAPTERS, adapter.key, adapter)
    made = _Tools(qtbot, session_factory)
    yield made
    made.service.gate.set()
    made.page.shutdown()


def _plan(qtbot: Any, tools: _Tools, key: str, start: Callable[[Any], None]) -> Any:
    tools.page.open_tool(key)
    page = tools.page.run_page
    audit(qtbot, page, 5)
    tools.service.gate.clear()
    start(page)
    qtbot.waitUntil(tools.service.planning.is_set)
    return page


def _settle(qtbot: Any, tools: _Tools) -> None:
    tools.service.gate.set()
    idle(qtbot, tools.page.run_page)
    _spin()
    idle(qtbot, tools.page.run_page)


def test_back_while_a_change_is_planned_asks_nothing_and_writes_nothing(
    qtbot: Any, tools: _Tools
) -> None:
    page = _plan(qtbot, tools, "example_labels", lambda page: page.apply_button.click())
    page.back_button.click()
    assert not page.isVisible()
    _settle(qtbot, tools)
    assert tools.asked == [] and not any("apply" in call for call in tools.service.calls)
    # Back on the tool: it says what became of the plan, and the ticks are kept.
    assert "Nothing was changed, because you left" in page.message_label.text()
    assert len(page.checked_rows()) == 4 and page.apply_button.isEnabled()


def test_another_tool_opened_while_a_change_is_planned_gives_the_plan_up(
    qtbot: Any, tools: _Tools
) -> None:
    page = _plan(qtbot, tools, "example_labels", lambda page: page.apply_button.click())
    tools.page.open_tool("example_other")
    assert tools.page.pending_tool == "example_other"
    _settle(qtbot, tools)
    assert tools.asked == [] and not any("apply" in call for call in tools.service.calls)
    assert page.adapter is tools_module.ADAPTERS["example_other"]
    assert "left" not in page.message_label.text()  # nothing about the first tool here


def test_a_writing_action_that_was_left_neither_asks_nor_offers_its_undo_elsewhere(
    qtbot: Any, tools: _Tools
) -> None:
    page = _plan(qtbot, tools, "example_merges", lambda page: page.run_action("merge"))
    tools.page.open_tool("example_other")
    _settle(qtbot, tools)
    assert tools.asked == [] and "write merge" not in tools.service.calls
    assert page.adapter is tools_module.ADAPTERS["example_other"]
    assert page._undo_operation is None and not page.undo_button.isVisible()


@pytest.mark.parametrize(
    ("key", "start", "written"),
    [
        ("example_labels", lambda page: page.apply_button.click(), "apply track 0000"),
        ("example_merges", lambda page: page.run_action("merge"), "write merge"),
    ],
)
@pytest.mark.parametrize("answer", [True, False])
def test_no_tool_opens_under_a_confirmation(
    qtbot: Any, tools: _Tools, key: str, start: Any, written: str, answer: bool
) -> None:
    tools.answer = answer
    tools.meanwhile = lambda: tools.page.open_tool("example_other")
    page = _plan(qtbot, tools, key, start)
    name = page.adapter.name
    _settle(qtbot, tools)
    # The question stood over its own tool, and the answer counted for that tool only.
    assert [(asked[1], asked[2]) for asked in tools.asked] == [(name, True)]
    assert any(call.startswith(written) for call in tools.service.calls) is answer
    qtbot.waitUntil(lambda: page.adapter is tools_module.ADAPTERS["example_other"])
    assert page._undo_operation is None and tools.page.pending_tool is None


def test_leaving_while_a_confirmed_write_runs_does_not_stop_it(qtbot: Any, tools: _Tools) -> None:
    page = _plan(qtbot, tools, "example_labels", lambda page: page.apply_button.click())
    tools.service.gate.set()
    qtbot.waitUntil(lambda: page.writing or bool(tools.asked))
    qtbot.waitUntil(lambda: any("apply" in call for call in tools.service.calls))
    page.back_button.click()
    _settle(qtbot, tools)
    assert "Repaired 4 files." in page.message_label.text()
