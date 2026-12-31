"""Documentation diagrams: one definition, a Mermaid block on GitHub and an SVG in the app.

GitHub renders Mermaid; the app's full guide cannot (``ui/documentation_rendering`` draws packaged
SVG through ``QSvgRenderer``). Each diagram below is defined once, as nodes on a grid and the edges
between them, and this script writes it twice:

* the Mermaid block between ``<!-- diagram:NAME:begin ... -->`` and ``<!-- diagram:NAME:end -->``
  in every Markdown page that shows it;
* ``src/beatneat/assets/docs/NAME.svg``, drawn here (no Mermaid renderer is needed) in the
  Midnight values of the design tokens the app maps to Daylight
  (``documentation_rendering.DIAGRAM_TOKENS``), in IBM Plex Sans, with a ``<title>`` and a
  ``<desc>``. A full-guide section shows it with ``DocDiagram(NAME, title, description)``.

``python scripts/docs_diagrams.py --write`` rewrites both; ``--check`` exits 1 when either is
stale; without an option it lists the diagrams. The output depends only on this file and the
tokens, so it is deterministic.
"""

from __future__ import annotations

import argparse
import html
import math
import sys
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Literal

ROOT = Path(__file__).resolve().parents[1]
SVG_DIRECTORY = ROOT / "src" / "beatneat" / "assets" / "docs"
sys.path.insert(0, str(ROOT / "src"))

Tone = Literal["accent", "ok", "danger", "write", "neutral"]
Shape = Literal["box", "decision", "start", "end"]
Route = Literal["auto", "h", "v", "above", "below", "right"]

TEXT_FONT = "IBM Plex Sans"
TITLE_FONT = "Barlow"
WIDTH = 960.0
MARGIN = 24.0
HEADER = 76.0
TITLE_SIZE = 13.5
DETAIL_SIZE = 11.5
LABEL_SIZE = 11.0


@dataclass(frozen=True)
class Node:
    """One box (or a start/end point) at a grid cell."""

    key: str
    title: str
    detail: str = ""
    column: int = 0
    row: int = 0
    tone: Tone = "neutral"
    shape: Shape = "box"


@dataclass(frozen=True)
class Edge:
    """An arrow from one node to another; ``route`` picks the path's first direction."""

    source: str
    target: str
    label: str = ""
    dashed: bool = False
    route: Route = "auto"
    # Moves the path sideways (pixels), so two edges between the same boxes run in parallel.
    shift: float = 0.0
    # Where the label sits beside its segment: "auto" is above a horizontal one and right of a
    # vertical one.
    label_side: Literal["auto", "left", "right", "above", "below"] = "auto"


@dataclass(frozen=True)
class Diagram:
    name: str
    title: str
    subtitle: str
    description: str
    kind: Literal["flowchart", "state"]
    direction: Literal["LR", "TD"]
    nodes: tuple[Node, ...]
    edges: tuple[Edge, ...]
    # The Markdown pages (relative to the repository) that show the Mermaid block.
    pages: tuple[str, ...] = field(default=())
    column_gap: float = 44.0
    row_gap: float = 58.0


