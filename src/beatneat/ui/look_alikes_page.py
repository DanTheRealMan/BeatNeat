"""The page of Fingerprint look-alikes (0.9.10): scope, groups, and one group's copies side by side.

``LookAlikesPage`` is widgets and choices only. A choice marks copies; it never moves a file.
``LookAlikesController`` reads the groups, plays copies, asks the question and removes, and tells
the page what runs (:meth:`LookAlikesPage.show_run`).

The page has two views. The list holds the groups under one chip. Enter opens a group, the keys of
``look_alikes_keys`` decide it, and Escape goes back to the list first.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal, cast

from PySide6.QtCore import QItemSelectionModel, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.look_alikes import REMOVE_COPIES, CheckedScope, LookAlike
from beatneat.ui import look_alikes_answer as answer
from beatneat.ui import messages_joined_tools as joined
from beatneat.ui import review_messages as msg
from beatneat.ui.design_system import StateBadgeDelegate
from beatneat.ui.look_alikes_cards import CopyPanel, GroupPlace, GroupView
from beatneat.ui.look_alikes_model import FILTERS, SURE, GroupRow, LookAlikesModel
from beatneat.ui.table_fit import TableFit, install_fit_menu
from beatneat.ui.table_widgets import PersistentTableBehavior
from beatneat.ui.tool_chips import CountChip, CountChips, FilterRow
from beatneat.ui.tool_header import PAGE_TOUCHES
from beatneat.ui.tool_model import ToolFilter
from beatneat.ui.tool_scope import CoverageLine, ScopeCards, ScopeChoice
from beatneat.ui.tool_shell import ToolShell
from beatneat.ui.tool_steps import PAGE_APPLY, PAGE_CHECK, PAGE_DONE, PAGE_REVIEW, PAGE_SCOPE

if TYPE_CHECKING:
    from beatneat.application.duplicate_service import LookAlikeCoverage
    from beatneat.db.engine import SessionFactory

RunKind = Literal["", "check", "plan", "remove", "bytes"]

_CHIPS: Final = {
    "open": (msg.LOOK_ALIKES_CHIP_OPEN, msg.LOOK_ALIKES_CHIP_OPEN_TIP),
    "sure": (msg.LOOK_ALIKES_SURE, msg.LOOK_ALIKES_SURE_TIP),
    "ear": (msg.LOOK_ALIKES_EAR, msg.LOOK_ALIKES_EAR_TIP),
    "decided": (msg.LOOK_ALIKES_CHIP_DECIDED, msg.LOOK_ALIKES_CHIP_DECIDED_TIP),
    "removed": (msg.LOOK_ALIKES_CHIP_REMOVED, msg.LOOK_ALIKES_CHIP_REMOVED_TIP),
}
_WIDTHS: Final = (300, 80, 200, 150, 170)
# A shown page says anew how long ago its check was, so an old answer never looks fresh.
_AGE_MS: Final = 60_000

# The chosen scope, and the folder when it is one.
ScopeKey = tuple[str, str]


def _fit() -> TableFit:
    """How the columns share the width. The third keeps room for its longest badge."""

    badge = max(msg.LOOK_ALIKES_SURE(), msg.LOOK_ALIKES_EAR(), key=len) + "MMM"
    return TableFit(
        elastic={0: 16, 2: 10, 4: 12}, compact={1: "000", 3: badge}, weights={0: 3, 2: 2}
    )


@dataclass(frozen=True, slots=True)
class RunState:
    """What runs now, or waits after a Pause, in words the page shows."""

    kind: RunKind = ""
    title: str = ""
    # The words beside the bar.
    line: str = ""
    done: int = 0
    # None: not counted.
    total: int | None = None
    paused: bool = False
    can_pause: bool = False
    can_continue: bool = False
    can_cancel: bool = False
    pause_tip: str = ""
    continue_tip: str = ""
    cancel_tip: str = ""


# One choice that Undo takes back: each group with what was marked before it.
_Change = tuple[tuple[str, frozenset[Path] | None], ...]


def _without(history: list[_Change], keys: set[str]) -> list[_Change]:
    left = (tuple(each for each in change if each[0] not in keys) for change in history)
    return [change for change in left if change]


@dataclass(slots=True)
class _Results:
    """What one check covered, and the choices on its groups. The model keeps the groups."""

    answer: CheckedScope | None
    found: int
    history: list[_Change]
    scope: ScopeKey
    changed: bool
    stopped: bool


class LookAlikesPage(ToolShell):
    """Scope, groups and copies. The controller answers its signals."""

    check_asked = Signal()
    duplicates_requested = Signal()
    # Another scope card was chosen: what can a check of it compare?
    scope_chosen = Signal()
    # A copy to play; the one that plays now is stopped instead.
    play_asked = Signal(object)
    # A copy to play from the same place, and every copy of the group.
    switch_asked = Signal(object, object)
    bytes_asked = Signal(str)
    remove_asked = Signal()
    undo_asked = Signal()

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        writing: Callable[[], bool],
        running: Callable[[], bool],
        duration: Callable[[float], str],
        k_is_previous: Callable[[], bool] = lambda: False,
    ) -> None:
        super().__init__(
            msg.LOOK_TITLE(),
            "duplicates",
            description=msg.LOOK_ALIKES_ABOUT(),
            touches=PAGE_TOUCHES["look_alikes"],
            writing=writing,
            running=running,
        )
        from beatneat.ui.joined_tool_parts import duplicate_parts

        self.parts = duplicate_parts(self, 1, self.duplicates_requested.emit)
        self.setProperty("tool", "look_alikes")
        self._k_is_previous = k_is_previous
        self.model = LookAlikesModel(self)
        # What the last check covered (None: nothing is checked yet), and what it found then.
        self._answer: CheckedScope | None = None
        self._found = 0
        # The last check was cancelled or failed.
        self._stopped = False
        # Something wrote to the library after the check.
        self._changed = False
        self.removable_paths: frozenset[Path] | None = None
        self._asked_scope: ScopeKey = ("", "")
        self._checked_scope: ScopeKey = ("", "")
        # Other tracks are selected in Library than the ones that were checked.
        self._selection_changed = False
        # What a check can compare, and of which scope.
        self._covers: tuple[ScopeKey, LookAlikeCoverage] | None = None
        self._counting: ScopeKey | None = None
        # Why nothing can be removed now (another job, Safe Mode).
        self.blocked = ""
        # How many moved copies Undo can put back.
        self.undoable = 0
        # The last thing that ended was a removal, not a check.
        self._done = False
        self.run = RunState()
        self.playing: Path | None = None
        self._selected_in_library = 0
        self._track = ""
        # The groups of a removal that runs: their choices wait.
        self._locked: frozenset[str] = frozenset()
        # The groups in the order in which the open group's Previous and Next go.
        self._order: tuple[str, ...] = ()
        self._chosen = ""
        self._history: list[_Change] = []
        self._hint = False
        # What the tool showed before Library opened it for one track.
        self._aside: _Results | None = None
        self._build_scope()
        self._build_list(session_factory)
        self.group = GroupView(duration)
        self.group.hide()
        self.add_below(self.group)
        policy = self.below.sizePolicy()
        policy.setVerticalPolicy(QSizePolicy.Policy.Expanding)
        self.below.setSizePolicy(policy)
        self._connect()
        self._age = QTimer(self)
        self._age.setInterval(_AGE_MS)
        self._age.timeout.connect(self._show_summary)
        self.filters.hide()
        self.splitter.hide()
        self.refresh()

    # Building ----------------------------------------------------------------------------------

    def _build_scope(self) -> None:
        self.cards = ScopeCards()
        self.folder_row = FilterRow(browse=True)
        self.folder_row.build(
            [
                ToolFilter(
                    "folder",
                    msg.LOOK_ALIKES_SCOPE_FOLDER(),
                    kind="text",
                    placeholder=msg.LOOK_ALIKES_FOLDER_HINT(),
                    browse="folder",
                )
            ],
            lambda text: text,
        )
        self.folder_row.hide()
        self.coverage = CoverageLine()
        self.fingerprint_missing = QPushButton()
        self.fingerprint_missing.hide()
        self.add_scope(self.cards, self.folder_row, self.coverage, self.fingerprint_missing)
        self._show_scopes()

    def _build_list(self, session_factory: SessionFactory) -> None:
        self.chips = CountChips(
            [CountChip(value, _CHIPS[value][0](), _CHIPS[value][1]()) for value in FILTERS]
        )
        self.add_filters(self.chips)
        holder = QWidget()
        column = QVBoxLayout(holder)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        self.table = QTableView()
        self.table.setObjectName("lookAlikesTable")
        self.table.setAccessibleName(msg.LOOK_ALIKES_GROUPS())
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setItemDelegateForColumn(SURE, StateBadgeDelegate(self.table))
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        PersistentTableBehavior(
            self.table,
            session_factory,
            table_id="look-alike-groups",
            default_widths=_WIDTHS,
            default_sort_column=SURE,
            server_sort=self._sort,
            fit=_fit(),
        )
        install_fit_menu(self.table)
        column.addWidget(self.table, 1)
        self.compare_button = QPushButton(msg.LOOK_ALIKES_COMPARE())
        self.compare_button.setObjectName("lookAlikesCompareButton")
        self.compare_button.setProperty("kind", "primary")
        self.compare_button.setProperty("actionIcon", "none")
        self.compare_button.setToolTip(msg.LOOK_ALIKES_COMPARE_TIP())
        column.addWidget(self.compare_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.set_body(holder)

    def _connect(self) -> None:
        self.cards.changed.connect(lambda _value: self._scope_changed())
        self.folder_field.textChanged.connect(lambda _text: self.refresh())
        self.folder_row.submitted.connect(self.summary.check_button.click)
        self.summary.check_button.clicked.connect(lambda: self.check_asked.emit())
        self.chips.chosen.connect(self._show_chip)
        self.table.activated.connect(lambda index: self.open_group(self.model.key_at(index)))
        self.table.selectionModel().currentRowChanged.connect(self._row_chosen)
        self.model.modelReset.connect(self._restore_row)
        self.compare_button.clicked.connect(lambda: self.open_group(self._chosen))
        self.bar.all_button.clicked.connect(lambda: self.keep_suggested_in_sure_groups())
        view = self.group
        view.list_button.clicked.connect(lambda: self.show_list())
        view.previous_button.clicked.connect(lambda: self.step(-1))
        view.next_button.clicked.connect(lambda: self.step(1))
        view.suggested_button.clicked.connect(lambda: self.keep_suggested())
        view.all_button.clicked.connect(lambda: self.keep_all())
        view.undo_button.clicked.connect(lambda: self.undo_choice())
        view.bytes_button.clicked.connect(lambda: self.bytes_asked.emit(self.open_key))
        view.keep_chosen.connect(self.choose)
        view.play_asked.connect(self._play)
        view.key_pressed.connect(self._key)
        view.moved_to.connect(self._bring_into_view)
        self.on_write(
            self.bar.apply_button, "remove copies", self.remove_asked.emit, self.marked_copies
        )
        self.on_write(
            self.bar.undo_button,
            "put removed copies back",
            self.undo_asked.emit,
            lambda: self.undoable,
        )

    # Scope -------------------------------------------------------------------------------------

    @property
    def folder(self) -> str:
        """The folder the person typed or chose."""

        return self.folder_field.text().strip()

    @property
    def folder_field(self) -> QLineEdit:
        return cast(QLineEdit, self.folder_row.widgets["folder"])

    @property
    def scope_value(self) -> str:
        """ "all", "selected", "folder" or "" before one is chosen."""

        return self.cards.value()

    @property
    def checked(self) -> bool:
        return self._answer is not None

    @property
    def checked_selection(self) -> bool:
        """The shown answer is about tracks that were selected in Library."""

        return self.checked and not self._track and self._checked_scope[0] == "selected"

    def set_selected(self, count: int, *, changed: bool = False) -> None:
        """How many tracks are selected in Library, and whether they are other ones than those
        that were checked."""

        if (count, changed) != (self._selected_in_library, self._selection_changed):
            self._selected_in_library, self._selection_changed = count, changed
            self._show_scopes()
            self.refresh()

    def _show_scopes(self) -> None:
        chosen = self.cards.value() if self.cards.cards else ""
        count = self._selected_in_library
        self.cards.set_choices(
            [
                ScopeChoice("all", msg.LOOK_ALIKES_SCOPE_ALL(), msg.LOOK_ALIKES_SCOPE_ALL_NOTE()),
                ScopeChoice(
                    "selected",
                    msg.LIBRARY_SCOPE_NAMED(count=count)
                    if count
                    else msg.LOOK_ALIKES_SCOPE_SELECTED(),
                    msg.LOOK_ALIKES_CONTEXT() if count else msg.LOOK_ALIKES_SCOPE_SELECTED_NONE(),
                ),
                ScopeChoice(
                    "folder", msg.LOOK_ALIKES_SCOPE_FOLDER(), msg.LOOK_ALIKES_SCOPE_FOLDER_NOTE()
                ),
            ]
        )
        self.cards.blockSignals(True)
        self.cards.set_value(chosen or "all")
        self.cards.blockSignals(False)

    def _scope_changed(self) -> None:
        if self.checked_selection and self.scope_value != "selected":
            self._say_marks_off(self.forget_results())
            self.removable_paths = None
        self.folder_row.setVisible(self.scope_value == "folder")
        self.refresh()
        self.scope_chosen.emit()

    def show_track(self, name: str) -> None:
        """Look for the copies of one Library track (``name``), or of the chosen scope ("")."""

        if bool(name) != bool(self._track):
            aside, self._aside = self._aside, None
            if name:
                self._aside = self._put_aside()
                lost = self.forget_results()
            else:
                lost = self.forget_results()
                self._bring_back(aside)
        else:
            lost = self.forget_results() if name != self._track else 0
        self._track = name
        self.show_list()
        self._say_marks_off(lost)

    def _say_marks_off(self, lost: int) -> None:
        if lost:
            self._say(msg.LOOK_ALIKES_MARKS_OFF(n=lost))

    def _put_aside(self) -> _Results:
        """The tool's own groups and choices, kept while one track's copies are shown."""

        self.model.put_aside()
        return _Results(
            self._answer,
            self._found,
            self._history,
            self._checked_scope,
            self._changed,
            self._stopped,
        )

    def _bring_back(self, kept: _Results | None) -> None:
        if kept is None:
            return
        self._answer, self._found = kept.answer, kept.found
        self._history = kept.history
        self._checked_scope = kept.scope
        self._changed, self._stopped = kept.changed, kept.stopped
        self.model.bring_back()

    def counting_coverage(self, pending: bool) -> None:
        self._covers = None
        self._counting = self.scope_key() if pending else None
        self._show_coverage()

    def show_coverage(self, scope: ScopeKey, coverage: LookAlikeCoverage) -> None:
        """What a check of ``scope`` can compare. It is not shown for any other scope."""

        self._counting = None
        self._covers = scope, coverage
        self._show_coverage()

    def _show_coverage(self) -> None:
        """Before a check. After it the summary says what was compared."""

        words = ""
        if self._counting == self.scope_key() and not self.answered:
            words = joined.COUNTING()
        elif self._covers is not None and not self.answered:
            scope, coverage = self._covers
            words = answer.coverage_words(coverage) if scope == self.scope_key() else ""
        self.coverage.show_text(words)
        waiting = 0
        if self.answered and self._answer and not self._changed:
            waiting = self._answer.coverage.gaps.get("waiting", 0)
        elif words and self._covers:
            waiting = self._covers[1].gaps.get("waiting", 0)
        self.fingerprint_missing.setText(msg.DUP_MISSING_PRINTS(n=waiting))
        self.fingerprint_missing.setVisible(bool(waiting))
        self.fingerprint_missing.setEnabled(not self.run.kind and not self.blocked)

    def scope_key(self) -> ScopeKey:
        """The chosen scope. Until one is chosen the page speaks of the whole Library."""

        value = self.scope_value or "all"
        return value, self.folder if value == "folder" else ""

    @property
    def whole(self) -> bool:
        """The last check compared every track with every other."""

        return self._answer is not None and self._answer.complete

    @property
    def answered(self) -> bool:
        """The last check was about the scope that is chosen now."""

        return self.checked and not self._another_scope()

    def _another_scope(self) -> bool:
        if not self.checked or self._track:
            return False
        now = self.scope_key()
        return now != self._checked_scope or (now[0] == "selected" and self._selection_changed)

    def check_started(self) -> None:
        """The groups that arrive next are the ones of the scope as it is now."""

        self._asked_scope = self.scope_key()

    def check_stopped(self) -> None:
        """The check failed or was cancelled without a list of its own."""

        self._stopped, self._done = True, False
        self.refresh()

    def _out_of_date(self) -> str:
        """Why the listed groups are not the ones a check would list now ("": they are)."""

        if not self.checked:
            return ""
        if self._another_scope():
            return msg.TOOL_PAGE_STALE_SCOPE()
        return msg.LOOK_ALIKES_STALE() if self._changed else ""

    def _scope_problem(self) -> str:
        """Why Check waits ("": it does not)."""

        value = self.scope_value
        if self._track:
            return ""
        if not value:
            return msg.TOOL_PAGE_SCOPE_NONE()
        if value == "selected" and not self._selected_in_library:
            return msg.LOOK_ALIKES_SCOPE_EMPTY()
        if value == "folder" and not self.folder:
            return msg.LOOK_ALIKES_FOLDER_EMPTY()
        return ""

    def _scope_words(self) -> str:
        if self._track:
            return msg.LOOK_ALIKES_SCOPE_TRACK(name=self._track)
        card = self.cards.cards.get(self.scope_value)
        return msg.TOOL_PAGE_FACT_CHOOSE() if card is None else card.choice.title

    # Results -----------------------------------------------------------------------------------

    def show_checked(
        self,
        found: Sequence[LookAlike],
        covered: CheckedScope,
        same: Mapping[str, LookAlike] | None = None,
    ) -> None:
        """What a check found, and what it covered. ``same``: see ``LookAlikesModel.show``."""

        self._answer, self._found = covered, len(found)
        self._stopped, self._done = covered.part is not None, False
        self._changed = self._selection_changed = False
        self._checked_scope = self._asked_scope
        self._history = []
        self.group.forget_bytes()
        lost = self.model.show(found, same=same)
        self._after_groups_changed()
        if self._track and found:
            self.open_group(found[0].key)
        self._say_marks_off(lost)

    def forget_results(self) -> int:
        """Another track or scope: nothing is checked yet. How many marks this took off."""

        self._answer, self._found = None, 0
        self._changed = self._stopped = False
        self._history = []
        lost = self.model.show((), keep_removed=False)
        self.show_list()
        return lost

    def set_stale(self) -> None:
        """Something else changed the library after the check."""

        if self._aside is not None:
            self._aside.changed = True
        if self.checked and not self._changed:
            self._changed = True
            self.refresh()

    def read_again(self, keys: Iterable[str], found: Iterable[LookAlike]) -> None:
        """What a removal or its Undo left of these groups. Older choices can't come back."""

        touched = set(keys)
        self.group.forget_bytes(touched)
        self.model.read_again(touched, found)
        self._history = _without(self._history, touched)
        if self._aside is not None:
            self._aside.history = _without(self._aside.history, touched)
        self._after_groups_changed()

    def _after_groups_changed(self) -> None:
        row = self.model.group(self.open_key) if self.in_group else None
        if row is not None:
            self.group.show_group(row, self._place(row.key))
        elif self.in_group:
            self.show_list()
        self.refresh()

    # The list ----------------------------------------------------------------------------------

    def _sort(self, column: int, descending: bool) -> None:
        self.model.sort_by(column, descending)

    def _show_chip(self, chip: str) -> None:
        self.model.set_chip(chip)
        self.refresh()

    def show_chip(self, chip: str) -> None:
        self.chips.set_value(chip)
        self._show_chip(chip)

    def _row_chosen(self, *_rows: object) -> None:
        self._chosen = self.model.key_at(self.table.currentIndex())
        self.compare_button.setEnabled(bool(self._chosen))

    def _restore_row(self) -> None:
        """After the list changed: the same group again, else the first one."""

        place = max(0, self.model.place(self._chosen))
        if self.model.rowCount():
            index = self.model.index(place, 0)
            self.table.selectionModel().setCurrentIndex(
                index,
                QItemSelectionModel.SelectionFlag.ClearAndSelect
                | QItemSelectionModel.SelectionFlag.Rows,
            )
            self.table.scrollTo(index)
        self._row_chosen()

    # One group ---------------------------------------------------------------------------------

    @property
    def in_group(self) -> bool:
        return not self.group.isHidden()

    @property
    def open_key(self) -> str:
        """The group whose copies are shown ("" in the list)."""

        row = self.group.row
        return "" if row is None or not self.in_group else row.key

    def _place(self, key: str) -> GroupPlace:
        at = self._order.index(key) if key in self._order else 0
        return GroupPlace(at, max(1, len(self._order)))

    def open_group(self, key: str) -> None:
        """Show a group's copies. Previous and Next then follow the list as it is now."""

        row = self.model.group(key)
        if row is None:
            return
        if not self.in_group:
            self._order = self.model.listed()
        if key not in self._order:
            self._order = (key,)
        self._chosen = key
        self.group.show()
        self.group.show_group(row, self._place(key))
        for card in self.group.cards:
            allowed = self.removable_paths is None or card.path in self.removable_paths
            card.choice.setEnabled(allowed)
            card.choice.setToolTip("" if allowed else msg.LOOK_ALIKES_CONTEXT())
        self.group.set_playing(self.playing)
        self.group.list_button.setVisible(not self._track)
        self.refresh()
        self.group.focus_copy()
        self._clear_hint()

    def show_list(self) -> None:
        """Back to the groups, listed anew after the choices."""

        was_open = self.in_group
        self.group.hide()
        self.group.row = None
        if was_open:
            self.model.changed()
        self.refresh()
        if was_open:
            # Only now the table is visible, so the next key reaches it.
            self.table.setFocus(Qt.FocusReason.OtherFocusReason)

    def step(self, by: int) -> bool:
        """The group before or after the open one. False at an end of the list."""

        at = self._place(self.open_key).at + by
        while 0 <= at < len(self._order):
            if self.model.group(self._order[at]) is not None:
                self.open_group(self._order[at])
                return True
            at += by
        return False

    def step_undecided(self) -> None:
        at = self._place(self.open_key).at
        for key in (*self._order[at + 1 :], *self._order[:at]):
            row = self.model.group(key)
            if row is not None and row.under("open"):
                self.open_group(key)
                return
        self._say(msg.LOOK_ALIKES_NO_UNDECIDED())

    def _bring_into_view(self, card: CopyPanel) -> None:
        self.page_scroll.ensureWidgetVisible(card, 0, 12)

    def _escape(self) -> None:
        if self.in_group and not self._track:
            self.show_list()
            return
        super()._escape()

    # Choices -----------------------------------------------------------------------------------

    def choose(self, path: Path, keep: bool) -> bool:
        """Keep or remove one copy of the open group. One copy always stays."""

        row = self.group.row
        if row is None or row.gone or row.found.member(path) is None:
            return False
        marked = row.marked - {path} if keep else row.marked | {path}
        if len(marked) >= len(row.found.members):
            self.group.refresh()  # the pressed Remove goes back to Keep
            self._say(msg.LOOK_ALIKES_ONE_STAYS())
            return False
        return self._decide(row, frozenset(marked))

    def keep_only(self, path: Path) -> None:
        """Keep this copy, mark the others, and go on to the next group."""

        row = self.group.row
        if row is None or row.gone or row.found.member(path) is None:
            return
        if self._decide(row, row.found.others(path)):
            self.step(1)

    def keep_suggested(self) -> None:
        row = self.group.row
        if row is None or row.gone:
            return
        if row.found.suggested is None:
            self._say(msg.LOOK_ALIKES_NO_SUGGESTION())
            return
        if self._decide(row, row.found.goes_for_suggested):
            self.step(1)

    def keep_all(self) -> None:
        row = self.group.row
        if row is not None and not row.gone:
            self._decide(row, frozenset())

    def _decide(self, row: GroupRow, remove: frozenset[Path]) -> bool:
        if self.removable_paths is not None and not remove <= self.removable_paths:
            self.group.refresh()
            self._say(msg.LOOK_ALIKES_CONTEXT())
            return False
        if row.key in self._locked:
            self.group.refresh()
            self._say(msg.LOOK_ALIKES_LOCKED())
            return False
        self._history.append(((row.key, row.remove),))
        self.model.decide(row.key, remove)
        self.group.refresh()
        self._clear_hint()
        self.refresh()
        return True

    def keep_suggested_in_sure_groups(self) -> None:
        """Mark the other copies of every sure group that has no decision yet."""

        others = {
            row.key: row.found.goes_for_suggested
            for row in self.model.groups()
            if row.under("sure")
            and row.key not in self._locked
            and row.found.suggested
            and (
                self.removable_paths is None
                or row.found.others(row.found.suggested) <= self.removable_paths
            )
        }
        if not others:
            return
        self._history.append(tuple((key, None) for key in others))
        for key, copies in others.items():
            self.model.decide(key, copies)
        self._after_batch()
        self.outcome.show_outcome(
            msg.LOOK_ALIKES_SURE_MARKED(n=sum(map(len, others.values()))),
            "neutral",
            [(msg.LOOK_ALIKES_SURE_UNDO(), self.undo_choice)],
        )
        self._hint = True

    def undo_choice(self) -> None:
        """Take back the last choice, and show its group when one is open."""

        if not self._history:
            self._say(msg.LOOK_ALIKES_NO_CHOICE())
            return
        if any(key in self._locked for key, _before in self._history[-1]):
            self._say(msg.LOOK_ALIKES_LOCKED())
            return
        change = self._history.pop()
        for key, before in change:
            if self.model.group(key) is not None:
                self.model.decide(key, before)
        self._clear_hint()
        if self.in_group and len(change) == 1 and self.model.group(change[0][0]) is not None:
            self.open_group(change[0][0])
        self._after_batch()

    def _after_batch(self) -> None:
        if self.in_group:
            self.group.refresh()
        else:
            self.model.changed()
        self.refresh()

    def _key(self, action: str) -> None:
        view = self.group
        if action.isdigit():
            row = view.row
            if row is not None and int(action) <= len(row.found.members):
                self.keep_only(row.found.members[int(action) - 1].path)
            return
        if action == "keep" and self._k_is_previous():
            action = "previous"
        if action in {"keep", "remove"}:
            if view.current is not None:
                self.choose(view.current, action == "keep")
            return
        {
            "next": lambda: self.step(1),
            "previous": lambda: self.step(-1),
            "undecided": self.step_undecided,
            "left": lambda: view.step_copy(-1),
            "right": lambda: view.step_copy(1),
            "play": lambda: self._play(view.current),
            "switch": self._switch,
            "suggested": self.keep_suggested,
            "undo": self.undo_choice,
        }[action]()

    def _say(self, text: str) -> None:
        """A short answer to a choice that did nothing. The next choice clears it."""

        self.outcome.show_outcome(text, "neutral")
        self._hint = True

    def _clear_hint(self) -> None:
        if self._hint:
            self._hint = False
            self.outcome.show_outcome("")

    # Listening ---------------------------------------------------------------------------------

    def _play(self, path: Path | None) -> None:
        if path is not None:
            self.play_asked.emit(path)

    def _switch(self) -> None:
        """Play the copy after the one that plays, from the same place."""

        cards = [card for card in self.group.cards if not card.went]
        if not cards:
            return
        paths = [card.path for card in cards]
        now = self.playing if self.playing in paths else self.group.current
        at = paths.index(now) if now in paths else -1
        wanted = paths[(at + 1) % len(paths)]
        self.group.focus_copy(wanted)
        self.switch_asked.emit(wanted, tuple(paths))

    def show_playback(self, message: str, active: bool) -> None:
        """What the player says about a copy; nothing plays any more when not ``active``."""

        if not active:
            self.set_playing(None)
        self.group.show_playback(message)

    def set_playing(self, path: Path | None) -> None:
        self.playing = path
        self.group.set_playing(path)

    # Removing ----------------------------------------------------------------------------------

    def marked_copies(self) -> tuple[Path, ...]:
        """Every copy marked for removal: what a click on Remove is about."""

        return tuple(
            member.path
            for row in self.model.marks()
            for member in row.found.members
            if member.path in row.marked
        )

    def lock(self, keys: Iterable[str]) -> None:
        """These groups are part of a removal: their choices wait until it ends."""

        self._locked = frozenset(keys)

    def set_undoable(self, copies: int) -> None:
        self.undoable = copies
        self._done = copies > 0
        self._stopped = self._stopped and not copies
        self.refresh()

    def set_blocked(self, reason: str) -> None:
        if reason != self.blocked:
            self.blocked = reason
            self.refresh()

    def show_run(self, run: RunState) -> None:
        """What runs now; ``RunState()`` when nothing does."""

        line = self.run_line
        started = run.kind != self.run.kind or run.paused != self.run.paused
        self.run = run
        line.setVisible(bool(run.kind))
        if run.kind:
            if started:
                writes = run.kind == "remove"
                note = msg.TOOL_PAGE_RUN_NOTE_WRITES() if writes else msg.TOOL_PAGE_RUN_NOTE()
                line.set_step(run.title, note, writes=writes)
            line.progress_bar.setRange(0, run.total or 0)
            line.progress_bar.setValue(run.done)
            line.progress_bar.setVisible(not run.paused or bool(run.total))
            line.progress_label.setText(run.line)
            line.progress_label.setVisible(bool(run.line))
            for button, shown, tip in (
                (line.pause_button, run.can_pause, run.pause_tip),
                (line.continue_button, run.can_continue, run.continue_tip),
                (line.cancel_button, run.can_cancel, run.cancel_tip),
            ):
                button.setVisible(shown)
                if tip:
                    button.setToolTip(tip)
        if started:
            self.refresh()

    # What the page says ------------------------------------------------------------------------

    def refresh(self) -> None:
        """The parts that follow the results, the choices and the run."""

        opened = self.in_group
        busy = bool(self.run.kind) and not self.run.paused
        self.scope.setVisible(not opened and not self._track)
        stale = self._out_of_date()
        self._show_summary()
        self._show_coverage()
        self.summary.setVisible(not opened or bool(stale))
        self.filters.setVisible(self.checked and not opened)
        self.splitter.setVisible(self.checked and not opened)
        # Before a check it holds the free room, so the parts above keep together.
        self.below.setVisible(opened or not self.checked)
        counts = self.model.counts()
        self.chips.set_counts(counts)
        problem = self._scope_problem()
        check = self.summary.check_button
        check.setText(msg.TOOL_PAGE_CHECK_AGAIN() if self.checked else msg.TOOL_PAGE_CHECK())
        check.setEnabled(not problem and not busy)
        check.setToolTip(problem or msg.TOOL_PAGE_CHECK_TIP())
        self.group.undo_button.setEnabled(bool(self._history))
        self.group.bytes_button.setEnabled(not self.run.kind and not self.blocked)
        self.compare_button.setEnabled(bool(self._chosen) and self.model.rowCount() > 0)
        self._show_bar(counts, busy)
        self._show_steps(counts)

    def _show_summary(self) -> None:
        """What the last check proves, and when it was made."""

        if not self.isVisible():
            self._age.stop()
        elif not self._age.isActive():
            self._age.start()
        covered = self._answer
        stale = self._out_of_date()
        self.summary.set_stale(stale)
        self.summary.headline_label.setText(
            msg.TOOL_PAGE_NOT_CHECKED()
            if covered is None
            else answer.headline(
                covered,
                self._found,
                whole=not self._track and self._checked_scope[0] == "all",
                out_of_date=bool(stale),
            )
        )
        note = (
            msg.LOOK_ALIKES_CHECK_NOTE()
            if covered is None
            else answer.note(covered, nothing=not self._found)
        )
        problem = self._scope_problem()
        self.summary.note_label.setText(f"{problem} {note}" if problem else note)

    def _show_bar(self, counts: Mapping[str, int], busy: bool) -> None:
        bar = self.bar
        copies = sum(len(row.marked) for row in self.model.marks())
        waiting = bool(self.run.kind)
        another_scope = self._another_scope()
        bar.set_selection(
            msg.LOOK_ALIKES_MARKED_BAR(n=copies) if copies else msg.LOOK_ALIKES_NONE_MARKED()
        )
        if self.blocked:
            why = self.blocked
        elif not self.checked:
            why = msg.LOOK_ALIKES_WHY_CHECK()
        elif self.run.paused:
            why = msg.LOOK_ALIKES_WHY_PAUSED()
        elif waiting:
            why = msg.LOOK_ALIKES_WHY_WAIT()
        elif another_scope:
            why = msg.TOOL_PAGE_STALE_SCOPE()
        elif self._stopped and not copies:
            why = msg.LOOK_ALIKES_UNFINISHED()
        elif not self._found and self._answer is not None:
            why = (
                msg.LOOK_ALIKES_FINGERPRINT_FIRST()
                if self._answer.coverage.gaps.get("waiting")
                else msg.LOOK_ALIKES_NO_COPIES()
            )
        elif not copies:
            why = msg.LOOK_ALIKES_WHY_MARK()
        elif copies > REMOVE_COPIES:
            why = msg.LOOK_ALIKES_WHY_LIMIT(limit=REMOVE_COPIES)
        else:
            why = msg.LOOK_ALIKES_WHY_READY()
        bar.set_apply(
            msg.LOOK_ALIKES_REMOVE_N(n=copies) if copies else msg.LOOK_ALIKES_REMOVE(),
            why,
            enabled=bool(copies) and not waiting and not another_scope and not self.blocked,
            kind="remove",
        )
        sure = counts["sure"]
        bar.all_button.setVisible(self.checked and sure > 0 and not self.in_group)
        bar.all_button.setText(msg.LOOK_ALIKES_KEEP_SURE(n=sure))
        bar.all_button.setToolTip(msg.LOOK_ALIKES_KEEP_SURE_TIP())
        bar.all_button.setEnabled(not busy)
        bar.done.setVisible(self.undoable > 0)
        bar.undo_button.setText(msg.LOOK_ALIKES_PUT_BACK(n=max(1, self.undoable)))
        bar.undo_button.setToolTip(msg.LOOK_ALIKES_PUT_BACK_TIP())
        bar.undo_button.setEnabled(not waiting and not self.blocked)

    def _show_steps(self, counts: Mapping[str, int]) -> None:
        kind = self.run.kind
        marked = bool(self.model.marks())
        step = (
            PAGE_CHECK
            if kind == "check"
            else PAGE_APPLY
            if kind in {"plan", "remove"}
            else PAGE_CHECK
            if self._stopped and not marked
            else PAGE_DONE
            if self._done and not marked
            else PAGE_REVIEW
            if self.checked
            else PAGE_SCOPE
        )
        groups = sum(1 for row in self.model.groups() if not row.gone)
        facts = {
            PAGE_SCOPE: self._scope_words(),
            PAGE_CHECK: msg.TOOL_PAGE_FACT_CHECKING()
            if kind == "check" and not self.run.paused
            else msg.TOOL_PAGE_FACT_PAUSED()
            if kind == "check"
            else msg.TOOL_PAGE_FACT_UNFINISHED()
            if self._stopped
            else msg.TOOL_PAGE_FACT_READS()
            if self._answer is None
            else answer.check_fact(self._answer),
            PAGE_APPLY: msg.TOOL_PAGE_FACT_PLANNING()
            if kind == "plan"
            else msg.TOOL_PAGE_FACT_WRITING()
            if kind == "remove" and not self.run.paused
            else msg.TOOL_PAGE_FILES(),
            PAGE_DONE: msg.TOOL_PAGE_FACT_UNDO(),
        }
        if self._answer is not None:
            facts[PAGE_REVIEW] = (
                msg.TOOL_PAGE_FACT_STALE()
                if self._out_of_date()
                else msg.LOOK_ALIKES_FACT_DECIDED(done=groups - counts["open"], total=groups)
                if groups
                else ""  # what it found is no group any more
                if self._found
                else answer.empty_fact(self._answer)
            )
        self.steps.set_facts(facts)
        stopped = self._stopped and step == PAGE_CHECK and kind != "check"
        # Tracks that were not compared: neither step may look as if it were done.
        open_steps = () if self._answer is None or self.whole else (PAGE_CHECK, PAGE_REVIEW)
        self.steps.set_current(step, stopped=stopped, partial=open_steps)


__all__ = ["LookAlikesPage", "RunKind", "RunState", "ScopeKey"]
