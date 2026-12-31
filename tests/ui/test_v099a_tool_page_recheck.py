"""0.9.9: the list after a write, an Undo, a change of scope and a check that goes on.

One Apply takes a few hundred files; a check can read a whole library. So the page reads again
only what a write or an Undo touched, or marks it from what the write reported. Results of
another scope than the page shows cannot be applied, a tick never moves to another proposal, and
the numbers in the chips are never added up twice. Everything is synthetic.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from tests.ui.test_v099a_tool_page import _CardTool, _LabelTool, _Service
from tests.ui.tool_pages import apply, audit, cell, idle, log, open_page, row_of

import beatneat.ui.tools_workspace as tools_module
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.ui_state_repository import ToolAuditRecord, ToolAuditRepository
from beatneat.ui.tool_model import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    Change,
    PreviewOutcome,
    ToolAction,
    ToolFilter,
    ToolOption,
    ToolRow,
)
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_steps import PAGE_APPLY, PAGE_DONE, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.tools_workspace import ToolsCallbacks, ToolsWorkspace

_STALE = "Check again to go on."


def _track(number: int) -> str:
    return f"track {number:04}"


def _row(key: str, **more: Any) -> ToolRow:
    return ToolRow(
        key,
        (key, ""),
        "An example kept the old label.",
        **{"change": Change("Best Of", "Paper Moons"), **more},
    )


class _Again(_LabelTool):
    """Synthetic: it can read a few files again."""

    key = "example_again"

    def recheck(
        self,
        service: _Service,
        keys: Sequence[str],
        progress: Any,
        is_cancelled: Callable[[], bool],
        *,
        query: Any = None,
    ) -> Sequence[ToolRow]:
        service.calls.append("recheck " + ",".join(keys))
        if service.fail == "recheck":
            raise RuntimeError("The folder is away.")
        while service.fail == "wait" and not is_cancelled():
            threading.Event().wait(0.005)
        return [_row(key) for key in keys if key not in service.fixed]


def _again(qtbot: Any, service: _Service, adapter: Any = None) -> ToolRunPage:
    page, _specs = open_page(qtbot, service, adapter or _Again())
    audit(qtbot, page, service.count + 1)
    return page


def _view(page: ToolRunPage) -> Any:
    assert page._view is not None
    return page._view


def _keys(page: ToolRunPage) -> list[str]:
    return [row.key for row in page.rows]


def _ticks(page: ToolRunPage) -> list[str]:
    return [row.key for row in page.checked_rows()]


def _count(page: ToolRunPage, value: str) -> int | None:
    count = _view(page).chips["state"].count(value)
    return None if count is None else int(count)


# After a write ---------------------------------------------------------------------------------


@pytest.mark.parametrize("adapter", [_LabelTool, _Again], ids=["reported", "read again"])
def test_apply_and_undo_touch_only_the_written_rows(qtbot: Any, adapter: type[Any]) -> None:
    service = _Service(6)
    page = _again(qtbot, service, adapter())
    counted: list[tuple[str, int, str]] = []
    checked: list[str] = []
    page.recounted.connect(lambda *found: counted.append(found))
    page.audited.connect(lambda key, *_found: checked.append(key))
    again = ["recheck track 0001,track 0003"] if adapter is _Again else []

    apply(qtbot, page, [_track(1), _track(3)])
    assert service.calls[-1 - len(again) :] == ["apply track 0001,track 0003", *again]
    assert service.calls.count("audit") == 1, "the rest of the library is not read again"
    assert _keys(page) == [_track(0), _track(2), _track(4), _track(5), "other"]
    assert _count(page, "repair") == 4 and _count(page, "left") == 1
    assert page.headline_label.text() == "4 results left to change"
    assert "2 changed since then" in page.note_label.text()
    assert counted == [(adapter.key, 4, "4 results left to change")] and checked == []
    # The write's card stays in view, and the next Apply is ready at once.
    outcome = _view(page).shell.outcome
    assert page.current_step() == PAGE_DONE and outcome.isVisible()
    assert outcome.message_label.text() == "Repaired 2 files."
    page.set_checked([_track(0)])
    assert page.apply_button.isEnabled() and page.undo_button.isEnabled()

    page.undo_button.click()
    idle(qtbot, page, lambda: "undo op-1" in service.calls)
    assert service.calls.count("audit") == 1
    assert _keys(page) == [*(_track(number) for number in range(6)), "other"], "in their old order"
    assert _count(page, "repair") == 6 and "changed since" not in page.note_label.text()
    assert not page.undo_button.isVisible() and page.message_label.text() == "Undid the repair."


def test_a_check_that_keeps_what_it_finds_never_runs_without_a_click(qtbot: Any) -> None:
    """Such a check needs the writer: after a write the write's own result decides."""

    class Keeps(_Again):
        audit_uses_writer = True

    service = _Service(4)
    page = _again(qtbot, service, Keeps())
    apply(qtbot, page, [_track(1)])
    page.undo_button.click()
    idle(qtbot, page, lambda: "undo op-1" in service.calls)
    assert not any(call.startswith("recheck") for call in service.calls)
    assert service.calls.count("audit") == 1
    assert _track(1) in _keys(page)


