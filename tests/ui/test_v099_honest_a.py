"""0.9.9: the shared page claims only what a check or a write has proven.

* A stopped check never becomes a whole one, whatever happens to the rows it found.
* The check of a part (a folder, an artist) never says "OK" for the library.
* A file that is not read again after a write is not done, and a file that a write could not put
  back is never "left unchanged".

Everything is synthetic.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v099a_release_ids import _BROKEN, _KEPT, _STALE
from tests.ui.test_v099a_release_ids import _Service as _ReleaseService
from tests.ui.test_v099a_tool_page import _CardTool, _LabelTool, _Service
from tests.ui.tool_pages import apply, idle, open_page
from tests.ui.tool_stand_in import StandIn

from beatneat.application.tool_states import read_tool_states
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.ui_state_repository import (
    ToolAuditRecord,
    ToolAuditRepository,
)
from beatneat.messages import Catalog, current_catalog, using_catalog
from beatneat.ui import messages_tools_shared as labels
from beatneat.ui import tools_workspace as tools_module
from beatneat.ui.release_ids_tool import ReleaseIdsTool
from beatneat.ui.tool_catalog import ADAPTERS
from beatneat.ui.tool_model import (
    AuditOutcome,
    Change,
    PreviewOutcome,
    ToolAction,
    ToolFilter,
    ToolRow,
)
from beatneat.ui.tool_page_view import on_new_page
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW
from beatneat.ui.tools_list import row_facts
from beatneat.ui.tools_workspace import ToolsCallbacks, ToolsWorkspace
from beatneat.ui.whole_check_tool import write_problems
from beatneat.ui.write_cover_page import WriteCoverTool

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
_FOLDER = "M:/Music/Paper Moons"


def _change(key: str) -> ToolRow:
    return ToolRow(key, (key, ""), "", change=Change("Best Of", "Paper Moons"))


class _Folders(_LabelTool):
    """Synthetic: it can check one folder. Each check gives the next of ``outcomes``."""

    key = "example_folders"
    cancellable = resumable = True
    actions = ()
    filters = (
        ToolFilter("folder", "Look in", browse="folder"),
        ToolFilter("kind", "Kind", kind="choice", choices=(("Every kind", ""), ("One", "one"))),
        ToolFilter("below", "Read", kind="choice", choices=(("Also below", True), ("Here", False))),
        ToolFilter("find", "Find", live=True, match=lambda row, value: value in row.key),
    )

    def __init__(self, *outcomes: AuditOutcome) -> None:
        self.outcomes = list(outcomes)

    def audit(  # type: ignore[override]
        self,
        service: _Service,
        progress: Any,
        is_cancelled: Callable[[], bool],
        *,
        query: Any,
        offset: int = 0,
    ) -> AuditOutcome:
        return self.outcomes.pop(0)

    def found_text(self, found: int) -> str:
        return f"{found} labels to put right" if found else "Every label is right"


def _found(*keys: str, **facts: Any) -> AuditOutcome:
    rows = tuple(_change(key) for key in keys)
    return AuditOutcome(rows, f"{len(rows)} to repair", "", len(rows), **facts)


def _tools(qtbot: Any, factory: Any) -> ToolsWorkspace:
    workspace = ToolsWorkspace(
        factory,
        lambda: _Service(),
        ToolsCallbacks(lambda _key: None, lambda _topic: None, lambda: None, lambda _key: None),
        plex_enabled=lambda: True,
        defer_reads=lambda: True,
        confirm=lambda _parent, _spec: True,
    )
    qtbot.addWidget(workspace)
    workspace.show()
    return workspace


def _check(qtbot: Any, page: ToolRunPage) -> None:
    before = page._audited_at
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audited_at not in (None, before))


# A stopped check -------------------------------------------------------------------------------


@pytest.mark.parametrize("folder", ["", _FOLDER], ids=["library", "folder"])
@pytest.mark.parametrize("goes_on", [True, False], ids=["paused", "cancelled"])
def test_a_stopped_check_stays_one_after_its_rows_are_done(
    qtbot: Any, folder: str, goes_on: bool
) -> None:
    stopped = _found("a", read=100, total=240, cancelled=True, next_offset=100 if goes_on else None)
    page, _specs = open_page(qtbot, _Service(), _Folders(stopped))
    counted: list[tuple[Any, ...]] = []
    page.audited.connect(lambda *facts: counted.append(facts))
    page.recounted.connect(lambda *facts: counted.append(facts))
    page.set_filter_values({"folder": folder})
    _check(qtbot, page)
    page.set_checked(["a"])
    page.apply_button.click()  # a paused page stands on Check, and Apply works there too
    idle(qtbot, page, lambda: page._applied is not None)
    assert page.rows == ()
    assert page.headline_label.text() == "Nothing to change so far"
    note = page.note_label.text()
    assert "Check again for the rest" in note
    assert note.startswith("Ended after 100 of 240 · ") and "Checked" not in note
    assert page.steps.fact(PAGE_REVIEW) == "Not finished"
    assert str(page.steps.marks[PAGE_REVIEW].property("step")) == "partial"
    # The last whole check stays the saved one.
    assert counted == []


@pytest.mark.parametrize("goes_on", [True, False], ids=["paused", "cancelled"])
@pytest.mark.parametrize("key", sorted(ADAPTERS))
def test_no_tool_calls_a_stopped_or_open_check_all_clear(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: str, goes_on: bool
) -> None:
    """Every registered tool, in its own words: on the page, in the saved result and so in the
    list of tools at the next start."""

    tool = StandIn(ADAPTERS[key])
    monkeypatch.setitem(tools_module.ADAPTERS, key, tool)
    if key == "folder_art":  # the list of tools makes this one itself
        monkeypatch.setattr(ToolsWorkspace, "_folder_art_tool", lambda _self: tool)
    factory = create_session_factory(create_database(tmp_path / "saved.sqlite3"))
    before = ToolAuditRecord(NOW, 240, "240 to put right")
    with factory.begin() as session:
        ToolAuditRepository(session).save(key, before)

    def saved() -> ToolAuditRecord:
        with factory() as session:
            return ToolAuditRepository(session).load_all()[key]

    workspace = _tools(qtbot, factory)
    try:
        workspace.open_tool(key)
        page = workspace.run_page
        page._ask = lambda *_question: True  # a new check gives up the results of a stopped one
        for spec in tool.filters:
            if spec.kind == "cards":
                page.set_filter_values({spec.key: spec.choices[-1][1]})
        away = tool.row("away", selectable=False, unread=True, left_out="The drive was away.")
        stopped = AuditOutcome(
            (tool.row("one"),),
            "1 found",
            "",
            1,
            cancelled=True,
            read=100,
            total=240,
            next_offset=100 if goes_on else None,
        )
        clear = {str(labels.TOOL_PAGE_NONE_LEFT()), str(labels.TOOL_PAGE_FACT_NOTHING())}
        if hasattr(tool, "found_text"):
            clear.add(str(tool.found_text(0)))
        clear.discard("")

        def claims_nothing() -> None:
            said = page.headline_label.text()
            assert not [words for words in clear if words in said], said
            if page._view is not None:
                assert page._view.shell.outcome.tone != "success"
                assert page.steps.fact(PAGE_REVIEW) not in clear
                assert str(page.steps.marks[PAGE_REVIEW].property("step")) != "done"

        for rows, heading in (
            ((), "Nothing to change so far"),
            ((away,), "1 not checked"),
        ):
            if page.check_paused():
                page._cancel_now()  # else it asks whether to go on
            tool.outcomes = [replace(stopped, rows=(*stopped.rows, *rows))]
            _check(qtbot, page)
            claims_nothing()
            if on_new_page(tool) and page.apply_button.isVisible():
                page.set_checked(["one"])
                page.apply_button.click()
                idle(qtbot, page, lambda: page._applied is not None)
                assert [row.key for row in page.rows] == [row.key for row in rows]
                assert page.headline_label.text() == heading
                claims_nothing()
            kept = saved()
            assert (kept.at, kept.found, kept.summary) == (before.at, before.found, before.summary)
        if page.check_paused():
            page._cancel_now()
        if not on_new_page(tool):
            return  # the older look has no count of what was left open
        # A whole check that found nothing, but could not read one: neither page nor list say OK.
        tool.outcomes = [AuditOutcome((away,), "Nothing found", "", 0, read=240, total=240)]
        _check(qtbot, page)
        assert page.headline_label.text() == "1 not checked"
        claims_nothing()
        if page.checked_whole:  # not when the page has cards
            assert (saved().found, saved().unread, saved().clear) == (0, 1, False)
            assert "1 not checked" in saved().summary
        # One folder, one artist or one kind never speaks for the tool.
        kept = saved()
        for spec in tool.filters:
            if spec.live or spec.kind not in {"text", "choice"}:
                continue
            some = "Paper Moons" if spec.kind == "text" else spec.choices[-1][1]
            page.set_filter_values({spec.key: some})
            tool.outcomes = [AuditOutcome((tool.row("one"),), "1 found", "", 1, read=1, total=1)]
            _check(qtbot, page)
            assert not page.checked_whole and saved() == kept, spec.key
            page.set_filter_values({spec.key: "" if spec.kind == "text" else spec.choices[0][1]})
        state = read_tool_states(factory, now=datetime.now(UTC))[key]
        assert row_facts(key, state, datetime.now(UTC)).attention
    finally:
        workspace.shutdown()


def test_a_check_stopped_at_its_first_file_read_none(qtbot: Any) -> None:
    page, _specs = open_page(
        qtbot, _Service(), _Folders(_found(read=0, total=500, cancelled=True, next_offset=0))
    )
    _check(qtbot, page)
    page._cancel_now()
    assert page.steps.fact(PAGE_CHECK) in {"0 read", "Paused"}
    page.audit_run.cancel()
    page._update()
    assert page.steps.fact(PAGE_CHECK) == "0 read"


# The check of a part ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("chosen", "whole"),
    [
        ({}, True),
        ({"find": "a"}, True),  # a live filter only narrows the list
        ({"folder": " "}, True),
        ({"folder": _FOLDER}, False),
        ({"kind": "one"}, False),
        ({"below": False}, False),
        ({"folder": _FOLDER, "kind": "one"}, False),
    ],
)
def test_a_page_knows_whether_it_checked_everything(
    qtbot: Any, chosen: dict[str, Any], whole: bool
) -> None:
    page, _specs = open_page(qtbot, _Service(), _Folders(_found()))
    assert not page.checked_whole  # nothing was checked yet
    page.set_filter_values(chosen)
    _check(qtbot, page)
    assert page.checked_whole is whole


def test_a_tool_can_say_which_scope_is_the_whole(qtbot: Any) -> None:
    class _Whole(_CardTool):
        def whole_scope(self, query: Any) -> bool:
            return bool(query["scope"] == "all")

    for tool, scope, whole in (
        (_Whole(), "all", True),
        (_Whole(), "folder", False),
        (_CardTool(), "all", False),  # a card covers a part until a tool says otherwise
    ):
        page, _specs = open_page(qtbot, _Service(), tool)
        page.set_filter_values({"scope": scope})
        _check(qtbot, page)
        assert page.checked_whole is whole
    # It reads the tracks that were chosen for it, never the library.
    assert not WriteCoverTool.whole_scope(None, {})  # type: ignore[arg-type]


def test_a_run_that_ended_at_its_limit_is_no_whole_check(qtbot: Any) -> None:
    for facts, whole in (
        ({"read": 500, "total": 500}, True),
        ({"read": 500, "total": 900, "more_available": True}, False),
        ({"read": 500, "total": 900, "more_available": True, "next_offset": 500}, False),
        # The list has a page of the results, but the service counted all of them.
        ({"read": 500, "total": 900, "more_available": True, "counts_whole": True}, True),
    ):
        page, _specs = open_page(qtbot, _Service(), _Folders(_found("a", **facts)))
        _check(qtbot, page)
        assert page.checked_whole is whole, facts


def test_the_list_of_tools_keeps_the_whole_check(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    adapter = _Folders(_found("c"), _found("a", "b"), _found("c"), _found(), _found("c"))
    monkeypatch.setitem(tools_module.ADAPTERS, adapter.key, adapter)
    workspace = _tools(qtbot, factory)

    def saved() -> int | None:
        with factory() as session:
            record = ToolAuditRepository(session).load_all().get(adapter.key)
        return None if record is None else record.found

    try:
        workspace.open_tool(adapter.key)
        page = workspace.run_page
        page.set_filter_values({"folder": _FOLDER})
        _check(qtbot, page)
        assert saved() is None  # a folder: the tool itself never ran
        page.set_filter_values({"folder": ""})
        _check(qtbot, page)
        assert saved() == 2
        # A folder with one wrong file, which is then repaired: the library still has its two.
        page.set_filter_values({"folder": _FOLDER})
        _check(qtbot, page)
        apply(qtbot, page, ["c"])
        assert saved() == 2
        # A whole check without findings, then a folder with one: the whole one stays, with its
        # time beside it.
        page.set_filter_values({"folder": ""})
        _check(qtbot, page)
        assert saved() == 0
        page.set_filter_values({"folder": _FOLDER})
        _check(qtbot, page)
        assert saved() == 0
    finally:
        workspace.shutdown()


# After a write ---------------------------------------------------------------------------------


class _Gone(_ReleaseService):
    """The files of the last write don't come back: their folder is away."""

    def audit_release_ids(self, **kwargs: Any) -> dict[str, Any]:
        if kwargs.get("paths"):
            self.calls.append(("audit", kwargs))
            return {"items": [], "summary": {"by_status": {}}}
        return super().audit_release_ids(**kwargs)


