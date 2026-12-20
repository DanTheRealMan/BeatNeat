"""English sources for the Help language check. IDs survive heading and body changes."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from functools import cached_property
from html.parser import HTMLParser
from pathlib import Path

from markdown_it import MarkdownIt

from .program_help import program_pages
from .render import MARKER, ROOT, source_html, without_ids

STORE = Path(__file__).with_name("translations")
INDEX = STORE / "english.json"
IMPORTANT = (
    "docs/user-guide.md",
    "docs/beatneat-upgrade.md",
    "docs/user-guide/review-and-apply.md",
    "docs/user-guide/activity-undo-and-recovery.md",
    "docs/privacy.md",
    "docs/glossary.md",
)
WORD = re.compile(r"[A-Za-z]+(?:['\u2019-][A-Za-z]+)*")


class _Prose(HTMLParser):
    """Count displayed prose and image descriptions, excluding code and URLs."""

    def __init__(self) -> None:
        super().__init__()
        self.words = 0
        self.depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"pre", "code"}:
            self.depth += 1
        if tag == "img":
            self.handle_data(dict(attrs).get("alt") or "")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"pre", "code"}:
            self.depth -= 1

    def handle_data(self, data: str) -> None:
        if not self.depth:
            self.words += len(WORD.findall(re.sub(r"(?:https?://|www\.)\S+", " ", data)))


@dataclass(frozen=True)
class Section:
    key: str
    markdown: str

    @cached_property
    def html(self) -> str:
        return source_html(self.markdown)

    @cached_property
    def digest(self) -> str:
        # Only a Markdown soft break is equivalent to a space. Code, hard breaks,
        # ordered warnings, link destinations and image references all matter.
        structured = source_html(self.markdown, join_lines=True)
        return hashlib.sha256(structured.encode("utf8")).hexdigest()

    @cached_property
    def words(self) -> int:
        reader = _Prose()
        reader.feed(self.html)
        reader.close()
        return reader.words


def parse_sections(source: str) -> list[Section]:
    """Require a stable ID immediately below every heading, including the page title."""
    headings = [
        token.map[0]
        for token in MarkdownIt("gfm-like2", {"linkify": False}).parse(source)
        if token.type == "heading_open" and token.map
    ]
    lines = source.splitlines(keepends=True)
    if not headings or headings[0] or source.count("<!-- help:") != len(headings):
        raise ValueError("Each Help page must start with a heading and name each section once")
    parts: list[Section] = []
    seen: set[str] = set()
    for start, end in zip(headings, [*headings[1:], len(lines)], strict=True):
        marker = MARKER.fullmatch(lines[start + 1]) if end > start + 1 else None
        if not marker or marker[1] in seen:
            raise ValueError(f"Missing or duplicate Help ID below line {start + 1}")
        seen.add(marker[1])
        parts.append(Section(marker[1], lines[start] + "".join(lines[start + 2 : end])))
    return parts


type Pages = dict[str, list[Section]]


def english_pages() -> Pages:
    pages: Pages = {}
    for page in IMPORTANT:
        source = (ROOT / page).read_text("utf8")
        parts = parse_sections(source)
        if "".join(part.html for part in parts) != source_html(without_ids(source)):
            raise ValueError(f"Section boundary changes the rendered text of {page}")
        pages[page] = parts
    for page, entries in program_pages().items():
        pages[page] = [Section(key, text) for key, text in entries.items()]
    return pages


def inventory(pages: Pages) -> dict[str, dict[str, object]]:
    seen: set[str] = set()
    result = {}
    for page, parts in pages.items():
        digests = {}
        for part in parts:
            if part.key in seen:
                raise ValueError(f"Duplicate Help ID {part.key} in {page}")
            seen.add(part.key)
            digests[part.key] = part.digest
        result[page] = {"words": sum(part.words for part in parts), "sections": digests}
    return result
