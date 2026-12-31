"""0.9.8 (part F1): the shared five-step tool page in a read-only window (owner ruling, 0.9.7).

"If the user requests a process in the UI which requires write access while it is in read-only
mode, the system should explain why the action is blocked and ask the user if they want to switch
to write mode." The page's steps that write (Preview, Apply, Undo, a chosen value, a More action
that saves or plans a change) used to fail with "The preview did not finish..." in a read-only
window that no automation server writes for (an AI app's helper or another window writes). They
now say why at the click and ask "Switch this window to writing?" once; the actions that only
read (Show my choices, Show earlier merges, Missing albums' Use this artist and Export) run on
the read service without the writer.

Everything is synthetic: fake tools and services, the 0.7.80 lease harness.
"""

from __future__ import annotations

import ast
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v0775_writer_takeover_window import _flush
from tests.ui.test_v097_write_access_question import HELPER, _read_only
from tests.ui.tool_pages import audit, idle

from beatneat.ui.action_availability import ReadOnlyReason
from beatneat.ui.tool_catalog import ADAPTERS
from beatneat.ui.tool_page_view import on_new_page
from beatneat.ui.tool_run import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolAction,
    ToolRow,
    ToolRunPage,
    tool_writes,
)
from beatneat.ui.write_confirmation import WriteConfirmationSpec

_SOURCE = Path(__file__).resolve().parents[2] / "src" / "beatneat" / "ui"


def _spec(title: str) -> WriteConfirmationSpec:
    return WriteConfirmationSpec(title=title, summary="", rows=(), steps=("Write.",))


class _Service:
    def __init__(self, name: str) -> None:
        self.name = name
        self.calls: list[str] = []


class _Tool:
    """A tool that writes: an audit, a preview, an Apply with Undo, a chosen value, an action
    that only reads and one that saves a decision."""

    key = "example_tool"
    name = "Example tool"
    description = "A synthetic tool."
    help_topic = "tools"
    columns = ("Name",)
    why_column = "Why"
    noun = "file"
    cancellable = False
    has_full_tool = False
    actions = (
        ToolAction("journal", "Show earlier changes", "Reads.", reads_only=True),
        ToolAction("forget", "Remove my choice", "Saves a decision.", needs_row=True),
    )

    def audit(self, service: _Service, progress: Any, is_cancelled: Callable[[], bool]) -> Any:
        service.calls.append("audit")
        rows = tuple(ToolRow(key, (key,), "why", choices=("Other",)) for key in ("a", "b"))
        return AuditOutcome(rows=rows, headline="2 rows", read_note="", found=2)

    def preview(self, service: _Service, rows: Sequence[ToolRow]) -> PreviewOutcome:
        service.calls.append("preview")
        return PreviewOutcome(_spec("Write 2 files"), len(rows), "Ready.")

    def apply(self, service: _Service, preview: PreviewOutcome, progress: Any) -> ApplyOutcome:
        service.calls.append("apply")
        return ApplyOutcome("Wrote 2 files.", "op-1", 2)

    def undo(self, service: _Service, operation_id: str) -> str:
        service.calls.append("undo")
        return "Undone."

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        return _spec("Undo 2 files")

    def choose(self, service: _Service, row: ToolRow, value: str) -> str:
        service.calls.append(f"choose {value}")
        return "Saved."

    def run_action(self, service: _Service, key: str, rows: Any, query: Any) -> ActionOutcome:
        service.calls.append(f"action {key} on {service.name}")
        return ActionOutcome("Done.")


class _Blocker:
    """The page's write blocker, as a read-only window gives it: a ``ReadOnlyReason`` whose
    click asks (recorded); ``None`` once the window writes."""

    def __init__(self) -> None:
        self.read_only = True
        self.asked: list[str] = []
        self.retries: list[Callable[[], None]] = []

    def __call__(self, action: str, retry: Callable[[], None]) -> str | None:
        if not self.read_only:
            return None

        def ask() -> None:
            self.asked.append(action)
            self.retries.append(retry)

        return ReadOnlyReason("This window is read-only.", action, ask)


