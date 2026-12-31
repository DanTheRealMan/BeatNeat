"""What the shared tool page counts of a list of results (0.9.10).

A list can hold every song of a Library. The page asks the same of it at each click: which results
a chip lets through, how many there are, which of them can be ticked and which are. All of that but
the ticks follows from the rows alone, and rows never change (a check, a recheck or an order makes
a new tuple). So a worker answers it once, before the page gets the list, and the answers hold as
long as the page holds these very rows. Nothing here can be out of date, and nothing touches a
widget. Without a worker's answers (a short list, a choice kept in the page) the page finds the
same ones itself at the first question.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from itertools import compress, filterfalse
from operator import attrgetter
from typing import Any, Final

from beatneat.application.gui_yield import pause_for_gui
from beatneat.ui import review_messages as labels
from beatneat.ui.tool_model import ToolFilter, ToolRow, starts_checked

type UndoKind = Callable[[ToolRow], str | None]

# No Python step for each row where one of these is enough.
_KEY: Final = attrgetter("key")
_CHOICES: Final = attrgetter("choices")
_SELECTABLE: Final = attrgetter("selectable")
_WAITS: Final = attrgetter("needs_choice")
_UNTICKED: Final = attrgetter("needs_choice", "starts_unchecked")
_OPEN: Final = attrgetter("unread", "unsolved")
# Up to so many single ticks are looked up in a list; for more it is read again.
_FEW: Final = 8
# So many rows at a time, then the window gets its turn.
_STEP: Final = 2_000


def starts_ticked(row: ToolRow, kind: UndoKind | None) -> bool:
    """Whether a result starts ticked. A change that Undo takes back only in part
    (``undo_kind(row)`` is "some_undo") is ticked by the person, never for them."""

    return row.selectable and starts_checked(row) and (kind is None or kind(row) != "some_undo")


class Ticks(dict[str, bool]):
    """What the person ticked (True) or took the tick from (False), by the result's key. Every
    other result is as it starts. ``single`` names the keys set one by one since the last change
    of many (``sweeps`` counts those), so a list that knew its ticks looks at these only."""

    def __init__(self) -> None:
        super().__init__()
        self.sweeps = 0
        self.single: list[str] = []

    def _swept(self) -> None:
        self.sweeps += 1
        self.single = []

    def __setitem__(self, key: str, ticked: bool) -> None:
        super().__setitem__(key, ticked)
        self.single.append(key)

    def __delitem__(self, key: str) -> None:
        super().__delitem__(key)
        self._swept()

    def __ior__(self, other: Any) -> Any:  # type: ignore[misc]
        self._swept()
        return super().__ior__(other)

    def update(self, *args: Any, **more: bool) -> None:
        self._swept()
        super().update(*args, **more)

    def pop(self, *args: Any) -> Any:
        self._swept()
        return super().pop(*args)

    def popitem(self) -> tuple[str, bool]:
        self._swept()
        return super().popitem()

    def setdefault(self, key: str, ticked: bool = False) -> bool:
        self._swept()
        return super().setdefault(key, ticked)

    def clear(self) -> None:
        self._swept()
        super().clear()


class Listed:
    """Some results in their order, and what the page asks of them."""

    def __init__(self, rows: Iterable[ToolRow], kind: UndoKind | None = None) -> None:
        self.rows = tuple(rows)
        self._kind = kind
        self._read = 0
        self._able: list[ToolRow] = []
        self._keys: list[str] = []
        self._starts: list[bool] = []
        self._kinds: set[str | None] = set()
        self._waiting = self._open = 0
        self._choices = False
        # The ticks that ``_on`` was made of: their sweeps, and how many single ones it has.
        self._made_of: tuple[Ticks | None, int, int] = (None, 0, 0)
        self._on: list[bool] = []
        self._ticked: list[ToolRow] = []

    def _read_on(self, step: int) -> None:
        part = self.rows[self._read : self._read + step]
        able = list(filter(_SELECTABLE, part))
        self._able += able
        self._keys += map(_KEY, able)
        if self._kind is None:
            self._starts += [not (waits or unticked) for waits, unticked in map(_UNTICKED, able)]
        else:
            self._starts += [starts_ticked(row, self._kind) for row in able]
            self._kinds.update(map(self._kind, able))
        self._waiting += sum(map(_WAITS, part))
        self._open += sum([unread or unsolved for unread, unsolved in map(_OPEN, part)])
        self._choices = self._choices or any(map(_CHOICES, part))
        self._read += step

    def steps(self) -> Iterator[None]:
        while self._read < len(self.rows):
            self._read_on(_STEP)
            yield

    def _whole(self) -> None:
        if self._read < len(self.rows):
            self._read_on(len(self.rows))

    @property
    def able(self) -> Sequence[ToolRow]:
        """Those that can be ticked."""

        self._whole()
        return self._able

    @property
    def keys(self) -> Sequence[str]:
        """The keys of ``able``."""

        self._whole()
        return self._keys

    @property
    def undo_kinds(self) -> set[str | None]:
        """What the tool's own ``undo_kind`` says of ``able``."""

        self._whole()
        return self._kinds

    @property
    def waiting(self) -> int:
        """How many wait for the person's decision."""

        self._whole()
        return self._waiting

    @property
    def left_open(self) -> int:
        """How many are left open: not read, or not right and without a repair here."""

        self._whole()
        return self._open

    def answers(self) -> tuple[str, ...]:
        """How many of the things that the person named are right, and how many aren't there
        ("1 is right", "1 not found"); 0.9.10."""

        given = [row.answer for row in self.rows]
        right, absent = given.count("right"), given.count("absent")
        return (
            *((labels.TOOL_ANSWERS_N_RIGHT(n=right),) if right else ()),
            *((labels.TOOL_ANSWERS_N_ABSENT(n=absent),) if absent else ()),
        )

    @property
    def with_choices(self) -> bool:
        self._whole()
        return self._choices

    def without_waiting(self) -> Sequence[ToolRow]:
        """Those of ``able`` that need no decision."""

        return list(filterfalse(_WAITS, self.able)) if self.waiting else self.able

    def ticked(self, ticks: Ticks) -> list[ToolRow]:
        """Those that are ticked: as the person left them, or as they start."""

        known, sweeps, seen = self._made_of
        since = ticks.single[seen:]
        if known is not ticks or sweeps != ticks.sweeps or len(since) > _FEW:
            self._found(ticks, self._as_kept(ticks))
        elif since:
            for key in set(since):
                self._set(key, ticks[key])
            self._found(ticks, self._on)
        return list(self._ticked)

    def tick(self, ticks: Ticks, wanted: Collection[str]) -> None:
        """Tick those of ``wanted`` and no others of this list."""

        if wanted is self.keys:
            on = [True] * len(self._keys)
        elif not wanted:
            on = [False] * len(self._keys)
        else:
            on = list(map(set(wanted).__contains__, self._keys))
        ticks.update(zip(self._keys, on, strict=True))
        self._found(ticks, on)

    def _as_kept(self, ticks: Ticks) -> list[bool]:
        self._whole()
        if not ticks:
            return self._starts.copy()
        kept = map(ticks.get, self._keys)
        return [
            start if tick is None else tick for tick, start in zip(kept, self._starts, strict=True)
        ]

    def _set(self, key: str, ticked: bool) -> None:
        at = -1
        while True:  # a key can stand here twice, or not at all
            try:
                at = self._keys.index(key, at + 1)
            except ValueError:
                return
            self._on[at] = ticked

    def _found(self, ticks: Ticks, on: list[bool]) -> None:
        self._on, self._ticked = on, list(compress(self._able, on))
        self._made_of = (ticks, ticks.sweeps, len(ticks.single))


