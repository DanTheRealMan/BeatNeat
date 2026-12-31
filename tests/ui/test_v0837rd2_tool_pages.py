"""0.8.37 part RD2, stage 2: the five-step page's new slots.

The comment-frames, duplicate-copies and Plex-artist windows retired onto the page (their own
tests drive the page: test_v0757, test_v0761, test_v0762, test_v0763, test_v0766-0768,
test_v0789). This module covers what the page gained for them, with a fake adapter:

* a **write action** in the More menu (drawn in write-text, after a separator): it plans, the one
  structured confirmation follows, and only then the adapter writes; a declined confirmation
  writes nothing; an action on the checked rows is enabled only while a checked row applies;
* a **removal tool**: the red removal button and its own words for Apply and Undo, the Undo's
  confirmation naming what the write took away (``ApplyOutcome.context``);
* the **origin**: a tool opened from another workspace goes back there.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from tests.ui.tool_pages import audit, idle, log, open_page, preview

from beatneat.ui.action_icons import REMOVE_ACTION, WRITE_ACTION_PROPERTY
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_run import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolAction,
    ToolRow,
)
from beatneat.ui.write_confirmation import WriteConfirmationSpec


def _spec(title: str, kind: str = "write") -> WriteConfirmationSpec:
    return WriteConfirmationSpec(
        title=title,
        summary="",
        rows=(),
        steps=("Write.",),
        kind=kind,  # type: ignore[arg-type]
    )


class FakeService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[str, ...]]] = []


class SlotTool:
    """A removal tool with a read action, a write action on the checked rows, and Restore."""

    key = "slot_tool"
    name = "Slot tool"
    description = "A fake tool for the page's slots."
    help_topic = "tools"
    columns = ("Name",)
    why_column = "Why"
    noun = "group"
    cancellable = False
    has_full_tool = False
    apply_kind = "remove"
    apply_text = "Remove copies…"
    undo_text = "Restore…"
    actions = (
        ToolAction("read", "Show earlier changes", "Reads the journal.", progress_text="Reading…"),
        ToolAction(
            "merge",
            "Merge the checked items…",
            "Plans the merge of the checked mergeable rows and asks first.",
            writes="write",
            on_checked=True,
            applies=lambda row: row.key.startswith("m"),
        ),
    )

    def audit(
        self, service: FakeService, progress: Any, is_cancelled: Callable[[], bool]
    ) -> AuditOutcome:
        service.calls.append(("audit", ()))
        rows = tuple(ToolRow(key, (key,), "why") for key in ("m1", "m2", "x3"))
        return AuditOutcome(rows=rows, headline="3 rows", read_note="", found=3)

    def preview(self, service: FakeService, rows: Sequence[ToolRow]) -> PreviewOutcome:
        keys = tuple(row.key for row in rows)
        service.calls.append(("preview", keys))
        return PreviewOutcome(_spec("Remove 3 copies", "remove"), len(keys), "Ready.")

    def apply(self, service: FakeService, preview: PreviewOutcome, progress: Any) -> ApplyOutcome:
        service.calls.append(("apply", ()))
        return ApplyOutcome("Removed 3 copies.", "run-1", 3, context={"paths": ["a", "b", "c"]})

    def undo(self, service: FakeService, operation_id: str) -> str:
        service.calls.append(("undo", (operation_id,)))
        return "Restored 3 copies."

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        return _spec(f"Restore {len(outcome.context['paths'])} copies")

    def choose(self, service: FakeService, row: ToolRow, value: str) -> str:
        return ""

    def run_action(
        self, service: FakeService, key: str, rows: Sequence[ToolRow], query: Any
    ) -> ActionOutcome | PreviewOutcome:
        keys = tuple(row.key for row in rows)
        service.calls.append((f"action {key}", keys))
        if key == "read":
            return ActionOutcome("1 entry · listed in Results.", ("journal line",))
        return PreviewOutcome(
            _spec(f"Merge {len(keys)} items"), len(keys), "Planned.", lines=("plan line",)
        )

    def apply_action(
        self, service: FakeService, key: str, preview: PreviewOutcome, progress: Any
    ) -> ApplyOutcome:
        service.calls.append((f"apply {key}", ()))
        return ApplyOutcome("Merged 2 items.", None, 2, lines=("merged m1, m2",))


def _action(page: Any, key: str) -> Any:
    return next(a for a in page.more_menu.actions() if a.objectName() == f"toolRunAction_{key}")


def test_a_write_action_plans_asks_then_writes_the_checked_rows(qtbot: Any) -> None:
    service = FakeService()
    page, specs = open_page(qtbot, service, SlotTool())
    merge = _action(page, "merge")
    assert merge.property(WRITE_ACTION_PROPERTY) is True
    assert _action(page, "read").property(WRITE_ACTION_PROPERTY) is None
    # The writes come after the reads, apart.
    assert [a.isSeparator() for a in page.more_menu.actions()] == [False, True, False]
    assert "asks before it writes" in page.more_button.toolTip()
    page._refresh_more_menu()
    assert not merge.isEnabled()  # nothing checked

    audit(qtbot, page, 3)
    page.set_checked(["x3"])
    page._refresh_more_menu()
    assert not merge.isEnabled()  # the checked row is not one it applies to
    page.set_checked(["m1", "m2", "x3"])
    page._refresh_more_menu()
    assert merge.isEnabled()

    merge.trigger()
    idle(qtbot, page, lambda: "Merged 2 items." in page.message_label.text())
    assert [spec.title for spec in specs] == ["Merge 2 items"]
    assert ("action merge", ("m1", "m2")) in service.calls
    assert ("apply merge", ()) in service.calls
    assert "plan line" in log(page) and "merged m1, m2" in log(page)
    # It was audited: the rows are read again after the write.
    idle(qtbot, page, lambda: [name for name, _ in service.calls].count("audit") == 2)


def test_a_declined_write_action_writes_nothing_and_a_read_action_never_asks(qtbot: Any) -> None:
    service = FakeService()
    page, specs = open_page(qtbot, service, SlotTool(), confirm=lambda _spec: False)
    page.run_action("read")
    idle(qtbot, page, lambda: "1 entry" in page.message_label.text())
    assert specs == [] and "journal line" in log(page)

    audit(qtbot, page, 3)
    page.run_action("merge")
    idle(qtbot, page, lambda: "Cancelled · nothing was changed." in page.message_label.text())
    assert len(specs) == 1
    assert not any(name.startswith("apply") for name, _ in service.calls)


def test_a_removal_tool_has_the_red_button_and_restores_what_it_took(qtbot: Any) -> None:
    service = FakeService()
    page, specs = open_page(qtbot, service, SlotTool())
    assert page.apply_button.text() == "Remove copies…"
    assert page.apply_button.property("kind") == "remove"
    assert page.apply_button.property("writeAction") is None
    assert page.undo_button.text() == "Restore…"

    audit(qtbot, page, 3)
    preview(qtbot, page)
    page.apply_button.click()
    idle(qtbot, page, lambda: page.undo_button.isVisible())
    page.undo_button.click()
    idle(qtbot, page, lambda: "Restored 3 copies." in page.message_label.text())
    assert [spec.title for spec in specs] == ["Remove 3 copies", "Restore 3 copies"]
    assert ("undo", ("run-1",)) in service.calls

    # Another tool brings the amber write button and the plain words back.
    from beatneat.ui.tool_catalog import ADAPTERS

    idle(qtbot, page)
    page.open_tool(ADAPTERS["credits"], last_audit=None)
    assert page.apply_button.text() == "Apply…" and page.undo_button.text() == "Undo…"
    assert page.apply_button.property("kind") == "write"
    assert page.apply_button.property("writeAction") is True


def test_a_removal_write_action_is_drawn_in_danger() -> None:
    from PySide6.QtGui import QAction

    from beatneat.ui.action_icons import mark_write_action

    action = QAction("Move to the Recycle Bin…")
    mark_write_action(action, remove=True)
    assert action.property(WRITE_ACTION_PROPERTY) == REMOVE_ACTION


def test_the_retired_windows_open_their_pages_with_back_to_where_they_came_from(
    qtbot: Any, tmp_path: Any
) -> None:
    from beatneat.db.engine import create_database, create_session_factory

    window = MainWindow(create_session_factory(create_database(tmp_path / "rd2.sqlite3")))
    qtbot.addWidget(window)
    try:
        window._user_settings = window._user_settings.model_copy(update={"plex_enabled": True})
        window.navigation.setCurrentRow(int(Workspace.TOOLS))
        tools = window.tools_workspace
        tools.refresh_states()
        # Plex artist items: a row of the Plex group that opens the five-step page.
        tools.rows["plex_artists"].open_button.click()
        assert tools.run_page.adapter is not None
        assert tools.run_page.adapter.key == "plex_artists"
        assert tools.run_page.back_button.text() == "Back to Tools"
        tools.run_page.back_button.click()
        assert tools.pages.currentIndex() == 0
        # The shortcut opens the dedicated Duplicates workspace.
        window.tools_wiring.open_duplicate_copies_tool()
        assert window.navigation.currentRow() == Workspace.DUPLICATES
        assert tools.pages.currentIndex() == 0
        assert tools.run_page.back_button.text() == "Back to Tools"
    finally:
        window.close()
