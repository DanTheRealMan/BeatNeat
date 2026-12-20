"""0.8.58: every "Settings > Group > Section" path in the app's text and the docs is a real one.

Settings has 14 categories (``ui/settings_layout.SETTINGS_GROUPS``). Text written before the
reorganisation still sent people to groups that no longer exist, such as "Safety & recovery" or
"Identification & sources". This test reads every path that starts with "Settings" and a
separator (``>``, ``→``, the single angle quote U+203A, ``&gt;`` or a spaced ``/``):

- in the string literals of ``src/`` (docstrings and comments are developer text and are skipped);
- in the Markdown under ``docs/`` (the version history under ``docs/changelog/`` keeps the names
  each release had).

The first part must be a group's label, and a part after it must be one of that group's sections.
Labels can hold commas ("Singles, edits and versions"), so the parts are matched by the known
labels, not split on punctuation.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from beatneat.ui.settings_layout import SETTINGS_GROUPS

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src" / "beatneat"
DOCS = ROOT / "docs"
HISTORY = DOCS / "changelog"

# Markdown escapes ">" as "\>"; older messages wrote "Settings / Covers".
_SEPARATOR = r"(?:\s*(?:\\?>|→|\u203a|&gt;)\s*|\s+/\s+)"
_PATH = re.compile(r"\bSettings" + _SEPARATOR)
_NEXT_SEPARATOR = re.compile(_SEPARATOR)
# Emphasis that may open a part: "Settings > Backups and recovery > **Database size**".
_MARKUP = re.compile(r"^(?:\*\*|\*|<b>|<i>|`)+")
# A word that continues a longer, older name after a label ("Appearance & updates").
_CONTINUED = re.compile(r"\s*(?:&amp;|&)(?=\s)")

# Places that are not a Settings group: the workspace's own controls.
WORKSPACE_PLACES = ("Profile", "Always show advanced")
# Other programs' Settings pages that the text sends people to (Plex Web, GitHub, Windows;
# 0.8.63: Kodi's Settings > Services > Control and Settings > Media > Music; 0.8.67: the Claude
# app's Settings > Developer; 0.9.2: its Settings > Extensions, and
# Windows' Settings > Apps).
EXTERNAL_PLACES = (
    "Scheduled Tasks",
    "Troubleshooting",
    "Developer",
    "Developer settings",
    "Extensions",
    "Personalization",
    "Accessibility",
    "Services",
    "Media",
    "Apps",
)

# The group names before the 13 categories (0.8.56), and the tab names before them.
RETIRED_GROUPS = (
    "Library & files",
    "Identification & sources",
    "Albums & compilations",
    "Names & credits",
    "Safety & recovery",
    "Appearance & updates",
    "Appearance & diagnostics",
)
_RETIRED = re.compile(
    "|".join(
        r"\s+(?:&amp;|&)\s+".join(map(re.escape, name.split(" & "))) for name in RETIRED_GROUPS
    )
)

_GROUPS = sorted(SETTINGS_GROUPS, key=lambda group: len(group.label), reverse=True)


def _label_at(text: str, labels: list[str]) -> str | None:
    """The longest of ``labels`` that ``text`` starts with as a whole name, else None."""

    for label in sorted(labels, key=len, reverse=True):
        if not text.startswith(label):
            continue
        rest = text[len(label) :]
        if rest[:1].isalnum() or _CONTINUED.match(rest):
            continue
        return label
    return None


def path_problem(text: str) -> str | None:
    """Why the path at the start of ``text`` (just after "Settings >") is wrong, else None."""

    text = _MARKUP.sub("", text, count=1)
    if not text.strip() or _label_at(text, [*WORKSPACE_PLACES, *EXTERNAL_PLACES]) is not None:
        return None
    for group in _GROUPS:
        if _label_at(text, [group.label]) is None:
            continue
        rest = text[len(group.label) :]
        separator = _NEXT_SEPARATOR.match(rest)
        if separator is None:
            return None
        section_text = rest[separator.end() :]
        section_text = _MARKUP.sub("", section_text, count=1)
        labels = [section.label for section in group.sections]
        if _label_at(section_text, labels) is not None:
            return None
        return f"{group.label!r} has no section at {section_text[:40]!r}"
    return f"no group at {text[:40]!r}"


def problems(text: str) -> Iterator[str]:
    for match in _PATH.finditer(text):
        problem = path_problem(text[match.end() :])
        if problem is not None:
            yield problem
    for match in _RETIRED.finditer(text):
        yield f"a retired group name {match.group(0)!r}"


def _docstrings(tree: ast.AST) -> set[int]:
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            body = node.body
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                found.add(id(body[0].value))
    return found


def _source_strings() -> Iterator[tuple[str, str]]:
    for path in sorted(SOURCE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        skipped = _docstrings(tree)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in skipped
            ):
                where = f"{path.relative_to(ROOT).as_posix()}:{node.lineno}"
                yield where, " ".join(node.value.split())


def _markdown_words(text: str) -> str:
    """The document as one line: wrapped lines joined, blockquote markers dropped."""

    lines = (re.sub(r"^\s*(?:>\s*)*", "", line) for line in text.splitlines())
    return " ".join(line for line in lines if line)


def _documents() -> Iterator[tuple[str, str]]:
    for path in sorted(DOCS.rglob("*.md")):
        if HISTORY in path.parents:
            continue
        yield path.relative_to(ROOT).as_posix(), _markdown_words(path.read_text(encoding="utf-8"))


def test_the_checker_knows_old_and_current_names() -> None:
    assert list(problems("Settings > Identification and research > Online sources")) == []
    assert list(problems("Settings → Albums and releases → Singles, edits and versions")) == []
    angled = "Settings \u203a Duplicates \u203a Audio quality \u203a Advanced \u203a Rank by"
    assert list(problems(angled)) == []
    assert list(problems("in Settings > Appearance.")) == []
    assert list(problems("Settings → Profile (the card above the groups)")) == []
    assert list(problems("Plex's Settings > Scheduled Tasks")) == []
    for old in (
        "Settings > Identification & sources",
        "Settings > Safety & recovery > Backup strategy",
        "Settings > Library & files",
        "Settings > Appearance & updates > GitHub token",
        "Settings &gt; Albums &amp; compilations",
        "Settings > Naming",
        "Choose a backup directory in Settings / Safety & recovery first.",
        "Enable artwork embedding in Settings / Covers.",
        "Settings > Plex > Plex check",
        "Settings > Covers > Albums view",
        "Settings > Library and scanning > Duplicate copies",
        "Settings \\> Albums & compilations \\> Rule conflicts",
        "beside the database size in Safety & recovery",
    ):
        assert list(problems(old)), old


@pytest.mark.parametrize(
    ("source", "reader"),
    [("src", _source_strings), ("docs", _documents)],
)
# GitHub's hosted runner (2 physical cores, branch coverage) took over 180 s; here about 30 s.
@pytest.mark.timeout(600)
def test_every_settings_path_names_a_real_group_and_section(source: str, reader: object) -> None:
    assert callable(reader)
    found = [f"{where}: {problem}" for where, text in reader() for problem in problems(text)]
    assert found == [], f"{len(found)} Settings paths in {source} name an old place:\n" + "\n".join(
        found
    )
