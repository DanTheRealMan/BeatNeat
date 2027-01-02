"""The frame around a tool: its keys, and the redesigned page every tool shares.

0.9.9: ``bind_tool_keys`` moved out of ``tool_run.py`` (which still offers it). ``ToolShell`` puts
the parts of a tool page in their places; it knows nothing about a tool. The shared results page
(``ToolRunPage``) fills one, and a tool with its own page (Trim, Genres) puts its body into one::

    shell = ToolShell(
        "Trim silence",
        "audio-trim",
        touches=("files", "undo"),
        writing=lambda: self.writing,  # the window stays open until the write has ended
        running=lambda: self.busy,  # Escape does not leave a running step
    )
    shell.add_scope(folder_row)
    shell.set_body(songs_table)
    shell.set_inspector(waveform)
    shell.on_write(shell.bar.apply_button, "trim songs", self.apply)
    shell.on_write(shell.bar.undo_button, "undo this change", self.undo)

``on_write`` asks at the click whether this window may write. A write that no such button starts
asks with ``write_refused`` first. Tools gives the page its ``write_blocker`` when it opens.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QHideEvent, QKeySequence, QResizeEvent, QShortcut, QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QPushButton,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui import review_messages as labels
from beatneat.ui.action_availability import ReadOnlyReason, ShownAction, ask_at_click
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.focus_order import order_focus
from beatneat.ui.page_parts import keep_out, show_with_page
from beatneat.ui.tool_action_bar import ToolActionBar
from beatneat.ui.tool_focus import ToolFocus, follow_steps
from beatneat.ui.tool_header import OUTSIDE, TEXT_WIDTH, ToolHeader, Touch, touch_words
from beatneat.ui.tool_read_only import ReadOnlyNotice
from beatneat.ui.tool_run_labels import back_to
from beatneat.ui.tool_status_line import CheckSummary, OutcomeCard, RunLine
from beatneat.ui.tool_steps import PAGE_APPLY, PAGE_STEP_NAMES, StepRail, page_step_names
from beatneat.ui.write_access_question import SameClick

WriteBlocker = Callable[[str, Callable[[], None]], str | None]


def bind_tool_keys(page: QWidget, back: QPushButton, *actions: QPushButton) -> QShortcut:
    """Escape goes back, and Enter presses the button that has the focus."""

    escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), page)
    escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
    escape.setAutoRepeat(False)
    escape.activated.connect(back.click)
    bind_enter(*actions)
    return escape


def bind_enter(*buttons: QPushButton) -> None:
    for button in buttons:
        enter = QShortcut(button)
        enter.setKeys([QKeySequence(Qt.Key.Key_Return), QKeySequence(Qt.Key.Key_Enter)])
        enter.setContext(Qt.ShortcutContext.WidgetShortcut)
        enter.setAutoRepeat(False)
        enter.activated.connect(button.click)


class ToolShell(QWidget):
    """A tool page: header, steps, notice, scope, status, results with a pane, and the bar.

    Its parts are public: ``header``, ``steps``, ``notice``, ``summary``, ``run_line``,
    ``outcome``, ``bar``. It keeps the navigation of ``ToolFormPage`` (``back_requested``,
    ``help_requested``, ``set_origin``, ``writing``), so the window treats both alike."""

    back_requested = Signal()
    help_requested = Signal(str)
    # The page came into view (again): what a setting decides may have changed meanwhile.
    shown = Signal()

    # The pane stands beside the results from this many average letters on, below it before.
    WIDE_LETTERS = 112

    def __init__(
        self,
        title: str = "",
        help_topic: str = "",
        *,
        description: str = "",
        touches: Sequence[Touch] = (),
        server: str = "",
        actions: bool = False,
        writing: Callable[[], bool] | None = None,
        running: Callable[[], bool] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        """``writing`` (a write runs: the window can't close) and ``running`` (any step runs:
        Escape stays on the page) are required unless the tool only reads. ``parent``: where the
        page will stand. Built there, hidden, its parts are styled once; a finished page that
        moves there is styled anew, and that took longer than all of its building."""

        super().__init__(parent)
        if parent is not None:
            keep_out(self)
        self.setObjectName("toolPage")
        self.resuming_part = False
        self.help_topic = help_topic
        self._writing = writing
        self._running = running
        # Why this window can't write now (``blocker(action, retry)``, as the page's own clicks
        # ask it); None: the tool needs no writing. The notice follows it.
        self.write_blocker: WriteBlocker | None = None
        # The check itself keeps what it finds, so it needs writing too.
        self.check_writes = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.page_scroll = QScrollArea()
        self.page_scroll.setObjectName("toolPageScroll")
        self.page_scroll.setWidgetResizable(True)
        self.page_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.page_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # No Tab stop of its own: Tab shows each part, and Page Down scrolls from any button.
        self.page_scroll.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        outer.addWidget(self.page_scroll, 1)
        content = QWidget()
        content.setObjectName("toolPageContent")
        self.page_scroll.setWidget(content)
        column = QVBoxLayout(content)
        column.setContentsMargins(0, 0, 0, 12)
        column.setSpacing(12)

        self.header = ToolHeader()
        self.header.back_button.clicked.connect(self.back_requested)
        self.header.help_button.clicked.connect(lambda: self.help_requested.emit(self.help_topic))
        column.addWidget(self.header)
        self.steps = StepRail()
        column.addWidget(self.steps)
        self.notice = ReadOnlyNotice()
        self.notice.switch_requested.connect(self._ask_for_writing)
        column.addWidget(self.notice)
        self.scope, self._scope_column = _part("toolPageScope")
        column.addWidget(self.scope)
        self.outcome = OutcomeCard()
        column.addWidget(self.outcome)
        self.summary = CheckSummary()
        column.addWidget(self.summary)
        self.run_line = RunLine()
        column.addWidget(self.run_line)
        self.filters, self._filter_column = _part("toolPageFilters")
        column.addWidget(self.filters)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setObjectName("toolPageSplitter")
        self.splitter.setChildrenCollapsible(False)
        self.splitter.installEventFilter(self)
        self._unshared = False  # ``_share`` waits for the splitter to come into view.
        self.body: QWidget | None = None
        self.inspector: QWidget | None = None
        column.addWidget(self.splitter, 1)
        self.below, self._below_column = _part("toolPageBelow")
        column.addWidget(self.below)

        self.bar = ToolActionBar()
        outer.addWidget(self.bar)
        self._settle = deferred_layout_timer(self, self._arrange)
        self._pane_fit = deferred_layout_timer(self, self._fit_inspector)
        # Parts come and go with the tool and its results: the Tab order follows them.
        self._reorder = deferred_layout_timer(self, lambda: order_focus(self))
        escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        escape.setAutoRepeat(False)
        escape.activated.connect(self._escape)
        bind_enter(
            self.header.back_button,
            self.summary.check_button,
            self.run_line.continue_button,
            self.bar.apply_button,
            self.bar.undo_button,
        )
        self.keyboard = ToolFocus(self)
        self.outcome.changed.connect(self.keyboard.later)
        self.run_line.changed.connect(self.keyboard.later)
        follow_steps(self.keyboard, self.summary.check_button, goal="results")
        follow_steps(self.keyboard, self.bar.apply_button, self.bar.undo_button, goal="card")
        follow_steps(
            self.keyboard,
            self.run_line.pause_button,
            self.run_line.continue_button,
            self.run_line.cancel_button,
        )
        self.set_origin(None)
        self.set_tool(
            title, description=description, touches=touches, server=server, actions=actions
        )

    # What the page is for ---------------------------------------------------------------------

    def set_tool(
        self,
        title: str,
        *,
        description: str = "",
        touches: Sequence[Touch] = (),
        server: str = "",
        actions: bool = False,
    ) -> None:
        """Name the tool and what it touches. A tool that only reads ends at Review and has a
        bar only for its More ``actions``; one that changes something outside BeatNeat has an
        amber Apply step."""

        writes = "reads" not in touches
        if writes and (self._writing is None or self._running is None):
            raise ValueError(
                "A tool page that changes something needs writing= and running=: without them "
                "the window can close during a write."
            )
        self.setAccessibleName(title)
        self.page_scroll.setAccessibleName(title)
        self.header.set_tool(title, description, touches, server=server)
        outside = next((touch for touch in touches if touch in OUTSIDE), None)
        self.steps.set_names(page_step_names(writes=writes))
        self.steps.set_write_step(
            PAGE_STEP_NAMES[PAGE_APPLY] if outside else None,
            touch_words(outside, server=server)[0] if outside else "",
        )
        self.changes_something = writes
        self.bar.set_reading(not writes)
        self.bar.done.set_only_here("undo_here" in touches)
        show_with_page(self.bar, writes or actions)

    def set_touches(self, touches: Sequence[Touch], *, server: str = "") -> None:
        """Say anew what the tool touches and how it is taken back, in the header's chips: an
        Undo can depend on what is listed or on a setting. The steps stay as ``set_tool`` made
        them."""

        self.header.touches.set_touches(touches, server=server)

    def resume_part(self, show: Callable[[], None]) -> None:
        """Switch back inside a tool. Preserve the form, including its scroll position."""
        bar = self.page_scroll.verticalScrollBar()
        position = bar.value()
        self.resuming_part = True
        try:
            show()
        finally:
            self.resuming_part = False
        bar.setValue(position)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._reorder.start()
        self.keyboard.watch(True)
        self.shown.emit()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self.keyboard.watch(False)

    def focusNextPrevChild(self, forward: bool) -> bool:
        """Tab goes down the page as it is read (header, scope, Check, filters, results, the pane,
        Apply), not in the order in which its parts were made."""

        order_focus(self)
        return super().focusNextPrevChild(forward)

    def set_origin(self, origin: str | None) -> None:
        """The workspace the tool was opened from; None is Tools."""

        self.header.set_back(back_to(origin))

    @property
    def writing(self) -> bool:
        return self._writing is not None and self._writing()

    # Where the focus goes ---------------------------------------------------------------------

    def focus_later(self) -> None:
        """The page was brought up to date: once it stands still, the focus goes to what the person
        waits for, or back to a control that can be used again (``tool_focus``)."""

        self.keyboard.later()

    def step_runs(self) -> bool:
        """Whether a step runs, or waits for Continue."""

        return not self.run_line.isHidden() or (self._running is not None and self._running())

    def reading_results(self) -> bool:
        """Whether the list is still read after a step. A page that says so calls ``focus_later``
        once the list is there."""

        return False

    def results_view(self) -> QWidget | None:
        """The list the person waits for after a check. None while it holds nothing."""

        body = self.body
        if body is None:
            return None
        views = body.findChildren(QAbstractItemView)
        if isinstance(body, QAbstractItemView):
            views = [body]
        return next((view for view in views if _holds_rows(view)), None)

    # Writing --------------------------------------------------------------------------------

    def undone_elsewhere(self, operations: Collection[str]) -> None:
        """0.9.10: Activity took these changes back. A page that offers their Undo itself, and does
        not read the journal when it is shown again, no longer offers it."""

    def refresh_write_access(self) -> None:
        """Show or hide the notice that this window only reads. It asks nothing."""

        reason = self._read_only_reason()
        self.notice.set_reason(
            reason,
            can_switch=isinstance(reason, ReadOnlyReason) and reason.ask is not None,
            check_writes=self.check_writes,
            applies=self.changes_something,
        )

    def _read_only_reason(self) -> str | None:
        if self.write_blocker is None:
            return None
        return self.write_blocker(
            ShownAction(labels.TOOL_PAGE_SWITCH_ACTION()), self.refresh_write_access
        )

    def on_write(
        self,
        button: QPushButton,
        action: str,
        run: Callable[[], object],
        targets: Callable[[], object] | None = None,
    ) -> None:
        """Let ``button`` start a step that writes. In a window that only reads the click says
        so and asks whether to switch (``action``: "trim songs"); once the window writes, the
        same click runs, unless ``targets()`` (what it acts on) changed meanwhile."""

        def click() -> None:
            name = button.text().replace("&", "").rstrip("…").strip()
            if button.isEnabled() and not self.write_refused(action, click, name, targets):
                self.keyboard.began(button, None if button is self.summary.check_button else "card")
                run()

        button.clicked.connect(lambda _checked=False: click())

    def write_refused(
        self,
        action: str,
        retry: Callable[[], None],
        button: str,
        targets: Callable[[], object] | None = None,
    ) -> bool:
        """At a click that writes: True when this window can't write now. The result card says
        why, and a read-only window asks whether to switch to writing."""

        if self.write_blocker is None:
            return False
        reason = ask_at_click(
            self.write_blocker(action, SameClick(retry, targets or (lambda: None), button))
        )
        if reason:
            self.outcome.show_outcome(str(reason), "danger")
        return bool(reason)

    def _ask_for_writing(self) -> None:
        """The notice's button: ask whether to switch this window to writing."""

        ask_at_click(self._read_only_reason())
        self.refresh_write_access()

    def _escape(self) -> None:
        # Escape never leaves a running step by accident; the Back button still does.
        if not self.writing and (self._running is None or not self._running()):
            self.back_requested.emit()

    # What the page holds ----------------------------------------------------------------------

    def add_scope(self, *widgets: QWidget) -> None:
        """What to check: cards, a folder, options, and the line with what they cover."""

        self._add(self.scope, self._scope_column, widgets)

    def add_filters(self, *widgets: QWidget) -> None:
        """What narrows the results: the chips, a search box."""

        self._add(self.filters, self._filter_column, widgets)

    def add_below(self, *widgets: QWidget) -> None:
        """Under the results: pages, a log."""

        self._add(self.below, self._below_column, widgets)

    def _add(self, part: QWidget, column: QVBoxLayout, widgets: Sequence[QWidget]) -> None:
        for widget in widgets:
            column.addWidget(widget)
        show_with_page(part, True)
        self._reorder.start()

    def set_body(self, body: QWidget | None) -> None:
        """The results: a table, or the tool's own content; None: nothing."""

        if self.body is not None and self.body is not body:
            self.body.setParent(None)
        self.body = body
        if body is None:
            return
        body.hide()  # Else the splitter measures it now, with every part in it.
        self.splitter.insertWidget(0, body)
        show_with_page(body, True)
        self._share()
        self._reorder.start()

    def set_inspector(self, inspector: QWidget | None) -> None:
        """The pane beside the results (``WhyInspector``, a picture); None: no pane."""

        if self.inspector is not None and self.inspector is not inspector:
            self.inspector.removeEventFilter(self)
            self.inspector.hide()
            self.inspector.setParent(None)
        self.inspector = inspector
        if inspector is not None:
            if self.splitter.indexOf(inspector) < 0:
                self.splitter.addWidget(inspector)
                inspector.installEventFilter(self)
            show_with_page(inspector, True)
        self._share()
        self._reorder.start()

    @property
    def wide(self) -> bool:
        return self.splitter.orientation() == Qt.Orientation.Horizontal

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._settle.start()

    def _arrange(self) -> None:
        wide = self.width() >= self.WIDE_LETTERS * self.fontMetrics().averageCharWidth()
        if wide == self.wide:
            return
        self.splitter.setOrientation(Qt.Orientation.Horizontal if wide else Qt.Orientation.Vertical)
        self._share()

    def _share(self) -> None:
        if self.body is not None:
            self.body.setMinimumHeight(max(140, self.body.minimumHeight()))
        if self.inspector is not None:
            self._fit_inspector()
            self.inspector.setMinimumWidth(240 if self.wide else 0)
        # Sharing the room measures all that stands there: a page that opens with a question
        # instead of its results need not do that.
        self._unshared = not self.splitter.isVisible()
        if self.splitter.count() > 1 and not self._unshared:
            self.splitter.setStretchFactor(0, 5)
            self.splitter.setStretchFactor(1, 2)
            self.splitter.setSizes([700, 290] if self.wide else [300, 170])

    def _fit_inspector(self) -> None:
        """Under the results the pane is never lower than what it holds needs (buttons on two
        lines, a large text size); the page scrolls instead."""

        pane = self.inspector
        if pane is None:
            return
        height = 0
        if not self.wide:
            height = 140
            if (layout := pane.layout()) is not None:
                needed = layout.totalMinimumSize().height()
                if layout.hasHeightForWidth():
                    needed = max(needed, layout.totalMinimumHeightForWidth(pane.width()))
                height = max(height, needed)
        if height != pane.minimumHeight():
            pane.setMinimumHeight(height)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.inspector and event.type() in (
            QEvent.Type.LayoutRequest,
            QEvent.Type.Resize,
        ):
            self._pane_fit.start()
        elif watched is self.splitter and self._unshared and event.type() == QEvent.Type.Show:
            self._share()
        return super().eventFilter(watched, event)


def _holds_rows(view: QAbstractItemView) -> bool:
    model = view.model()
    reached = bool(view.focusPolicy() & Qt.FocusPolicy.TabFocus)
    return reached and view.isVisible() and model is not None and model.rowCount() > 0


def _part(name: str) -> tuple[QWidget, QVBoxLayout]:
    part = QWidget()
    part.setObjectName(name)
    column = QVBoxLayout(part)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(8)
    part.hide()
    return part, column


__all__ = ["TEXT_WIDTH", "ToolShell", "bind_enter", "bind_tool_keys"]