DIAGRAMS: tuple[Diagram, ...] = (
    Diagram(
        name="review-states",
        title="From proposal to applied",
        subtitle="Approve records a decision. Apply writes. Undo restores the original.",
        description=(
            "A proposal (Ready) is approved with A, which freezes its values and writes nothing; "
            "U undoes the decision. By default, Apply and Approve and apply now show one "
            "confirmation that lists every change with problems first, then a verified write "
            "(backup, staged copy, verification, promotion). The track is then Applied, listed in "
            "Activity, where Undo restores it with either backup setting. Keep as is leaves "
            "the track Unresolved with its current tags."
        ),
        kind="flowchart",
        direction="LR",
        nodes=(
            Node("P", "Proposal", "Ready: waiting for your decision", 0, 1, "accent"),
            Node("A", "Approved", "Values frozen; nothing written yet", 0, 0, "accent"),
            Node("C", "Confirm by default", "Problems first, then changes", 1, 1, "neutral"),
            Node("W", "Verified write", "Backup, stage, verify, promote", 2, 1, "write"),
            Node("D", "Applied", "Listed in Activity", 3, 1, "ok"),
            Node("R", "Restored", "Original file", 3, 2, "neutral"),
            Node("U", "Unresolved", "Current tags kept", 0, 2, "neutral"),
        ),
        edges=(
            Edge("P", "A", "Approve (A)", shift=-30, label_side="left"),
            Edge("A", "P", "Undo the decision (U)", shift=30),
            Edge("P", "C", "Approve and apply now"),
            Edge("A", "C", "Apply bar (Ctrl+Enter)"),
            Edge("C", "W"),
            Edge("W", "D"),
            Edge("D", "R", "Undo in Activity"),
            Edge("P", "U", "Keep as is"),
        ),
        pages=("docs/user-guide/review-and-apply.md",),
        column_gap=76.0,
        row_gap=64.0,
    ),
    Diagram(
        name="duplicate-decision",
        title="Which copies leave, and how they come back",
        subtitle="Comparing reads only; nothing leaves until you confirm, and nothing is deleted.",
        description=(
            "Compare copies reads the library and changes nothing. Files are grouped only with "
            "proof that they hold one recording: an identical file or audio, a matching "
            "fingerprint, or the same reviewed recording. Without proof, or for another version "
            "or two positions of one album, they are kept apart. Each group keeps the best copy "
            "of each format class (audio quality, then the location priority, folder fit, "
            "reviewed tags, standard name and shorter path), or the copy you choose. The preview "
            "shows which copy stays and why; if you confirm, the other copies go to the Recycle "
            "Bin or the recovery folder, never deleted, and their playlist entries, ratings "
            "and plays move to the kept copy. Undo restores the copies and takes the carries back."
        ),
        kind="flowchart",
        direction="LR",
        nodes=(
            Node("A", "Compare copies", "Reads the library; changes nothing", 0, 0, "neutral"),
            Node(
                "B",
                "Proof of one recording?",
                "Identical file or audio, a matching fingerprint, the same reviewed recording",
                1,
                0,
                "accent",
                "decision",
            ),
            Node(
                "N",
                "Kept apart",
                "No proof, another version, or two positions of one album",
                1,
                1,
                "neutral",
            ),
            Node(
                "K",
                "Keep the best copy",
                "Per format class: audio quality, then location, folder fit, tags, name, path; "
                "or the copy you choose",
                2,
                0,
                "accent",
            ),
            Node("P", "Preview", "Which copy stays, and why", 3, 0, "neutral"),
            Node(
                "C",
                "You confirm?",
                "One confirmation lists every copy that leaves",
                3,
                1,
                "accent",
                "decision",
            ),
            Node("X", "Nothing changes", "Every copy stays where it is", 2, 1, "neutral"),
            Node(
                "R",
                "Remove the other copies",
                "Recycle Bin or the recovery folder, never deleted; playlists, ratings and plays "
                "move to the kept copy",
                3,
                2,
                "danger",
            ),
            Node("Z", "Undo", "Restores the copies and takes the carries back", 2, 2, "ok"),
        ),
        edges=(
            Edge("A", "B"),
            Edge("B", "K", "yes"),
            Edge("B", "N", "no"),
            Edge("K", "P"),
            Edge("P", "C"),
            Edge("C", "X", "no"),
            Edge("C", "R", "yes"),
            Edge("R", "Z", "Undo"),
        ),
        pages=("docs/user-guide/duplicates.md",),
        column_gap=56.0,
        row_gap=52.0,
    ),
    Diagram(
        name="undo-recovery",
        title="Backups, Undo and recovery",
        subtitle="File Undo depends on the backup BeatNeat keeps.",
        description=(
            "Every write (an Apply, Full Auto, a cover, a repair or a rename) first copies the "
            "original and verifies the copy, then records each step in the journal; Activity "
            "lists the change. Under Full file backup, the default, the backup is kept, and Undo "
            "in Activity checks that the file is still the one written, asks you to confirm and "
            "restores it, itself a verified, journaled write that marks the change Undone. Under "
            "Database history only, ordinary writes release the backup and the journal "
            "still records what changed, but the file cannot be undone. A write a crash "
            "interrupted is completed at the next start only when its bytes prove it finished; "
            "anything else waits in Recovery attention with its backup untouched."
        ),
        kind="flowchart",
        direction="LR",
        nodes=(
            Node("W", "A write", "Apply, Full Auto, a cover, a repair, a rename", 0, 0, "write"),
            Node("B", "Verified backup", "The original copied and checked first", 1, 0, "accent"),
            Node(
                "J",
                "Journal",
                "Every step recorded; Activity lists the change",
                2,
                0,
                "accent",
            ),
            Node(
                "S",
                "Keep the backup?",
                "Settings > Backups and recovery",
                3,
                0,
                "accent",
                "decision",
            ),
            Node(
                "F",
                "Backup kept",
                "Full file backup (default) or required by the write",
                4,
                0,
                "ok",
            ),
            Node(
                "H",
                "Backup released",
                "Database history only. Activity keeps the record, and an Apply its old tags for "
                "Undo.",
                3,
                1,
                "neutral",
            ),
            Node(
                "U",
                "Undo in Activity",
                "Checks the file is still the one written",
                4,
                1,
                "accent",
            ),
            Node("R", "Restored", "A verified, journaled write; marked Undone", 4, 2, "ok"),
            Node(
                "C",
                "Interrupted by a crash",
                "Completed at the next start only if its bytes prove it; else Recovery attention",
                0,
                1,
                "danger",
            ),
        ),
        edges=(
            Edge("W", "B"),
            Edge("B", "J"),
            Edge("J", "S"),
            Edge("S", "F"),
            Edge("S", "H", "history only"),
            Edge("F", "U", "Undo"),
            Edge("U", "R", "you confirm"),
            Edge("W", "C", "a crash", dashed=True),
        ),
        pages=("docs/user-guide/activity-undo-and-recovery.md", "docs/data-safety.md"),
        column_gap=40.0,
        row_gap=52.0,
    ),
    Diagram(
        name="writer-lease",
        title="One writer at a time",
        subtitle="The desktop and the background server share one database; one of them writes.",
        description=(
            "At start the window can write when nothing else holds the writer lease, and opens "
            "read-only when a server or another window holds it. From read-only, Take over "
            "writing drains the server; Stop, or a server that cannot be drained, returns to "
            "read-only. Once the server has exited, or the holder stopped and you make your next "
            "change, startup recovery runs and the window can write. A window that writes beside "
            "a read-only background server can hand writing to it and becomes read-only (when the "
            "server does not take writing in time, the window keeps it). When the window closes, "
            "a server takes over about 20 seconds later."
        ),
        kind="state",
        direction="LR",
        nodes=(
            Node("Start", "", "", 0, 1, "neutral", "start"),
            Node("Writable", "Writable", "This window writes", 1, 0, "ok"),
            Node("ReadOnly", "Read-only", "Another process holds the lease", 1, 2, "neutral"),
            Node("Recovering", "Recovering", "Startup recovery runs", 2, 1, "accent"),
            Node("TakingOver", "Taking over", "Draining the server", 3, 2, "accent"),
            Node("End", "", "", 3, 0, "neutral", "end"),
        ),
        edges=(
            Edge("Start", "Writable", "nothing else holds the lease", route="v"),
            Edge("Start", "ReadOnly", "a server or another window holds it", route="v"),
            Edge("ReadOnly", "TakingOver", "Take over writing…"),
            Edge(
                "TakingOver",
                "ReadOnly",
                "Stop, or the server cannot be drained",
                route="below",
                label_side="below",
            ),
            Edge("TakingOver", "Recovering", "the server has exited", route="v"),
            Edge("ReadOnly", "Recovering", "holder stopped, then your next change", route="v"),
            Edge("Recovering", "Writable", "startup recovery finished", route="v", shift=30),
            Edge("Writable", "End", "window closed (a server takes over about 20 s later)"),
            # 0.8.59: a window that writes hands writing to a read-only automation server.
            Edge(
                "Writable",
                "ReadOnly",
                "Hand writing to the server…",
                shift=-34,
                label_side="left",
            ),
        ),
        pages=("docs/user-guide/automation-server.md",),
        column_gap=70.0,
        row_gap=58.0,
    ),
)