def test_two_applies_in_a_row_keep_the_list_and_the_undo_of_the_last(qtbot: Any) -> None:
    service = _Service(5)
    page = _again(qtbot, service)
    apply(qtbot, page, [_track(0)])
    apply(qtbot, page, [_track(2)])
    assert _keys(page) == [_track(1), _track(3), _track(4), "other"]
    assert "2 changed since then" in page.note_label.text()
    service.fixed.discard(_track(2))
    page.undo_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 5)
    assert _keys(page) == [_track(1), _track(2), _track(3), _track(4), "other"]
    assert service.calls.count("audit") == 1


class _Partly(_LabelTool):
    """Synthetic: one of its files could not be written."""

    named = False

    def apply(self, service: _Service, preview: PreviewOutcome, progress: Any) -> ApplyOutcome:
        done = tuple(preview.context[:-1])
        service.fixed.update(done)
        return ApplyOutcome(
            f"Repaired {len(done)} files.",
            "op-1",
            len(done),
            problems=("1 could not be written.",),
            written=done if self.named else None,
        )


@pytest.mark.parametrize("named", [False, True])
def test_a_row_that_may_not_be_written_waits_for_the_next_check(qtbot: Any, named: bool) -> None:
    service = _Service()
    adapter = _Partly()
    adapter.named = named
    page = _again(qtbot, service, adapter)
    apply(qtbot, page, [_track(0), _track(1), _track(2)])
    done = [_track(0), _track(1)] if named else []
    waits = [key for key in (_track(0), _track(1), _track(2)) if key not in done]
    assert _keys(page) == [*waits, _track(3), "other"]
    assert all(not row.selectable for row in page.rows if row.key in waits)
    assert _ticks(page) == []
    page.set_filter_values({"state": "left"})
    assert cell(page, row_of(page, _track(2)), 2) == "Left out: not checked since the last write"
    # The next check knows.
    page.audit_button.click()
    idle(qtbot, page, lambda: page.rows[0].selectable)
    assert _keys(page) == [_track(2), _track(3), "other"]


@pytest.mark.parametrize("fail", ["recheck", "wait"])
def test_a_recheck_that_does_not_end_leaves_the_write_as_it_is(qtbot: Any, fail: str) -> None:
    service = _Service()
    page = _again(qtbot, service)
    page.set_checked([_track(0), _track(1)])
    service.fail = fail
    page.apply_button.click()
    if fail == "wait":
        qtbot.waitUntil(lambda: page._runner.phase == "recheck" and service.calls[-1][0] == "r")
        assert _view(page).shell.run_line.title_label.text() == (
            "Checking the 2 changed results again…"
        )
        assert _view(page).shell.run_line.property("writes") is not True
        assert page.cancel_button.isEnabled() and not page.apply_button.isEnabled()
        page.cancel_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 3)
    # The write named no problem, so its rows are done; its card and its Undo stay.
    assert _keys(page) == [_track(2), _track(3), "other"]
    outcome = _view(page).shell.outcome
    assert page.current_step() == PAGE_DONE and outcome.property("outcome") == "ok"
    assert page.undo_button.isEnabled() and page.audit_button.text() == "Check again"
    assert ("The folder is away." in log(page)) is (fail == "recheck")


class _BreaksOff(_Again):
    """Synthetic: the answer to its first write or Undo is lost half way."""

    lost = ("apply",)

    def apply(self, service: _Service, preview: PreviewOutcome, progress: Any) -> ApplyOutcome:
        if "apply" not in self.lost:
            return super().apply(service, preview, progress)
        service.calls.append("apply " + ",".join(preview.context))
        service.fixed.add(preview.context[0])
        raise RuntimeError("The server did not answer.")

    def undo(self, service: _Service, operation_id: str) -> str:
        if "undo" not in self.lost:
            return super().undo(service, operation_id)
        service.calls.append(f"undo {operation_id}")
        service.fixed.discard(sorted(service.fixed)[0])
        raise RuntimeError("The server did not answer.")