def _page(qtbot: Any) -> tuple[ToolRunPage, _Service, _Service, _Blocker, list[str]]:
    reads, writes, blocker = _Service("read"), _Service("write"), _Blocker()
    confirmed: list[str] = []

    def confirm(_parent: Any, spec: WriteConfirmationSpec) -> bool:
        confirmed.append(spec.title)
        return True

    page = ToolRunPage(
        lambda: reads,
        write_service_factory=lambda: writes,
        confirm=confirm,
        ask=lambda *_args: True,
        ask_text=lambda *_args: None,
        write_blocker=blocker,
    )
    qtbot.addWidget(page)
    page.show()
    page.open_tool(_Tool(), last_audit=None)  # type: ignore[arg-type]
    audit(qtbot, page, 2)
    return page, reads, writes, blocker, confirmed


def test_each_step_that_writes_asks_and_starts_nothing(qtbot: Any) -> None:
    page, _reads, writes, blocker, confirmed = _page(qtbot)
    page.table.selectRow(0)

    page.preview()
    page.choose(page.rows[0], "Other")
    page.run_action("forget")
    assert not page.busy
    assert blocker.asked == ["preview these changes", "save your choice", "remove my choice"]
    assert writes.calls == [] and confirmed == []
    assert page.message_label.text() == "This window is read-only."

    # Once the window writes, the click's retry starts it again (only on what was clicked).
    blocker.read_only = False
    blocker.retries[0]()
    idle(qtbot, page, page.apply_button.isEnabled)
    assert writes.calls == ["preview"]

    blocker.read_only = True
    page.apply()
    assert blocker.asked[-1] == "apply these changes" and confirmed == []
    blocker.read_only = False
    page.apply()
    idle(qtbot, page, lambda: "apply" in writes.calls)
    idle(qtbot, page, lambda: page.undo_button.isEnabled())

    blocker.read_only = True
    page.undo()
    assert blocker.asked[-1] == "undo this change"
    assert "undo" not in writes.calls


class _Questions(_Tool):
    """Synthetic: a More action that plans a change and, with ``reviewed``, an Undo that is
    checked before it is asked about."""

    reviewed = False
    actions = (ToolAction("merge", "Merge both…", "Plans a change.", writes="write"),)

    def run_action(self, service: _Service, key: str, rows: Any, query: Any) -> Any:
        service.calls.append("plan")
        return PreviewOutcome(_spec("Merge both"), 1, "Ready.")

    def apply_action(
        self, service: _Service, key: str, preview: PreviewOutcome, progress: Any
    ) -> ApplyOutcome:
        service.calls.append("merge")
        return ApplyOutcome("Merged both.", None, 1)

    def needs_undo_review(self, outcome: ApplyOutcome) -> bool:
        return self.reviewed

    def review_undo(
        self, service: _Service, outcome: ApplyOutcome, progress: Any
    ) -> PreviewOutcome:
        return PreviewOutcome(_spec("Undo 2 files"), 2, "Ready.")

    def undo_reviewed(self, service: _Service, context: Any, progress: Any, stopped: Any) -> str:
        return self.undo(service, "op-1")


class _ReviewedUndo(_Questions):
    reviewed = True


