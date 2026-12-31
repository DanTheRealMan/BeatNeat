"""What a tool gives the shared tool pages: its rows, results, filters, actions and adapter.

0.9.9: moved out of ``tool_run.py`` (which still offers every name), so that the shared parts
(``tool_shell.py`` and its neighbors) can use them without importing the page. The members an
adapter may declare are described in ``tool_run.py``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from beatneat.messages import viewing_draft
from beatneat.ui import review_messages as labels
from beatneat.ui.navigation_history import Place
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.service_task import Progress
from beatneat.ui.write_confirmation import WriteConfirmationSpec


@dataclass(frozen=True, slots=True)
class Change:
    """0.9.9: a value now and after the change, for a cell or the detail pane. "" is an empty
    value; ``after`` None means that the value is removed. ``whole``: the hover text, where the
    two are only the ends of paths (0.9.10)."""

    now: str
    after: str | None
    whole: str = ""

    def text(self) -> str:
        """The change in one line, as the cell sorts, copies and explains it."""

        return labels.TOOL_PAGE_CHANGE(now=self.shown_now(), after=self.shown_after())

    def spoken(self) -> str:
        return labels.TOOL_PAGE_CHANGE_SPOKEN(now=self.shown_now(), after=self.shown_after())

    def shown_now(self) -> str:
        return self.now or labels.TOOL_PAGE_EMPTY_VALUE()

    def shown_after(self) -> str:
        if self.after is None:
            return labels.TOOL_PAGE_REMOVED_VALUE()
        return self.after or labels.TOOL_PAGE_EMPTY_VALUE()


@dataclass(frozen=True, slots=True)
class Why:
    """0.9.9: what the detail pane says of one result, in plain words.

    ``title`` and ``path`` name it, ``changes`` are its values now and after, ``text`` says why,
    ``facts`` are (name, value) pairs, ``note`` is a hint about what comes next, and
    ``technical`` holds the (name, value) pairs that stay folded: IDs, raw tag names. ``steps``
    (0.9.10) are buttons that lead on: check another name, open another tool."""

    title: str
    path: str = ""
    text: str = ""
    changes: tuple[tuple[str, Change], ...] = ()
    facts: tuple[tuple[str, str], ...] = ()
    note: str = ""
    technical: tuple[tuple[str, str], ...] = ()
    steps: tuple[NextStep, ...] = ()
    comparison_name: str = ""
    comparison: tuple[tuple[str, tuple[str, ...]], ...] = ()


@dataclass(frozen=True, slots=True)
class NextStep:
    """0.9.9: where a finished write leads: a button that opens another tool (its key) or, with
    ``place``, a view of the window (``review_place("approved")``).

    0.9.10: ``files`` opens ``tool`` for these files, and ``check`` fills the filters of this page
    and checks again."""

    text: str
    tool: str = ""
    place: Place | None = None
    files: tuple[str, ...] = field(default=(), repr=False)
    check: Mapping[str, Any] | None = None
    filters: Mapping[str, Any] | None = None


def review_place(
    state: Literal["decide", "approved", "applied", "skipped"], *, paths: tuple[str, ...] = ()
) -> Place:
    """Review's proposals with that state chosen, as its own state buttons show them."""

    return Place(int(Workspace.REVIEW), "0", (("state", state), ("paths", paths)))


# Presentation only. Filtering, selection, support output and commands use the original row.
RowText = tuple[tuple[str, ...], str, str]