def test_a_write_that_breaks_off_reads_its_rows_again(qtbot: Any) -> None:
    """Something may have been written. Nothing of it keeps its tick under "Checked just now"."""

    service = _Service(5)
    page = _again(qtbot, service, _BreaksOff())
    apply(qtbot, page, [_track(1), _track(2)])
    assert service.calls[-2:] == ["apply track 0001,track 0002", "recheck track 0001,track 0002"]
    assert _keys(page) == [_track(0), _track(2), _track(3), _track(4), "other"]
    assert _ticks(page) == [] and _reason(page, _track(2))
    assert "1 changed since then" in page.note_label.text()
    # The card and the rail still say that Apply broke off.
    outcome = _view(page).shell.outcome
    assert outcome.property("outcome") == "danger" and outcome.isVisible()
    assert "The server did not answer." in outcome.message_label.text()
    assert page.current_step() == PAGE_APPLY and page.steps.stopped


def test_a_write_that_breaks_off_leaves_its_rows_out_when_they_cannot_be_read(
    qtbot: Any,
) -> None:
    service = _Service(4)

    class _NoRecheck(_BreaksOff):
        recheck = None  # type: ignore[assignment]

    page = _again(qtbot, service, _NoRecheck())
    apply(qtbot, page, [_track(1), _track(2)])
    waits = [row for row in page.rows if row.key in {_track(1), _track(2)}]
    assert [row.selectable for row in waits] == [False, False] and _ticks(page) == []
    assert all(row.left_out == "not checked since the last write" for row in waits)
    assert page.steps.stopped


def test_an_undo_that_breaks_off_reads_its_rows_again(qtbot: Any) -> None:
    service = _Service(4)
    adapter = _BreaksOff()
    adapter.lost = ("undo",)
    page = _again(qtbot, service, adapter)
    apply(qtbot, page, [_track(1), _track(2)])
    page.undo_button.click()
    idle(qtbot, page, lambda: len(service.calls) == 6)
    assert service.calls[-2:] == ["undo op-1", "recheck track 0001,track 0002"]
    assert _keys(page) == [_track(0), _track(1), _track(3), "other"] and _ticks(page) == []
    assert page.undo_button.isEnabled(), "the rest can still be undone"


def test_a_broken_change_for_the_whole_tool_puts_the_list_out_of_date(qtbot: Any) -> None:
    class _Breaks(_Whole):
        def apply_action(self, service: _Service, key: str, preview: Any, progress: Any) -> Any:
            raise RuntimeError("The server did not answer.")

    page = _again(qtbot, _Service(), _Breaks())
    page.run_action("merge")
    idle(qtbot, page, lambda: "did not answer" in page.message_label.text())
    assert not page.apply_button.isEnabled()
    assert _STALE in _view(page).shell.bar.why_label.text()


class _Few(_Again):
    """Synthetic: one Apply takes two rows."""

    preview_limit = 2


def test_only_what_one_apply_takes_is_read_again(qtbot: Any) -> None:
    service = _Service(5)

    class _Limited(_Few):
        def preview(self, service: _Service, rows: Sequence[ToolRow], *, query: Any = None) -> Any:
            return super().preview(service, rows[: self.preview_limit], query=query)

    page = _again(qtbot, service, _Limited())
    apply(qtbot, page)
    assert service.calls[-1] == "recheck track 0000,track 0001"
    assert _ticks(page) == [_track(2), _track(3), _track(4)], "the others stay for the next Apply"
    apply(qtbot, page)
    assert service.calls[-1] == "recheck track 0002,track 0003"
    assert service.calls.count("audit") == 1


def test_the_undo_of_an_earlier_write_reads_nothing_and_says_so(qtbot: Any) -> None:
    service = _Service()
    page = _again(qtbot, service)
    page.restore_recent_undo(ApplyOutcome("Repaired 3 files.", "op-9", 3))
    page.undo_button.click()
    idle(qtbot, page, lambda: "undo op-9" in service.calls)
    assert service.calls == ["audit", "undo op-9"] and len(page.rows) == 5
    assert page.message_label.text() == "Undid the repair."
    assert "Check again to list the files that Undo restored" in page.note_label.text()