class ListFacts:
    """One list of results with its chips and the tool's own ``undo_kind``."""

    def __init__(
        self,
        rows: tuple[ToolRow, ...],
        filters: Iterable[ToolFilter] = (),
        kind: UndoKind | None = None,
    ) -> None:
        self.rows = rows
        self.whole = Listed(rows, kind)
        self._kind = kind
        self._chips = {spec.key: spec for spec in filters if spec.kind == "chips"}
        self._parts: dict[tuple[str, str], Listed] = {}
        self._left_open: Listed | None = None

    def through(self, asked: Sequence[tuple[ToolFilter, str]]) -> Listed:
        """The results that every filter in ``asked`` lets through with its value."""

        listed = self.whole
        # A chip's own answer is kept. What somebody types narrows it.
        for spec, value in sorted(asked, key=lambda one: one[0].key not in self._chips):
            if spec.match is None or not value or value == spec.named:
                continue
            if listed is self.whole and spec.key in self._chips:
                listed = self._part(spec, value)
            else:
                listed = Listed([row for row in listed.rows if spec.match(row, value)], self._kind)
        return listed

    def _part(self, spec: ToolFilter, value: str) -> Listed:
        if (part := self._parts.get((spec.key, value))) is None:
            match = spec.match
            if match is None:
                raise ValueError("A cached filter requires a matcher.")
            part = Listed([row for row in self.rows if match(row, value)], self._kind)
            self._parts[spec.key, value] = part
        return part

    def held(self, spec: ToolFilter, value: str) -> int:
        """How many results a chip lets through."""

        return len(self.through(((spec, value),)).rows)

    @property
    def chips(self) -> dict[tuple[str, str], int]:
        """How many results each chip lets through, by its filter and value."""

        return {
            (spec.key, str(choice)): self.held(spec, str(choice))
            for spec in self._chips.values()
            for _words, choice in spec.choices
        }

    @property
    def left_open(self) -> Listed:
        """The results that are left open."""

        if self._left_open is None:
            rows = [row for row in self.rows if row.unread or row.unsolved]
            self._left_open = Listed(rows, self._kind)
        return self._left_open

    def steps(self) -> Iterator[None]:
        """Answer everything beforehand, a little in each step."""

        yield from self.whole.steps()
        for spec in self._chips.values():
            for _words, choice in spec.choices:
                match, value = spec.match, str(choice)
                if match is None or value in {"", spec.named} or (spec.key, value) in self._parts:
                    continue
                found: list[ToolRow] = []
                for first in range(0, len(self.rows), _STEP):
                    part = self.rows[first : first + _STEP]
                    found += [row for row in part if match(row, value)]
                    yield
                listed = Listed(found, self._kind)
                yield from listed.steps()
                self._parts[spec.key, value] = listed
        if self.whole.left_open:
            yield from self.left_open.steps()
        else:
            self._left_open = Listed((), self._kind)

    def prepare(self) -> ListFacts:
        """All ``steps`` at once, on a worker. The window has its turn in between."""

        for _step in self.steps():
            pause_for_gui()
        return self


def facts_of(rows: tuple[ToolRow, ...], adapter: object) -> ListFacts:
    """The list as the page of ``adapter`` asks for it."""

    kind = getattr(adapter, "undo_kind", None)
    return ListFacts(rows, getattr(adapter, "filters", ()), kind if callable(kind) else None)


__all__ = ["ListFacts", "Listed", "Ticks", "facts_of", "starts_ticked"]