@pytest.mark.parametrize(
    ("tool", "step", "asked", "wrote"),
    [
        (_Questions, "apply", "apply these changes", "apply"),
        (_Questions, "undo", "undo this change", "undo"),
        (_ReviewedUndo, "undo", "undo this change", "undo"),
        (_Questions, "merge", "merge both", "merge"),
    ],
    ids=["apply", "undo", "reviewed undo", "action"],
)
def test_nothing_is_written_when_writing_is_lost_while_the_question_is_open(
    qtbot: Any, tool: type[_Questions], step: str, asked: str, wrote: str
) -> None:
    """Another program can take over writing while a confirmation waits for its answer."""

    writes, blocker = _Service("write"), _Blocker()
    blocker.read_only = False
    lose = False
    questions: list[str] = []

    def confirm(_parent: Any, spec: WriteConfirmationSpec) -> bool:
        questions.append(spec.title)
        blocker.read_only = lose
        return True

    page = ToolRunPage(
        lambda: _Service("read"),
        write_service_factory=lambda: writes,
        confirm=confirm,
        ask=lambda *_args: True,
        ask_text=lambda *_args: None,
        write_blocker=blocker,
    )
    qtbot.addWidget(page)
    page.show()
    page.open_tool(tool(), last_audit=None)  # type: ignore[arg-type]
    audit(qtbot, page, 2)
    page.preview()
    idle(qtbot, page, page.apply_button.isEnabled)
    if step == "undo":
        page.apply()
        idle(qtbot, page, page.undo_button.isEnabled)
    questions.clear()

    lose = True
    if step == "merge":
        page.run_action("merge")
    else:
        getattr(page, step)()
    idle(qtbot, page, lambda: bool(blocker.asked))
    assert len(questions) == 1 and blocker.asked == [asked]
    assert wrote not in writes.calls
    assert page.message_label.text() == "This window is read-only."

    # Once the window writes again, the same click asks again before anything is written.
    lose = blocker.read_only = False
    blocker.retries[0]()
    idle(qtbot, page, lambda: wrote in writes.calls)
    assert len(questions) == 2 and writes.calls.count(wrote) == 1


def test_an_action_that_only_reads_runs_on_the_read_service_without_asking(qtbot: Any) -> None:
    page, reads, writes, blocker, _confirmed = _page(qtbot)

    page.run_action("journal")
    idle(qtbot, page, lambda: page.message_label.text() == "Done.")
    assert blocker.asked == []
    assert reads.calls[-1] == "action journal on read" and writes.calls == []


@pytest.mark.parametrize(
    ("key", "action"),
    [
        ("artist_names", "choices"),
        ("artist_names", "journal"),
        ("album_duplicates", "journal"),
        ("missing_albums", "use_artist"),
        ("missing_albums", "export_csv"),
        ("plex_playlist_repeats", "ordered_audit"),
    ],
)
def test_the_actions_that_only_read_are_marked(key: str, action: str) -> None:
    actions = {spec.key: spec for spec in ADAPTERS[key].actions}
    assert actions[action].reads_only, f"{key}: {action} reads only"


# Every More action anywhere that runs on the read service, also in a read-only window. A new one
# must be added here by name (review fix: a wrong ``reads_only`` slipped past a list of examples).
_READS_ONLY: frozenset[str] = frozenset(
    {
        "album_duplicates_tool.py:journal",
        "artist_names_tool.py:choices",
        "artist_names_tool.py:journal",
        "missing_albums_tool.py:use_artist",
        "missing_albums_tool.py:change_artist",
        "missing_albums_tool.py:open_page",
        "missing_albums_tool.py:export_csv",
        "plex_playlist_repeats_tool.py:ordered_audit",
        "tool_adapters_duplicates.py:broken_albums",
    }
)


def _tool_actions() -> list[tuple[str, str, dict[str, ast.expr]]]:
    """Every ``ToolAction(...)`` in the UI sources: (file:key, keywords)."""

    import importlib

    found = []
    for path in sorted(_SOURCE.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        module = None
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "ToolAction"
            ):
                continue
            first = node.args[0] if node.args else None
            if isinstance(first, ast.Constant):
                key = str(first.value)
            else:
                assert isinstance(first, ast.Name), f"{path.name}:{node.lineno}"
                module = module or importlib.import_module(f"beatneat.ui.{path.stem}")
                key = str(getattr(module, first.id))
            keywords = {item.arg: item.value for item in node.keywords if item.arg}
            found.append((f"{path.name}:{key}", path.name, keywords))
    return found


