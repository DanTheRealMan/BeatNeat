"""Inventory untranslated presentation calls and choices made by caption.

Use the syntax tree for Python, the HTML parser for the web templates and a conservative
line scan for the small bootstrap scripts and browser client. Each exception is reproducible
from a tracked file and the kind of display call, even after a change in line numbers.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

# The files that declare the tool pages' texts (0.9.9) and those of Duplicates' "Why this copy is
# kept" (0.9.10) and the reworded ones of the other pages, beside ``review_messages.py``.
TOOL_FILES = (
    "messages_duplicates",
    "messages_pages",
    "messages_review",
    "messages_tools_shared",
    "messages_tools_plex",
    "messages_tools_tags",
    "messages_tools_audio",
    "messages_tools_listening",
    "messages_tools_split",
)
_ROOT = Path(__file__).resolve().parents[1]
# The other ``messages_*.py`` belong to one page, which reads their names from the file itself.
# Every one is taken: a file that nobody named here was never translated.
PAGE_FILES = tuple(
    path.stem
    for path in sorted((_ROOT / "src" / "beatneat" / "ui").glob("messages_*.py"))
    if path.stem not in TOOL_FILES
)
_MESSAGE_FILES = ("review_messages", *TOOL_FILES, *PAGE_FILES)
_DISPLAY = frozenset(
    [
        "QLabel",
        "QPushButton",
        "QRadioButton",
        "QCheckBox",
        "QGroupBox",
        "QMenu",
        "QAction",
        "QToolButton",
        "setText",
        "setWindowTitle",
        "setToolTip",
        "setStatusTip",
        "setAccessibleName",
        "setAccessibleDescription",
        "setPlaceholderText",
        "setWhatsThis",
        "setTitle",
        "setInformativeText",
        "setDetailedText",
        "setHorizontalHeaderLabels",
        "addAction",
        "addMenu",
        "addItem",
        "showMessage",
        "input",
        "print",
        "information",
        "warning",
        "critical",
        "question",
        "announce",
        "say_progress",
    ]
)
_LABEL_READS = frozenset(
    [
        "text",
        "currentText",
        "itemText",
        "buttonText",
        "title",
        "accessibleName",
        "tr",
        "translate",
        "pgettext",
        "npgettext",
    ]
)


@dataclass(frozen=True)
class Finding:
    kind: str
    line: int
    purpose: str
    expression: str


def _name(node: ast.expr) -> str:
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ""


def _contains_words(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str) and bool(re.search("[A-Za-z]", node.value))
    if isinstance(node, ast.IfExp):
        return _contains_words(node.body) or _contains_words(node.orelse)
    if isinstance(node, (ast.JoinedStr, ast.List, ast.Tuple, ast.BinOp)):
        return any(
            _contains_words(child)
            for child in ast.iter_child_nodes(node)
            if isinstance(child, ast.expr)
        )
    return False


class _PythonChecks(ast.NodeVisitor):
    def __init__(self) -> None:
        self.found: list[Finding] = []
        self.modules = {"words", *_MESSAGE_FILES}
        self.functions = {"_", "tr", "translate", "gettext", "ngettext", "pgettext", "npgettext"}
        self.aliases: dict[str, str] = {}

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            if alias.name.rpartition(".")[2] in _MESSAGE_FILES and alias.asname:
                self.modules.add(alias.asname)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            if node.module == "gettext" and alias.name in self.functions:
                self.functions.add(alias.asname or alias.name)
            elif alias.name in _MESSAGE_FILES:
                self.modules.add(alias.asname or alias.name)
            elif (node.module or "").rpartition(".")[2] in _MESSAGE_FILES:
                self.functions.add(alias.asname or alias.name)

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        previous = self.aliases
        self.aliases = previous.copy()
        self.generic_visit(node)
        self.aliases = previous

    visit_AsyncFunctionDef = visit_FunctionDef

    def _caption(self, value: ast.expr) -> str:
        """Follow local labels and string transforms, not a function's unrelated return value."""
        if isinstance(value, ast.Name):
            return self.aliases.get(value.id, "")
        if isinstance(value, ast.Call):
            name = _name(value.func)
            if name in self.functions:
                return "translated"
            if isinstance(value.func, ast.Attribute):
                owner = value.func.value
                if _name(owner) in self.modules and name.isupper():
                    return "translated"
                if name in _LABEL_READS:
                    return "caption"
                if name in {
                    "strip",
                    "lower",
                    "upper",
                    "replace",
                    "casefold",
                    "startswith",
                    "endswith",
                }:
                    return self._caption(owner)
            if name not in {"bool", "str", "len"}:
                return ""
        if isinstance(value, ast.IfExp):
            return max(self._caption(value.body), self._caption(value.orelse))
        return max(
            (
                self._caption(child)
                for child in ast.iter_child_nodes(value)
                if isinstance(child, ast.expr)
            ),
            default="",
        )

    def visit_Assign(self, node: ast.Assign | ast.AnnAssign | ast.NamedExpr) -> None:
        if node.value is not None:
            caption = self._caption(node.value)
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    if caption:
                        self.aliases[target.id] = caption
                    else:
                        self.aliases.pop(target.id, None)
        self.generic_visit(node)

    visit_AnnAssign = visit_Assign
    visit_NamedExpr = visit_Assign

    def _decision(self, node: ast.expr) -> None:
        if source := self._caption(node):
            self.found.append(
                Finding("choice", node.lineno, f"{source} decision", ast.unparse(node))
            )

    def visit_Compare(self, node: ast.Compare) -> None:
        self._decision(node)
        self.generic_visit(node)

    def visit_If(self, node: ast.If | ast.IfExp | ast.While) -> None:
        if not isinstance(node.test, ast.Compare):
            self._decision(node.test)
        self.generic_visit(node)

    visit_IfExp = visit_If
    visit_While = visit_If

    def visit_Subscript(self, node: ast.Subscript) -> None:
        self._decision(node.slice)
        self.generic_visit(node)

    def visit_Match(self, node: ast.Match) -> None:
        self._decision(node.subject)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        name = _name(node.func)
        args = node.args
        # The shared notice dispatcher preserves the original display calls. Its first
        # argument selects a channel, so only check the arguments after it for captions.
        if name == "show_notice" and args and isinstance(args[0], ast.Constant):
            channel = args[0].value
            if channel in {"question", "warning", "critical", "information", "tray"}:
                name = "showMessage" if channel == "tray" else channel
                args = args[1:]
        if node.args and name in {"get", "findText", "index", "setCurrentText"}:
            self._decision(node.args[0])
        if name in _DISPLAY:
            for value in [*args, *(arg.value for arg in node.keywords)]:
                if _contains_words(value):
                    self.found.append(Finding("literal", node.lineno, name, ast.unparse(value)))
        self.generic_visit(node)


