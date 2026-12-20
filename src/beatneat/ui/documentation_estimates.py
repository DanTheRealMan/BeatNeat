"""How tall the guide's parts not built yet will be, roughly (0.8.x unreleased, part U).

Help's full guide is built as it is read (0.8.26). It used to seem to stream the content in over
time and slowly build out the content window: the scroll range grew with every piece built and a
long Settings group filled in one paragraph at a time. The guide now gives what is not built yet
a placeholder of about its height, so the scroll range is close to its final size from the first
paint and building the rest moves nothing in view.

The estimate counts lines: a paragraph's characters (its markup left out) over the characters a
line holds, plus a little for spacing; a table by its rows, a list by its items, a diagram or a
closed group by a fixed height (a card by its title and summary), a code block by its lines at
the narrower monospaced width. ``LineScale`` turns lines into pixels, learning the pixels a line
really takes from the parts already built. Qt-free.
"""

from __future__ import annotations

import html
import math
import re
from dataclasses import dataclass
from typing import Final

from beatneat.ui.documentation_model import (
    DocBlock,
    DocCallout,
    DocCode,
    DocCollapsible,
    DocDiagram,
    DocHeading,
    DocItem,
    DocList,
    DocRelated,
    DocTable,
    DocText,
    DocumentationSection,
)

_MARKUP = re.compile(r"<[^>]+>")
# The fewest characters a line is counted with (a narrow column).
_MIN_LINE: Final = 12.0
# Fixed heights, in lines: a sub-heading, a closed Show/Hide group, a diagram.
HEADING_LINES: Final = 2.2
CLOSED_GROUP_LINES: Final = 2.0
DIAGRAM_LINES: Final = 18.0
# 0.8.x (unreleased, part X): a code block's label bar and margins, and how much wider a line
# of its monospaced text is than a line of the guide's text (characters a line holds).
CODE_FRAME_LINES: Final = 2.4
CODE_CHAR_WIDTH: Final = 1.25
# A closed card's frame around its title and summary.
CARD_FRAME_LINES: Final = 1.4


def text_length(markup: str) -> int:
    """The characters a reader sees (markup and entities resolved)."""

    return len(html.unescape(_MARKUP.sub("", markup)))


def text_lines(markup: str, chars_per_line: float) -> float:
    """The wrapped lines of one paragraph."""

    return float(max(1, math.ceil(text_length(markup) / max(_MIN_LINE, chars_per_line))))


def _item_lines(item: DocItem, chars_per_line: float, depth: int) -> float:
    own = text_lines(item.text, chars_per_line - 4 * (depth + 1)) + 0.35
    return own + sum(_item_lines(child, chars_per_line, depth + 1) for child in item.children)