def test_undo_without_a_check_or_a_scope_keeps_its_own_message(qtbot: Any) -> None:
    service = _Service()
    page, _specs = open_page(qtbot, service, _CardTool())
    page.restore_recent_undo(ApplyOutcome("Repaired 3 files.", "op-9", 3))
    page.undo_button.click()
    idle(qtbot, page, lambda: "undo op-9" in service.calls)
    assert page.message_label.text() == "Undid the repair."
    assert not any(call == "audit" for call in service.calls) and page.rows == ()


class _Stops(_Again):
    """Synthetic: its first check stops half way."""

    cancellable = resumable = True

    def audit(
        self,
        service: _Service,
        progress: Any,
        is_cancelled: Callable[[], bool],
        *,
        query: Any,
        offset: int = 0,
    ) -> AuditOutcome:
        service.calls.append(f"audit {offset}")
        rows = tuple(_row(_track(number)) for number in range(offset, offset + 3))
        return AuditOutcome(
            rows,
            "3 to repair",
            "3 read",
            3,
            cancelled=not offset,
            next_offset=None if offset else 3,
            read=offset + 3,
            total=6,
            counts={"repair": 3, "left": 1},
        )


def test_a_stopped_check_starts_over_after_a_write(qtbot: Any) -> None:
    service = _Service()
    page, _specs = open_page(qtbot, service, _Stops())
    audit(qtbot, page, 3)
    assert page._can_continue()
    page.set_checked([_track(1)])
    page.apply_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 2)
    # Where it stopped is counted in files; the write may have moved some.
    assert not page._can_continue() and page.audit_button.text() == "Check again"
    assert "Check again for the rest" in page.note_label.text()
    assert _count(page, "repair") == 2


# Another scope ---------------------------------------------------------------------------------


class _Options(_CardTool):
    key = "example_options"
    options = (
        ToolOption("deep", "Look twice", "The check reads it."),
        ToolOption("careful", "Slowly", "Only Apply reads it.", apply_only=True),
    )
    actions = (
        ToolAction("merge", "Merge", "Writes.", writes=True, on_checked=True),
        ToolAction("journal", "Show earlier changes", "Reads.", reads_only=True),
    )


def test_results_of_another_scope_cannot_be_applied(qtbot: Any) -> None:
    service = _Service()
    page, _specs = open_page(qtbot, service, _Options())
    page.set_filter_values({"scope": "all"})
    audit(qtbot, page, 5)
    bar = _view(page).shell.bar
    summary = _view(page).shell.summary
    assert page.apply_button.isEnabled() and not summary.stale_label.isVisible()

    page.set_filter_values({"scope": "folder", "folder": "C:/Other"})
    assert not page.apply_button.isEnabled() and _STALE in bar.why_label.text()
    assert summary.stale_label.isVisible() and _STALE in summary.stale_label.text()
    assert not summary.note_label.isVisible()
    assert page.steps.fact(PAGE_REVIEW) == "Out of date" and page.current_step() == PAGE_SCOPE
    assert page.audit_button.isEnabled() and page.audit_button.text() == "Check again"
    page.apply_checked()
    page.run_action("merge")
    # What the scope covers is read on a thread of its own, at any moment: it is no step.
    steps = [call for call in service.calls if not call.startswith("coverage")]
    assert not page.busy and steps == ["audit"], "nothing plans a change of the other scope"

    # The checked scope again: its results still hold.
    page.set_filter_values({"scope": "all", "folder": ""})
    assert page.apply_button.isEnabled() and not summary.stale_label.isVisible()
    assert page.current_step() == PAGE_REVIEW and len(_ticks(page)) == 4

    page._option_boxes["careful"].setChecked(True)
    assert page.apply_button.isEnabled(), "only Apply reads that option"
    page._option_boxes["deep"].setChecked(True)
    assert not page.apply_button.isEnabled() and _STALE in bar.why_label.text()
    page.audit_button.click()
    idle(qtbot, page, page.apply_button.isEnabled)
    assert page.out_of_date() == "" and page.steps.fact(PAGE_REVIEW) == "4 found"


def test_a_filter_of_the_list_leaves_the_results_valid(qtbot: Any) -> None:
    page = _again(qtbot, _Service())
    page.set_filter_values({"find": "0002"})
    assert page.out_of_date() == "" and page.apply_button.isEnabled()
    page.set_filter_values({"find": "", "state": "left"})
    assert page.out_of_date() == ""