# ---- Mermaid ------------------------------------------------------------------------------------


def _mermaid_text(text: str) -> str:
    return text.replace('"', "#quot;")


def mermaid(diagram: Diagram) -> str:
    lines: list[str] = []
    if diagram.kind == "state":
        lines.append("stateDiagram-v2")
        for node in diagram.nodes:
            if node.shape == "box" and node.title != node.key:
                lines.append(f'  state "{_mermaid_text(node.title)}" as {node.key}')
        names = {
            node.key: "[*]" if node.shape in ("start", "end") else node.key
            for node in diagram.nodes
        }
        for edge in diagram.edges:
            label = f": {edge.label}" if edge.label else ""
            lines.append(f"  {names[edge.source]} --> {names[edge.target]}{label}")
        return "\n".join(lines)
    lines.append(f"flowchart {diagram.direction}")
    for node in diagram.nodes:
        text = _mermaid_text(node.title + (f"<br/>{node.detail}" if node.detail else ""))
        if node.shape == "decision":
            lines.append(f'  {node.key}{{"{text}"}}')
        else:
            lines.append(f'  {node.key}["{text}"]')
    for edge in diagram.edges:
        arrow = "-.->" if edge.dashed else "-->"
        label = f'|"{_mermaid_text(edge.label)}"|' if edge.label else ""
        lines.append(f"  {edge.source} {arrow}{label} {edge.target}")
    return "\n".join(lines)