def test_a_file_that_is_not_read_again_is_not_done(qtbot: Any) -> None:
    page, _specs = open_page(qtbot, _Gone([_KEPT, _STALE]), ReleaseIdsTool())
    _check(qtbot, page)
    apply(qtbot, page, [_KEPT["path"], _STALE["path"]])
    assert page.left_open.unread == 2
    # Each file counts once: not checked, and no longer as one that can be repaired.
    assert page.headline_label.text() == "2 not checked"
    assert page.steps.fact(PAGE_REVIEW) == "2 not checked"
    assert page._view is not None and page._view.shell.outcome.tone == "neutral"
    assert [row.unread for row in page.rows] == [True, True]
    assert "not checked since the last write" in page.rows[0].left_out


def test_a_tool_that_names_every_row_it_read_loses_none(qtbot: Any) -> None:
    class _Refuses(_Folders):
        recheck_names_all = True  # its re-read names every row that it can read

        def recheck(self, *_args: Any, **_kwargs: Any) -> Sequence[ToolRow]:
            return ()

        def apply(self, *args: Any, **kwargs: Any) -> Any:
            done = super().apply(*args, **kwargs)
            return replace(done, count=1, written=("a",), left_out={"b": "Its file is open."})

    page, _specs = open_page(qtbot, _Service(), _Refuses(_found("a", "b", read=2)))
    _check(qtbot, page)
    apply(qtbot, page, ["a", "b"])
    assert [row.key for row in page.rows] == ["a", "b"]
    assert "not checked since" in page.rows[0].left_out
    assert page.rows[1].left_out == "Its file is open."
    assert page.headline_label.text() == "2 not checked"


