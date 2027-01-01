"""What a tool's list becomes after a write, without checking the whole library again (0.9.9).

One Apply changes at most a few hundred files, and a check can read every file of a library. So
the page reads again only the rows that a write or an Undo touched (an adapter's ``recheck``), or
marks them from what the write reported, and keeps the rest of its list. ``ui/tool_run.py`` says
when; here is only the arithmetic, without a widget or a service.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace

from beatneat.messages import Catalog, using_catalog
from beatneat.ui import messages_tools_tags as words
from beatneat.ui import review_messages as labels
from beatneat.ui.system_error_words import plain_words
from beatneat.ui.tool_list_facts import ListFacts
from beatneat.ui.tool_model import ApplyOutcome, PreviewOutcome, ToolFilter, ToolRow
from beatneat.ui.write_confirmation import ChangeRow


@dataclass(frozen=True, slots=True)
class Written:
    """The rows one write takes, as they were listed before it."""

    rows: tuple[ToolRow, ...]
    # The whole list before the write (an Undo puts its rows back where they were), and the
    # check that made it.
    listed: tuple[ToolRow, ...] = ()
    check: int = 0

    @property
    def keys(self) -> tuple[str, ...]:
        return tuple(row.key for row in self.rows)


@dataclass(frozen=True, slots=True)
class CheckedAgain:
    """The rows of a write as they are now (None: that check did not end)."""

    rows: tuple[ToolRow, ...] | None
    # The list with them in their places, made beside the window's thread (None: not made).
    again: ListedAgain | None = None


@dataclass(frozen=True, slots=True)
class ListedAgain:
    """The list ``before`` a write with the rows of that write as they are ``now`` (None: done)."""

    before: tuple[ToolRow, ...]
    now: Mapping[str, ToolRow | None]
    facts: ListFacts
    # The rows that the write (or the Undo) changed.
    changed: tuple[str, ...]
    returned: tuple[ToolRow, ...]
    seen: Mapping[str, ToolRow]
    found_change: int
    unread_change: int
    unsolved_change: int


def after_a_write(note: str) -> str:
    """What the check read, without its "Nothing was written.": that was true of the check, and
    beside the result of a write it would deny the write. A note without a translation has the
    English sentence in every language."""

    with using_catalog(Catalog("en")):
        english = words.RELEASE_IDS_NOTHING_WRITTEN()
    for sentence in (words.RELEASE_IDS_NOTHING_WRITTEN(), english):
        note = note.replace(f" {sentence}", "").removeprefix(sentence)
    return note.strip()


def finished(written: Written, outcome: ApplyOutcome) -> frozenset[str]:
    """The rows this write certainly finished: those it names, else all of them when it changed
    at least as many as it was given and reports no problem."""

    keys = written.keys
    if outcome.written is not None:
        return frozenset(keys).intersection(outcome.written)
    if outcome.problems or outcome.paused or outcome.count < len(keys):
        return frozenset()
    return frozenset(keys)


def undo_rows(plan: PreviewOutcome | None, outcome: ApplyOutcome) -> tuple[ChangeRow, ...]:
    """What the question before an Undo lists: the confirmed changes, turned round. Nothing when
    the write did not finish all of them (the page can't say which), or when it isn't known. A
    line without a name is no file's or item's own change (a merge in Plex), and Undo leaves it."""

    if (
        plan is None
        or plan.spec is None
        or outcome.paused
        or outcome.problems
        or outcome.count < max(1, plan.count)
    ):
        return ()
    return tuple(
        ChangeRow(row.track, row.field, row.after or None, row.before or labels.TOOL_PAGE_BACK())
        for row in plan.spec.rows
        if row.track
    )


def unsure(row: ToolRow, reason: str) -> ToolRow:
    """A row that a write may have changed: it is left out, and counts as not checked, until it is
    checked again."""

    return replace(
        row, selectable=False, needs_choice=False, change=None, left_out=reason, unread=True
    )


def left_after(written: Written, outcome: ApplyOutcome) -> dict[str, ToolRow | None]:
    """What a write leaves of its rows, as far as its result says: a finished one goes, one that
    it never got to stays as it is, and any other waits for a check."""

    done = finished(written, outcome)
    untouched = frozenset(outcome.not_reached)
    return {
        row.key: None
        if row.key in done
        else row
        if row.key in untouched
        else unsure(row, labels.TOOL_PAGE_UNSURE())
        for row in written.rows
    }


def changed_by(
    written: Written, outcome: ApplyOutcome, now: Mapping[str, ToolRow | None]
) -> tuple[str, ...]:
    """The rows a write changed: those it names and those that are gone ``now``. When neither is
    known, as many as it counted."""

    done = finished(written, outcome).union(key for key, row in now.items() if row is None)
    if done or outcome.written is not None:
        return tuple(key for key in written.keys if key in done)
    known = {*outcome.not_reached, *outcome.left_out}
    return tuple(key for key in written.keys if key not in known)[: max(0, outcome.count)]


def same_proposal(
    old: ToolRow | None,
    new: ToolRow,
    proposal: Callable[[ToolRow], object] | None = None,
) -> bool:
    """Whether a tick on ``old`` still means ``new``.

    The cells are not enough: a group can hold another file and look the same. So the whole
    proposal has to be equal: the row's ``payload``, or what the tool's ``proposal(row)`` answers
    (a payload can hold more, such as the time of the check). None: nothing to compare, so the
    tick is not carried on."""

    if old is None:
        return False
    if old is new:
        return True
    if (old.needs_choice, old.change, old.cells) != (new.needs_choice, new.change, new.cells):
        return False
    before, after = (
        (old.payload, new.payload) if proposal is None else (proposal(old), proposal(new))
    )
    return before is not None and after is not None and bool(before == after)


def not_as_seen(
    rows: Iterable[ToolRow],
    seen: Mapping[str, ToolRow],
    proposal: Callable[[ToolRow], object] | None,
) -> Iterator[tuple[str, bool]]:
    """The keys of those ``rows`` that can be ticked and are not what the person saw, and
    whether each is new."""

    for now in rows:
        if now.selectable and not same_proposal(old := seen.get(now.key), now, proposal):
            yield now.key, old is None


def why_unticked(row: ToolRow, outcome: ApplyOutcome, *, read: bool, done: bool, same: bool) -> str:
    """Why a row that a write took came back without its tick (``read``: it was read again)."""

    if reason := outcome.left_out.get(row.key):
        return plain_words(str(reason))
    if not read:
        return labels.TOOL_PAGE_MAY_BE_DONE()
    if done:
        return labels.TOOL_PAGE_STILL_OPEN()
    return labels.TOOL_PAGE_NOT_INCLUDED() if same else labels.TOOL_PAGE_NOT_CONFIRMED()


def merged(
    rows: Sequence[ToolRow],
    again: Mapping[str, ToolRow | None],
    written: Written,
    *,
    same_check: bool,
) -> tuple[ToolRow, ...]:
    """``rows`` with the rows of ``again`` in their place (None: the row is done and goes).

    A row that comes back after an Undo stands where it was, when the list is still of the same
    check; any other row that was not listed stands at the end."""

    listed = {row.key: row for row in rows}
    back = [key for key, row in again.items() if row is not None and key not in listed]
    order: Iterable[str] = listed
    if back and same_check:
        before = [row.key for row in written.listed]
        known = set(before)
        order = (*before, *(key for key in listed if key not in known))
    result: list[ToolRow] = []
    placed: set[str] = set()
    for key in order:
        row = again[key] if key in again else listed.get(key)
        placed.add(key)
        if row is not None:
            result.append(row)
    result.extend(row for key in back if key not in placed and (row := again[key]) is not None)
    return tuple(result)


def chip_changes(
    filters: Sequence[ToolFilter], before: Sequence[ToolRow], after: Sequence[ToolRow]
) -> dict[tuple[str, str], int]:
    """How the number in each chip changes when ``before`` becomes ``after``."""

    changes = {}
    for spec in filters:
        if spec.kind != "chips":
            continue
        for _words, choice in spec.choices:
            value = str(choice)

            def held(rows: Sequence[ToolRow], spec: ToolFilter = spec, value: str = value) -> int:
                if not value or spec.match is None:
                    return len(rows)
                return sum(bool(spec.match(row, value)) for row in rows)

            changes[spec.key, value] = held(after) - held(before)
    return changes


__all__ = [
    "CheckedAgain",
    "ListedAgain",
    "Written",
    "changed_by",
    "chip_changes",
    "finished",
    "left_after",
    "merged",
    "not_as_seen",
    "same_proposal",
    "unsure",
    "why_unticked",
]
