"""Drop "(unreleased)" from released versions in the code and the documents (0.7.99).

While a version is built, every new text names it "0.7.N (unreleased)" (capability, setting and
documentation strings, docstrings, comments, the change logs). Until 0.7.99 only the documents
were checked at release, so 298 API, MCP and settings descriptions (and some 500 comments) still
said "unreleased" of the versions 0.7.94 to 0.7.98 after they shipped. This script finds and
rewrites those labels for every version at or below ``pyproject.toml``'s (``N`` below):

* ``0.7.N (unreleased)`` -> ``0.7.N``; ``0.7.N (unreleased, ruling cl)`` -> ``0.7.N (ruling
  cl)``; ``0.7.N (unreleased; part B)`` -> ``0.7.N (part B)``;
* ``(0.7.N, unreleased)`` -> ``(0.7.N)``; ``0.7.N, unreleased, part B`` -> ``0.7.N, part B``;
  ``0.7.N unreleased, part B`` -> ``0.7.N, part B``;
* a label a line break, or a string literal's end and the next one's start, separates from its
  version (``"0.7.N "`` / ``"(unreleased) part B"``), the break kept.

0.8.1: the lines keep their structure. 0.8.0's bump joined a docstring's two lines
into one of 157 characters (``(0.7.N,`` / ``unreleased: x`` became ``(0.7.N: x``). Across a line
break in a docstring or comment (a ``#`` continuation too), punctuation that directly followed
the label moves up to the version, the label's own separator comma goes, and the break with its
indentation stays: ``(0.7.N,`` / ``unreleased: x`` -> ``(0.7.N:`` / ``x``; ``0.7.N`` /
``(unreleased): x`` -> ``0.7.N:`` / ``x``; ``0.7.N`` / ``unreleased and x`` -> ``0.7.N`` /
``and x``. A line the label (and its punctuation) ended goes. A version's line takes the
punctuation only while it stays within the longest line the text had there or ruff's 100
characters; past that the punctuation starts the next line. Across a string literal's break the
punctuation stays in the next literal (``"(0.7.N"`` / ``"): y"``); ``"(0.7.N, "`` /
``"unreleased)."`` still joins into ``"(0.7.N)."``, but only while the joined line fits the same
way (else ``"(0.7.N"`` / ``")."``).

``python scripts/release_labels.py --write`` rewrites ``src``, ``scripts``, ``docs``, ``README.md``
and ``CHANGELOG.md`` (``tests`` hold examples of stale labels on purpose); ``--check`` exits 1
and lists every stale label (the release hygiene test,
``tests/unit/automation/test_v0769_interface_parity.py``, runs the same check); without an option
it lists them. Run ``--write`` with the version bump.
"""

from __future__ import annotations

import argparse
import re
import runpy
import sys
import tomllib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# What --write and --check cover (the tests keep examples of stale labels on purpose).
TARGETS = ("src", "scripts", "docs", "README.md", "CHANGELOG.md")
_SUFFIXES = frozenset({".py", ".md"})
_VERSION = r"(?P<version>\d+\.\d+\.\d+)"
_MARKS = r"(?P<marks>`?\*{0,2})"
# A break between a version and its label: a space; a line break inside a docstring or comment
# (a text break: the line break, the next line's indentation and its "#"); a string literal
# ending and the next one starting ("0.7.N " / "(unreleased) ...").
_BREAK = r"(?:\r?\n[ \t]*(?:#+ ?)?| ?[\"']\r?\n[ \t]*[rRbBuUfF]{0,2}[\"'] ?)"
# Every stale form the check reports and the rewrite removes.
_LABELS = (
    # "0.7.N (unreleased)", "0.7.N (unreleased, ruling cl)", "0.7.N (unreleased; part B)"
    re.compile(
        _VERSION + _MARKS + r"(?P<join> |" + _BREAK + r")"
        r"\(unreleased(?:(?P<close>\))(?P<space> ?)|(?P<more>[,;]) ?)"
    ),
    # "(0.7.N, unreleased)", "0.7.N, unreleased, part B", "0.7.N unreleased, part B"
    re.compile(
        _VERSION + _MARKS + r"(?P<join>,? |,?" + _BREAK + r")"
        r"(?P<label>unreleased)(?:(?P<close>\))|(?P<more>[,;]) ?|\b)"
    ),
)
# What follows a label across a text break, on the label's line: the punctuation directly after
# it (":", ".", "),", "!", "—"; not an opening bracket) or a spaced dash (" — "), the spaces after
# that, and the line's end when nothing else is left on it.
_TAIL = re.compile(
    r"(?P<punctuation>[^\w\s(\[{<]+|[ \t]+[-\u2013\u2014]+(?=\s|\Z)|)(?P<gap>[ \t]*)"
    r"(?P<end>\r?\n|\Z)?"
)
# ruff's line length (pyproject.toml): punctuation moves up to a version's line, and two string
# literals join, only while the line stays within this or the longest line the text had there.
_LINE_LENGTH = 100