_DOUBT = "1 file may have changed and could not be put back. Look in Activity."


@pytest.mark.parametrize("written", [0, 2])
@pytest.mark.parametrize("named", [True, False], ids=["file named", "only the write"])
def test_a_file_that_could_not_be_put_back_is_named(written: int, named: bool) -> None:
    failed = {"path": "M:/Music/a.mp3", "message": "The disk is full.", "recovery_required": named}
    fine = {"path": "M:/Music/b.mp3", "message": "In use.", "recovery_required": False}
    result = {
        "file_count": written,
        "failed_files": [failed, fine] if named else [fine],
        "failed_count": 2 if named else 1,
        "not_written": [{"path": "M:/Music/c.mp3"}],
        "recovery_required": True,
    }
    said = write_problems(result)
    assert said[:3] == (
        _DOUBT,
        "1 file failed and was left unchanged.",
        "1 file was not written and stays as it was.",
    )
    done = ReleaseIdsTool()._applied(result)
    assert "Nothing was written" not in done.message
    assert done.problems == said and done.count == written


def test_the_page_never_says_nothing_was_written_then(qtbot: Any) -> None:
    class _Broken(_ReleaseService):
        def execute_release_id_repair(self, **kwargs: Any) -> dict[str, Any]:
            path = str(kwargs["paths"][0])
            return {
                "status": "failed",
                "file_count": 0,
                "files": [],
                "failed_files": [{"path": path, "message": "Lost.", "recovery_required": True}],
                "failed_count": 1,
                "recovery_required": True,
            }

    page, _specs = open_page(qtbot, _Broken([_KEPT, _BROKEN]), ReleaseIdsTool())
    _check(qtbot, page)
    apply(qtbot, page, [_KEPT["path"]])
    text = page.message_label.text()
    assert text.startswith(_DOUBT) and "Nothing" not in text and "unchanged" not in text
    assert page._view is not None and page._view.shell.outcome.tone == "danger"