class _Whole(_Again):
    """Synthetic: an action that changes something for the whole tool."""

    key = "example_whole"
    actions = (
        ToolAction("merge", "Merge", "Writes.", writes=True),
        ToolAction("forget", "Forget", "Saves.", needs_row=True),
    )

    def run_action(self, service: _Service, key: str, rows: Any, query: Any) -> Any:
        service.calls.append(f"plan {key}")
        if key == "forget":
            return ActionOutcome("Forgot it.", recheck=True)
        return self.preview(service, rows or [_row("everything")])

    def apply_action(self, service: _Service, key: str, preview: Any, progress: Any) -> Any:
        return ApplyOutcome("Merged.", "op-3", 1)


def test_a_change_for_the_whole_tool_puts_the_list_out_of_date(qtbot: Any) -> None:
    service = _Service()
    page = _again(qtbot, service, _Whole())
    page.run_action("merge")
    idle(qtbot, page, lambda: page.message_label.text() == "Merged.")
    assert service.calls.count("audit") == 1 and not page.apply_button.isEnabled()
    assert _STALE in _view(page).shell.bar.why_label.text()
    assert page.undo_button.isEnabled() and page.current_step() == PAGE_DONE
    page.undo_button.click()
    idle(qtbot, page, lambda: "undo op-3" in service.calls)
    assert not any(call.startswith("recheck") for call in service.calls)
    assert not page.apply_button.isEnabled(), "the undone rows are not known either"
    page.audit_button.click()
    idle(qtbot, page, page.apply_button.isEnabled)


def test_an_action_on_a_row_reads_that_row_again(qtbot: Any) -> None:
    service = _Service()
    page = _again(qtbot, service, _Whole())
    page.table.selectRow(1)
    service.fixed.add(_track(1))
    page.run_action("forget")
    idle(qtbot, page, lambda: len(page.rows) == 4)
    assert service.calls == ["audit", "plan forget", "recheck track 0001"]


# Ticks -----------------------------------------------------------------------------------------


class _Turn(_Again):
    """Synthetic: a saved choice changes what the other rows would do."""

    key = "example_turn"
    filters: tuple[ToolFilter, ...] = ()
    after: tuple[ToolRow, ...] = ()

    def audit(
        self, service: _Service, progress: Any, is_cancelled: Any, *, query: Any
    ) -> AuditOutcome:
        service.calls.append("audit")
        first = tuple(_row(key, payload="a label") for key in ("a", "b", "c", "d"))
        rows = self.after if service.calls.count("audit") > 1 else first
        return AuditOutcome(rows, "4 to repair", "4 read", 4)

    def choices(self, row: ToolRow) -> tuple[str, ...]:
        return ("Paper Moons", "Best Of")

    def choose(self, service: _Service, row: ToolRow, value: str) -> str:
        service.calls.append(f"choose {row.key}")
        return "Saved."


class _TurnAgain(_Turn):
    def recheck(self, service: _Service, keys: Any, *_args: Any, query: Any = None) -> Any:
        service.calls.append("recheck " + ",".join(keys))
        return [_row(key, change=Change("Best Of", "Lantern Song")) for key in keys]


def test_a_tick_stays_only_on_the_change_it_was_given_for(qtbot: Any) -> None:
    service = _Service()

    class _Whole(_Turn):
        recheck = None  # type: ignore[assignment]
        after = (
            _row("a", change=Change("Best Of", "Lantern Song")),
            _row("b", change=Change("Best Of", "Harbor")),
            _row("c", needs_choice=True, payload="a label"),
            _row("d", payload="a label"),
            _row("e", payload="a label"),
        )

    page, _specs = open_page(qtbot, service, _Whole())
    audit(qtbot, page, 4)
    page.set_checked(["a", "b", "c", "d"])
    page.choose(page.rows[0], "Lantern Song")
    idle(qtbot, page, lambda: service.calls.count("audit") == 2)
    # Its own choice, and the one that did not change. Not "b" (another value), "c" (it may
    # lose something now) or "e" (new).
    assert _ticks(page) == ["a", "d"]


def test_a_saved_choice_reads_only_its_own_row_again(qtbot: Any) -> None:
    service = _Service()
    page, _specs = open_page(qtbot, service, _TurnAgain())
    audit(qtbot, page, 4)
    page.choose(page.rows[1], "Lantern Song")
    idle(qtbot, page, lambda: "recheck b" in service.calls)
    assert service.calls == ["audit", "choose b", "recheck b"]
    assert _keys(page) == ["a", "b", "c", "d"] and _ticks(page) == ["a", "b", "c", "d"]
    assert cell(page, 1, 2) == "Best Of → Lantern Song"