@dataclass(frozen=True, slots=True)
class StaleLabel:
    """One released version still labelled unreleased."""

    path: Path
    line: int
    text: str

    def describe(self, root: Path = ROOT) -> str:
        try:
            shown = self.path.relative_to(root)
        except ValueError:
            shown = self.path
        return f"{shown}:{self.line}: {self.text}"


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def pyproject_version(root: Path = ROOT) -> str:
    document = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    return str(document["project"]["version"])


def _released(version: str, current: str) -> bool:
    return version_key(version) <= version_key(current)


def _line_around(text: str, position: int) -> tuple[int, int]:
    """Where the line holding ``position`` starts and ends (its line break left out)."""
    start = text.rfind("\n", 0, position) + 1
    end = text.find("\n", position)
    if end < 0:
        end = len(text)
    if end > start and text[end - 1] == "\r":
        end -= 1
    return start, end


def _fits(match: re.Match[str], replacement: str, end: int) -> bool:
    """Whether ``replacement`` for the text from ``match``'s start to ``end`` keeps the lines it
    leaves within the longest of the lines it came from, or within ruff's line length."""
    text = match.string
    start, stop = _line_around(text, match.start())[0], _line_around(text, end)[1]
    before = text[start:stop].split("\n")
    after = (text[start : match.start()] + replacement + text[end:stop]).split("\n")
    longest = max(len(line.rstrip("\r")) for line in before)
    return max(len(line.rstrip("\r")) for line in after) <= max(longest, _LINE_LENGTH)


def _across_text_break(
    match: re.Match[str], head: str, join: str, label_end: int
) -> tuple[str, int]:
    """A label a line break in a docstring or comment separates from its version (``join``, the
    break without the label's separator comma; ``label_end``, where the label ends): the break
    and its indentation stay, punctuation that directly followed the label moves up to the
    version, and a line the label ended goes."""
    tail = _TAIL.match(match.string, label_end)
    assert tail is not None  # every part of it may be empty
    punctuation, line_ends, end = tail["punctuation"], tail["end"] is not None, tail.end("gap")
    # "(0.7.N," / "unreleased: x" -> "(0.7.N:" / "x"; "0.7.N" / "unreleased and x" -> "0.7.N" /
    # "and x"; "0.7.N" / "(unreleased)." -> "0.7.N." (the label's line goes)
    moved = head + punctuation + ("" if line_ends else join)
    if _fits(match, moved, end):
        return moved, end
    # The version's line would grow too long: the punctuation stays in front of the next line.
    return head + join + punctuation.lstrip(" \t"), end if line_ends else tail.end("punctuation")


def _replacement(match: re.Match[str]) -> tuple[str, int]:
    """What replaces ``match`` and where the text it replaces ends (past the match when
    punctuation after the label moves up to the version across a text break)."""
    head, join = match["version"] + match["marks"], match["join"]
    text_break = "\n" in join and not any(quote in join for quote in "\"'")
    literal_break = "\n" in join and not text_break
    if match.re is _LABELS[0]:
        if match["close"]:
            if text_break:
                # "0.7.N" / "(unreleased) part B" -> "0.7.N" / "part B";
                # "0.7.N" / "(unreleased): x" -> "0.7.N:" / "x"
                return _across_text_break(match, head, join, match.end("close"))
            if literal_break:
                # "0.7.N " / "(unreleased) part B" -> "0.7.N " / "part B" (the label's own space
                # goes); a label followed by punctuation takes the break's space with it:
                # "(0.7.N" / "): ...".
                return head + (join if match["space"] else join.lstrip(" ")), match.end()
            # "0.7.N (unreleased) part B" -> "0.7.N part B"
            return head + match["space"], match.end()
        # "0.7.N (unreleased, ruling cl)" -> "0.7.N (ruling cl)"
        return head + join + "(", match.end()
    if text_break:
        # "(0.7.N," / "unreleased, part B" -> "(0.7.N," / "part B"; "(0.7.N," / "unreleased: x"
        # -> "(0.7.N:" / "x"; "(0.7.N," / "unreleased)." -> "(0.7.N)."
        return _across_text_break(match, head, join.lstrip(","), match.end("label"))
    if match["more"]:
        # "0.7.N, unreleased, part B" / "0.7.N unreleased, part B" -> "0.7.N, part B";
        # across a string literal's break: "0.7.N, " / "part B".
        if literal_break:
            return head + match["more"] + join.lstrip(","), match.end()
        at_line_end = match.string[match.end() : match.end() + 1] in {"", "\r", "\n"}
        return head + match["more"] + ("" if at_line_end else " "), match.end()
    # "(0.7.N, unreleased)" -> "(0.7.N)"; "0.7.N unreleased." -> "0.7.N.". Across a string
    # literal's break the literals join while the line fits ("(0.7.N, " / "unreleased)." ->
    # "(0.7.N)."); past that the break stays: "(0.7.N" / ").", "0.7.N" / ": x", "0.7.N " / "and x".
    close = match["close"] or ""
    if not literal_break or _fits(match, head + close, match.end()):
        return head + close, match.end()
    join = join.lstrip(",")
    if close or not match.string.startswith(" ", match.end()):
        return head + join.lstrip(" ") + close, match.end()
    # One space between the version and the word: the break's, else the one after the label.
    spaced = join.startswith(" ") or join.endswith(" ")
    return head + join, match.end() + int(spaced)