# Failures and languages ------------------------------------------------------------------------


@pytest.mark.parametrize("phase", ["choose", "action"])
def test_a_lost_choice_may_have_been_saved(qtbot: Any, phase: str) -> None:
    class _Saves(_Folders):
        actions = (
            ToolAction("keep", "Keep it", "Saves a decision."),
            ToolAction("list", "List", "Reads.", reads_only=True),
        )

    page, _specs = open_page(qtbot, _Service(), _Saves(_found("a")))
    _check(qtbot, page)
    page._runner_action = "keep"
    page._on_failed(phase, "The server is gone.")
    text = page.message_label.text()
    assert "The server is gone." in text and "It may have been saved anyway. Check again." in text
    assert "Nothing was written" not in text
    if phase == "action":
        page._runner_action = "list"  # it only reads
        page._on_failed(phase, "The server is gone.")
        assert "Nothing was written." in page.message_label.text()


def test_undo_and_actions_answer_in_the_language_of_the_window(qtbot: Any) -> None:
    seen: list[str] = []

    class _Speaks(_Folders):
        actions = (ToolAction("fix", "Fix all", "Writes.", writes="write"),)

        def apply(self, *args: Any, **kwargs: Any) -> Any:
            seen.append(f"apply {current_catalog().language}")
            return super().apply(*args, **kwargs)

        def undo(self, *args: Any, **kwargs: Any) -> Any:
            seen.append(f"undo {current_catalog().language}")
            return super().undo(*args, **kwargs)

        def run_action(self, service: Any, key: str, rows: Any, query: Any) -> Any:
            seen.append(f"plan {current_catalog().language}")
            return self.preview(service, [_change("b")])

        def apply_action(self, service: Any, key: str, preview: Any, progress: Any) -> Any:
            seen.append(f"action {current_catalog().language}")
            return super().apply(service, preview, progress)

    with using_catalog(Catalog("de")):
        page, _specs = open_page(qtbot, _Service(), _Speaks(_found("a", "b"), _found()))
        _check(qtbot, page)
        apply(qtbot, page, ["a"])
        page.undo()
        idle(qtbot, page, lambda: "undo de" in seen or "undo en" in seen)
        page.run_action("fix")
        idle(qtbot, page, lambda: any(item.startswith("action") for item in seen))
    assert seen == ["apply de", "undo de", "plan de", "action de"]


def test_a_reviewed_undo_answers_in_that_language_too(qtbot: Any) -> None:
    seen: list[str] = []

    class _Reviewed(_Folders):
        def needs_undo_review(self, _applied: Any) -> bool:
            return True

        def review_undo(self, _service: Any, applied: Any, _progress: Any) -> Any:
            seen.append(f"review {current_catalog().language}")
            return PreviewOutcome(self.undo_spec(applied), 1, "", context={})

        def undo_reviewed(self, *_args: Any) -> str:
            seen.append(f"undo {current_catalog().language}")
            return "Back."

    with using_catalog(Catalog("de")):
        page, _specs = open_page(qtbot, _Service(), _Reviewed(_found("a")))
        _check(qtbot, page)
        apply(qtbot, page, ["a"])
        page.undo()
        idle(qtbot, page, lambda: len(seen) == 2)
    assert seen == ["review de", "undo de"]