def test_a_file_that_still_needs_a_change_after_a_write_is_not_ticked(qtbot: Any) -> None:
    service = _Service()
    page, _specs = open_page(qtbot, service, _TurnAgain())
    audit(qtbot, page, 4)
    apply(qtbot, page, ["a", "b"])
    assert _keys(page) == ["a", "b", "c", "d"] and _ticks(page) == []
    page.set_checked(["b"])
    assert page.apply_button.isEnabled()


class _Groups(_Again):
    """Synthetic: every row stands for a group; its cells do not say what the group holds."""

    key = "example_groups"
    filters: tuple[ToolFilter, ...] = ()
    # What the groups are after the write ({key: payload}; a key that is not here is done).
    now: dict[str, Any] = {}  # noqa: RUF012
    outcome = ApplyOutcome("Done.", "op-1", 1)

    def audit(
        self, service: _Service, progress: Any, is_cancelled: Any, *, query: Any
    ) -> AuditOutcome:
        service.calls.append("audit")
        rows = tuple(_row(key, payload={"files": 2}) for key in ("a", "b", "c", "d"))
        return AuditOutcome(rows, "4 to repair", "4 read", 4)

    def recheck(self, service: _Service, keys: Any, *_args: Any, query: Any = None) -> Any:
        service.calls.append("recheck " + ",".join(keys))
        return [_row(key, payload=self.now[key]) for key in keys if key in self.now]

    def apply(self, service: _Service, preview: PreviewOutcome, progress: Any) -> ApplyOutcome:
        service.calls.append("apply " + ",".join(preview.context))
        return self.outcome


def _groups(qtbot: Any, outcome: ApplyOutcome, now: dict[str, Any] | None) -> ToolRunPage:
    """The page after ``outcome`` for a, b and c; d was not ticked for that Apply but waits."""

    adapter = _Groups()
    adapter.outcome = outcome
    if now is None:
        adapter.recheck = None  # type: ignore[assignment, method-assign]
    else:
        adapter.now = now
    page, _specs = open_page(qtbot, _Service(), adapter)
    audit(qtbot, page, 4)
    apply(qtbot, page, ["a", "b", "c"])
    return page


def _reason(page: ToolRunPage, key: str) -> str:
    """What the page says of a row that came back: in its tick cell and in the detail pane."""

    page.table.selectRow(row_of(page, key))
    item = page.table.item(row_of(page, key), 0)
    assert item is not None
    why = _view(page).why.note
    assert item.toolTip() and item.toolTip() in why.text() and not why.isHidden()
    assert item.data(Qt.ItemDataRole.AccessibleDescriptionRole) == item.toolTip()
    return item.toolTip()


def test_a_row_left_out_as_changed_comes_back_unticked_with_its_reason(qtbot: Any) -> None:
    """One more file joined the group after the check. The cells look the same, so the next
    click would write what nobody confirmed."""

    outcome = ApplyOutcome(
        "Repaired 1 group. 1 was left out.",
        "op-1",
        1,
        written=("a", "c"),
        left_out={"b": "One more file joined it since the check."},
    )
    page = _groups(qtbot, outcome, {"b": {"files": 3}})
    assert _keys(page) == ["b", "d"] and _ticks(page) == []
    assert _reason(page, "b") == "One more file joined it since the check."
    assert "1 came back without its tick: select it to see why" in page.note_label.text()
    page.set_checked(["b"])
    assert page.apply_button.isEnabled(), "the person can look at it and tick it again"


@pytest.mark.parametrize("read_again", [True, False], ids=["read again", "reported"])
@pytest.mark.parametrize(
    "outcome",
    [
        ApplyOutcome("Refused.", None, 0, problems=("Nothing was written.",)),
        ApplyOutcome("Repaired 1.", "op-1", 1, problems=("2 failed.",), written=("a",)),
        ApplyOutcome("Repaired 1. 2 not confirmed.", "op-1", 1),
    ],
    ids=["refused", "failed", "not confirmed"],
)
def test_what_a_write_did_not_do_never_keeps_its_tick(
    qtbot: Any, outcome: ApplyOutcome, read_again: bool
) -> None:
    same = {key: {"files": 2} for key in ("a", "b", "c")}
    for key in outcome.written or ():
        del same[key]
    page = _groups(qtbot, outcome, same if read_again else None)
    assert _keys(page) == [*same, "d"] and _ticks(page) == []
    why = (
        "The last change did not include it, so its tick is gone."
        if read_again
        else "It is not known whether the last change reached it. Check again to see."
    )
    assert {_reason(page, key) for key in same} == {why}
    page.set_checked(["d"])
    assert _ticks(page) == ["d"]


