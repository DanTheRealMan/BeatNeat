"""0.9.9: a tool with a page of its own on the shared frame (``ToolShell``) can't be closed or
left during a write, and asks at the click whether this window may write.

The source audit reads every page that is built on the frame; the made-up pages below show what
it lets pass and what it refuses.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from tests.ui.test_v097_write_access_question import _called, _referred

from beatneat.ui.action_availability import ReadOnlyReason
from beatneat.ui.tool_shell import ToolShell
from beatneat.ui.write_access_question import SameClick

_SOURCE = Path(__file__).parents[2] / "src/beatneat/ui"


def _shell(qtbot: Any, **options: Any) -> ToolShell:
    shell = ToolShell(
        "Trim silence",
        "audio-trim",
        touches=("files", "undo"),
        writing=options.get("writing", lambda: False),
        running=options.get("running", lambda: False),
    )
    qtbot.addWidget(shell)
    shell.resize(1000, 700)
    shell.show()
    return shell


@pytest.mark.parametrize("touches", [(), ("files", "undo"), ("library",), ("plex",)])
def test_a_page_that_changes_something_must_say_when_it_writes(
    qtbot: Any, touches: tuple[Any, ...]
) -> None:
    with pytest.raises(ValueError, match="needs writing= and running="):
        ToolShell("Trim silence", touches=touches)
    with pytest.raises(ValueError, match="needs writing= and running="):
        ToolShell("Trim silence", touches=touches, running=lambda: False)
    reader = ToolShell("Full decode check", touches=("reads",))
    qtbot.addWidget(reader)
    assert not reader.writing and reader.bar.isHidden()
    with pytest.raises(ValueError, match="needs writing= and running="):
        reader.set_tool("Trim silence", touches=touches)


def test_escape_never_leaves_a_page_that_writes(qtbot: Any) -> None:
    writing = [True]
    shell = _shell(qtbot, writing=lambda: writing[0])  # its ``running`` forgot the write
    shell.activateWindow()
    qtbot.waitUntil(shell.isActiveWindow)
    left: list[bool] = []
    shell.back_requested.connect(lambda: left.append(True))
    shell.header.back_button.setFocus()
    QTest.keyClick(shell.header.back_button, Qt.Key.Key_Escape)
    assert left == [] and shell.writing
    writing[0] = False
    QTest.keyClick(shell.header.back_button, Qt.Key.Key_Escape)
    assert left == [True]


def test_a_write_button_of_an_own_page_asks_in_a_window_that_only_reads(qtbot: Any) -> None:
    shell = _shell(qtbot)
    wrote: list[str] = []
    asked: list[tuple[str, object]] = []
    songs = ["one"]
    shell.on_write(
        shell.bar.apply_button, "trim songs", lambda: wrote.append("apply"), lambda: tuple(songs)
    )
    shell.bar.set_apply("Trim 3 songs…", "", enabled=True)
    shell.bar.apply_button.click()
    assert wrote == ["apply"]  # this window writes

    def blocked(action: str, retry: Any) -> str:
        reason = ReadOnlyReason("Another window writes to the library.", action)
        reason.ask = lambda: asked.append((action, retry))
        return reason

    shell.write_blocker = blocked
    shell.bar.apply_button.click()
    assert wrote == ["apply"]
    assert "Another window writes" in shell.outcome.message_label.text()
    (action, retry) = asked[0]
    assert action == "trim songs"
    # The same click goes on once the window writes, about the same songs and by its own name.
    assert isinstance(retry, SameClick) and retry.button == "Trim 3 songs"
    assert retry.targets() == ("one",)
    shell.write_blocker = lambda _action, _retry: None
    retry()
    assert wrote == ["apply", "apply"]
    # A click that arrives after the button was turned off does nothing.
    shell.bar.set_apply("Trim 3 songs…", "Choose a song.", enabled=False)
    retry()
    assert wrote == ["apply", "apply"]


def test_a_reader_with_actions_shows_only_its_more_menu(qtbot: Any) -> None:
    shell = ToolShell("Full decode check", touches=("reads",), actions=True)
    qtbot.addWidget(shell)
    shell.show()
    assert shell.bar.isVisible() and not shell.bar.apply_button.isVisible()
    assert not shell.bar.selection_label.isVisible() and not shell.bar.all_button.isVisible()


# -- the source audit ---------------------------------------------------------------------------

# The shared page fills a frame too; its steps are read by
# ``test_every_page_step_that_reaches_the_writer_asks_first``.
_SHARED_PAGE = "tool_page_view.py"
# What asks whether this window may write: the frame's own two, the hook some pages are given, and
# the route of a write that the server can do for this window (``ToolWriteRoute``).
_GATES = frozenset({"on_write", "write_refused", "write_blocked", "_write_blocked", "allows_apply"})
_WRITE_BUTTONS = frozenset({"apply_button", "undo_button"})


def _reads_only(call: ast.Call) -> bool:
    touches = next((item.value for item in call.keywords if item.arg == "touches"), None)
    return any(
        isinstance(node, ast.Constant) and node.value == "reads"
        for node in (ast.walk(touches) if touches is not None else ())
    )


def _frames(tree: ast.Module) -> list[ast.Call]:
    """Every ``ToolShell(...)``, and the ``super().__init__(...)`` of a page that is one."""

    found = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and _called(node) == "ToolShell"
    ]
    for page in ast.walk(tree):
        if isinstance(page, ast.ClassDef) and "ToolShell" in map(_referred, page.bases):
            found.extend(
                node
                for node in ast.walk(page)
                if isinstance(node, ast.Call)
                and _called(node) == "__init__"
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Call)
                and _called(node.func.value) == "super"
            )
    return found


def _names(nodes: Iterable[ast.AST]) -> set[str]:
    return {name for node in nodes for part in ast.walk(node) if (name := _referred(part))}


def _asks_to_confirm(call: ast.Call) -> bool:
    name = _called(call) or ""
    return name == "confirm_write" or name.strip("_") == "confirm"


def _problems(name: str, source: str) -> list[str]:
    """What is unsafe about the page of this module: nothing when it has no frame that writes."""

    tree = ast.parse(source)
    frames = [call for call in _frames(tree) if not _reads_only(call)]
    if not frames:
        return []
    found = [
        f"{name}:{call.lineno} has no {needed}="
        for call in frames
        for needed in ("writing", "running")
        if needed not in {keyword.arg for keyword in call.keywords}
    ]
    if name == _SHARED_PAGE:
        return found
    functions = {node.name: node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    # A step is safe when it asks, when ``on_write`` starts it, or when only safe steps reach it.
    started = {
        step for call in calls if _called(call) == "on_write" for step in _names(call.args[2:3])
    }
    asks = {step for step, node in functions.items() if _names([node]) & (_GATES - {"on_write"})}
    asks |= started
    reached: dict[str, set[str]] = {step: set() for step in functions}
    for caller, node in functions.items():
        gated = [part for part in ast.walk(node) if isinstance(part, ast.Call)]
        through = {
            id(part)
            for call in gated
            if _called(call) == "on_write"
            for argument in call.args
            for part in ast.walk(argument)
        }
        for part in ast.walk(node):
            step = _referred(part)
            if step in reached and step != caller and id(part) not in through:
                reached[step].add(caller)

    def safe(step: str, seen: frozenset[str] = frozenset()) -> bool:
        if step in asks:
            return True
        callers = reached.get(step, set()) - seen
        return bool(callers) and all(safe(caller, seen | {step}) for caller in callers)

    for call in calls:
        target = call.func.value if isinstance(call.func, ast.Attribute) else None
        if (
            _called(call) == "connect"
            and isinstance(target, ast.Attribute)
            and target.attr == "clicked"
            and _referred(target.value) in _WRITE_BUTTONS
            and not _names(call.args) & asks
        ):
            found.append(f"{name}:{call.lineno} a write button starts a step that does not ask")
    for step, node in functions.items():
        confirms = any(
            isinstance(part, ast.Call) and _asks_to_confirm(part) for part in ast.walk(node)
        )
        if confirms and not safe(step):
            found.append(f"{name}:{node.lineno} {step} confirms a write and never asked")
    if not started and not asks:
        found.append(f"{name} never asks whether this window may write")
    return found


def test_every_page_on_the_shared_frame_guards_its_writes() -> None:
    problems: list[str] = []
    seen: list[str] = []
    for path in sorted(_SOURCE.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        if "ToolShell" not in source or path.name == "tool_shell.py":
            continue
        if _frames(ast.parse(source)):
            seen.append(path.name)
        problems.extend(_problems(path.name, source))
    assert _SHARED_PAGE in seen
    assert problems == []


_PAGE = """
class ExamplePage(QWidget):
    def __init__(self) -> None:
        self.shell = ToolShell("Example", touches=("files", "undo"){guards})
        {connect}

    def apply(self) -> None:
        {ask}
        if confirm_write(self, spec):
            self.runner.start("apply", self.work)