def test_exactly_the_listed_actions_only_read_and_none_also_writes() -> None:
    actions = _tool_actions()
    assert len(actions) >= 15  # the walk finds the actions
    reads_only = set()
    for name, _file, keywords in actions:
        value = keywords.get("reads_only")
        if value is None:
            continue
        assert isinstance(value, ast.Constant) and isinstance(value.value, bool), name
        if value.value:
            reads_only.add(name)
            writes = keywords.get("writes")
            assert writes is None or (isinstance(writes, ast.Constant) and not writes.value), (
                f"{name} is marked reads_only and writes"
            )
    assert reads_only == _READS_ONLY
    with pytest.raises(ValueError, match="cannot both write and only read"):
        ToolAction("example", "Example", "Example.", writes="write", reads_only=True)


def test_the_actions_that_save_a_decision_or_plan_a_change_need_writing() -> None:
    needs_writing = [
        f"{key}:{spec.key}"
        for key, adapter in ADAPTERS.items()
        for spec in getattr(adapter, "actions", ())
        if not spec.reads_only
    ]
    assert "artist_names:remove_choice" in needs_writing
    assert "plex_playlist_repeats:verify" in needs_writing


_WRITING_TOOLS = sorted(key for key, adapter in ADAPTERS.items() if tool_writes(adapter))


