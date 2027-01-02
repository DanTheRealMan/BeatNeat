"""The redesigned look of the shared tool page (0.9.9): a ``ToolShell`` the page's tool fills.

``ToolRunPage`` keeps the work: the checks, the plan, the one confirmation, the write, Undo and
every write check. This view keeps the look. The page shows it for a tool that declares
``page_style = "scope"`` and its older arrangement for every other tool; both share the page's one
table. ``parts`` names the widgets under the page's own attribute names, so the page's code and
its callers use one name for both.

When the last tool has moved, the older arrangement goes and this view is the page.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from functools import partial
from inspect import signature
from itertools import chain
from operator import attrgetter
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QLineEdit, QPushButton, QWidget

from beatneat.messages import Message, current_catalog, using_catalog
from beatneat.ui import review_messages as labels
from beatneat.ui import tool_run_labels as display
from beatneat.ui.action_availability import set_action_blocker
from beatneat.ui.messages_tools_audio import SOUND_OPTIONS
from beatneat.ui.plex_details import ArtistChoice, cached_artists
from beatneat.ui.selection_tools import EXCEPTIONS
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.tool_action_bar import ApplyKind, set_kind
from beatneat.ui.tool_changes import ChangeCellDelegate
from beatneat.ui.tool_chips import CountChip, CountChips, FilterRow, OptionRow
from beatneat.ui.tool_header import OUTSIDE, UNDO_KINDS, Touch, touch_words
from beatneat.ui.tool_inspector import InspectorAction, WhyInspector
from beatneat.ui.tool_list_facts import Listed
from beatneat.ui.tool_model import ApplyOutcome, NextStep, ToolAdapter, ToolFilter, ToolRow, Why
from beatneat.ui.tool_scope import CoverageLine, ScopeCards, ScopeChoice
from beatneat.ui.tool_shell import ToolShell
from beatneat.ui.tool_status_line import Tone
from beatneat.ui.tool_steps import PAGE_APPLY, PAGE_CHECK, PAGE_DONE, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.tool_suggestions import Suggestions

if TYPE_CHECKING:
    from beatneat.ui.tool_run import ToolRunPage

# Read for every result of a list, which can hold 190,000 of them: no Python step for each.
_KEY: Final = attrgetter("key")
_WAITS: Final = attrgetter("needs_choice")

# What the older look says, and what the redesigned pages say for it.
_PAGE_WORDS: Final[dict[str, Message]] = {
    old.context: new
    for old, new in (
        (labels.TOOL_RUN_NOT_AUDITED, labels.TOOL_PAGE_NOT_CHECKED),
        (labels.TOOL_RUN_NOT_RUN, labels.TOOL_PAGE_NOT_CHECKED),
        (labels.TOOL_RUN_AUDIT_TIP, labels.TOOL_PAGE_CHECK_TIP),
        (labels.TOOL_RUN_AUDIT_TIP_KEEPS, labels.TOOL_PAGE_CHECK_TIP_KEEPS),
        (labels.TOOL_RUN_AUDIT_NOTE, labels.TOOL_PAGE_CHECK_NOTE),
        (labels.TOOL_RUN_AUDIT_NOTE_KEEPS, labels.TOOL_PAGE_CHECK_NOTE_KEEPS),
        (labels.TOOL_RUN_LAST_AUDIT, labels.TOOL_PAGE_LAST_CHECK),
        (labels.TOOL_RUN_LAST_RUN, labels.TOOL_PAGE_LAST_CHECK),
        (labels.TOOL_RUN_AUDITED, labels.TOOL_PAGE_CHECKED),
        (labels.TOOL_RUN_RAN, labels.TOOL_PAGE_CHECKED),
        (labels.TOOL_RUN_READING, labels.TOOL_PAGE_CHECKING),
        (labels.TOOL_RUN_AUDIT_CANCELLED, labels.TOOL_PAGE_CHECK_CANCELLED),
        (labels.TOOL_RUN_FAIL_AUDIT, labels.TOOL_PAGE_CHECK_FAILED),
        (labels.TOOL_RUN_FAIL_PREVIEW, labels.TOOL_PAGE_PLAN_FAILED),
        (labels.TOOL_RUN_PREVIEW_CHANGED, labels.TOOL_PAGE_PLAN_CHANGED),
        (labels.TOOL_RUN_PAUSED_NOTE, labels.TOOL_PAGE_PAUSED),
        (labels.TOOL_RUN_CANCELLED_NOTE, labels.TOOL_PAGE_CANCELLED),
        (labels.TOOL_RUN_CANCEL_RESULTS, labels.TOOL_PAGE_CANCELLED_RESULTS),
        (labels.TOOL_RUN_ENDED_NOTE, labels.TOOL_PAGE_ENDED),
        (labels.TOOL_RUN_CANCEL_AUDIT_TIP, labels.TOOL_PAGE_CANCEL_TIP),
        (labels.TOOL_RUN_PAUSE_AUDIT_TIP, labels.TOOL_PAGE_PAUSE_TIP),
        (labels.TOOL_RUN_NOT_PAUSED, labels.TOOL_PAGE_NOT_PAUSED),
        (labels.TOOL_RUN_AUDITING, labels.TOOL_PAGE_AUDITING),
        (labels.TOOL_RUN_FINISHING, labels.TOOL_PAGE_FINISHING),
        (labels.TOOL_RUN_BUSY_AUDIT, labels.TOOL_PAGE_BUSY_CHECK),
        (labels.TOOL_RUN_BUSY_PREVIEW, labels.TOOL_PAGE_BUSY_PLAN),
        (labels.TOOL_RUN_OPEN_FIRST, labels.TOOL_PAGE_OPEN_FIRST),
        (labels.TOOL_RUN_RESTART_AUDIT, labels.TOOL_RUN_RESTART_CHECK),
        (labels.TOOL_RUN_RESTART_QUESTION, labels.TOOL_RUN_RESTART_CHECK_QUESTION),
    )
}

FilterWidget = QLineEdit | QComboBox | CountChips | ScopeCards


def on_new_page(adapter: object) -> bool:
    """Whether the tool has the redesigned page (its ``page_style`` is "scope")."""

    return getattr(adapter, "page_style", "") == "scope"


def page_message(message: Message) -> Message:
    return _PAGE_WORDS.get(message.context, message)


def header_text(key: str, description: str) -> str:
    """What the tool ``key`` does, and why it does not take the selected songs."""

    if (explanation := EXCEPTIONS.get(key)) is None:
        return description
    end = "" if description.endswith((".", "!", "?", "…")) else "."
    return f"{description}{end} {explanation()}"


# Beside another kind, each of these means that Undo is only for some of the changes.
_NOT_ALL: Final = frozenset({"no_undo", "some_undo"})
# Not "the next preview plans it again": only where a sentence or a clause starts with the word.
_PREVIEW_AGAIN: Final = re.compile(
    r"(^|[.;:,·!?]\s|\(|\b(?:and|then|or) )([Pp])review(?: [\w']+){0,4}? again\b"
)


def check_again_words(text: str) -> str:
    """A service's refusal in this page's words: "Preview again" is right for its other callers
    (the automation API, a page of the older look), but here only Check again reads anew."""

    return _PREVIEW_AGAIN.sub(
        lambda found: f"{found[1]}{'C' if found[2] == 'P' else 'c'}heck again", text
    )


def tool_touches(adapter: object) -> tuple[Touch, ...]:
    """What the tool touches: its own ``touches``, else what its older declarations say."""

    declared = getattr(adapter, "touches", None)
    if declared:
        return tuple(declared)
    if not getattr(adapter, "writes", True):
        return ("reads",)
    kind = getattr(adapter, "apply_kind", "write")
    undo = bool(getattr(adapter, "has_undo", True))
    if kind in {"write", "remove"}:
        return ("files", "undo" if undo else "no_undo")
    return ("plex", "can_undo" if undo else "no_undo")


class ToolPageView:
    """Fills a ``ToolShell`` with what the page's tool found."""

    def __init__(self, page: ToolRunPage) -> None:
        self.page = page
        self._suggestions = TaskRunner(page, asked=False)
        self._suggestions.succeeded.connect(self._suggested)
        self.artist_picker: ArtistChoice | None = None
        self.receipt_picker: Suggestions | None = None
        self._drafts: dict[str, str] = {}
        self._receipt_scope = ""
        self.shell = shell = ToolShell(
            writing=lambda: page.writing, running=lambda: page.busy, parent=page
        )
        # Its own name: the tour points at these steps, not at another tool page's.
        shell.steps.setObjectName("toolRunPageSteps")
        shell.back_requested.connect(page.back_requested)
        shell.help_requested.connect(page.help_requested)
        shell.header.full_tool_button.clicked.connect(page.open_full_tool)
        self.repair_options = QPushButton(SOUND_OPTIONS())
        self.repair_options.setCheckable(True)
        self.repair_options.setMinimumHeight(24)
        self.repair_options.hide()
        self.repair_options.toggled.connect(shell.scope.setVisible)
        if summary_row := shell.summary.layout():
            summary_row.addWidget(self.repair_options)
        shell.summary.check_button.clicked.connect(page.restart_or_audit)
        shell.summary.load_more_button.clicked.connect(page.load_more)
        shell.run_line.pause_button.clicked.connect(page.pause)
        shell.run_line.continue_button.clicked.connect(page.continue_audit)
        shell.run_line.cancel_button.clicked.connect(page.cancel)
        bar = shell.bar
        bar.more_menu.aboutToShow.connect(page._refresh_more_menu)
        bar.choose_button.clicked.connect(lambda: page._row_menu(None))
        bar.all_button.clicked.connect(self._choose_all)
        bar.apply_button.clicked.connect(page.apply_checked)
        bar.undo_button.clicked.connect(page.undo)

        self.cards: dict[str, ScopeCards] = {}
        self.chips: dict[str, CountChips] = {}
        # {filter: (its empty chip, the one chosen instead)}, see ``skip_empty``.
        self._moved: dict[str, tuple[str, str]] = {}
        self._card_box, self._chip_box = QWidget(), QWidget()
        self.scope_row, self.result_row = FilterRow(browse=True), FilterRow(browse=True)
        self.options_row = OptionRow()
        self.coverage = CoverageLine()
        for row in (self.scope_row, self.result_row):
            row.changed.connect(page._filter_changed)
            row.submitted.connect(page.restart_or_audit)
        self.scope_row.changed.connect(lambda _key: self.read_coverage())
        self.options_row.changed.connect(page._option_changed)
        self.options_row.changed.connect(lambda _key: self.read_coverage())
        self._scope_widgets: list[QWidget] = []
        self.why = WhyInspector()
        self.delegate = ChangeCellDelegate(
            page.table,
            lambda: page.busy,
            lambda: bool(getattr(page.adapter, "single_choice", False)),
        )
        self._coverage_runner = TaskRunner(shell, asked=False)
        self._coverage_runner.succeeded.connect(self._covered)
        self._coverage_runner.failed.connect(lambda _phase, _message: self.coverage.show_text(""))
        self._coverage_wanted = False
        # What the tool's own ``read_undo`` answered last (None: it has none, or not yet).
        self._undo_read: Touch | None = None
        self._undo_runner = TaskRunner(shell, asked=False)
        self._undo_runner.succeeded.connect(self._undo_known)
        shell.shown.connect(self.read_undo)
        shell.outcome.log_toggled.connect(page.lower_tabs.setVisible)
        shell.outcome.log_toggled.connect(self._reveal_log)
        # Where the last check or write ended early (a step of the rail), or None.
        self.stopped_at: int | None = None
        # The last write is shown as done until the next check.
        self.done = False
        self.following_check: int | None = None
        # The rows that the chips and live filters let through, and what was counted of them.
        self.list = Listed(())
        self._waiting = 0
        self._counted: tuple[ToolRow, ...] | None = None
        self._with_choices = False
        # What Tick all ticks, and how many rows can be ticked: counted when the table is filled.
        self._tickable: Sequence[ToolRow] = ()
        self._waits_apart = False
        self._selectable = 0
        # The same for the whole result, also what a chip or a filter hides.
        self.total = 0
        self._shown: frozenset[str] = frozenset()
        # How many listed rows each chip holds: {filter key: {chip value: rows}}.
        self._held: dict[str, dict[str, int]] = {}
        # Only the rows that are left open are listed (``open_button``), and whether the button
        # has something to choose between.
        self._only_open = False
        self._open_apart = False
        shell.summary.open_button.clicked.connect(self._toggle_open)
        self.parts: dict[str, object] = {
            "back_button": shell.header.back_button,
            "title_label": shell.header.title_label,
            "description_label": shell.header.description_label,
            "help_button": shell.header.help_button,
            "full_tool_button": shell.header.full_tool_button,
            "waiting_label": shell.header.waiting_label,
            "steps": shell.steps,
            "headline_label": shell.summary.headline_label,
            "note_label": shell.summary.note_label,
            "load_more_button": shell.summary.load_more_button,
            "audit_button": shell.summary.check_button,
            "message_label": shell.outcome.message_label,
            "options_row": self.options_row,
            "progress_box": shell.run_line,
            "progress_bar": shell.run_line.progress_bar,
            "progress_label": shell.run_line.progress_label,
            "pause_button": shell.run_line.pause_button,
            "continue_button": shell.run_line.continue_button,
            "cancel_button": shell.run_line.cancel_button,
            "results_splitter": shell.splitter,
            "selection_label": bar.selection_label,
            "more_button": bar.more_button,
            "more_menu": bar.more_menu,
            "choose_button": bar.choose_button,
            "apply_button": bar.apply_button,
            "undo_button": bar.undo_button,
        }

    # A tool opens ----------------------------------------------------------------------------

    def open(self, adapter: ToolAdapter, title: str) -> None:
        """Name the tool, its steps and what it touches; build its scope and its filters."""

        shell = self.shell
        self.stopped_at, self.done = None, False
        self.following_check = None
        self._only_open = self._open_apart = False
        self.list, self._counted, self._waiting = Listed(()), None, 0
        self._with_choices = False
        self._tickable, self._shown, self._selectable = [], frozenset(), 0
        self.total = 0
        self.touches = self._declared = tool_touches(adapter)
        self._undo_read = None
        self.server = str(getattr(adapter, "server_name", "") or "")
        from beatneat.ui.guide_tasks import TASK_TOPICS

        shell.help_topic = TASK_TOPICS.get(adapter.key, adapter.help_topic)
        description = header_text(
            adapter.key,
            display.adapter_text(
                adapter, str(getattr(adapter, "subtitle", "") or adapter.description)
            ),
        )
        shell.set_tool(
            title,
            description=description,
            touches=self.touches,
            server=self.server,
            # What a tool that only reads offers besides: an export, a choice it saves.
            actions=bool(getattr(adapter, "actions", ()) or getattr(adapter, "free_choice", "")),
        )
        self.repair_options.setChecked(False)
        self.repair_options.hide()
        shell.steps.show()
        shell.outcome.show_outcome("")
        shell.outcome.set_log(False)
        shell.set_inspector(self.why)
        self._suggestions.discard()
        self.artist_picker = None
        self.receipt_picker = None
        self._drafts.clear()
        self._receipt_scope = ""
        self._build_filters(getattr(adapter, "filters", ()))
        make_line = getattr(adapter, "cover_read_line", None)
        if adapter.key == "folder_art" and make_line is not None:
            line = make_line()
            self._scope_widgets.append(line)
            shell.add_scope(line)
        field = self.scope_row.widgets.get("artists")
        if adapter.key in {"plex_artists", "album_duplicates"} and isinstance(field, QLineEdit):
            self.artist_picker = ArtistChoice(field)
            field.setPlaceholderText(labels.PICK_ARTIST())
            if adapter.key == "plex_artists":
                field.setToolTip(labels.PICK_PART())
            self.refresh_choices()
        receipt = self.scope_row.widgets.get("scope_value")
        if (
            adapter.key == "media_servers"
            and isinstance(receipt, QLineEdit)
            and "scope" in self.cards
        ):
            self.receipt_picker = Suggestions(receipt)
            self._choose_receipt()
        self.options_row.build(getattr(adapter, "options", ()), self.page._tool_text)
        shell.scope.setVisible(
            bool(self.cards)
            or bool(self.scope_row.widgets)
            or bool(self.options_row.boxes)
            or callable(getattr(adapter, "coverage", None))
        )
        self.why.show_why(None, writes=self.page._writes)
        self.coverage.show_text("")
        shell.refresh_write_access()
        self.read_coverage()
        self.read_undo()

    def _choose_receipt(self) -> None:
        from beatneat.ui.media_servers_tool import MediaServersTool

        picker = self.receipt_picker
        if picker is None:
            return
        field = picker.edit
        scope = self.cards["scope"].value()
        if self._receipt_scope:
            self._drafts[self._receipt_scope] = field.text()
        self._receipt_scope = scope
        picker.enabled = scope == "one"
        picker.popup.hide()
        picker.items = ()
        self._suggestions.discard()
        parent = field.parentWidget()
        if parent is not None:
            browse = parent.findChild(QPushButton, "toolRunBrowse_scope_value")
            if browse is not None:
                browse.setVisible(scope == "folder")
            parent.setVisible(scope in {"one", "folder"})
        field.setText(self._drafts.get(scope, ""))
        field.setPlaceholderText(
            labels.PICK_RECEIPT() if picker.enabled else labels.SERVERS_FOLDER()
        )
        if picker.enabled:
            factory = self.page.service_factory
            catalog = current_catalog()

            def load(_progress: Progress) -> object:
                with using_catalog(catalog):
                    return MediaServersTool.receipt_choices(factory())

            def start() -> None:
                self._suggestions.start("receipts", load)

            self._suggestions.replace_when_idle(start)

    def refresh_choices(self) -> None:
        if self.artist_picker is None:
            return
        factory = self.page.service_factory

        def start() -> None:
            self._suggestions.start("artists", lambda _: cached_artists(factory()))

        self._suggestions.replace_when_idle(start)

    def _suggested(self, phase: str, result: Any) -> None:
        if phase == "artists" and self.artist_picker is not None:
            self.artist_picker.library, self.artist_picker.items = result
        if phase == "receipts" and self.receipt_picker and self.receipt_picker.enabled:
            self.receipt_picker.items = result

    def _reveal_log(self, shown: bool) -> None:
        if shown:
            from PySide6.QtCore import QTimer

            QTimer.singleShot(
                0,
                self.page,
                lambda: self.shell.page_scroll.ensureWidgetVisible(self.page.lower_tabs),
            )

    def _build_filters(self, filters: Sequence[ToolFilter]) -> None:
        """Cards, the other filters a check reads and the options stand in Scope; the chips and
        the live filters stand above the results."""

        text = self.page._tool_text
        for widget in self._scope_widgets:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
        self._scope_widgets, self.cards, self.chips = [], {}, {}
        for spec in filters:
            notes = (*spec.notes, *("" for _ in spec.choices[len(spec.notes) :]))
            words = [
                (str(value), name if spec.choices_are_data else text(name), text(note))
                for (name, value), note in zip(spec.choices, notes, strict=False)
            ]
            if spec.kind == "cards":
                cards = ScopeCards([ScopeChoice(*choice) for choice in words])
                cards.setAccessibleName(text(spec.label))
                cards.changed.connect(lambda _value, key=spec.key: self._scope_chosen(key))
                self.cards[spec.key] = cards
                self._scope_widgets.append(cards)
                self.shell.add_scope(cards)
            elif spec.kind == "chips":
                chips = CountChips([CountChip(*choice) for choice in words])
                chips.setAccessibleName(text(spec.label))
                chips.chosen.connect(lambda _value, key=spec.key: self.page._filter_changed(key))
                self.chips[spec.key] = chips
                self._scope_widgets.append(chips)
                if spec.named:
                    self._offer(spec, chips, named=False)
                self.shell.add_filters(chips)
        rows = [spec for spec in filters if spec.kind in {"text", "choice"}]
        self.scope_row.build([spec for spec in rows if not spec.live], text)
        self.result_row.build([spec for spec in rows if spec.live], text)
        self.shell.add_scope(self.scope_row, self.options_row, self.coverage)
        self.shell.add_filters(self.result_row)

    def offer_answers(self, *, choose: bool) -> None:
        """0.9.10: the chip with an answer for everything the person named. ``choose``: they
        asked for something else than before, so it is the chosen one."""

        named = self.page.named
        for spec in getattr(self.page.adapter, "filters", ()):
            if spec.named and (chips := self.chips.get(spec.key)) is not None:
                self._offer(spec, chips, named=named, choose=choose)

    def skip_empty(self, counts: Mapping[str, int]) -> None:
        """0.9.10: no empty list after a check while another chip holds its results
        (``ToolFilter.skips_empty``). The next check starts at the chip it moved away from."""

        for spec in getattr(self.page.adapter, "filters", ()):
            chips = self.chips.get(spec.key)
            if not spec.skips_empty or chips is None:
                continue
            chosen = chips.value()
            before, found = self._moved.pop(spec.key, ("", ""))
            start = before if chosen == found and before else chosen
            wanted = start
            if counts.get(start) == 0:
                values = [str(value) for _name, value in spec.choices]
                wanted = next((value for value in values if counts.get(value)), start)
            if wanted != start:
                self._moved[spec.key] = (start, wanted)
            chips.buttons[wanted].setChecked(True)  # tells nobody: the list is filled after this

    @staticmethod
    def _offer(spec: ToolFilter, chips: CountChips, *, named: bool, choose: bool = False) -> None:
        """Of these chips only those that hold something are there, and the first one."""

        chips.offer(spec.named, named, choose=choose)
        values = [str(value) for _name, value in spec.choices]
        chips.hide_empty(spec.named if named else next(v for v in values if v != spec.named))

    @property
    def filter_widgets(self) -> dict[str, FilterWidget]:
        return {**self.cards, **self.scope_row.widgets, **self.chips, **self.result_row.widgets}

    @property
    def option_boxes(self) -> dict[str, QCheckBox]:
        return self.options_row.boxes

    def _scope_chosen(self, key: str) -> None:
        if key == "scope" and self.receipt_picker:
            self._choose_receipt()
        self.page._filter_changed(key)
        self.read_coverage()

    def scope_missing(self) -> bool:
        """Cards are offered and none is chosen: there is nothing to check yet."""

        return bool(self.scope_reason())

    def scope_reason(self) -> str:
        if any(not cards.value() for cards in self.cards.values()):
            return labels.TOOL_PAGE_SCOPE_NONE()
        reason = getattr(self.page.adapter, "scope_reason", None)
        return str(reason(self.page.query())) if callable(reason) else ""

    # What the scope covers ---------------------------------------------------------------------

    def read_coverage(self) -> None:
        """Ask the tool, off the window's thread, what its scope covers (an adapter's
        ``coverage(service, query)``: a sentence). It only reads what the service knows."""

        read = getattr(self.page.adapter, "coverage", None)
        if not callable(read):
            return
        if self._coverage_runner.busy:
            self._coverage_wanted = True
            return
        if self.scope_missing():
            self.coverage.show_text("")
            return
        factory, query = self.page.service_factory, self.page.query()
        adapter, catalog = self.page.adapter, current_catalog()

        def work(_progress: Progress) -> object:
            service = factory()
            with using_catalog(catalog):
                return adapter, str(read(service, query) or "")

        self._coverage_runner.start("coverage", work)

    def _covered(self, _phase: str, result: object) -> None:
        adapter, text = cast("tuple[object, str]", result)
        if self._coverage_wanted:
            self._coverage_wanted = False
            self.read_coverage()
        elif adapter is self.page.adapter:
            self.coverage.show_text(text)

    def shutdown(self) -> None:
        self._suggestions.close()
        self._coverage_runner.discard()
        self._undo_runner.discard()

    # Undo --------------------------------------------------------------------------------------

    def read_undo(self) -> None:
        """Ask the tool, off the window's thread, how its changes can be taken back now (an
        adapter's ``read_undo(service)``: a kind of Undo). A setting can take the Undo away, and
        the page must not promise it even before the first check."""

        adapter = self.page.adapter
        read = getattr(adapter, "read_undo", None)
        if not callable(read) or self._undo_runner.busy:
            return
        factory = self.page.service_factory
        self._undo_runner.start("undo_kind", lambda _progress: (adapter, read(factory())))

    def set_touches(self, touches: Sequence[Touch], *, server: str = "") -> None:
        """What the tool touches from now on (``ToolRunPage.set_touches``)."""

        self._declared = tuple(touches)
        self.server = server or self.server
        self.touches = ()
        self._show_undo_kind()
        self.update()

    def _undo_known(self, _phase: str, result: object) -> None:
        adapter, kind = cast("tuple[object, Touch | None]", result)
        if adapter is self.page.adapter:
            self._undo_read = kind
            self._show_undo_kind()
            self.update()

    def _undo_kinds(self, rows: Iterable[ToolRow]) -> set[str]:
        """How the changes of ``rows`` can be taken back: each row's own kind (an adapter's
        ``undo_kind(row)``; "some_undo": only a part of that row's change), else the tool's."""

        own = getattr(self.page.adapter, "undo_kind", None)
        if not callable(own):
            return self._with_usual(())
        return self._with_usual({own(row) for row in rows if row.selectable})

    def _with_usual(self, kinds: Iterable[str | None]) -> set[str]:
        declared = [str(touch) for touch in self._declared if touch in UNDO_KINDS]
        usual = str(self._undo_read or (declared[0] if declared else ""))
        return {str(kind or usual) for kind in kinds} or {usual}

    def all_can_be_undone(self, rows: Sequence[ToolRow]) -> bool:
        """Every one of ``rows`` has an Undo for its whole change. A tool with ``undo_in_plan``
        says so itself in its question."""

        if getattr(self.page.adapter, "undo_in_plan", False):
            return False
        kinds = self._undo_kinds(rows)
        return bool(kinds) and kinds <= {"undo", "can_undo", "undo_here"}

    def _show_undo_kind(self) -> None:
        """The header's chip and the rail say what is true of the listed changes."""

        kinds = self._with_usual(self.list.undo_kinds)
        if not self.list.undo_kinds:
            fallback = getattr(self.page.adapter, "empty_undo_kind", None)
            if callable(fallback) and (empty_kind := fallback(self.page.query())):
                kinds = {empty_kind}
        if len(kinds) == 1:
            (kind,) = kinds
        elif kinds & _NOT_ALL:
            kind = "some_undo"
        else:
            kind = "undo_here" if "undo_here" in kinds else "can_undo"
        if kind == "no_undo" and self.page._undo_operation is not None:
            # The remaining changes can be irreversible even while the last batch has Undo.
            kind = "some_undo"
        others = tuple(touch for touch in self._declared if touch not in UNDO_KINDS)
        touches = (*others, cast(Touch, kind)) if kind else others
        if touches == self.touches:
            return
        self.touches = touches
        self.shell.set_touches(touches, server=self.server)
        if self.page._undo_operation is None:
            self.shell.bar.done.set_only_here(kind == "undo_here")

    # The results ----------------------------------------------------------------------------

    @property
    def listed(self) -> tuple[ToolRow, ...]:
        """The rows the chips and live filters let through, as the table was last filled."""

        return self.list.rows

    def reordered(self, listed: Listed) -> None:
        """The same rows as before, perhaps in another order: every number stays."""

        self.list = listed

    def filled(self, listed: Listed, counts: Any, *, complete: bool) -> None:
        """The table shows new rows: count them once, not at every tick."""

        page = self.page
        self.list = listed
        # A change that waits for the person's decision is ticked by hand, one at a time.
        choices_too = bool(getattr(page.adapter, "tick_all_takes_choices", False))
        self._waiting = listed.waiting
        self._with_choices = listed.with_choices
        self._waits_apart = bool(self._waiting) and not choices_too
        self._tickable = listed.without_waiting() if self._waits_apart else listed.able
        pictures = page.picture_panel is not None
        # A picture tool's ticks stay valid while a filter hides them: they count too.
        self._shown = frozenset(map(_KEY, listed.rows)) if pictures else frozenset()
        self._selectable = len(page.facts.whole.able if pictures else listed.able)
        if self._counted is not page._rows:
            self._count(counts, complete=complete)
        self._only_open = self.only_open
        # The button has something to show when others are listed too, or a filter hides them.
        self._open_apart = self._only_open
        if (count := len(page.open_rows)) and not self._only_open:
            self._open_apart = (listed.left_open, len(listed.rows)) != (count, count)
        self._show_undo_kind()

    @property
    def only_open(self) -> bool:
        """Whether the list holds only what is left open (off as soon as nothing is)."""

        return self._only_open and bool(self.page.open_rows)

    def _toggle_open(self) -> None:
        self._only_open = not self.only_open
        self.page._fill_table()

    def _count(self, counts: Any, *, complete: bool) -> None:
        page = self.page
        self._counted = page._rows
        self.total = len(page.facts.whole.able)
        self._held = {}
        filters: Sequence[ToolFilter] = getattr(page.adapter, "filters", ())
        for spec in filters:
            chips = self.chips.get(spec.key)
            if chips is None:
                continue
            held = {chip.value: page.facts.held(spec, chip.value) for chip in chips.chips}
            self._held[spec.key] = held
            known = {str(value): int(count) for value, count in dict(counts).items()}
            if not known and complete and page._audit_summary is not None:
                known = held
            chips.set_counts(known)

    def recounted(
        self, changes: Mapping[tuple[str, str], int], counts: Mapping[str, int], *, complete: bool
    ) -> None:
        """A few rows of the list changed after a write: the numbers follow without counting
        the whole list again."""

        if self.shell.outcome.tone == "ok" and not self._nothing_open():
            self.shell.outcome.set_tone("neutral")  # the write is done, its files were not read
        self._counted = self.page._rows
        self.total = len(self.page.facts.whole.able)
        for (key, value), change in changes.items():
            held = self._held.get(key)
            if held is not None and value in held:
                held[value] += change
        for key, chips in self.chips.items():
            chips.set_counts(counts or (self._held.get(key, {}) if complete else {}))

    def hidden(self, rows: Sequence[ToolRow], planned: Sequence[str] | None = None) -> int:
        """How many of these ticked rows the list does not show. Only a picture tool has any:
        elsewhere a tick that a filter hides waits. ``planned``: the keys that a plan changes,
        when it left some of ``rows`` out."""

        if self.page.picture_panel is None:
            return 0
        if planned is not None:
            wanted = frozenset(planned)
            rows = [row for row in rows if row.key in wanted]
        return sum(row.key not in self._shown for row in rows)

    def _part_note(self) -> str:
        """That the chosen chip counts more results than the check lists ("" when it lists
        them all, or while more of them can be loaded)."""

        page = self.page
        if page._next_page is not None or page.audit_run.can_continue:
            return ""
        if self.only_open:
            shown, n = len(self.list.rows), page.left_open.unread + page.left_open.unsolved
            return labels.TOOL_PAGE_PART(shown=shown, n=n) if shown < n else ""
        for key, chips in self.chips.items():
            value = chips.value()
            held = self._held.get(key, {}).get(value, 0)
            if (count := chips.count(value) or 0) > held:
                return labels.TOOL_PAGE_PART(shown=held, n=count)
        return ""

    def show_row(self, row: ToolRow | None) -> None:
        """Why the selected result is listed, and Play and Show in Library for its file."""

        page = self.page
        adapter = page.adapter
        if row is None or adapter is None:
            self.why.show_why(None, writes=page._writes)
            return
        explain = getattr(adapter, "why", None)
        why = explain(row) if callable(explain) else self._plain_why(adapter, row)
        if reason := page.why_unticked(row.key):
            why = replace(why, note=f"{reason} {why.note}".strip())
        actions = [InspectorAction(step.text, partial(self.go_on, step)) for step in why.steps]
        primary = getattr(adapter, "inspector_action", None)
        if (
            primary
            and (spec := page._action_spec(primary)) is not None
            and (spec.applies is None or spec.applies(row))
        ):
            actions.append(
                InspectorAction(page._tool_text(spec.label), partial(page.run_action, primary))
            )
        if page.row_actions is not None:
            actions += page.row_actions(row)
        self.why.show_why(why, actions, writes=page._writes and not row.answer)

    def go_on(self, step: NextStep) -> None:
        """Where a button of a result card or of the detail pane leads."""

        page = self.page
        if step.check is not None:
            page.check_for(step.check)
        elif step.filters is not None:
            page.open_filtered_requested.emit(step.tool, step.filters)
        elif step.files:
            page.files_requested.emit(step.tool, tuple(map(Path, step.files)))
        elif step.place is not None:
            page.place_requested.emit(step.place)
        else:
            page.open_requested.emit(step.tool)

    @staticmethod
    def _plain_why(adapter: ToolAdapter, row: ToolRow) -> Why:
        """The row's own cells, for a tool that has no ``why`` of its own."""

        words, explanation, _tip = row.text_for_display()
        headings = [display.adapter_text(adapter, heading) for heading in adapter.columns]
        details = getattr(adapter, "details_text", None)
        if getattr(adapter, "has_details", False) and callable(details):
            explanation = str(details(row))
        return Why(
            title=words[0] if words else row.key,
            path=row.key if getattr(adapter, "rows_are_files", False) else "",
            text=explanation,
            facts=tuple(
                (heading, value)
                for heading, value in list(zip(headings, words, strict=False))[1:]
                if value
            ),
        )

    def typed_filter(self) -> str:
        """The words typed in a live text filter ("" without any)."""

        return next(
            (
                widget.text().strip()
                for widget in self.result_row.widgets.values()
                if isinstance(widget, QLineEdit) and widget.text().strip()
            ),
            "",
        )

    def empty_text(self) -> str:
        """Why the list is empty: nothing in this chip, no match, nothing found."""

        page = self.page
        if page.adapter is None or (page.busy and not page._rows):
            return ""
        if page._rows:
            if query := self.typed_filter():
                return labels.TOOL_RUN_NONE_MATCH(query=query)
            return labels.TOOL_PAGE_CHIP_EMPTY() if self.chips else ""
        if page._audit_summary is None:
            start = str(getattr(page.adapter, "start_text", "") or "")
            return display.adapter_text(page.adapter, start) if start else ""
        return page._audit_summary[0]

    # Running and ending ------------------------------------------------------------------------

    def started(self, phase: str, text: str) -> None:
        """A step runs: name it, and draw it in amber when it changes something outside."""

        writes = phase in {"apply", "undo", "action_apply"}
        if phase != "preview":
            self.page._focus_on_apply &= phase == "apply"
        outside = writes and any(touch in OUTSIDE for touch in self.touches)
        note = labels.TOOL_PAGE_RUN_NOTE_WRITES() if writes else labels.TOOL_PAGE_RUN_NOTE()
        if phase == "audit" and self.page._keeps():
            note = labels.TOOL_PAGE_CHECK_NOTE_KEEPS()
        self.shell.run_line.set_step(text, note, writes=outside)
        # Cancel asks first, except while the change is only planned.
        self.shell.run_line.cancel_button.setText(
            labels.CANCEL() if phase in {"preview", "recheck"} else labels.TOOL_RUN_CANCEL()
        )
        if phase != "recheck":
            self.stopped_at = None  # reading the rows of a broken write again ends nothing
        if phase == "preview" or (phase == "audit" and self.page._refresh):
            self.shell.outcome.show_outcome("")
            self.done = False

    def message(self, text: str, tone: str) -> None:
        self.shell.outcome.show_outcome(
            check_again_words(text), "danger" if tone == "danger" else "neutral"
        )

    def applied(self, result: ApplyOutcome, text: str) -> None:
        """A write ended: say what it did in green, or in red when something went wrong, and
        lead on to the next tool."""

        page = self.page
        self.done = not (result.paused or result.cancelled) and not (
            getattr(page.adapter, "single_choice", False)
            and result.not_reached
            and not result.count
        )
        if result.undo_operation_id is not None and page._written is not None:
            kinds = self._undo_kinds(page._written.rows)
            self.shell.bar.done.set_only_here("undo_here" in kinds)
        # Green only when all is well: nothing is left open, and no chosen row was left out.
        well = self.done and bool(result.count) and self._nothing_open() and not result.left_out
        tone: Tone = "danger" if result.problems else "ok" if well else "neutral"
        actions: list[tuple[str, Callable[[], object]]] = []
        step = result.next_step
        if step is not None:
            actions.append((step.text, partial(self.go_on, step)))
        self.shell.outcome.show_outcome(check_again_words(text), tone, actions)

    def failed(self, phase: str) -> None:
        self.stopped_at = {
            "audit": PAGE_CHECK,
            "apply": PAGE_APPLY,
            "action_apply": PAGE_APPLY,
        }.get(phase)

    def ended(self, phase: str) -> None:
        """Move the focus to what the person waits for: the results after a check, the card
        after a write. Only from inside the page, and never from a field they type in."""

        if phase == "audit":
            self.read_undo()
            if self.page.named and self.page._refresh and self.page._selected_row() is None:
                self.page.table.selectRow(0)  # 0.9.10: the answer is there, with what helps
        focus = QApplication.focusWidget()
        came_from_apply = self.page._focus_on_apply and self.page.isVisible()
        if phase == "preview" and not self.page.busy:
            # Declined, cancelled or refused: back to Apply, or to the card that says why.
            self.page._focus_on_apply = False
            if came_from_apply and (focus is None or self.shell.isAncestorOf(focus)):
                button = self.shell.bar.apply_button
                target = button if button.isEnabled() else self.shell.outcome
                target.setFocus(Qt.FocusReason.OtherFocusReason)
            return
        if phase == "apply":
            self.page._focus_on_apply = False
        if focus is None and came_from_apply:
            focus = self.shell.bar
        if (
            focus is None
            or isinstance(focus, QLineEdit)
            or not (focus is self.shell or self.shell.isAncestorOf(focus))
        ):
            return
        page = self.page
        reason = Qt.FocusReason.OtherFocusReason
        if phase in {"apply", "undo", "action_apply"} and not self.shell.outcome.isHidden():
            self.shell.outcome.setFocus(reason)
        elif phase == "audit" and page._refresh and self.list.rows:
            if page._selected_row() is None:
                page.table.selectRow(0)
            page.table.setFocus(reason)

    # State -------------------------------------------------------------------------------------

    def step(self) -> int:
        """Scope, Check, Review, Apply or Done, from what the page does and has."""

        page = self.page
        phase = page._runner.phase
        if self.stopped_at is not None and not phase:
            return self.stopped_at
        if not phase and page.another_scope():
            return PAGE_SCOPE
        if phase in {"preview", "apply", "action_apply"} or page._apply_paused():
            return PAGE_APPLY
        if phase in {"undo", "undo_review"}:
            return PAGE_DONE
        if (phase == "audit" and (page._refresh or page._continuing)) or page.check_paused():
            return PAGE_CHECK
        if self.following_check == page._check_number:
            return PAGE_APPLY
        if self.done and page._writes:
            return PAGE_DONE
        return PAGE_SCOPE if page._audit_summary is None else PAGE_REVIEW

    def _facts(self, step: int) -> dict[int, str]:
        page = self.page
        phase = page._runner.phase
        found = page._audit_total_found
        checked = page._audit_summary is not None
        facts = {PAGE_SCOPE: self._scope_words()}
        if phase == "audit":
            facts[PAGE_CHECK] = labels.TOOL_PAGE_FACT_CHECKING()
        elif page.check_paused():
            facts[PAGE_CHECK] = labels.TOOL_PAGE_FACT_PAUSED()
        elif checked and page.names:
            facts[PAGE_CHECK] = labels.TOOL_ANSWERS_NAMES(n=page.names)
        elif checked and (page._audit_read or not page.check_complete):
            # Some checks count the entries read but report missing data inside them.
            missing = (
                0
                if getattr(page.adapter, "read_includes_partial", False)
                else page.left_open.unread
            )
            for reason in getattr(page.adapter, "read_exclusions", ()):
                missing = max(0, missing - page.left_open.unread_reasons.get(reason, 0))
            facts[PAGE_CHECK] = labels.TOOL_PAGE_FACT_READ(n=max(0, page._audit_read - missing))
        else:
            facts[PAGE_CHECK] = labels.TOOL_PAGE_FACT_READS()
        if checked:
            facts[PAGE_REVIEW] = self._review_fact(found)
        if not page._writes:
            return facts
        if phase == "preview":
            facts[PAGE_APPLY] = labels.TOOL_PAGE_FACT_PLANNING()
        elif phase in {"apply", "action_apply"}:
            facts[PAGE_APPLY] = labels.TOOL_PAGE_FACT_WRITING()
        else:
            what = next((touch for touch in self.touches if touch in {*OUTSIDE, "records"}), None)
            facts[PAGE_APPLY] = touch_words(what, server=self.server)[0] if what else ""
        applied = page._applied
        if step == PAGE_DONE and applied is not None and applied.count:
            facts[PAGE_DONE] = labels.TOOL_PAGE_FACT_DONE(n=applied.count)
        elif "no_undo" in self.touches:
            facts[PAGE_DONE] = labels.TOOL_PAGE_FACT_NO_UNDO()
        elif "undo_here" in self.touches:
            facts[PAGE_DONE] = labels.TOOL_PAGE_FACT_UNDO_HERE()
        elif "some_undo" in self.touches:
            facts[PAGE_DONE] = labels.TOOL_PAGE_FACT_SOME_UNDO()
        else:
            facts[PAGE_DONE] = labels.TOOL_PAGE_FACT_UNDO()
        return facts

    def _review_fact(self, found: int) -> str:
        page = self.page
        if page.out_of_date():
            return labels.TOOL_PAGE_FACT_STALE()
        own = getattr(page.adapter, "review_left", None)
        left = str(own(page.left_open)) if callable(own) else page.left_open.short()
        if page.named:
            left = " · ".join(part for part in (left, *page.facts.whole.answers()) if part)
        if found:
            words = labels.TOOL_PAGE_FACT_FOUND(n=found)
            return f"{words} · {left}" if left else words
        # Only a check that ended, and got an answer for everything, can say that there is nothing.
        if not page.check_complete or self.stopped_at == PAGE_CHECK:
            return labels.TOOL_PAGE_FACT_UNFINISHED()
        return left or labels.TOOL_PAGE_FACT_NOTHING()

    def _nothing_open(self) -> bool:
        """Whether the last check ended with an answer for every item of its scope, and leaves
        none wrong that the tool can't put right."""

        return self.page.check_complete and not self.page.left_open

    def _scope_words(self) -> str:
        """The chosen card, folder or choice, or that the tool covers everything it can."""

        page = self.page
        described = getattr(page.adapter, "scope_text", None)
        if callable(described) and (text := str(described(page.query()) or "")):
            return text
        for cards in self.cards.values():
            chosen = cards.cards.get(cards.value())
            return labels.TOOL_PAGE_FACT_CHOOSE() if chosen is None else chosen.choice.title
        for widget in self.scope_row.widgets.values():
            if isinstance(widget, QLineEdit) and widget.text().strip():
                return widget.text().strip()
        return labels.TOOL_PAGE_FACT_ALL()

    def update(self) -> None:
        """Every control follows the page's state. Runs at each tick and selection, so it counts
        only the ticks; what the rows add up to was counted when the table was filled."""

        page, shell = self.page, self.shell
        adapter = page.adapter
        busy_reason = page._tool_busy_reason()
        busy = bool(busy_reason)
        checked = page.checked_rows()
        planned = page._planned(checked)
        step = self.step()
        stopped = self.stopped_at == step and not busy
        partial = frozenset() if self._nothing_open() else frozenset({PAGE_CHECK, PAGE_REVIEW})
        if (step, stopped, partial) != (
            shell.steps.current,
            shell.steps.stopped,
            shell.steps.partial,
        ):
            shell.steps.set_current(step, stopped=stopped, partial=partial)
        if adapter is not None and adapter.key == "repair_files":
            finished = step in (PAGE_REVIEW, PAGE_DONE) and not busy
            self.repair_options.setVisible(finished)
            shell.scope.setVisible(not finished or self.repair_options.isChecked())
            shell.steps.setVisible(not finished)
        shell.steps.set_facts(self._facts(step))
        self._update_check(adapter, busy_reason, step)
        if not busy:
            page._show_job_checkpoint(page._can_continue(), page._apply_paused())
            if page._can_continue():
                shell.run_line.set_step(
                    labels.TOOL_PAGE_FACT_PAUSED(), "", writes=page._apply_paused()
                )
        # What narrows the results has nothing to narrow before the first check.
        shell.filters.setVisible(
            (bool(self.chips) or bool(self.result_row.widgets))
            and (page._audit_summary is not None or bool(page._rows))
            and not self.only_open
        )
        page._update_result_pager(busy)
        if part := self._part_note():
            page._result_cap_note.setText(part)
            page._result_cap_note.show()
        for widget in (*self.filter_widgets.values(), *self.option_boxes.values()):
            widget.setEnabled(not busy)
        if getattr(adapter, "key", "") == "album_duplicates":
            from beatneat.ui import messages_tools_plex as album_words

            box = self.option_boxes.get("splits")
            if box is not None:
                named = bool(str(page.filter_value("artists") or "").strip(" ;"))
                box.setEnabled(not busy and not named)
                box.setText(
                    album_words.ALBUM_NAMED_ONLY()
                    if named
                    else album_words.ALBUM_DUPLICATES_SPLITS_TOO()
                )
        if page.picture_panel is not None:
            page.picture_panel.setEnabled(not busy)
        page.empty_state.refresh()
        shell.outcome.set_log(not page.log.document().isEmpty())
        if page._writes:
            self._update_bar(adapter, busy_reason, checked, planned)
        self._update_more(adapter, busy_reason)

    def _update_check(self, adapter: ToolAdapter | None, busy_reason: str, step: int) -> None:
        page, summary = self.page, self.shell.summary
        first = page._audited_at is None and page.audit_run.state not in {"paused", "stopped"}
        text = str(getattr(adapter, "check_text", "") or "") if first else ""
        summary.check_button.setText(
            display.adapter_text(adapter, text)
            if text
            else labels.TOOL_PAGE_CHECK()
            if first
            else labels.TOOL_PAGE_CHECK_AGAIN()
        )
        summary.set_stale("" if busy_reason else page.out_of_date())
        missing = self.scope_reason()
        if callable(getattr(adapter, "scope_reason", None)) and (missing or first):
            summary.note_label.setText(
                missing or display.adapter_text(adapter, getattr(adapter, "start_text", ""))
            )
            summary.note_label.setVisible(True)
        if getattr(adapter, "needs_folder", False):
            from beatneat.ui.messages_tools_plex import SERVERS_FOLDER_NEEDED

            hint = SERVERS_FOLDER_NEEDED()
            waits = bool(missing)
            if not str(page.filter_value("folder") or "").strip():
                missing, waits = hint, True
            if first and not page.has_last_check:
                note = missing or display.adapter_text(adapter, getattr(adapter, "start_text", ""))
            else:
                # What the last check found stays; the hint stands before it while it is true.
                found = summary.note_label.text().removeprefix(hint).lstrip()
                note = f"{missing} {found}" if waits else found
            summary.note_label.setText(note)
        set_action_blocker(
            summary.check_button,
            busy_reason or missing,
            enabled=adapter is not None
            and bool(getattr(adapter, "audit_available", True))
            and not page._apply_paused(),
        )
        set_kind(summary.check_button, "primary" if step <= PAGE_CHECK else "plain")
        can_continue = page._can_continue()
        run_line = self.shell.run_line
        run_line.continue_button.setVisible(can_continue)
        run_line.continue_button.setEnabled(can_continue)
        more = page._next_page is not None and not page.audit_run.can_continue
        summary.load_more_button.setVisible(more)
        set_action_blocker(summary.load_more_button, busy_reason, enabled=more)
        summary.open_button.setVisible(self._open_apart)
        summary.open_button.setText(
            labels.TOOL_PAGE_OPEN_ALL() if self.only_open else labels.TOOL_PAGE_OPEN_SHOW()
        )
        summary.open_button.setAccessibleName(summary.open_button.text())
        # The running line stands in for the summary of a check that has not ended.
        summary.setVisible(page._runner.phase != "audit" or bool(page._rows))

    def _update_bar(
        self,
        adapter: ToolAdapter | None,
        busy_reason: str,
        checked: Sequence[ToolRow],
        planned_rows: Sequence[ToolRow],
    ) -> None:
        page, bar = self.page, self.shell.bar
        chosen, planned, selectable = len(checked), len(planned_rows), self._selectable
        for spec in getattr(adapter, "filters", ()):
            if spec.waiting and spec.waiting in page._audit_counts:
                # Use the cached chip list, including choices ticked under another filter.
                choices = page.facts.through(((spec, spec.waiting),))
                waiting = len(choices.rows) - len(choices.ticked(page._checks))
                chips = self.chips[spec.key]
                if chips.count(spec.waiting) != waiting:
                    chips.set_counts({**page._audit_counts, spec.waiting: waiting})
        if page._audit_summary is None:
            bar.set_selection("")
        elif chosen:
            bar.set_selection(labels.TOOL_PAGE_CHOSEN(chosen=chosen, total=max(selectable, chosen)))
        else:
            bar.set_selection(labels.TOOL_PAGE_NONE_CHOSEN())
        declared = getattr(adapter, "preview_limit", None)
        limited = isinstance(declared, int) and 0 < declared < planned
        count = declared if limited and isinstance(declared, int) else planned
        enabled = False
        if busy_reason:
            why = busy_reason
        elif page._apply_paused():
            why = labels.TOOL_PAGE_WHY_PAUSED()
        elif page._audit_summary is None:
            why = labels.TOOL_PAGE_WHY_CHECK()
        elif stale := page.out_of_date():
            why = stale
        elif not selectable:
            why = (
                labels.TOOL_PAGE_WHY_NOTHING()
                if self._nothing_open() and not self._waiting
                else labels.TOOL_PAGE_WHY_CHOOSE()
                if self._waiting
                else labels.TOOL_PAGE_WHY_OPEN()
            )
        elif blocked := page.apply_blocker(planned_rows):
            why = blocked
        elif not planned:
            why = labels.TOOL_PAGE_WHY_CHOOSE()
        else:
            enabled = True
            why = labels.TOOL_PAGE_WHY_READY()
            if limited:
                why += " " + labels.TOOL_PAGE_WHY_LIMIT(limit=count)
        if hidden := self.hidden(planned_rows[:count]):
            why += " " + labels.TOOL_PAGE_HIDDEN(n=hidden)
        if self._waiting and not busy_reason:
            waiting = self._waiting - sum(map(_WAITS, checked))
            if waiting > 0:
                why += " " + labels.TOOL_PAGE_WAITING(n=waiting)
        text = self._apply_text(adapter, count, planned_rows)
        bar.set_apply(text, why, enabled=enabled, kind=self._kind())
        # A tool that changes one item at a time has no Tick all (``tick_all = False``).
        bar.all_button.setVisible(
            (page.whole_list and bool(self._tickable))
            or (len(self._tickable) > 1 and bool(getattr(adapter, "tick_all", True)))
        )
        bar.all_button.setEnabled(not busy_reason)
        bar.all_button.setText(
            (labels.UNTICK_WHOLE_LIST() if page.whole_list else labels.TOOL_PAGE_CHOOSE_NONE())
            if self._all_ticked(checked)
            else (labels.TICK_WHOLE_LIST() if page.whole_list else labels.TOOL_PAGE_CHOOSE_ALL())
        )
        self._update_undo(adapter, busy_reason)

    def _update_more(self, adapter: ToolAdapter | None, busy_reason: str) -> None:
        """More and Use another value: a tool that only reads can have them too."""

        page, bar = self.page, self.shell.bar
        set_action_blocker(bar.more_button, busy_reason, enabled=adapter is not None)
        selected = page._selected_row()
        typed = bool(getattr(adapter, "free_choice", ""))
        bar.choose_button.setVisible(typed or self._with_choices)
        can_choose = selected is not None and (bool(selected.choices) or typed)
        why = busy_reason or ("" if can_choose else labels.TOOL_RUN_CHOOSE_VALUE())
        set_action_blocker(bar.choose_button, why, enabled=can_choose)

    def _update_undo(self, adapter: ToolAdapter | None, busy_reason: str) -> None:
        page, bar = self.page, self.shell.bar
        has_undo = page._undo_operation is not None
        bar.done.setVisible(has_undo or bool(getattr(adapter, "show_undo", False)))
        text = display.adapter_text(adapter, str(getattr(adapter, "undo_text", "") or ""))
        count = page._applied.count if page._applied is not None else 0
        bar.undo_button.setText(
            text
            or (labels.TOOL_PAGE_UNDO_COUNT(n=count) if count else labels.TOOL_PAGE_UNDO_BUTTON())
        )
        outside = any(touch in OUTSIDE for touch in self.touches)
        set_kind(bar.undo_button, "write" if outside else "primary")
        reason = busy_reason or page._undo_selection_reason()
        set_action_blocker(bar.undo_button, reason, enabled=has_undo and not page._apply_paused())

    def _apply_text(self, adapter: ToolAdapter | None, count: int, rows: Sequence[ToolRow]) -> str:
        """Apply named for its result: the tool's ``apply_label(count)`` ("Repair 9 files…"), or
        ``apply_label(count, query)`` when the chip or a filter decides its words, or
        ``apply_label(count, query, rows)`` when the ticked rows do, else its fixed words, else
        the count of what it changes."""

        fixed = str(getattr(adapter, "apply_text", "") or "")
        if fixed:
            return display.adapter_text(adapter, fixed)
        if not count:
            return labels.TOOL_PAGE_APPLY_BUTTON()
        named = getattr(adapter, "apply_label", None)
        if callable(named):
            given = (count, self.page.query(), rows)
            return str(named(*given[: len(signature(named).parameters)]))
        if getattr(adapter, "noun", "") == "file":
            return labels.TOOL_PAGE_APPLY_FILES(n=count)
        return labels.TOOL_PAGE_APPLY_CHANGES(n=count)

    def _kind(self) -> ApplyKind:
        style = getattr(self.page.adapter, "apply_style", None)
        if callable(style):
            style = style(self.page.query())
        if style == "remove" or getattr(self.page.adapter, "apply_kind", "") == "remove":
            return "remove"
        return "write" if any(touch in OUTSIDE for touch in self.touches) else "primary"

    def _all_ticked(self, checked: Sequence[ToolRow]) -> bool:
        if self.page.picture_panel is not None:  # a tick can be on a row that is not listed
            return frozenset(map(_KEY, checked)).issuperset(map(_KEY, self._tickable))
        by_hand = sum(map(_WAITS, checked)) if self._waits_apart else 0
        return len(checked) - by_hand >= len(self._tickable)

    def _choose_all(self) -> None:
        """Tick every listed change that needs no decision (what is ticked by hand stays
        ticked), or none of the listed ones when all of these are ticked."""

        checked = self.page.checked_rows()
        if self._all_ticked(checked):
            self.page.set_checked([])
        else:
            self.page.set_checked(
                list(map(_KEY, chain(self._tickable, checked)))
                if self._waits_apart
                else self.list.keys
            )


__all__ = ["ToolPageView", "tool_touches"]