def begin_marker(name: str) -> str:
    return f"<!-- diagram:{name}:begin (generated by scripts/docs_diagrams.py) -->"


def end_marker(name: str) -> str:
    return f"<!-- diagram:{name}:end -->"


def markdown_block(diagram: Diagram) -> str:
    return (
        f"{begin_marker(diagram.name)}\n\n```mermaid\n{mermaid(diagram)}\n```\n\n"
        f"{end_marker(diagram.name)}"
    )


def page_path(page: str, name: str) -> Path:
    """The page that shows a diagram: ``page`` itself, or, when ``page`` was split into pages of
    its own (``docs/user-guide.md`` → ``docs/user-guide/``, see ``scripts/docs_split.py``), the
    page of that folder that holds the diagram's markers."""

    path = ROOT / page
    if path.is_file() and begin_marker(name) in path.read_text(encoding="utf-8"):
        return path
    folder = path.with_suffix("")
    if folder.is_dir():
        for candidate in sorted(folder.rglob("*.md")):
            if begin_marker(name) in candidate.read_text(encoding="utf-8"):
                return candidate
    return path


def updated_page(text: str, diagram: Diagram, page: str) -> str:
    begin, end = begin_marker(diagram.name), end_marker(diagram.name)
    if begin not in text or end not in text:
        raise SystemExit(f"{page} has no markers for the {diagram.name} diagram.")
    start = text.index(begin)
    stop = text.index(end, start) + len(end)
    return text[:start] + markdown_block(diagram) + text[stop:]


# ---- SVG ----------------------------------------------------------------------------------------


def _tokens() -> dict[str, str]:
    from beatneat.ui.theme import THEME_TOKENS

    return THEME_TOKENS["midnight"]


TONE_TOKEN: dict[Tone, str] = {
    "accent": "accent",
    "ok": "ok",
    "danger": "danger",
    "write": "write_text",
    "neutral": "muted",
}


def _wrap(text: str, width: float, size: float, bold: bool = False) -> list[str]:
    """Greedy word wrap at an estimated advance (IBM Plex Sans: about 0.5 em, 0.57 bold)."""

    per_character = size * (0.57 if bold else 0.5)
    limit = max(8, int(width / per_character))
    lines: list[str] = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if len(candidate) <= limit or not current:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _f(value: float) -> str:
    return f"{value:.1f}"


@dataclass
class _Box:
    node: Node
    x: float
    y: float
    width: float
    height: float

    @property
    def cx(self) -> float:
        return self.x + self.width / 2

    @property
    def cy(self) -> float:
        return self.y + self.height / 2

    @property
    def left(self) -> float:
        return self.x

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def top(self) -> float:
        return self.y

    @property
    def bottom(self) -> float:
        return self.y + self.height