@pytest.mark.parametrize(
    ("payload", "kept"),
    [({"files": 2}, True), ({"files": 3}, False), (None, False)],
    ids=["the same", "another", "nothing to compare"],
)
def test_only_an_unchanged_row_that_was_not_reached_keeps_its_tick(
    qtbot: Any, payload: Any, kept: bool
) -> None:
    outcome = ApplyOutcome("Cancelled.", "op-1", 1, written=("a",), not_reached=("c",))
    page = _groups(qtbot, outcome, {"b": {"files": 2}, "c": payload})
    assert _keys(page) == ["b", "c", "d"] and _ticks(page) == (["c"] if kept else [])
    if not kept:
        assert _reason(page, "c") == (
            "It is not what you confirmed any more, so its tick is gone. Look at it first."
        )


def test_a_row_that_was_not_reached_needs_no_second_check(qtbot: Any) -> None:
    """Without a ``recheck`` it stays as it was listed: the write never got to it."""

    outcome = ApplyOutcome("Cancelled.", "op-1", 1, written=("a",), not_reached=("c",))
    page = _groups(qtbot, outcome, None)
    assert _ticks(page) == ["c"]
    assert [row.key for row in page.rows if row.selectable] == ["c", "d"]


def test_a_tool_can_say_what_its_proposal_is(qtbot: Any) -> None:
    """Its payload holds the time of the check: that alone is no other proposal."""

    class _Timed(_Groups):
        outcome = ApplyOutcome("Cancelled.", "op-1", 1, written=("a",), not_reached=("b", "c"))

        def proposal(self, row: ToolRow) -> object:
            return row.payload.get("files")

    adapter = _Timed()
    adapter.now = {"b": {"files": 2, "read": "10:02"}, "c": {"files": 3, "read": "10:02"}}
    page, _specs = open_page(qtbot, _Service(), adapter)
    audit(qtbot, page, 4)
    apply(qtbot, page, ["a", "b", "c"])
    assert _ticks(page) == ["b"]


def test_a_check_that_ran_by_itself_ticks_nothing_new(qtbot: Any) -> None:
    """The person has not seen a row that such a check adds."""

    service = _Service()

    class _Grows(_Turn):
        recheck = None  # type: ignore[assignment]
        after = (_row("a"), _row("e"))

    page, _specs = open_page(qtbot, service, _Grows())
    audit(qtbot, page, 4)
    page.choose(page.rows[0], "Lantern Song")
    idle(qtbot, page, lambda: service.calls.count("audit") == 2)
    assert _keys(page) == ["a", "e"] and _ticks(page) == ["a"]


def test_a_check_that_fails_leaves_the_ticks_as_they_were(qtbot: Any) -> None:
    """The list stays, and so does what the person took out of it."""

    service = _Service(4)
    page = _again(qtbot, service)
    page.set_checked([_track(1)])
    service.fail = "audit"
    page.audit_button.click()
    idle(qtbot, page, lambda: page.steps.stopped)
    assert _ticks(page) == [_track(1)]
    service.fail = ""
    page.audit_button.click()
    idle(qtbot, page, lambda: service.calls.count("audit") == 3)
    assert len(_ticks(page)) == 4, "a new check starts with its own ticks"


def test_a_write_that_changed_nothing_is_not_counted_as_a_change(qtbot: Any) -> None:
    refused = ApplyOutcome("Refused.", None, 0, problems=("Nothing was written.",))
    page = _groups(qtbot, refused, {key: {"files": 2} for key in ("a", "b", "c")})
    assert "changed since then" not in page.note_label.text()
    some = ApplyOutcome("Repaired 1.", "op-1", 1, problems=("2 failed.",))
    page = _groups(qtbot, some, {key: {"files": 2} for key in ("b", "c")})
    assert "1 changed since then" in page.note_label.text()


# Counts ----------------------------------------------------------------------------------------