def findings(code: str) -> list[Finding]:
    visitor = _PythonChecks()
    visitor.visit(ast.parse(code))
    return visitor.found


class _Markup(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.found: list[Finding] = []
        self.hidden = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self.hidden = True
        for key, value in attrs:
            if value and key in {"alt", "aria-label", "placeholder", "title"}:
                self.found.append(Finding("literal", self.getpos()[0], key, value))

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self.hidden = False

    def handle_data(self, data: str) -> None:
        if not self.hidden and data.strip():
            self.found.append(Finding("literal", self.getpos()[0], "HTML text", data.strip()))


_DECISION = re.compile(
    r"(?:textContent|innerText|\.label)\s*[!=]==?|[!=]==?\s*\w+\.(?:label|textContent|innerText)"
)
_WEB = re.compile(
    r"""(?:textContent|innerText|ariaLabel|placeholder|title)\s*=(?!=)|\b(?:announce|alert|confirm|prompt|setAttribute)\("""
)
_SETUP = re.compile(
    r"\b(?:Read-Host|Write-Host|Write-Warning|MsgBox|echo|printf|read -p|input)\b", re.I
)


def scan(extension: str, source: str) -> list[Finding]:
    if extension == ".py":
        return findings(source)
    if extension == ".html":
        page = _Markup()
        page.feed(source)
        page.close()
        return page.found
    found = []
    for line, text in enumerate(source.splitlines(), 1):
        if extension == ".js" and _DECISION.search(text):
            found.append(Finding("choice", line, "browser caption decision", text.strip()))
        display = _WEB if extension == ".js" else _SETUP
        if display.search(text) and re.search(r"""["'\x60][^"'\x60]*[a-zA-Z]""", text):
            found.append(
                Finding("literal", line, "browser" if extension == ".js" else "setup", text.strip())
            )
    return found


def _sources(root: Path) -> Iterable[Path]:
    base = root / "src/beatneat"
    for folder in ("ui", "installer", "automation/browser_review"):
        yield from (base / folder).rglob("*.py")
    for suffix in ("*.js", "*.html"):
        yield from (base / "assets/browser_review").rglob(suffix)
    for name in (
        "install.ps1",
        "install.sh",
        "install.cmd",
        "packaging/windows/brand-upgrade.ps1",
        "packaging/windows/beatneat.iss",
    ):
        if (root / name).is_file():
            yield root / name


def check_inventory(root: Path, *, record: bool = False) -> list[str]:
    """File-level checksums keep the ledger compact. List each exception at its current line."""

    ledger = root / "translations/legacy.json"
    actual = {}
    lines = []
    for path in sorted(_sources(root)):
        relative = path.relative_to(root).as_posix()
        items = scan(path.suffix, path.read_text(encoding="utf-8-sig"))
        if not items:
            continue
        counts = Counter(item.kind for item in items)
        data = sorted((item.kind, item.purpose, item.expression) for item in items)
        actual[relative] = {
            **counts,
            "sha256": hashlib.sha256(json.dumps(data).encode()).hexdigest(),
        }
        for item in items:
            if item.purpose == "translated decision":
                raise ValueError(f"{relative}:{item.line} makes a decision from translated text")
            lines.append(f"{relative}:{item.line} {item.kind} {item.purpose} {item.expression}")
    if record:
        ledger.write_text(
            json.dumps(actual, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
        )
    else:
        expected = json.loads(ledger.read_text(encoding="utf-8"))
        drift = sorted(
            key for key in actual.keys() | expected.keys() if actual.get(key) != expected.get(key)
        )
        if drift:
            raise ValueError("Review literal text and caption decisions in " + ", ".join(drift))
    return lines
