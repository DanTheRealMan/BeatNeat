"""Production checks must still run under optimized Python."""

import ast
from pathlib import Path


def test_source_checks_do_not_depend_on_assertions() -> None:
    found = []
    root = Path(__file__).parents[2] / "src"
    for path in root.rglob("*.py"):
        source = path.read_bytes()
        if b"assert" in source:
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.Assert):
                    found.append((path.name, node.lineno))
    assert not found
