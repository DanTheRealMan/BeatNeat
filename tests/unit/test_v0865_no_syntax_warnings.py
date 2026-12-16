"""0.8.65: no source or test file makes Python warn while compiling it.

A backslash in a plain string ("M:\\Music") is an invalid escape sequence. Python warns about it
at every compile (a SyntaxWarning), and a later Python makes it an error. Three test files had
one in a Windows path; such paths are raw strings now.
"""

from __future__ import annotations

import warnings
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]


def test_no_file_warns_when_it_is_compiled() -> None:
    warned: list[str] = []
    for folder in ("src", "tests", "scripts"):
        for path in sorted((_ROOT / folder).rglob("*.py")):
            source = path.read_bytes()
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                compile(source, str(path), "exec")
            warned.extend(
                f"{path.relative_to(_ROOT)}:{item.lineno}: {item.message}"
                for item in caught
                if issubclass(item.category, SyntaxWarning)
            )
    assert warned == []