@dataclass(frozen=True, slots=True)
class ToolRow:
    """One result of an audit: what it would change and why."""

    key: str
    cells: tuple[str, ...]
    why: str
    needs_choice: bool = False
    selectable: bool = True
    # 0.9.8: the row starts unchecked although nothing waits for a choice (a tool that previews
    # the one row the person picks: "needs your choice" would be said of every row).
    starts_unchecked: bool = False
    tooltip: str = ""
    # Other values the user can choose for this row ("change"); empty when none.
    choices: tuple[str, ...] = ()
    payload: Any = field(default=None, compare=False)
    display_text: Callable[[ToolRow], RowText] | None = field(
        default=None, compare=False, repr=False
    )
    # 0.9.9: what the cell of ``ToolAdapter.change_column`` shows (now, then after).
    change: Change | None = None
    # 0.9.9: why this result is not part of the change ("changed on disk since the check"): the
    # row is dimmed and its change cell shows "Left out" with this reason. Set ``selectable``
    # False too.
    left_out: str = ""
    # 0.9.9: the check got no answer for this item (``unread``), or it is not right and this tool
    # can't put it right (``unsolved``). Set ``selectable`` False too, and say why in
    # ``left_out``. The page counts such rows and can list only them.
    unread: bool = False
    unsolved: bool = False
    # 0.9.10: the answer about something the person named that has nothing to change: it is
    # "right" (its change cell gets a green check mark, with the cell's own words), there is no
    # such thing ("absent"), or its cells say what else is true of it ("other"). Such a row has no
    # tick box. Set ``selectable`` False too.
    answer: Literal["", "right", "absent", "other"] = ""

    def text_for_display(self) -> RowText:
        if self.display_text is not None and viewing_draft():
            return self.display_text(self)
        return self.cells, self.why, self.tooltip


@dataclass(frozen=True, slots=True)
class AuditOutcome:
    """What an audit found."""

    rows: tuple[ToolRow, ...]
    headline: str
    read_note: str
    found: int
    more_available: bool = False
    # 0.8.20: the audit ended early (Pause or Cancel): what it read so far, the
    # first item it did not read (where a Continue goes on) and how many items it reads in all.
    cancelled: bool = False
    next_offset: int | None = None
    read: int = 0
    total: int = 0
    # 0.8.36: what the audit sums up, for the Results tab (counts by class or status, sources
    # that could not be read).
    lines: tuple[str, ...] = ()
    # A previous journaled write that this tool can still undo.
    recent_undo: ApplyOutcome | None = None
    # 0.8.61: why the audit stopped when nobody asked it to (a provider that did not
    # answer); the page shows it beside Stopped.
    stop_reason: str = ""
    # The badge and support record keep the original result. Only the page renders this pair.
    display_summary: Callable[[], tuple[str, str]] | None = field(
        default=None, compare=False, repr=False
    )
    # 0.9.9: how many results each chip holds ({chip value: count}), from the service: listed or
    # not, of everything this call read. Without it a complete result is counted here; an
    # incomplete one shows no numbers. A check that goes on after a stop adds its own numbers;
    # what Load more brings replaces them, because a page always counts the whole result.
    counts: Mapping[str, int] = field(default_factory=dict, compare=False)
    # 0.9.9: ``counts`` is for the whole result although this check went on after a stop (a
    # service that counts everything each time): the numbers are replaced, never added.
    counts_whole: bool = False
    # 0.9.9: how many items of the checked scope got no answer: they could not be reached or read,
    # failed at the scan, or a rule left them out. ``read`` and ``total`` count them too.
    unread: int = 0
    # 0.9.9: how many were checked, are not right, and can't be put right on this page. ``found``
    # does not count them. With any of either the page never says "Nothing found". The numbers of
    # a check that goes on after a stop are added like ``counts``.
    unsolved: int = 0
    # The same by reason: {reason: count}, with the reasons of ``tool_left_open`` or the adapter's
    # own (``reason_words``). Each number above is at least the sum of its reasons.
    unread_reasons: Mapping[str, int] = field(default_factory=dict, compare=False)
    unsolved_reasons: Mapping[str, int] = field(default_factory=dict, compare=False)
    # 0.9.10: the person named what was checked (typed names, chosen files), and ``rows`` holds an
    # answer for each. The page then starts with all of them (``ToolFilter.named``) and says how
    # they came out (the adapter's ``answers_text``). ``names``: how many names were typed.
    named: bool = False
    names: int = 0
    # A link to one result selects its row without ticking it for a write.
    focus_key: str = ""

    def __post_init__(self) -> None:
        if (named := sum(self.unread_reasons.values())) > self.unread:
            object.__setattr__(self, "unread", named)
        if (named := sum(self.unsolved_reasons.values())) > self.unsolved:
            object.__setattr__(self, "unsolved", named)