class _Paged(_LabelTool):
    """Synthetic: its service counts the whole result with every page."""

    key = "example_paged"
    pages = True
    filters = (_LabelTool.filters[0],)

    def audit(
        self, service: _Service, progress: Any, is_cancelled: Any, *, query: Any, offset: int = 0
    ) -> AuditOutcome:
        rows = tuple(_row(_track(offset + number)) for number in range(3))
        more = offset < 6
        return AuditOutcome(
            rows,
            "9 to repair",
            "9 read",
            9,
            more_available=more,
            next_offset=offset + 3 if more else None,
            counts={"repair": 9, "left": 1},
        )


def test_load_more_never_adds_up_the_counts_of_the_whole_result(qtbot: Any) -> None:
    page, _specs = open_page(qtbot, _Service(), _Paged())
    audit(qtbot, page, 3)
    for rows in (6, 9):
        page.load_more()
        idle(qtbot, page, lambda rows=rows: len(page.rows) == rows)
        assert (_count(page, "repair"), _count(page, "left")) == (9, 1)


@pytest.mark.parametrize("whole", [False, True])
def test_a_check_that_goes_on_adds_only_what_it_read_since(qtbot: Any, whole: bool) -> None:
    class _Counts(_Stops):
        def audit(self, *args: Any, **more: Any) -> AuditOutcome:
            return replace(super().audit(*args, **more), counts_whole=whole)

    page, _specs = open_page(qtbot, _Service(), _Counts())
    audit(qtbot, page, 3)
    page.continue_audit()
    idle(qtbot, page, lambda: len(page.rows) == 6)
    assert _count(page, "repair") == (3 if whole else 6)


# Focus -----------------------------------------------------------------------------------------


def _focus() -> QWidget | None:
    return QApplication.focusWidget()


@pytest.mark.parametrize("ending", ["declined", "cancelled", "refused"])
def test_the_keyboard_goes_to_cancel_and_back_to_apply(qtbot: Any, ending: str) -> None:
    service = _Service()
    page, _specs = open_page(qtbot, service, _Again(), confirm=lambda _spec: False)
    audit(qtbot, page, 5)
    page.activateWindow()
    qtbot.waitUntil(page.isActiveWindow)
    page.apply_button.setFocus()
    service.gate.clear()
    service.fail = "refuse" if ending == "refused" else ""
    QTest.keyClick(page.apply_button, Qt.Key.Key_Return)
    qtbot.waitUntil(service.planning.is_set)
    assert _focus() is page.cancel_button
    if ending == "cancelled":
        QTest.keyClick(page.cancel_button, Qt.Key.Key_Return)
    service.gate.set()
    idle(qtbot, page)
    assert _focus() is page.apply_button and len(_ticks(page)) == 4


def test_after_a_no_a_mouse_click_on_apply_leaves_the_focus_there_too(qtbot: Any) -> None:
    service = _Service()
    page, _specs = open_page(qtbot, service, _Again(), confirm=lambda _spec: False)
    audit(qtbot, page, 5)
    page.activateWindow()
    qtbot.waitUntil(page.isActiveWindow)
    page.table.setFocus()
    qtbot.mouseClick(page.apply_button, Qt.MouseButton.LeftButton)
    idle(qtbot, page)
    assert _focus() is page.apply_button and len(_ticks(page)) == 4


# The list of tools -----------------------------------------------------------------------------


def test_the_saved_check_gets_the_new_number_and_keeps_its_time(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    adapter, service = _Again(), _Service()
    monkeypatch.setitem(tools_module.ADAPTERS, adapter.key, adapter)
    workspace = ToolsWorkspace(
        factory,
        lambda: service,
        ToolsCallbacks(
            open_dialog=lambda _key: None,
            show_help=lambda _topic: None,
            open_plex_setup=lambda: None,
            wrote=lambda _key: None,
        ),
        plex_enabled=lambda: False,
        defer_reads=lambda: True,
        confirm=lambda _parent, _spec: True,
    )
    qtbot.addWidget(workspace)
    workspace.show()

    def saved() -> ToolAuditRecord:
        with factory() as session:
            return ToolAuditRepository(session).load_all()[adapter.key]

    try:
        workspace.open_tool(adapter.key)
        page = workspace.run_page
        audit(qtbot, page, 5)
        checked = datetime.now(UTC) - timedelta(hours=3)
        with factory.begin() as session:
            ToolAuditRepository(session).save(adapter.key, replace(saved(), at=checked))
        apply(qtbot, page, [_track(0)])
        assert (saved().at, saved().found) == (checked, 3)
        assert saved().summary == "3 results left to change"
    finally:
        workspace.shutdown()