def block_lines(block: DocBlock, chars_per_line: float) -> float:
    """About how many lines ``block`` takes at ``chars_per_line`` (a closed group: its button)."""

    if isinstance(block, DocHeading):
        return HEADING_LINES
    if isinstance(block, DocText):
        return text_lines(block.text, chars_per_line) + 0.6
    if isinstance(block, DocList):
        return 0.4 + sum(_item_lines(item, chars_per_line, 0) for item in block.items)
    if isinstance(block, DocTable):
        # A row's cells share the table's width, the longer ones taking more of it: about the
        # row's characters over a line, never fewer lines than its longest cell at full width.
        rows = sum(
            max(
                sum(text_length(cell) for cell in row) / max(_MIN_LINE, chars_per_line - 4),
                max(text_lines(cell, chars_per_line) for cell in row),
            )
            + 0.6
            for row in block.rows
        )
        caption = text_lines(block.caption, chars_per_line) if block.caption else 0.0
        return 2.0 + rows + caption
    if isinstance(block, DocCallout):
        # 0.8.62: its margins and a 16 px glyph column (24 px with its gap; 38 before).
        return 2.4 + text_lines(block.text, chars_per_line - 4)
    if isinstance(block, DocCode):
        return code_lines(block.text, chars_per_line)
    if isinstance(block, DocDiagram):
        # Figures stop growing on a wide page. The caption and viewer action share a row.
        return max(8, DIAGRAM_LINES * min(chars_per_line, 90) / 70) + max(
            2, text_lines(block.caption, min(chars_per_line, 90) - 15)
        )
    if isinstance(block, DocCollapsible):
        if block.style == "card":
            # Its title and summary, beside the chevron.
            inner = chars_per_line - 6
            summary = text_lines(block.summary, inner) if block.summary else 0.0
            return CARD_FRAME_LINES + text_lines(block.title, inner) + summary
        return CLOSED_GROUP_LINES
    if isinstance(block, DocRelated):
        group_lines = [
            1.5 + 3.1 * len(links)
            for title, links in block.groups
            if not block.settings_links or title != "Settings"
        ]
        if block.words:
            group_lines.append(3.4)
        if chars_per_line >= 75:
            group_lines = [
                max(group_lines[index : index + 2]) for index in range(0, len(group_lines), 2)
            ]
        if block.settings_links:
            count = len(block.settings_links)
            shown = count if count <= 5 else 4
            cards = sum(len(links) for title, links in block.groups if title == "Settings")
            rows = math.ceil(shown / 2) if chars_per_line >= 100 else shown
            group_lines.append(4.0 + 2.1 * rows + 3.1 * cards + (2.0 if shown < count else 0))
        return 5.0 + sum(group_lines)
    # What is left: a row of Settings chips (DocSettingsLinks).
    per_row = max(1, int(chars_per_line // 30))
    return 1.6 + 1.8 * math.ceil(len(block.links) / per_row)


def reflow_lines(
    sections: tuple[DocumentationSection, ...],
    pieces: tuple[tuple[DocBlock, ...], ...],
    prose_chars: int,
    full_chars: int,
) -> dict[tuple[int, int], tuple[int, float]]:
    """Plan the guide's line breaks from its model and the two target reading measures."""

    result: dict[tuple[int, int], tuple[int, float]] = {}
    for index, (section, blocks) in enumerate(zip(sections, pieces, strict=True)):
        result[index, -1] = (prose_chars, frame_lines(section, prose_chars))
        for position, block in enumerate(blocks):
            chars = full_chars if isinstance(block, DocTable | DocCode) else prose_chars
            result[index, position] = (chars, block_lines(block, chars))
    return result


def code_lines(text: str, chars_per_line: float) -> float:
    """A code block: its label bar, and each line of its text wrapped at the narrower
    monospaced line."""

    per_line = max(_MIN_LINE, (chars_per_line - 4) / CODE_CHAR_WIDTH)
    wrapped = sum(max(1, math.ceil(len(line) / per_line)) for line in text.splitlines() or [""])
    return CODE_FRAME_LINES + wrapped


def frame_lines(section: DocumentationSection, chars_per_line: float) -> float:
    """A section's frame: its title row, summary and paragraphs."""

    return (
        3.4
        + text_lines(section.summary, chars_per_line)
        + sum(text_lines(detail, chars_per_line) + 0.5 for detail in section.details)
    )


def paragraph_lines(markup: str, chars_per_line: float) -> float:
    """One paragraph of a Show/Hide group (Settings in detail), with the space after it."""

    return text_lines(markup, chars_per_line) + 0.7


@dataclass(slots=True)
class LineScale:
    """Pixels per estimated line, learnt from what is built (starts at ``initial``)."""

    initial: float
    lines: float = 0.0
    pixels: float = 0.0

    def observe(self, lines: float, pixels: float) -> None:
        if lines > 0 and pixels > 0:
            self.lines += lines
            self.pixels += pixels

    def reset(self) -> None:
        self.lines = 0.0
        self.pixels = 0.0

    @property
    def per_line(self) -> float:
        if self.lines <= 0:
            return self.initial
        # Never far from the font's own line: one odd part cannot swing every placeholder.
        return min(self.initial * 4, max(self.initial / 4, self.pixels / self.lines))

    def to_pixels(self, lines: float) -> int:
        return max(0, round(lines * self.per_line))


__all__ = [
    "CARD_FRAME_LINES",
    "CLOSED_GROUP_LINES",
    "CODE_CHAR_WIDTH",
    "CODE_FRAME_LINES",
    "DIAGRAM_LINES",
    "HEADING_LINES",
    "LineScale",
    "block_lines",
    "code_lines",
    "frame_lines",
    "paragraph_lines",
    "reflow_lines",
    "text_length",
    "text_lines",
]