@dataclass(frozen=True, slots=True)
class PreviewOutcome:
    """A planned write: its one confirmation, or why nothing can be written."""

    spec: WriteConfirmationSpec | None
    count: int
    message: str
    context: Any = field(default=None, compare=False)
    lines: tuple[str, ...] = ()
    # Only the two cache/scan requests below can run without a question.
    refresh_operation: str = ""
    # 0.9.9: the keys of the rows this plan changes, when it left ticked ones out: the question
    # then counts only these as hidden by a filter. None: all the ticked rows.
    planned: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class ApplyOutcome:
    """What a write did, and the operation its Undo takes."""

    message: str
    undo_operation_id: str | None
    count: int = 0
    problems: tuple[str, ...] = ()
    # 0.8.36: what the write did file by file (renamed, failed, merged), for the Results tab.
    lines: tuple[str, ...] = ()
    # 0.8.37: what the adapter's Undo confirmation names (the copies a removal took away).
    context: Any = field(default=None, compare=False)
    paused: bool = False
    # 0.9.9: the tool to go to next ("Open Duplicate albums").
    next_step: NextStep | None = None
    # 0.9.9: the keys of the rows this write finished. The page then knows which rows are done
    # without a check. None: all of them when ``count`` is at least that many and there is no
    # problem, else none of them for certain.
    written: tuple[str, ...] | None = None
    # 0.9.9: why a row was left out, refused, failed or not confirmed: {row key: a sentence}. Such
    # a row comes back without its tick (named here or not), and the page shows this reason.
    left_out: Mapping[str, str] = field(default_factory=dict, compare=False)
    # 0.9.9: the rows a cancelled or paused write never got to. Only they may keep their tick,
    # and only while their whole proposal is the same (``tool_recheck.same_proposal``).
    not_reached: tuple[str, ...] = ()
    # File paths in the receipt, independent of the table's row keys.
    result_files: tuple[str, ...] = ()
    cancelled: bool = False
    # A lookup changed the evidence for the whole list.
    reaudit: bool = False
    # Exact destinations of moves confirmed by receipts, keyed by original path.
    destinations: Mapping[str, str] = field(default_factory=dict, compare=False)


@dataclass(frozen=True, slots=True)
class ToolFilter:
    """A filter on the page's filter row (0.8.36): a text box or a choice.

    The audit reads it (an adapter with ``takes_query``), so a change applies at the next audit
    (Enter in a text box audits); a ``live`` filter narrows the listed rows at once instead
    (``match(row, value)``).

    0.9.9, on a redesigned page: ``chips`` are live and stand above the results with the number
    in each; ``cards`` choose what is checked and start with none chosen, their ``notes`` say
    what each covers. Everything that is not live stands in the Scope part.

    0.9.10: ``named`` is the value of the chip that holds every answer. It is there, and chosen,
    when the person named what was checked (``AuditOutcome.named``); ``match`` never sees it.
    ``skips_empty``: a check that leaves the chosen chip empty ends on the first one that holds
    something, for a tool that is always asked about one name."""

    key: str
    label: str
    kind: Literal["text", "choice", "chips", "cards"] = "text"
    placeholder: str = ""
    tooltip: str = ""
    # A choice's (words, value) pairs; the first is the default.
    choices: tuple[tuple[str, Any], ...] = ()
    live: bool = False
    match: Callable[[ToolRow, str], bool] | None = field(default=None, compare=False)
    # A saved device can be named exactly like one of the built-in commands.
    choices_are_data: bool = False
    # 0.9.9: a text box that holds a folder has a button that opens the folder dialog.
    browse: Literal["", "folder"] = ""
    # 0.9.9: what each choice means, in the order of ``choices`` (a card's note, a chip's tip).
    notes: tuple[str, ...] = ()
    named: str = ""
    skips_empty: bool = False
    # A chip for choices still waiting. Ticking a row settles it without hiding the tick.
    waiting: str = ""

    def __post_init__(self) -> None:
        if self.kind == "chips":
            object.__setattr__(self, "live", True)


@dataclass(frozen=True, slots=True)
class ToolOption:
    """A check box on the page (0.8.36) that the audit or the preview reads."""

    key: str
    label: str
    tooltip: str
    default: bool = False
    # 0.9.9: only the plan and the write read it. A change of any other option after a check
    # makes the results out of date (unless the adapter's ``adjust_rows`` lists them anew).
    apply_only: bool = False