def _layout(diagram: Diagram) -> tuple[dict[str, _Box], float, float]:
    """Boxes on the grid: one width for every column, each row as tall as its tallest box."""

    columns = max(node.column for node in diagram.nodes) + 1
    rows = max(node.row for node in diagram.nodes) + 1
    box_width = (WIDTH - 2 * MARGIN - (columns - 1) * diagram.column_gap) / columns
    inner = box_width - 24
    row_heights = [0.0] * rows
    for node in diagram.nodes:
        if node.shape in ("start", "end"):
            row_heights[node.row] = max(row_heights[node.row], 40.0)
            continue
        title_width = inner - (20 if node.shape == "decision" else 0)
        title_lines = len(_wrap(node.title, title_width, TITLE_SIZE, True))
        detail_lines = len(_wrap(node.detail, inner, DETAIL_SIZE)) if node.detail else 0
        height = 16 + title_lines * 17 + detail_lines * 15.5 + 10
        row_heights[node.row] = max(row_heights[node.row], height)
    tops = [HEADER + sum(row_heights[:row]) + row * diagram.row_gap for row in range(rows)]
    boxes: dict[str, _Box] = {}
    for node in diagram.nodes:
        x = MARGIN + node.column * (box_width + diagram.column_gap)
        y = tops[node.row]
        if node.shape in ("start", "end"):
            size = 22.0
            boxes[node.key] = _Box(
                node,
                x + box_width / 2 - size / 2,
                y + row_heights[node.row] / 2 - size / 2,
                size,
                size,
            )
        else:
            boxes[node.key] = _Box(node, x, y, box_width, row_heights[node.row])
    extra = diagram.row_gap if any(edge.route == "below" for edge in diagram.edges) else 0
    height = tops[-1] + row_heights[-1] + extra + MARGIN
    return boxes, box_width, height


def _path(
    source: _Box, target: _Box, route: Route, shift: float, row_gap: float
) -> list[tuple[float, float]]:
    """The arrow's points: straight, one elbow, or around (``above``/``below``)."""

    same_row = abs(source.cy - target.cy) < 1
    same_column = abs(source.cx - target.cx) < 1
    if route == "below":
        drop = max(source.bottom, target.bottom) + row_gap * 0.55
        return [
            (source.cx + shift, source.bottom),
            (source.cx + shift, drop),
            (target.cx + shift, drop),
            (target.cx + shift, target.bottom),
        ]
    if route == "above":
        rise = min(source.top, target.top) - row_gap * 0.45
        return [
            (source.cx + shift, source.top),
            (source.cx + shift, rise),
            (target.cx + shift, rise),
            (target.cx + shift, target.top),
        ]
    if same_row:
        y = source.cy + shift
        if target.cx > source.cx:
            return [(source.right, y), (target.left, y)]
        return [(source.left, y), (target.right, y)]
    if same_column:
        x = source.cx + shift
        if target.cy > source.cy:
            return [(x, source.bottom), (x, target.top)]
        return [(x, source.top), (x, target.bottom)]
    down = target.cy > source.cy
    rightward = target.cx > source.cx
    if route == "v":
        x = source.cx + shift
        y = target.cy + shift
        start = (x, source.bottom if down else source.top)
        return [start, (x, y), (target.left if rightward else target.right, y)]
    # Horizontal first (the default for a diagonal).
    y = source.cy + shift
    x = target.cx + shift
    start = (source.right if rightward else source.left, y)
    return [start, (x, y), (x, target.top if down else target.bottom)]


def _edge_svg(points: list[tuple[float, float]], colour: str, dashed: bool) -> list[str]:
    # Stop the line short of the arrowhead.
    (x1, y1), (x2, y2) = points[-2], points[-1]
    length = math.hypot(x2 - x1, y2 - y1) or 1.0
    ux, uy = (x2 - x1) / length, (y2 - y1) / length
    tip = (x2 - ux * 2, y2 - uy * 2)
    base = (tip[0] - ux * 8, tip[1] - uy * 8)
    line = [*points[:-1], base]
    d = "M" + " L".join(f"{_f(x)} {_f(y)}" for x, y in line)
    dash = ' stroke-dasharray="5 4"' if dashed else ""
    head = (
        f"M{_f(tip[0])} {_f(tip[1])} L{_f(base[0] - uy * 4.2)} {_f(base[1] + ux * 4.2)} "
        f"L{_f(base[0] + uy * 4.2)} {_f(base[1] - ux * 4.2)} Z"
    )
    return [
        f'<path d="{d}" fill="none" stroke="{colour}" stroke-width="1.6" stroke-linecap="round" '
        f'stroke-linejoin="round"{dash}/>',
        f'<path d="{head}" fill="{colour}"/>',
    ]


