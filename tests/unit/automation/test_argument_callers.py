"""What BeatNeat's own window, helpers and scripts send passes the check of every request.

The window's tests use stand-ins for the service, which refuse nothing. So the calls themselves are
read from the source here: an operation's name with the object beside it."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator, Mapping
from functools import cache
from pathlib import Path
from typing import Any

from beatneat.automation.argument_rules import (
    ArgumentRefused,
    argument_document,
    check_arguments,
    known_arguments,
)

ROOT = Path(__file__).resolve().parents[3]
SOURCES = sorted([*(ROOT / "src" / "beatneat").rglob("*.py"), *(ROOT / "scripts").glob("*.py")])
OPERATIONS = frozenset(argument_document()["operations"])
# These take an operation's arguments apart or add BeatNeat's own notes to a run.
NOT_REQUESTS = frozenset(
    {"src/beatneat/automation/runs.py", "src/beatneat/automation/argument_rules.py"}
)


_FIXED_TEXT = re.compile(r'^([A-Za-z_]\w*)(?:: [\w\[\]]+)? = "([a-z0-9_.]+)"$', re.MULTILINE)


def _with_calls(sources: list[Path]) -> list[Path]:
    """The files that name an operation, themselves or by a fixed text of another file. The rest
    can't call one, and reading them as Python takes most of the time."""

    texts = {path: _source(path) for path in sources}
    names = {
        name
        for text in texts.values()
        for name, value in _FIXED_TEXT.findall(text)
        if value in OPERATIONS
    }
    return [
        path
        for path, text in texts.items()
        if not OPERATIONS.isdisjoint(re.findall(r'"([a-z0-9_.]+)"', text))
        or not names.isdisjoint(re.findall(r"\w+", text))
    ]


@cache
def _source(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@cache
def _tree(path: Path) -> ast.Module:
    return ast.parse(_source(path))


@cache
def _fixed_texts(path: Path) -> Mapping[str, str]:
    """The fixed texts of an imported file, without reading it as Python."""

    return dict(_FIXED_TEXT.findall(_source(path)))


def _module(name: str) -> Path | None:
    base = ROOT / "src" / Path(*name.split("."))
    for path in (base.with_suffix(".py"), base / "__init__.py"):
        if path.is_file():
            return path
    return None


@cache
def _texts(path: Path) -> Mapping[str, str]:
    """The module's own and imported names for a fixed text."""

    found: dict[str, str] = {}
    for node in ast.walk(_tree(path)):
        if isinstance(node, ast.ImportFrom) and node.module:
            package = (
                ".".join(path.relative_to(ROOT / "src").parts[: -node.level])
                if (node.level and path.is_relative_to(ROOT / "src"))
                else ""
            )
            module = _module(".".join(filter(None, (package, node.module))))
            if module is not None and module != path:
                for item in node.names:
                    text = _fixed_texts(module).get(item.name)
                    if text is not None:
                        found[item.asname or item.name] = text
    return {**found, **_own_texts(path)}


@cache
def _own_texts(path: Path) -> Mapping[str, str]:
    found: dict[str, str] = {}
    for node in _tree(path).body:
        target, value = None, None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign):
            target, value = node.target, node.value
        if isinstance(target, ast.Name) and value is not None:
            text = _text(value, found)
            if text is not None:
                found[target.id] = text
    return found


def _text(node: ast.AST, names: Mapping[str, str]) -> str | None:
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.Name):
        return names.get(node.id)
    if isinstance(node, ast.JoinedStr):
        parts = [
            _text(item.value if isinstance(item, ast.FormattedValue) else item, names)
            for item in node.values
        ]
        return None if None in parts else "".join(str(part) for part in parts)
    return None


def _sent(node: ast.AST, scope: ast.AST) -> Iterator[tuple[str, ast.AST]]:
    """The names an argument object is given, with their values, as far as the source shows."""

    if isinstance(node, ast.Dict):
        for key, value in zip(node.keys, node.values, strict=True):
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                yield key.value, value
    elif isinstance(node, ast.IfExp):
        yield from _sent(node.body, scope)
        yield from _sent(node.orelse, scope)
    elif isinstance(node, ast.Name):
        for item in ast.walk(scope):
            targets: list[ast.expr] = []
            if isinstance(item, ast.Assign):
                targets = item.targets
            elif isinstance(item, ast.AnnAssign | ast.AugAssign):
                targets = [item.target]
            for target in targets:
                value = getattr(item, "value", None)
                if value is None:
                    continue
                if isinstance(target, ast.Name) and target.id == node.id:
                    if not isinstance(value, ast.Name):
                        yield from _sent(value, scope)
                elif (
                    isinstance(target, ast.Subscript)
                    and isinstance(target.value, ast.Name)
                    and target.value.id == node.id
                    and isinstance(target.slice, ast.Constant)
                    and isinstance(target.slice.value, str)
                ):
                    yield target.slice.value, value


def _keeps_own_notes(function: ast.expr) -> bool:
    """``activity.track`` names the files of a call. ``operation_runs.submit`` starts a run with
    BeatNeat's own notes beside its arguments. Neither is a request."""

    if not isinstance(function, ast.Attribute):
        return False
    owner = getattr(function.value, "attr", getattr(function.value, "id", None))
    return function.attr == "track" or (
        function.attr == "submit" and owner in {"runs", "operation_runs"}
    )


def _calls(path: Path) -> Iterator[tuple[int, str, dict[str, ast.AST]]]:
    names = _texts(path)
    scopes: list[tuple[ast.AST, ast.AST]] = []

    def visit(node: ast.AST, scope: ast.AST) -> None:
        inner = node if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) else scope
        if isinstance(node, ast.Call):
            scopes.append((node, inner))
        for child in ast.iter_child_nodes(node):
            visit(child, inner)

    visit(_tree(path), _tree(path))
    for call, scope in scopes:
        assert isinstance(call, ast.Call)
        if _keeps_own_notes(call.func):
            continue
        for position, argument in enumerate(call.args[:3]):
            operation = _text(argument, names)
            if operation not in OPERATIONS:
                continue
            given = [item.value for item in call.keywords if item.arg == "arguments"]
            given += call.args[position + 1 : position + 2]
            for item in given:
                sent = dict(_sent(item, scope))
                if sent:
                    yield call.lineno, str(operation), sent
            break


def _plain(value: ast.AST) -> tuple[bool, Any]:
    try:
        return True, ast.literal_eval(value)  # type: ignore[arg-type]
    except (ValueError, TypeError, SyntaxError):
        return False, None


def test_every_call_inside_beatneat_sends_known_names_and_kinds() -> None:
    wrong: list[str] = []
    seen = 0
    for path in _with_calls(SOURCES):
        place = path.relative_to(ROOT).as_posix()
        if place in NOT_REQUESTS:
            continue
        for line, operation, sent in _calls(path):
            seen += 1
            unknown = sorted(set(sent) - set(known_arguments(operation) or ()))
            if unknown:
                wrong.append(f"{place}:{line} {operation} sends {', '.join(unknown)}")
                continue
            fixed = {
                name: value
                for name, (ok, value) in ((name, _plain(item)) for name, item in sent.items())
                if ok
            }
            try:
                check_arguments(operation, fixed)
            except ArgumentRefused as refused:
                wrong.append(f"{place}:{line} {refused}")
    assert wrong == []
    assert seen > 150