"""
_GUARDS = ", writing=lambda: self.writing, running=lambda: self.busy"
_DIRECT = "self.shell.bar.apply_button.clicked.connect(self.apply)"
_THROUGH = 'self.shell.on_write(self.shell.bar.apply_button, "trim songs", self.apply)'
_ASK = 'if self.shell.write_refused("trim songs", self.apply, "Trim"): return'


@pytest.mark.parametrize(
    ("guards", "connect", "ask", "expected"),
    [
        (_GUARDS, _THROUGH, "pass", []),
        (_GUARDS, _DIRECT, _ASK, []),
        (_GUARDS, "self.menu.triggered.connect(self.apply)", _ASK, []),
        ("", _THROUGH, "pass", ["has no writing=", "has no running="]),
        # The page of the review: it writes unchecked.
        (
            _GUARDS,
            _DIRECT,
            "pass",
            [
                "a write button starts a step that does not ask",
                "apply confirms a write and never asked",
                "never asks whether this window may write",
            ],
        ),
        # A second way in (a menu, a shortcut) must ask as well.
        (
            _GUARDS,
            "self.menu.triggered.connect(self.apply)",
            "pass",
            ["apply confirms a write and never asked", "never asks whether this window may write"],
        ),
    ],
)
def test_the_audit_refuses_a_page_that_writes_unchecked(
    guards: str, connect: str, ask: str, expected: list[str]
) -> None:
    source = _PAGE.format(guards=guards, connect=connect, ask=ask)
    found = _problems("example_page.py", source)
    assert len(found) == len(expected), found
    for problem, words in zip(found, expected, strict=True):
        assert words in problem


def test_the_audit_reads_a_page_that_is_a_frame_and_leaves_a_reader_alone() -> None:
    page = (
        "class ExamplePage(ToolShell):\n"
        "    def __init__(self) -> None:\n"
        '        super().__init__("Example", touches=("files",))\n'
    )
    assert any("has no writing=" in problem for problem in _problems("example_page.py", page))
    assert _problems("example_page.py", page.replace('"files"', '"reads"')) == []