def rewrite(text: str, current: str) -> str:
    """``text`` with every released version's "(unreleased)" label dropped."""

    for pattern in _LABELS:
        parts: list[str] = []
        position = 0
        for match in pattern.finditer(text):
            if match.start() < position or not _released(match["version"], current):
                continue
            replacement, end = _replacement(match)
            parts += (text[position : match.start()], replacement)
            position = end
        text = "".join([*parts, text[position:]])
    return text


def stale_labels(text: str, current: str, path: Path) -> Iterator[StaleLabel]:
    """Every released version ``text`` still labels unreleased."""

    for pattern in _LABELS:
        for match in pattern.finditer(text):
            if _released(match["version"], current):
                line = text.count("\n", 0, match.start()) + 1
                yield StaleLabel(path, line, " ".join(match.group(0).split()))


def files(targets: Iterable[str] = TARGETS, root: Path = ROOT) -> Iterator[Path]:
    for target in targets:
        path = root / target
        if path.is_file():
            yield path
        elif path.is_dir():
            yield from sorted(
                item
                for item in path.rglob("*")
                if item.suffix in _SUFFIXES and item.is_file() and "__pycache__" not in item.parts
            )


NOTICE_START = "<!-- release-notice:begin -->"
NOTICE_END = "<!-- release-notice:end -->"


def release_notice(help_url: str = "SUPPORT.md") -> str:
    """Use the exact checkout's About text for the README and GitHub release draft."""
    package = runpy.run_path(str(ROOT / "src/beatneat/__init__.py"))
    stage = package["RELEASE_STAGE"]
    if not stage:
        return ""
    advice = str(package["RELEASE_ADVICE"]).replace(
        "report for help", f"[report for help]({help_url})"
    )
    return f"**{stage}** · {advice}"


def with_release_notice(text: str, notice: str) -> str:
    """Edit only the labelled notice. Never consume the README on a broken marker pair."""
    if text.count(NOTICE_START) != 1 or text.count(NOTICE_END) != 1:
        raise ValueError("README.md needs exactly one release notice marker pair")
    before, _, tail = text.partition(NOTICE_START)
    content, separator, after = tail.partition(NOTICE_END)
    if not separator or len(content.splitlines()) > 2:
        raise ValueError("Check the release notice markers in README.md")
    row = f"{notice}\n" if notice else ""
    return f"{before}{NOTICE_START}\n{row}{NOTICE_END}{after}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help="rewrite the stale labels")
    parser.add_argument("--check", action="store_true", help="fail when a label is stale")
    parser.add_argument(
        "--version", help="the released version (default: pyproject.toml's)", default=None
    )
    arguments = parser.parse_args(argv)
    current = arguments.version or pyproject_version()
    found: list[StaleLabel] = []
    readme = ROOT / "README.md"
    original = readme.read_text(encoding="utf-8")
    rendered = with_release_notice(original, release_notice())
    notice_stale = rendered != original
    if notice_stale:
        if arguments.write:
            readme.write_bytes(rendered.encode("utf-8"))
        else:
            print("README.md needs the current release notice. Run release_labels.py --write.")
    changed = int(notice_stale and arguments.write)
    for path in files():
        text = path.read_text(encoding="utf-8")
        labels = list(stale_labels(text, current, path))
        if not labels:
            continue
        found.extend(labels)
        if arguments.write:
            updated = rewrite(text, current)
            if updated != text:
                path.write_bytes(updated.encode("utf-8"))
                changed += 1
    if arguments.write:
        left = [
            label
            for path in files()
            for label in stale_labels(path.read_text(encoding="utf-8"), current, path)
        ]
        print(f"{changed} file(s) rewritten; {len(found)} label(s) dropped; {len(left)} left.")
        for label in left:
            print(label.describe(), file=sys.stderr)
        return 1 if left else 0
    for label in found:
        print(label.describe(), file=sys.stderr if arguments.check else sys.stdout)
    if arguments.check and found:
        print(
            f"{len(found)} released version label(s) say unreleased: run "
            "`uv run python scripts/release_labels.py --write`",
            file=sys.stderr,
        )
        return 1
    return int(arguments.check and notice_stale)


if __name__ == "__main__":
    raise SystemExit(main())