@dataclass(frozen=True, slots=True)
class ToolAction:
    """One entry of a tool's More menu (0.8.36): it reads, or saves a decision; it never writes
    a file (writes go through Preview and Apply…). 0.8.37: a write action (``writes``) plans a
    tool's second kind of change and writes it only after the structured confirmation."""

    key: str
    label: str
    tooltip: str
    # The progress line while it runs.
    progress_text: str = "Reading…"
    # It acts on the selected row (else on the tool).
    needs_row: bool = False
    # Whether it applies to that row (None: to every row).
    applies: Callable[[ToolRow], bool] | None = field(default=None, compare=False)
    # 0.8.37 (6A stage 2): a write action ("write", or "remove" for a move to the Recycle Bin):
    # ``run_action`` returns a PreviewOutcome, the page asks its confirmation, ``apply_action``
    # writes. Drawn in write-text (danger for a removal).
    # A "change" also confirms and runs protected, but only updates a library.
    writes: Literal["", "write", "remove", "change"] = ""
    # It acts on the checked rows it applies to (else on the selected row or the tool).
    on_checked: bool = False
    # An explicit action on all visible results, independent of the primary write choices.
    on_listed: bool = False
    # 0.9.8: it only reads (a list, a journal, an export to a file the person chooses; no
    # decision is saved): it runs on the page's read service, also in a read-only window. Any
    # other action needs writing, and in a read-only window its click asks to switch to writing.
    reads_only: bool = False
    # A secondary action can count something different from the primary write.
    progress_unit: str = ""

    def __post_init__(self) -> None:
        if self.reads_only and self.writes:
            # 0.9.8: an action that writes never runs on the read service.
            raise ValueError(f"The {self.key} action cannot both write and only read.")


@dataclass(frozen=True, slots=True)
class ActionOutcome:
    """What an action (or an Undo) did: the message, lines for the Results tab, and whether
    the rows changed (the page audits again)."""

    message: str
    lines: tuple[str, ...] = ()
    reaudit: bool = False
    keep_undo: bool = False
    # 0.9.9: only the rows the action was given changed: with the adapter's ``recheck`` they are
    # read again, without it everything is.
    recheck: bool = False
    result_files: tuple[str, ...] = ()


class ToolAdapter(Protocol):
    """One tool's part of the five steps: its words and its service calls.

    The optional members (0.8.36) are described in the module: ``filters``, ``options``,
    ``actions``, ``run_action``, ``free_choice``, ``has_details`` / ``details_text``,
    ``adjust_rows``, ``pages``, ``takes_query``, ``resumable`` and ``has_full_tool``; 0.8.37:
    ``apply_action``, ``apply_kind``, ``apply_text``, ``undo_text`` and ``row_paths``.
    Picture tools supply ``build_picture_panel(page)``."""

    key: str
    name: str
    description: str
    help_topic: str
    columns: tuple[str, ...]
    why_column: str
    noun: str
    # The audit stops early when asked (its operation takes ``is_cancelled``).
    cancellable: bool

    def audit(
        self, service: Any, progress: Progress, is_cancelled: Callable[[], bool]
    ) -> AuditOutcome: ...

    def preview(self, service: Any, rows: Sequence[ToolRow]) -> PreviewOutcome: ...

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome: ...

    def undo(self, service: Any, operation_id: str) -> str | ActionOutcome: ...

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec: ...

    def choose(self, service: Any, row: ToolRow, value: str) -> str: ...


def tool_writes(tool: object) -> bool:
    """Whether a tool (an adapter, or a ``ToolEntry``) declares that it writes; the default."""

    return bool(getattr(tool, "writes", True))


def starts_checked(row: ToolRow) -> bool:
    return not (row.needs_choice or row.starts_unchecked)


__all__ = [
    "ActionOutcome",
    "ApplyOutcome",
    "AuditOutcome",
    "Change",
    "NextStep",
    "Place",
    "PreviewOutcome",
    "RowText",
    "ToolAction",
    "ToolAdapter",
    "ToolFilter",
    "ToolOption",
    "ToolRow",
    "Why",
    "review_place",
    "starts_checked",
    "tool_writes",
]
