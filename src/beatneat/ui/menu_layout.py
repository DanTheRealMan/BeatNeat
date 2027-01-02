"""The sizes of the main menu and where its rows stand (0.9.13).

The menu has two forms. The wide one names every page beside its icon; the narrow one has the
name below the icon. Both show one box for each group of pages. The last box (Settings and
Documentation) stands at the bottom, and the spare room lies above it.

Every size is given at Medium text and grows and shrinks with the Text size. Nothing here needs
a window: ``ui/main_menu.py`` paints from these numbers.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final, Literal

# The saved choices of the setting "Main menu" (config.py, ``main_menu_form``).
MenuChoice = Literal["fit_window", "wide", "narrow"]

# The text the sizes were drawn for (the Medium size of the list's own words, in points).
MEDIUM_POINTS: Final = 10.0
# Beside the wide menu a page keeps at least this width; a smaller window gets the narrow form.
PAGE_WIDTH: Final = 996
# The window must be this much wider again before the names come back, so dragging its edge
# across the limit does not make the menu flicker.
RETURN_ROOM: Final = 24


@dataclass(frozen=True, slots=True)
class MenuSizes:
    """The measures of one form, in pixels."""

    narrow: bool
    scale: float
    # The whole menu with its line at the right.
    width: int
    # From the menu's edge to a box, above the first box, and between two boxes.
    side: int
    top: int
    gap: int
    least_gap: int
    # From a box's outer edge to its rows (with its 1 px line), and between two of its rows.
    box: int
    between: int
    row: int
    # Inside a row: from its edge to the icon, and from the icon to the name.
    cell: int
    icon: int
    icon_gap: int
    row_radius: int
    box_radius: int
    # The height of a number's badge, the job ring, and how far right of the row's edge the
    # narrow form's marks start.
    badge: int
    ring: int
    mark_left: int
    # Below the boxes: the space around the button, and the button.
    foot: int
    button: int

    @classmethod
    def of(cls, points: float, *, narrow: bool) -> MenuSizes:
        """The sizes for a list whose words are ``points`` high."""

        scale = max(0.5, points / MEDIUM_POINTS)

        def px(value: float) -> int:
            return max(1, round(value * scale))

        if narrow:
            return cls(
                narrow=True,
                scale=scale,
                width=px(76),
                side=px(5),
                top=px(8),
                gap=px(8),
                least_gap=px(4),
                box=1 + px(2),
                between=0,
                row=px(46),
                cell=0,
                icon=px(22),
                icon_gap=px(2),
                row_radius=px(7),
                box_radius=px(10),
                badge=px(16),
                ring=px(14),
                mark_left=px(29),
                foot=px(1),
                button=px(36),
            )
        return cls(
            narrow=False,
            scale=scale,
            width=px(204),
            side=px(10),
            top=px(10),
            gap=px(10),
            least_gap=px(4),
            box=1 + px(3),
            between=1,
            row=px(36),
            cell=px(9),
            icon=px(24),
            icon_gap=px(10),
            row_radius=px(7),
            box_radius=px(10),
            badge=px(20),
            ring=px(16),
            mark_left=0,
            foot=px(3),
            button=px(36),
        )


@dataclass(frozen=True, slots=True)
class RowPlan:
    """How much room each row has above and below it, by the row's number."""

    above: dict[int, int] = field(default_factory=dict)
    below: dict[int, int] = field(default_factory=dict)
    # The rows of each box, in order.
    boxes: tuple[tuple[int, ...], ...] = ()
    # The least height that shows every row (the gaps at their smallest).
    least: int = 0


def plan_rows(boxes: Sequence[Sequence[int]], sizes: MenuSizes, height: int) -> RowPlan:
    """Place the rows of ``boxes`` in ``height`` pixels.

    With room to spare the gaps are whole and the last box stands at the bottom. With less the
    gaps shrink first; below ``RowPlan.least`` the list scrolls."""

    shown = tuple(tuple(box) for box in boxes if box)
    if not shown:
        return RowPlan()
    rows = sum(map(len, shown))
    solid = (
        sizes.top
        + rows * sizes.row
        + (rows - len(shown)) * sizes.between
        + len(shown) * 2 * sizes.box
    )
    gaps = len(shown) - 1
    spare = max(0, height - solid)
    gap = min(sizes.gap, max(sizes.least_gap, spare // gaps)) if gaps else 0
    stretch = max(0, spare - gap * gaps) if gaps else 0
    above: dict[int, int] = {}
    below: dict[int, int] = {}
    for number, box in enumerate(shown):
        last = number == len(shown) - 1
        lead = sizes.top if number == 0 else gap + (stretch if last else 0)
        for place, row in enumerate(box):
            above[row] = lead + sizes.box if place == 0 else sizes.between
            below[row] = sizes.box if place == len(box) - 1 else 0
    return RowPlan(above, below, shown, solid + gaps * sizes.least_gap)


def narrow_wanted(
    choice: str, window: int, wide_menu: int, *, narrow_now: bool | None = None
) -> bool:
    """Whether the menu is narrow: the saved choice, or what a window of this width needs.

    ``narrow_now`` is the form on the screen (``None`` before the first one)."""

    if choice == "wide":
        return False
    if choice == "narrow":
        return True
    limit = wide_menu + PAGE_WIDTH + (RETURN_ROOM if narrow_now else 0)
    return window < limit


def choice_for(narrow: bool, *, fitting: bool) -> MenuChoice:
    """The choice the menu's button saves: back to following the window when the wanted form is
    the one the window gives (``fitting``), else that form for good."""

    if narrow == fitting:
        return "fit_window"
    return "narrow" if narrow else "wide"


__all__ = [
    "MEDIUM_POINTS",
    "PAGE_WIDTH",
    "RETURN_ROOM",
    "MenuChoice",
    "MenuSizes",
    "RowPlan",
    "choice_for",
    "narrow_wanted",
    "plan_rows",
]
