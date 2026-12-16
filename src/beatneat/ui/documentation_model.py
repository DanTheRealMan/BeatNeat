"""Declarative content model for the in-application Documentation workspace.

Sections keep their original plain ``details`` paragraphs and may add structured ``blocks``:
headings, rich paragraphs, bulleted or numbered lists with indentation, tables, callouts,
theme-aware SVG diagrams and charts, and links that open an exact Settings tab and control.

Rich text uses the Qt rich-text subset (``<b>``, ``<i>``, ``<code>``, ``<br>``) plus three
application link forms that the workspace resolves itself:

* ``settings:<tab>`` or ``settings:<tab>/<controlObjectName>`` opens Settings on that tab and
  focuses the named control;
* ``doc:<section-id>`` scrolls to another documentation section or sub-heading anchor;
* ``{icon:<name>}`` inserts a packaged icon inline (16 px; prefer an unboxed ``kind-*`` or
  ``settings-*`` icon, as the left menu's icons carry a box).
"""

from __future__ import annotations

import html
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from beatneat.ui.settings_layout import GROUPS_BY_KEY, PLACEMENTS, placement

# The keys of the forms that build the Settings rows, in their former tab order. They match
# ``SettingsTabFactories`` field names; a setting's reference and a documentation link name one.
# The workspace shows the rows in 14 categories instead (``ui/settings_layout.py``), so a link
# displays the group that shows its control (``link_group_label``).
SETTINGS_TAB_KEYS: tuple[str, ...] = (
    "library",
    "fingerprinting",
    "providers",
    "naming",
    "artwork",
    "integrations",
    "safety",
    "appearance_diagnostics",
)

CalloutTone = Literal["info", "safety", "warning", "tip"]
# 0.8.x (unreleased, part X): "toggle" is a Show/Hide button over the paragraphs; "card" a
# framed disclosure row with the title and a summary line, opened in place.
CollapsibleStyle = Literal["toggle", "card"]

# Each setting control's Settings group, registered by documentation_business_logic once its
# references exist, so a link names the group that shows the control.
_CONTROL_GROUPS: dict[str, str] = {}


def register_control_groups(groups: Mapping[str, str]) -> None:
    """Record the Settings group of each setting control (object name → group key)."""

    _CONTROL_GROUPS.update(groups)


def link_group_label(tab: str, control: str = "") -> str:
    """The label of the Settings group that shows ``control``: its setting's group, the group of
    the row that holds it, else the group the form of ``tab`` mostly feeds."""

    group = _CONTROL_GROUPS.get(control) if control else None
    if group is None and control:
        row = PLACEMENTS.get(f"@{control}")
        group = row.group if row is not None else None
    if group is None:
        group = tab if tab in GROUPS_BY_KEY else placement("", tab).group
    return GROUPS_BY_KEY[group].label


@dataclass(frozen=True, slots=True)
class SettingsLink:
    """One deep link into Settings: a tab and, optionally, the control to focus."""

    tab: str
    control: str = ""
    label: str = ""

    def __post_init__(self) -> None:
        if self.tab not in SETTINGS_TAB_KEYS and self.tab not in GROUPS_BY_KEY:
            raise ValueError(f"Unknown Settings tab key: {self.tab}")

    @property
    def href(self) -> str:
        return f"settings:{self.tab}/{self.control}" if self.control else f"settings:{self.tab}"

    @property
    def display(self) -> str:
        """ "Albums and releases → Duet": the group that shows the control, then the label."""

        group = link_group_label(self.tab, self.control)
        return f"{group} → {self.label}" if self.label else group


@dataclass(frozen=True, slots=True)
class DocHeading:
    """A sub-heading inside a section; an ``anchor`` makes it reachable from contents."""

    text: str
    icon_name: str | None = None
    anchor: str | None = None


@dataclass(frozen=True, slots=True)
class DocText:
    """One rich-text paragraph; an ``anchor`` (0.8.37, part LE) lets a link open the guide at
    it: Settings in detail gives each setting's paragraph its own (``setting_anchor``), inside
    its group's Show/Hide block."""

    text: str
    anchor: str | None = None


@dataclass(frozen=True, slots=True)
class DocItem:
    """One list entry with optional indented children."""

    text: str
    children: tuple[DocItem, ...] = ()


@dataclass(frozen=True, slots=True)
class DocList:
    """A bulleted (or numbered) list; nested children render indented."""

    items: tuple[DocItem, ...]
    ordered: bool = False


@dataclass(frozen=True, slots=True)
class DocTable:
    """A compact reference table; cells accept the same rich text as paragraphs."""

    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    caption: str = ""
    stretch: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        width = len(self.headers)
        if any(len(row) != width for row in self.rows):
            raise ValueError("Every documentation table row must match its header width.")
        if self.stretch and len(self.stretch) != width:
            raise ValueError("Documentation table stretch must match its header width.")


@dataclass(frozen=True, slots=True)
class DocCallout:
    """A highlighted note: info, safety guarantee, warning, or tuning tip.

    ``icon_name`` (0.8.x, unreleased) replaces the tone's own icon with another one. 0.8.62: a
    callout shows a small unboxed glyph from the compact action vocabulary (``action_icons``),
    so ``icon_name`` names one of its keys (``research``, ``history``); a name it does not draw
    shows the tone's glyph.
    """

    tone: CalloutTone
    title: str
    text: str
    icon_name: str | None = None