def _label_svg(
    points: list[tuple[float, float]], edge: Edge, tokens: dict[str, str], room: float
) -> list[str]:
    """The edge's label beside its longest segment: above a horizontal one, right of a vertical
    one (``label_side`` overrides), never across the line."""

    segments = list(pairwise(points))
    (x1, y1), (x2, y2) = max(
        segments, key=lambda s: math.hypot(s[1][0] - s[0][0], s[1][1] - s[0][1])
    )
    vertical = abs(x2 - x1) < 1
    side = edge.label_side
    if side == "auto":
        side = "right" if vertical else "above"
    length = math.hypot(x2 - x1, y2 - y1)
    width = room if vertical else max(length - 16, 70)
    lines = _wrap(edge.label, width, LABEL_SIZE)
    line_height = 13.5
    text_width = max(len(line) for line in lines) * LABEL_SIZE * 0.55
    block = len(lines) * line_height
    mx, my = (x1 + x2) / 2, (y1 + y2) / 2
    if side == "right":
        anchor, x, top = "start", mx + 8, my - block / 2
    elif side == "left":
        anchor, x, top = "end", mx - 8, my - block / 2
    elif side == "below":
        anchor, x, top = "middle", mx, my + 5
    else:
        anchor, x, top = "middle", mx, my - 5 - block
    if anchor == "start":
        rect_x = x - 3
    elif anchor == "end":
        rect_x = x - text_width - 5
    else:
        rect_x = x - text_width / 2 - 4
    parts = [
        f'<rect x="{_f(rect_x)}" y="{_f(top - 1)}" width="{_f(text_width + 8)}" '
        f'height="{_f(block + 2)}" rx="4" fill="{tokens["raised"]}" fill-opacity="0.85"/>'
    ]
    for index, line in enumerate(lines):
        baseline = top + (index + 1) * line_height - 3.5
        parts.append(
            f'<text x="{_f(x)}" y="{_f(baseline)}" font-family="{TEXT_FONT}" '
            f'font-size="{LABEL_SIZE}" text-anchor="{anchor}" fill="{tokens["text2"]}">'
            f"{html.escape(line)}</text>"
        )
    return parts


def svg(diagram: Diagram) -> str:
    tokens = _tokens()
    boxes, box_width, height = _layout(diagram)
    out: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_f(WIDTH)} {_f(height)}" '
        f'width="{_f(WIDTH)}" height="{_f(height)}" role="img">',
        f"<title>{html.escape(diagram.title)}</title>",
        f"<desc>{html.escape(diagram.description)}</desc>",
        f'<rect x="0.5" y="0.5" width="{_f(WIDTH - 1)}" height="{_f(height - 1)}" rx="14" '
        f'fill="{tokens["raised"]}" stroke="{tokens["line"]}" stroke-width="1"/>',
        f'<text x="{_f(MARGIN)}" y="34.0" font-family="{TITLE_FONT}" font-size="16" '
        f'font-weight="600" fill="{tokens["text"]}">{html.escape(diagram.title)}</text>',
        f'<text x="{_f(MARGIN)}" y="56.0" font-family="{TEXT_FONT}" font-size="12" '
        f'fill="{tokens["text2"]}">{html.escape(diagram.subtitle)}</text>',
    ]
    labels: list[str] = []
    room = diagram.column_gap + box_width / 2 - 12
    for edge in diagram.edges:
        source, target = boxes[edge.source], boxes[edge.target]
        points = _path(source, target, edge.route, edge.shift, diagram.row_gap)
        out.extend(_edge_svg(points, tokens["text2"], edge.dashed))
        if edge.label:
            labels.extend(_label_svg(points, edge, tokens, room))
    for box in boxes.values():
        out.extend(_node_svg(box, box_width, tokens))
    out.extend(labels)
    out.append("</svg>")
    return "\n".join(out) + "\n"


