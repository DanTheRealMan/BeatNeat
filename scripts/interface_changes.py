"""What changed for scripts, the API and MCP between two revisions, as a Markdown table.

``docs/automation.md`` promises that the changelog names every new operation, argument and result
field. This script compares the generated reference pages (``docs/automation/reference/``) of two
Git revisions and prints the table for ``docs/changelog/interface-changes.md``::

    uv run python scripts/interface_changes.py v0.9.8 HEAD

The reference lists an operation's arguments apart. Every other name in its text is a field or a
value, and the text does not tell the two apart, so the last column holds both. A name is new when
the operation's older text did not have it, and gone when its newer text has it nowhere. What can
stop a caller that worked before is marked "breaking": a name or an operation that is gone, and an
argument that is needed now. New words for the same thing can look like a name that is gone: check
the code before you publish such a mark.
"""

from __future__ import annotations

import argparse
import re
import subprocess
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = "docs/automation/reference"

_BLOCK = re.compile(r"<summary><code>([a-z0-9_.]+)</code>(.*?)</details>", re.S)
_SEGMENT = re.compile(r"^- \*\*(\w+):\*\* (.*?)(?=^- \*\*|\Z)", re.S | re.M)
# Settings have their own reference, and the other two hold names of operations and of routes.
_ELSEWHERE = frozenset({"Settings", "Effect", "Interfaces"})
# "`needed`, *`optional`*." opens the Arguments of every operation that takes any.
_ACCEPTED = re.compile(r"\*?`\w+`\*?(?:,\s+\*?`\w+`\*?)*\.")
_ARGUMENT = re.compile(r"(\*?)`(\w+)`")
_NAME = re.compile(r"(?:`|<code>)([A-Za-z]\w*)(?:`|</code>)")


@dataclass(frozen=True, slots=True)
class Operation:
    """One operation as its reference block describes it."""

    needed: frozenset[str]
    optional: frozenset[str]
    names: frozenset[str]

    @property
    def arguments(self) -> frozenset[str]:
        return self.needed | self.optional


def read_operations(pages: Iterable[str]) -> dict[str, Operation]:
    """Every operation on the reference pages, by name."""

    found = {}
    for page in pages:
        for name, block in _BLOCK.findall(page):
            segments = dict(_SEGMENT.findall(block))
            told = [_SEGMENT.sub("", block)]
            told += [text for label, text in segments.items() if label not in _ELSEWHERE]
            accepted = _ACCEPTED.match(segments.get("Arguments", ""))
            listed = _ARGUMENT.findall(accepted.group()) if accepted else []
            found[name] = Operation(
                needed=frozenset(item for star, item in listed if not star),
                optional=frozenset(item for star, item in listed if star),
                names=frozenset(_NAME.findall("\n".join(told))),
            )
    return found


def _codes(names: Iterable[str], note: str = "") -> list[str]:
    return [f"`{name}`{note}" for name in sorted(names)]


def _row(old: Operation, new: Operation) -> tuple[list[str], list[str]]:
    """The new and the breaking arguments, and the same of the fields and values."""

    demanded = new.needed - old.needed
    arguments = (
        _codes(new.optional - old.arguments)
        + _codes(demanded, " (**breaking:** needed now)")
        + _codes(old.arguments - new.arguments, " (**breaking:** gone)")
    )
    names = _codes(new.names - old.names - new.arguments) + _codes(
        old.names - new.names - old.arguments, " (**breaking:** gone)"
    )
    return arguments, names


def table(old: Mapping[str, Operation], new: Mapping[str, Operation]) -> str:
    """The Markdown table of every operation with a new name or without an old one."""

    rows = []
    for name in sorted({*old, *new}):
        if name not in new:
            rows.append((name, ["**breaking:** the operation is gone"], []))
        elif name not in old:
            arguments = _codes(new[name].needed, " (needed)") + _codes(new[name].optional)
            rows.append(
                (
                    f"{name}` (new operation)",
                    arguments,
                    _codes(new[name].names - new[name].arguments),
                )
            )
        elif any(changed := _row(old[name], new[name])):
            rows.append((name, *changed))
    lines = ["| Operation | New arguments | New fields and values |", "|---|---|---|"]
    for name, arguments, names in rows:
        title = f"`{name}" if name.endswith(")") else f"`{name}`"
        lines.append(f"| {title} | {', '.join(arguments)} | {', '.join(names)} |")
    return "\n".join(lines) if rows else "No operation, argument, field or value changed."


def _git(*arguments: str) -> str:
    done = subprocess.run(
        ["git", *arguments], cwd=ROOT, capture_output=True, check=True, encoding="utf-8"
    )
    return done.stdout


def read_revision(revision: str) -> dict[str, Operation]:
    names = _git("ls-tree", "-r", "--name-only", revision, "--", REFERENCE).split()
    found = read_operations(_git("show", f"{revision}:{name}") for name in names)
    if not found:
        raise SystemExit(f"{revision} has no operation reference in {REFERENCE}.")
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("old", help="the older revision, such as v0.9.8")
    parser.add_argument("new", help="the newer revision, such as HEAD")
    chosen = parser.parse_args()
    print(table(read_revision(chosen.old), read_revision(chosen.new)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