@dataclass(frozen=True, slots=True)
class DocCode:
    """A command, a script or a configuration file, shown exactly as it is to be typed or
    copied (0.8.x, unreleased, part X): IBM Plex Mono on a subtle surface, wrapping inside the
    reading width, with a Copy action that puts ``text`` on the clipboard unchanged.

    ``text`` is plain text (no markup); ``language_label`` names what it is ("PowerShell",
    "JSON", a file name).
    """

    text: str
    language_label: str = ""

    def __post_init__(self) -> None:
        if not self.text.strip():
            raise ValueError("A documentation code block needs its text.")


@dataclass(frozen=True, slots=True)
class DocDiagram:
    """A figure in ``assets/docs``. Use an SVG stem or a PNG filename."""

    asset: str
    title: str
    description: str

    @property
    def caption(self) -> str:
        sentence, separator, _rest = self.description.partition(". ")
        return f"{sentence}." if separator else sentence or self.title


_DIAGRAM_DIRECTORY = Path(__file__).resolve().parents[1] / "assets" / "docs"


def packaged_diagram(asset: str) -> DocDiagram:
    """A diagram whose title and description are its packaged SVG's ``<title>`` and ``<desc>``
    (0.8.36, part DOC): the diagrams ``scripts/docs_diagrams.py`` writes have one source for the
    Mermaid on GitHub, the SVG and these words (which the Help search reads)."""

    source = (_DIAGRAM_DIRECTORY / f"{asset}.svg").read_text(encoding="utf-8")
    title = re.search(r"<title>(.*?)</title>", source, flags=re.DOTALL)
    description = re.search(r"<desc>(.*?)</desc>", source, flags=re.DOTALL)
    if title is None or description is None:
        raise ValueError(f"The {asset} diagram has no title or description.")
    return DocDiagram(asset, html.unescape(title.group(1)), html.unescape(description.group(1)))


@dataclass(frozen=True, slots=True)
class DocSettingsLinks:
    """A row of Settings deep-link chips."""

    links: tuple[SettingsLink, ...]
    title: str = "Related settings"


# What a Show/Hide group may hold (0.8.x, unreleased: more than paragraphs).
CollapsibleBlock = DocText | DocList | DocTable | DocCallout | DocCode


@dataclass(frozen=True, slots=True)
class DocCollapsible:
    """Blocks shown on demand behind a Show/Hide button (0.7.71: Settings in detail).

    The blocks are built the first time the group is expanded, so a long reference costs
    nothing until a reader opens it; opening the anchor of the heading just before the group
    expands it.

    0.8.x (unreleased, part X): a group holds paragraphs, lists, callouts, tables and code
    blocks, and ``style="card"`` shows it as a framed row with its title and ``summary`` (an
    example's prompt, a recipe's purpose) that opens in place.
    """

    title: str
    blocks: tuple[CollapsibleBlock, ...]
    summary: str = ""
    style: CollapsibleStyle = "toggle"


@dataclass(frozen=True, slots=True)
class RelatedSection:
    section_id: str
    title: str
    icon_name: str
    summary: str


@dataclass(frozen=True, slots=True)
class DocRelated:
    """The links at the end of a guide section, in reading and tab order."""

    section_id: str
    groups: tuple[tuple[str, tuple[RelatedSection, ...]], ...]
    words: tuple[tuple[str, str], ...]
    previous: RelatedSection | None
    following: RelatedSection | None
    settings_links: tuple[SettingsLink, ...] = ()


DocBlock = (
    DocHeading
    | DocText
    | DocList
    | DocTable
    | DocCallout
    | DocCode
    | DocDiagram
    | DocSettingsLinks
    | DocCollapsible
    | DocRelated
)


@dataclass(frozen=True, slots=True)
class DocumentationSection:
    section_id: str
    title: str
    icon_name: str
    summary: str
    details: tuple[str, ...]
    workspace_row: int | None = None
    action_label: str | None = None
    blocks: tuple[DocBlock, ...] = ()
    settings_links: tuple[SettingsLink, ...] = ()
    # When set, the heading action opens Settings on this tab instead of ``workspace_row``.
    action_settings_tab: str | None = None

    def __post_init__(self) -> None:
        if (
            self.action_settings_tab is not None
            and self.action_settings_tab not in SETTINGS_TAB_KEYS
            and self.action_settings_tab not in GROUPS_BY_KEY
        ):
            raise ValueError(f"Unknown Settings tab key: {self.action_settings_tab}")


def bullets(*entries: str | tuple[str, tuple[str, ...]]) -> DocList:
    """Build a bulleted list; ``(text, (child, ...))`` entries become indented sub-bullets."""

    items: list[DocItem] = []
    for entry in entries:
        if isinstance(entry, tuple):
            text, children = entry
            items.append(DocItem(text, tuple(DocItem(child) for child in children)))
        else:
            items.append(DocItem(entry))
    return DocList(tuple(items))


def steps(*entries: str | tuple[str, tuple[str, ...]]) -> DocList:
    """Build a numbered list with optional indented sub-bullets."""

    return DocList(bullets(*entries).items, ordered=True)


def setting(tab: str, control: str, label: str, *, show_tab: bool = True) -> str:
    """Return an inline rich-text link that opens Settings on ``tab`` and focuses ``control``."""

    link = SettingsLink(tab, control, label)
    return f'<a href="{link.href}">{link.display if show_tab else label}</a>'


SETTINGS_DETAILS_PREFIX = "settings-details/"


def setting_anchor(group: str, field: str) -> str:
    """The guide anchor of one setting's paragraph in Settings in detail (0.8.37, part LE):
    ``settings-details/<group>/<field>``, below its group's heading ``settings-details/<group>``.
    """

    return f"{SETTINGS_DETAILS_PREFIX}{group}/{field}"
