"""0.9.10: the page is called Activity; no text of the program sends a person to "History"."""

from __future__ import annotations

import ast
import re
from pathlib import Path

UI = Path(__file__).parents[2] / "src/beatneat/ui"
# JRiver's "History to carry" and the switch of Plex playlists are other things of that name.
FORMER = re.compile(
    r"\b(?:in|from|See) History\b|"
    r"\bHistory (?:contains|has one|records|notes|can restore)\b"
)


def _said(tree: ast.Module) -> list[ast.Constant]:
    """Each text of a module but its docstrings."""

    docs = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        and node.body
        and isinstance(node.body[0], ast.Expr)
    }
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs
    ]


def test_no_text_names_the_former_history_page() -> None:
    sources = sorted(UI.rglob("*.py"))
    assert len(sources) > 500
    named = [
        f"{source.name}:{text.lineno}: {text.value}"
        for source in sources
        for text in _said(ast.parse(source.read_text(encoding="utf-8")))
        if FORMER.search(str(text.value))
    ]
    assert not named
