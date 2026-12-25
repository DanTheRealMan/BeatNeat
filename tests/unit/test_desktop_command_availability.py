"""Find silent busy returns from directly wired desktop commands."""

import ast
from pathlib import Path

import beatneat.ui as ui_package

_USER_SIGNALS = frozenset(
    {"clicked", "triggered", "activated", "doubleClicked", "itemActivated", "returnPressed"}
)
_BUSY_NAMES = frozenset(
    {
        "active",
        "busy",
        "_busy",
        "running",
        "is_running",
        "command_pending",
        "_has_active_job",
        "_blocking_job_key",
    }
)
_REPORTERS = frozenset({"report_blocker", "_reject_start_while_busy"})

# Provider dialogs and plugins are assigned to the laptop; a Cancel or Pause without a job
# has no state to change. The values explain why each narrowly scoped return is allowed.
_ALLOWED_RETURNS = {
    ("review_approvals_controller.py", "approve_selected_values"): (
        "The laptop owns the remaining Review approvals busy feedback."
    ),
    ("plugin_manager.py", "confirm"): "Plugin permission prompts are owned by the laptop.",
    ("review_discogs_styles_dialog.py", "_preview"): "The laptop owns Discogs Review previews.",
    ("review_gemini.py", "_ask"): "The laptop owns the Gemini Review request.",
    ("review_lastfm_tags_dialog.py", "_lookup"): "The laptop owns the Last.fm Review lookup.",
    ("review_wikidata.py", "_lookup"): "The laptop owns the Wikidata Review lookup.",
    ("database_size.py", "cancel"): "Cancel has no work when no storage job is running.",
    ("decode_verify_dialog.py", "toggle_pause"): "Pause has no work between decode jobs.",
    ("write_cover_cards.py", "_stop"): "Stop shows only while a search runs.",
}


def _name(identifier: str) -> str:
    return identifier.replace("_", "").casefold()


def _connected(tree: ast.Module) -> tuple[set[str], set[tuple[str, str]]]:
    local: set[str] = set()
    delegated: set[tuple[str, str]] = set()
    parameters: dict[str, set[str]] = {}
    for parameter in ast.walk(tree):
        if isinstance(parameter, ast.arg) and parameter.annotation is not None:
            types = parameters.setdefault(parameter.arg, set())
            types.update(
                _name(node.id)
                for node in ast.walk(parameter.annotation)
                if isinstance(node, ast.Name)
            )
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        signal = node.func.value
        if node.func.attr != "connect" or not node.args:
            continue
        if not (isinstance(signal, ast.Attribute) and signal.attr in _USER_SIGNALS):
            continue
        target = node.args[0]
        if isinstance(target, ast.Lambda):
            target = target.body.func if isinstance(target.body, ast.Call) else target.body
        if isinstance(target, ast.Name):
            local.add(target.id)
        if not isinstance(target, ast.Attribute):
            continue
        if isinstance(target.value, ast.Name) and target.value.id == "self":
            local.add(target.attr)
        elif isinstance(target.value, ast.Attribute):
            delegated.add((_name(target.value.attr), target.attr))
        elif isinstance(target.value, ast.Name):
            receivers = parameters.get(target.value.id, {_name(target.value.id)})
            delegated.update((receiver, target.attr) for receiver in receivers)
    return local, delegated


def _busy_test(test: ast.AST) -> bool:
    busy = False
    for node in ast.walk(test):
        if isinstance(node, ast.Attribute) and node.attr in _BUSY_NAMES:
            busy = True
        if isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name in _REPORTERS or name.startswith("confirm"):
                return False
    return busy


def _silent_busy_returns(
    tree: ast.Module,
    name: str,
    local: set[str],
    delegated: set[tuple[str, str]],
) -> list[tuple[str, str, int]]:
    found: list[tuple[str, str, int]] = []
    local_functions = {
        node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name in local
    }
    delegated_functions = {
        method
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
        for method in node.body
        if isinstance(method, ast.FunctionDef) and (_name(node.name), method.name) in delegated
    }
    for node in sorted(local_functions | delegated_functions, key=lambda method: method.lineno):
        for statement in node.body:
            if (
                isinstance(statement, ast.If)
                and len(statement.body) == 1
                and isinstance(statement.body[0], ast.Return)
                and (
                    statement.body[0].value is None
                    or isinstance(statement.body[0].value, ast.Constant)
                )
                and _busy_test(statement.test)
            ):
                found.append((name, node.name, statement.lineno))
    return found


def test_scan_catches_a_planted_silent_handler_without_false_alarms() -> None:
    planted = (
        "class Dialog:\n"
        "    def __init__(self):\n"
        "        self.start_button.clicked.connect(self.start)\n"
        "        self.undo_button.clicked.connect(self.undo)\n"
        "        self.cancel_button.clicked.connect(self.cancel)\n"
        "    def start(self):\n"
        "        if self._runner.busy:\n"
        "            return\n"
        "    def undo(self):\n"
        "        if report_blocker(self._busy_reason(), self.status.setText):\n"
        "            return\n"
        "    def cancel(self):\n"
        "        if not confirm_cancel(self, paused=not self.busy):\n"
        "            return\n"
        "    def _on_timer(self):\n"
        "        if self._runner.busy:\n"
        "            return\n"
    )
    assert _scan({"planted.py": planted}) == [("planted.py", "start", 7)]


def test_scan_follows_delegated_controller_and_job_handlers() -> None:
    wiring = (
        "def wire(self, job: CheckupJob | None):\n"
        "    self.undo.clicked.connect(self._window.change_controller.undo_changes)\n"
        "    check.clicked.connect(lambda: job.start_or_continue(self))\n"
    )
    commands = (
        "class ChangeController:\n"
        "    def undo_changes(self):\n"
        "        if self._window._has_active_job():\n"
        "            return\n"
        "class CheckupJob:\n"
        "    def start_or_continue(self, page):\n"
        "        if self.active:\n"
        "            return\n"
        "class UnrelatedJob:\n"
        "    def start_or_continue(self, page):\n"
        "        if self.active:\n"
        "            return\n"
    )
    assert _scan({"wiring.py": wiring, "commands.py": commands}) == [
        ("commands.py", "undo_changes", 3),
        ("commands.py", "start_or_continue", 7),
    ]


def _scan(sources: dict[str, str]) -> list[tuple[str, str, int]]:
    trees = {name: ast.parse(source) for name, source in sources.items()}
    connections = {name: _connected(tree) for name, tree in trees.items()}
    delegated = {handler for _local, handlers in connections.values() for handler in handlers}
    return [
        finding
        for name, tree in trees.items()
        for finding in _silent_busy_returns(tree, name, connections[name][0], delegated)
    ]


def test_no_direct_command_handler_returns_silently_on_a_busy_check() -> None:
    root = Path(ui_package.__file__).parent
    sources = {
        path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(root.rglob("*.py"))
    }
    found = [
        f"{name}:{line} {function}"
        for name, function, line in _scan(sources)
        if (name, function) not in _ALLOWED_RETURNS
    ]
    assert found == []