def _node_svg(box: _Box, box_width: float, tokens: dict[str, str]) -> list[str]:
    node = box.node
    if node.shape == "start":
        return [f'<circle cx="{_f(box.cx)}" cy="{_f(box.cy)}" r="9" fill="{tokens["text2"]}"/>']
    if node.shape == "end":
        return [
            f'<circle cx="{_f(box.cx)}" cy="{_f(box.cy)}" r="10" fill="none" '
            f'stroke="{tokens["text2"]}" stroke-width="1.6"/>',
            f'<circle cx="{_f(box.cx)}" cy="{_f(box.cy)}" r="5.5" fill="{tokens["text2"]}"/>',
        ]
    colour = tokens[TONE_TOKEN[node.tone]]
    dash = ' stroke-dasharray="6 4"' if node.shape == "decision" else ""
    parts = [
        f'<rect x="{_f(box.x)}" y="{_f(box.y)}" width="{_f(box.width)}" '
        f'height="{_f(box.height)}" rx="10" fill="{colour}" fill-opacity="0.12" '
        f'stroke="{colour}" stroke-width="1.2" stroke-opacity="0.7"{dash}/>'
    ]
    inner = box_width - 24
    y = box.y + 22
    title_x = box.x + 12
    if node.shape == "decision":
        parts.append(
            f'<path d="M{_f(box.x + 19)} {_f(box.y + 10)} L{_f(box.x + 26)} {_f(box.y + 17)} '
            f'L{_f(box.x + 19)} {_f(box.y + 24)} L{_f(box.x + 12)} {_f(box.y + 17)} Z" '
            f'fill="{colour}"/>'
        )
        title_x += 20
    title_width = inner - (20 if node.shape == "decision" else 0)
    for line in _wrap(node.title, title_width, TITLE_SIZE, True):
        parts.append(
            f'<text x="{_f(title_x)}" y="{_f(y)}" font-family="{TEXT_FONT}" '
            f'font-size="{TITLE_SIZE}" font-weight="600" fill="{tokens["text"]}">'
            f"{html.escape(line)}</text>"
        )
        y += 17
    y += 1.5
    for line in _wrap(node.detail, inner, DETAIL_SIZE) if node.detail else []:
        parts.append(
            f'<text x="{_f(box.x + 12)}" y="{_f(y)}" font-family="{TEXT_FONT}" '
            f'font-size="{DETAIL_SIZE}" fill="{tokens["text2"]}">{html.escape(line)}</text>'
        )
        y += 15.5
    return parts


# ---- the command --------------------------------------------------------------------------------


def outputs() -> dict[Path, str]:
    """Every file this script writes, with its current content."""

    files: dict[Path, str] = {}
    pages: dict[Path, str] = {}
    for diagram in DIAGRAMS:
        files[SVG_DIRECTORY / f"{diagram.name}.svg"] = svg(diagram)
        for page in diagram.pages:
            path = page_path(page, diagram.name)
            text = pages.get(path, path.read_text(encoding="utf-8"))
            pages[path] = updated_page(text, diagram, path.relative_to(ROOT).as_posix())
    files.update(pages)
    return files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help="rewrite the SVGs and Mermaid blocks")
    parser.add_argument("--check", action="store_true", help="fail when an output is stale")
    args = parser.parse_args(argv)
    files = outputs()
    if args.check:
        stale = [
            path.relative_to(ROOT).as_posix()
            for path, content in files.items()
            if not path.is_file() or path.read_text(encoding="utf-8") != content
        ]
        if stale:
            print(
                "Stale documentation diagrams: run scripts/docs_diagrams.py --write",
                *stale,
                sep="\n  ",
            )
            return 1
        print(f"{len(DIAGRAMS)} diagrams current.")
        return 0
    if args.write:
        for path, content in files.items():
            path.write_text(content, encoding="utf-8", newline="\n")
        print(f"Wrote {len(files)} files for {len(DIAGRAMS)} diagrams.")
        return 0
    for diagram in DIAGRAMS:
        print(f"{diagram.name}: {diagram.title} -> {', '.join(diagram.pages)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