@pytest.mark.parametrize("key", _WRITING_TOOLS)
def test_every_writing_tool_asks_at_preview_in_a_read_only_window(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    """Part of the source audit: every tool on the shared page (Plex artist items, Duplicate
    albums, Files named as another format, Compare with backup copies...) asks at Preview while
    an AI app's helper writes, and nothing reaches a server."""

    window, _writer, _lease, _threads, transport, questions = _read_only(qtbot, tmp_path, HELPER)
    window.tools_wiring.open_tool(key)
    page = window.tools_workspace.run_page
    assert page.adapter is not None and page.adapter.key == key
    width = len(page.adapter.columns)
    # A row the tool can change (Plex artist items previews only repairable ones). The chips and
    # the find box of a redesigned page read what is in a real row: this one is listed whatever
    # they say, so a tool that moves to that page needs nothing here.
    payload: dict[str, Any] = {"repairable": True}
    if key == "plex_playlist_repeats":
        payload.update(
            repeats=1,
            total=2,
            repeated_tracks=1,
            tracks=[("Paper Moons", 1, [2])],
            keep="first",
            blocked="",
            untested=False,
        )
    page._rows = (ToolRow("synthetic-row", ("Example",) * width, "why", payload=payload),)
    monkeypatch.setattr(page, "_visible", lambda _facts=None: page.facts.whole)
    page._fill_table()
    page.set_checked(["synthetic-row"])

    if on_new_page(page.adapter):
        # 0.9.9: no Preview button; Apply asks before it plans.
        page.apply_checked()
        asked = "apply these changes"
    else:
        page.preview()
        asked = "preview these changes"

    assert [ask.action for ask in questions.asked] == [asked], key
    assert "AI app's helper" in questions.asked[0].text
    assert not page.busy and transport.requests == []
    assert "AI app's helper" in page.message_label.text()  # why, where the click was


def test_a_routed_tool_page_previews_on_the_server_without_asking(
    qtbot: Any, tmp_path: Path
) -> None:
    # The automation API server writes: the page's write steps go to it, so nothing is asked.
    window, _writer, _lease, _threads, _transport, questions = _read_only(qtbot, tmp_path)
    assert window.tools_wiring._tool_page_write_blocker("preview these changes", lambda: None) is (
        None
    )
    assert questions.asked == []


def test_show_the_merge_journal_runs_in_a_read_only_window(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _writer, _lease, _threads, _transport, questions = _read_only(qtbot, tmp_path, HELPER)
    window.tools_wiring.open_tool("album_duplicates")
    page = window.tools_workspace.run_page
    seen: list[str] = []

    def journal(service: Any) -> dict[str, Any]:
        seen.append(type(service).__name__)
        return {"items": []}

    from beatneat.automation.service import AutomationService

    monkeypatch.setattr(
        AutomationService, "plex_album_merge_journal", lambda self, limit=50: journal(self)
    )
    page.run_action("journal")
    idle(qtbot, page)
    _flush(qtbot)

    assert questions.asked == []
    assert seen == ["AutomationService"]
    assert "earlier merges" in page.message_label.text()


# -- the source audit ---------------------------------------------------------------------------

# ToolRunPage methods that reach the writer without a click of their own: the audit (an adapter
# whose audit needs the writer has its own blocker, which asks), and the factory lookup itself.
_NOT_A_CLICK = frozenset({"__init__", "_audit_from", "_writer_for"})


def test_every_page_step_that_reaches_the_writer_asks_first() -> None:
    """A step of the shared page that uses the writer (``_writer_for`` or the write service
    factory) must go through the page's write gate (``_write_refused``), so a tool on the page
    can't slip through again."""

    tree = ast.parse((_SOURCE / "tool_run.py").read_text(encoding="utf-8"))
    page = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.name == "ToolRunPage"
    )
    reached: list[str] = []
    missing: list[str] = []
    for method in page.body:
        if not isinstance(method, ast.FunctionDef) or method.name in _NOT_A_CLICK:
            continue
        names = {node.attr if isinstance(node, ast.Attribute) else "" for node in ast.walk(method)}
        if not names & {"_writer_for", "_write_service_factory"}:
            continue
        reached.append(method.name)
        if "_write_refused" not in names:
            missing.append(method.name)
    assert {"preview", "apply", "undo", "choose", "run_action", "_continue_apply"} <= set(reached)
    assert missing == []


def test_every_confirmed_step_asks_for_writing_again_after_its_question() -> None:
    """Writing can be lost while the question is open: the last look is after the answer."""

    tree = ast.parse((_SOURCE / "tool_run.py").read_text(encoding="utf-8"))
    asking: list[str] = []
    for method in ast.walk(tree):
        if not isinstance(method, ast.FunctionDef):
            continue
        lines: dict[str, list[int]] = {"_confirmed": [], "_write_refused": []}
        for node in ast.walk(method):
            if isinstance(node, ast.Attribute) and node.attr in lines:
                lines[node.attr].append(node.lineno)
        if lines["_confirmed"]:
            asking.append(method.name)
            assert max(lines["_write_refused"], default=0) > max(lines["_confirmed"]), method.name
    assert {"apply", "undo", "_confirm_reviewed_undo", "_write_action"} <= set(asking)


def test_every_shared_tool_page_is_given_the_write_blocker() -> None:
    built: list[str] = []
    for path in sorted(_SOURCE.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "ToolRunPage"
            ):
                built.append(path.name)
                assert "write_blocker" in {keyword.arg for keyword in node.keywords}, path.name
    assert built == ["tools_workspace.py"]


def test_a_tool_opened_from_library_goes_back_to_library(qtbot: Any, tmp_path: Path) -> None:
    """A11: Library > More > Files named as another format returned to the Tools list."""

    from beatneat.ui.navigation_map import Workspace

    window, _writer, _lease, _threads, _transport, _questions = _read_only(qtbot, tmp_path)
    window.navigation.setCurrentRow(Workspace.LIBRARY)

    window.tools_wiring.open_tool("content_mismatch")
    page = window.tools_workspace.run_page
    assert window.navigation.currentRow() == Workspace.TOOLS
    assert page.origin is not None

    page.back_button.click()
    assert window.navigation.currentRow() == Workspace.LIBRARY
