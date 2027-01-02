"""Home's Configuration and health card: needs first, then the checks in groups (0.8.59).

Layout by width

* **"N need you"** leads the card when something needs the user: a red-outlined strip with one
  row per need, each as its sentence (``StatusRow.need``), why, its age or deadline and one Fix
  button that opens where it is fixed. Failing checks (a server that does not answer) come first
  with a solid red tile and a cross; then the most overdue or the soonest deadline. A click
  anywhere on a need's row does what its button does.
* **The other checks** follow under Library & storage, Identification, Media servers and This
  computer. Each group's line counts what works, what is off or for information, and what needs
  the user (listed above); each check has its icon, its detail and, on the right, a status icon
  with "checked 5 min ago" (or its state, when that is what matters).
* **Nothing needs you:** one calm "Everything is working" line instead of the strip.
* **Narrow cards**: each group folds to its heading, since its needs are listed above; the
  heading (click, Enter or Space) opens or folds that group, and **Show all** opens them all.

0.8.62: the card has no "N need you" badge beside its heading
any more; its strip, just below, says the same and lists each need. The other workspaces have the
Needs you button in their title rows (``ui/needs_you.py``).

Nothing here changes files, so nothing is amber: a need is a red outline and a failure is solid
red. Compact Home (one or two columns) lists every need and the
main checks, with **Show all**; wide Home lists every check. Narrow cards put a need's age and
button under its sentence. Every row that opens somewhere takes the keyboard focus (Tab, then
Enter or Space), in reading order after the card's header.

The card builds its rows only once the first facts arrive (never at start-up) and keeps them
across refreshes, updating them in place; it reads nothing itself.
"""

from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime
from itertools import pairwise

from PySide6.QtCore import Property, QEvent, QObject, QSize, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent, QPaintEvent, QResizeEvent
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.messages import viewing_draft
from beatneat.ui import messages_home as home_words
from beatneat.ui import review_messages as msg
from beatneat.ui.action_icons import NO_ACTION_ICON
from beatneat.ui.deferred_layout import (
    DeferredSteps,
    deferred_layout_timer,
    showing_together,
    width_with_scrollbar_room,
)
from beatneat.ui.design_system import GlyphLabel
from beatneat.ui.home_dashboard import (
    STATUS_GROUPS,
    StatusRow,
    freshness,
    ordered_needs,
)
from beatneat.ui.home_glyphs import HomeGlyph
from beatneat.ui.home_health_icons import HealthIcon, IconTile
from beatneat.ui.layout_items import is_spacer, layout_widgets
from beatneat.ui.widget_paint import widget_painter
from beatneat.ui.window_text import local_stamp

# Each group's icon in its line.
GROUP_ICONS: dict[str, str] = {
    "Library & storage": "database",
    "Identification": "search",
    "Media servers": "tv",
    "This computer": "laptop",
}
# Below this width the card is narrow: a need's age and button go under its sentence.
NARROW_WIDTH = 640


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    if isinstance(widget, QFrame):
        # 0.8.62: a frame takes its border's width only on a style change, so a property that
        # changes the border (the first group's header has no top line) needs one; without it
        # the header kept a 1 px room for a line it no longer drew until the next theme switch.
        QApplication.sendEvent(widget, QEvent(QEvent.Type.StyleChange))
    widget.update()


def _set_property(widget: QWidget, name: str, value: object) -> None:
    if widget.property(name) != value:
        widget.setProperty(name, value)
        _repolish(widget)


def _group_of(fact: StatusRow) -> str:
    return fact.group if fact.group in STATUS_GROUPS else STATUS_GROUPS[-1]


# The shell matches notices and existing rows by their English keys. Translate only
# the captions in this card, leaving provider names and notice titles intact.
_CHECK_NAMES = {
    item.text: item
    for item in (
        msg.HOME_WRITING,
        msg.HOME_SERVER,
        msg.HOME_PROFILE,
        msg.HOME_UPDATES,
        msg.HOME_OTHER_SERVERS,
        msg.HOME_DATABASE,
        msg.HOME_DB_BACKUP,
        msg.HOME_RECOVERY,
        msg.HOME_DISK_SPACE,
        msg.HOME_FINGERPRINTS,
        msg.HOME_ACOUSTID,
        msg.HOME_ASSISTANT,
        msg.HOME_LIBRARY_SCAN,
        msg.HOME_LIBRARY_COVERAGE,
    )
}
_GROUP_NAMES = {
    item.text: item
    for item in (
        msg.HOME_LIBRARY_STORAGE,
        msg.HOME_IDENTIFICATION,
        msg.HOME_MEDIA,
        msg.HOME_COMPUTER,
    )
}


def check_name(fact: StatusRow) -> str:
    item = _CHECK_NAMES.get(fact.label)
    return item() if item is not None and not fact.banner else fact.label


def _key(fact: StatusRow) -> tuple[str, str]:
    return fact.label, fact.destination


def _needs_you(count: int) -> str:
    return msg.HOME_NEEDS(n=count)


def _shown_ages(facts: tuple[StatusRow, ...], now: datetime) -> tuple[tuple[str, bool], ...]:
    """What the card shows that moves with the clock: each check's age ("5 min ago") and
    whether a need's deadline is still ahead (its calendar or clock icon)."""

    return tuple(
        (
            "" if fact.checked_at is None else freshness(fact.checked_at, now=now),
            fact.due_at is not None and fact.due_at > now,
        )
        for fact in facts
    )


class ConfigurationPanel(QFrame):
    """The card. ``activated`` carries the destination a row, a Fix button or Settings opens."""

    activated = Signal(str)
    # 0.8.61: the width the wide form needs changed (Home gives the card that width when the
    # cards beside it keep theirs).
    wide_width_changed = Signal()

    # The main checks compact Home lists beside every need (and the Database row).
    # 0.9.10: each media server opens its own settings.
    _COMPACT_DESTINATIONS = frozenset(
        {"mirror", "acoustid", "plex", "media_servers", "writer", "recovery"}
        | {"jellyfin", "emby", "navidrome", "jriver", "kodi", "lidarr"}
    )

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("homeConfiguration")
        self.setAccessibleName(msg.HOME_CONFIGURATION())
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(10)
        self._layout = layout
        header = QHBoxLayout()
        header.setSpacing(8)
        heading = QLabel(msg.HOME_CONFIGURATION())
        heading.setObjectName("homePanelHeading")
        # 0.8.61: in a narrow card (433 px in a 1600 px window's three columns) the heading
        # wraps under its badge and buttons instead of being cut.
        heading.setWordWrap(True)
        header.addWidget(heading)
        # Show all and Settings at the right (0.8.62: no badge; the strip below counts).
        header.addStretch(1)
        self._show_all = QPushButton()
        self._show_all.setObjectName("homeShowAllConfigurationButton")
        self._show_all.setProperty("kind", "quiet")
        self._show_all.setProperty("actionIcon", NO_ACTION_ICON)
        self._show_all.clicked.connect(self._toggle_all)
        header.addWidget(self._show_all)
        self._settings_button = QPushButton(msg.HOME_SETTINGS())
        self._settings_button.setObjectName("homeConfigurationSettingsButton")
        self._settings_button.setProperty("kind", "quiet")
        self._settings_button.setAccessibleName(msg.HOME_CONFIG_SETTINGS())
        self._settings_button.clicked.connect(lambda: self.activated.emit("profile"))
        header.addWidget(self._settings_button)
        layout.addLayout(header)
        self._empty = QLabel(msg.HOME_READING_CONFIG())
        layout.addWidget(self._empty)
        # Built with the first facts (never at start-up).
        self._strip: _NeedsStrip | None = None
        self._ready: _NeedsStrip | None = None
        self._all_working: _AllWorking | None = None
        self._groups: dict[str, _Group] = {}
        self._facts: tuple[StatusRow, ...] = ()
        # 0.8.61: what the last drawing showed (its ages, and which rows in which form), so
        # Home's poll with the same facts draws nothing and a new form is shown in one pass.
        self._ages: tuple[tuple[str, bool], ...] = ()
        self._structure: tuple[object, ...] = ()
        self.renders = 0
        self._compact = True
        self._expanded = False
        self._narrow = False
        self._wide_minimum = NARROW_WIDTH
        self._width_timer = deferred_layout_timer(self, self._follow_width)
        # The groups opened from their line while the card is narrow (they fold otherwise).
        self._opened_groups: set[str] = set()
        self._tab_chain: tuple[int, ...] = ()
        self._defer_rows = False
        self._draw_frames = DeferredSteps(self)
        self._render_rows()

    # -- what Home tells the card --------------------------------------------------------------

    def set_compact(self, compact: bool) -> None:
        if compact != self._compact:
            self._compact = compact
            self._render_rows()

    def set_rows(self, rows: tuple[StatusRow, ...]) -> bool:
        """Show ``rows``; False when the card already shows them with the same ages (0.8.61:
        Home's poll hands the same facts over every 0.75-5 s, and each drawing laid the card
        and its neighbours out again)."""

        if rows == self._facts and _shown_ages(rows, datetime.now(UTC)) == self._ages:
            return False
        self._facts = rows
        self._render_rows()
        return True

    # -- views of the facts (tests and the Home tour) ---------------------------------------------

    def need_rows(self) -> tuple[NeedRow, ...]:
        """The needs listed in the strip, in their order."""

        return () if self._strip is None else self._strip.rows()

    def check_rows(self) -> tuple[_ConfigurationRow, ...]:
        """The checks listed under the groups, in their order."""

        return tuple(row for group in self._groups.values() for row in group.rows())

    # -- rendering ------------------------------------------------------------------------------

    def minimumSizeHint(self) -> QSize:
        """Never wider than a narrow card needs: the wide layout's one-line rows must not stop
        Home from narrowing the card, which then stacks them (``NARROW_WIDTH``)."""

        hint = super().minimumSizeHint()
        return QSize(min(hint.width(), 280), hint.height())

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._width_timer.start()

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.LayoutRequest:
            self._width_timer.start()
        return super().event(event)

    def wide_width(self) -> int:
        """The width at which a narrow card takes its wide form (0.8.61; Home's column split)."""

        return width_with_scrollbar_room(self, self._wide_minimum)

    def _follow_width(self) -> None:
        if not self._narrow:
            # The public size hint is capped so the parent can narrow the card.
            measured = max(NARROW_WIDTH, self._layout.minimumSize().width())
            if measured != self._wide_minimum:
                self._wide_minimum = measured
                self.wide_width_changed.emit()
        threshold = self._wide_minimum
        if self._narrow:
            threshold = width_with_scrollbar_room(self, threshold)
        narrow = self.width() < threshold
        if narrow != self._narrow:
            self._narrow = narrow
            if self._facts:
                self._render_rows()

    def _toggle_all(self) -> None:
        self._expanded = not self._expanded
        if not self._expanded:
            self._opened_groups.clear()
        self._render_rows()

    def _toggle_group(self, name: str) -> None:
        """A narrow card's group line: open the group, or fold it again."""

        if name in self._opened_groups:
            self._opened_groups.discard(name)
        else:
            self._opened_groups.add(name)
        self._render_rows()
        group = self._groups.get(name)
        if group is not None:
            group.focus_line()

    def group_folded(self, name: str) -> bool:
        """Whether the group shows only its line (a narrow card; tests and the tour)."""

        group = self._groups.get(name)
        return group is not None and group.folded

    def group_line(self, name: str) -> QWidget | None:
        """The group's line (it opens and folds the group in a narrow card)."""

        group = self._groups.get(name)
        return None if group is None else group.line()

    def defer_updates(self) -> None:
        self._defer_rows = True

    def cancel_updates(self) -> None:
        self._draw_frames.clear()

    def _render_rows(self) -> None:
        steps = self._row_steps()
        if self._defer_rows and self.isVisible():
            self._draw_frames.replace(steps)
        else:
            self._draw_frames.clear()
            for _ in steps:
                pass

    def _row_steps(self) -> Generator[None, None, None]:
        self.renders += 1
        facts = self._facts
        needs = ordered_needs(facts)
        ready = tuple(fact for fact in facts if fact.ready_to_send)
        checks = tuple(fact for fact in facts if fact.tone != "attention")
        main = tuple(
            fact
            for fact in checks
            if fact.destination in self._COMPACT_DESTINATIONS or fact.label == "Database"
        )
        # Narrow: every group folds to its line; compact and wide
        # enough: the main checks, with Show all.
        fold_groups = self._narrow and not self._expanded
        folded = (
            self._compact
            and not self._expanded
            and bool(needs or ready or main)
            and not self._narrow
        )
        shown = main if folded else checks
        self._show_all.setVisible(
            (self._narrow and bool(checks))
            or (
                self._compact
                and bool(needs or ready or main)
                and len(needs) + len(ready) + len(main) < len(facts)
            )
        )
        self._show_all.setText(
            msg.HOME_FEWER() if self._expanded else msg.HOME_SHOW_ALL(count=len(facts))
        )
        if not facts:
            self._empty.show()
            for part in (self._strip, self._ready, self._all_working, *self._groups.values()):
                if part is not None:
                    part.hide()
            return
        now = datetime.now(UTC)
        self._ages = _shown_ages(facts, now)
        calm = any(fact.tone == "ok" for fact in facts) and all(
            fact.tone == "ok" or (fact.tone == "neutral" and fact.informational) for fact in facts
        )
        # A drawing that shows other rows, or the same rows in another form, shows new widgets:
        # the card is laid out with them once, not once per widget (0.8.61).
        structure = (
            tuple(_key(need) for need in needs),
            tuple(_key(row) for row in ready),
            tuple(_key(fact) for fact in shown),
            calm,
            fold_groups,
            frozenset(self._opened_groups),
            self._narrow,
        )
        changed, self._structure = structure != self._structure, structure
        strip = self._ensure_strip()
        with showing_together(strip, enabled=changed):
            strip.set_needs(needs, narrow=self._narrow, now=now)
        strip.setVisible(bool(needs))
        if self._ready is None:
            self._ready = _NeedsStrip(self, ready=True)
            self._ready.activated.connect(self.activated)
            self._layout.addWidget(self._ready)
        with showing_together(self._ready, enabled=changed):
            self._ready.set_needs(ready, narrow=self._narrow, now=now)
        self._ready.setVisible(bool(ready))
        working = self._ensure_all_working()
        working.setVisible(calm)
        if calm:
            working.show_summary(facts, now)
        yield
        first = True
        for name in STATUS_GROUPS:
            group = self._ensure_group(name)
            members = tuple(fact for fact in facts if _group_of(fact) == name)
            listed = tuple(fact for fact in shown if _group_of(fact) == name)
            with showing_together(group, enabled=changed):
                group.set_rows(listed, members, now=now)
                group.set_folded(
                    fold_groups and name not in self._opened_groups, foldable=self._narrow
                )
            group.setVisible(bool(listed))
            if listed:
                group.set_first(first)
                first = False
            yield
        self._empty.hide()
        self._align_columns()
        self._chain_tab_order()

    def _ensure_strip(self) -> _NeedsStrip:
        if self._strip is None:
            self._strip = _NeedsStrip(self)
            self._strip.activated.connect(self.activated)
            self._layout.addWidget(self._strip)
        return self._strip

    def _ensure_all_working(self) -> _AllWorking:
        if self._all_working is None:
            self._all_working = _AllWorking(self)
            self._layout.addWidget(self._all_working)
        return self._all_working

    def _ensure_group(self, name: str) -> _Group:
        group = self._groups.get(name)
        if group is None:
            group = _Group(name, self)
            group.activated.connect(self.activated)
            group.fold_toggled.connect(self._toggle_group)
            self._groups[name] = group
            self._layout.addWidget(group)
        return group

    def _align_columns(self) -> None:
        """Wide: one width for every check's name, so the details line up. Narrow: each detail
        goes under its name."""

        rows = [row for row in self.check_rows() if row.isVisibleTo(self)]
        if not rows:
            return
        width = None if self._narrow else min(max(row.label_width() for row in rows), 160)
        for row in rows:
            row.set_stacked(self._narrow)
            row.set_label_width(width)

    def _chain_tab_order(self) -> None:
        """Header, then the needs' buttons, then the checks: Tab follows the reading order."""

        chain: list[QWidget] = [self._show_all, self._settings_button]
        if self._strip is not None:
            chain += [row.focus_target() for row in self._strip.rows()]
        if self._ready is not None:
            chain += [row.focus_target() for row in self._ready.rows()]
        for group in self._groups.values():
            if group.line_focusable():
                chain.append(group.line())
            if not group.folded:
                chain += [
                    row for row in group.rows() if row.focusPolicy() != Qt.FocusPolicy.NoFocus
                ]
        signature = tuple(id(widget) for widget in chain)
        if signature == self._tab_chain:
            return
        self._tab_chain = signature
        for before, after in pairwise(chain):
            QWidget.setTabOrder(before, after)


class _NeedsStrip(QFrame):
    """The red-outlined "N need you" strip: one row per need, in Home's order."""

    activated = Signal(str)

    def __init__(self, parent: QWidget, *, ready: bool = False) -> None:
        super().__init__(parent)
        self._ready = ready
        self.setObjectName("homeConfigurationReady" if ready else "homeConfigurationNeeds")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 10)
        layout.setSpacing(6)
        header = QHBoxLayout()
        header.setContentsMargins(2, 0, 2, 0)
        header.setSpacing(8)
        icon = HealthIcon("servers" if ready else "alert", 16, self)
        icon.set_tone("off" if ready else "need")
        header.addWidget(icon)
        self._title = QLabel(self)
        self._title.setObjectName(
            "homeConfigurationReadyTitle" if ready else "homeConfigurationNeedsTitle"
        )
        header.addWidget(self._title)
        self._caption = _ElidedLabel(self)
        self._caption.setObjectName("homeConfigurationNeedsCaption")
        self._caption.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self._caption, 1)
        layout.addLayout(header)
        self._rows_layout = QVBoxLayout()
        self._rows_layout.setSpacing(6)
        layout.addLayout(self._rows_layout)
        self._rows: dict[tuple[str, str], NeedRow] = {}

    def rows(self) -> tuple[NeedRow, ...]:
        return tuple(row for row in layout_widgets(self._rows_layout) if isinstance(row, NeedRow))

    def row(self, key: tuple[str, str]) -> NeedRow | None:
        return self._rows.get(key)

    def set_needs(self, needs: tuple[StatusRow, ...], *, narrow: bool, now: datetime) -> None:
        title = home_words.READY_SEND(count=len(needs)) if self._ready else _needs_you(len(needs))
        self._title.setText(title)
        self._caption.set_full_text(
            home_words.SEND_WHEN()
            if self._ready
            else home_words.SERIOUS_FIRST() + " · " + msg.HOME_CLICK_ROW()
        )
        self._caption.setVisible((self._ready or len(needs) > 1) and not narrow)
        self.setAccessibleName(title)
        wanted = {_key(need) for need in needs}
        for key in self._rows.keys() - wanted:
            widget = self._rows.pop(key)
            self._rows_layout.removeWidget(widget)
            widget.hide()
            widget.deleteLater()
        for index, need in enumerate(needs):
            row = self._rows.get(_key(need))
            if row is None:
                row = NeedRow(self)
                row.activated.connect(self.activated)
                self._rows[_key(need)] = row
            if self._rows_layout.indexOf(row) != index:
                self._rows_layout.removeWidget(row)
                self._rows_layout.insertWidget(index, row)
            row.show_need(need, narrow=narrow, now=now)
            row.show()


class NeedRow(QFrame):
    """One need: its tile, sentence and why, its age or deadline, and its Fix button.

    0.8.62: the Needs you list (``ui/needs_you.py``) lists the same rows."""

    activated = Signal(str)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("homeConfigurationNeed")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(12, 10, 12, 10)
        self._grid.setHorizontalSpacing(12)
        self._grid.setVerticalSpacing(6)
        self._tile = IconTile("alert", parent=self)
        self._words = QWidget(self)
        self._words.setObjectName("homeConfigurationNeedWords")
        words = QVBoxLayout(self._words)
        words.setContentsMargins(0, 0, 0, 0)
        words.setSpacing(1)
        self._title = QLabel(self._words)
        self._title.setObjectName("homeConfigurationNeedTitle")
        self._title.setWordWrap(True)
        self._title.setTextFormat(Qt.TextFormat.PlainText)
        self._why = QLabel(self._words)
        self._why.setObjectName("homeConfigurationNeedWhy")
        self._why.setWordWrap(True)
        self._why.setTextFormat(Qt.TextFormat.PlainText)
        words.addWidget(self._title)
        words.addWidget(self._why)
        # The age or deadline: stacked and right-aligned beside the words, or inline under them.
        self._when = QWidget(self)
        self._when.setObjectName("homeConfigurationWhen")
        self._when_layout = QBoxLayout(QBoxLayout.Direction.TopToBottom, self._when)
        self._when_layout.setContentsMargins(0, 0, 0, 0)
        self._when_layout.setSpacing(1)
        self._when_icon = HealthIcon("clock", 14, self._when)
        self._when_icon.set_tone("need")
        self._due = QLabel(self._when)
        self._due.setObjectName("homeConfigurationDue")
        self._due_note = QLabel(self._when)
        self._due_note.setObjectName("homeConfigurationDueNote")
        for widget in (self._when_icon, self._due, self._due_note):
            self._when_layout.addWidget(widget, 0, Qt.AlignmentFlag.AlignRight)
        self._fix = QPushButton(self)
        self._fix.setObjectName("homeConfigurationFixButton")
        self._fix.setProperty("actionIcon", NO_ACTION_ICON)
        self._fix.clicked.connect(self._open)
        self._fact: StatusRow | None = None
        self._narrow: bool | None = None

    @property
    def fact(self) -> StatusRow | None:
        return self._fact

    @property
    def fix_button(self) -> QPushButton:
        return self._fix

    def focus_target(self) -> QWidget:
        return self._fix if not self._fix.isHidden() else self

    def focus_fix(self) -> None:
        self.focus_target().setFocus(Qt.FocusReason.OtherFocusReason)

    def show_need(self, need: StatusRow, *, narrow: bool, now: datetime) -> None:
        self._fact = need
        self._tile.set_icon(
            "cross" if need.failing else need.icon or "alert",
            "failing" if need.failing else "ready" if need.ready_to_send else "need",
        )
        self._title.setText(need.need or check_name(need))
        why = need.why or need.detail
        self._why.setText(why)
        self._why.setVisible(bool(why))
        ahead = need.due_at is not None and need.due_at > now
        self._when_icon.set_key("calendar" if ahead else "clock")
        self._due.setText(need.due)
        self._due_note.setText(need.due_note)
        self._when.setVisible(bool(need.due))
        self._when.setToolTip(" · ".join(text for text in (need.due, need.due_note) if text))
        opens = bool(need.destination)
        self._fix.setVisible(opens)
        self._fix.setText(need.action or msg.HOME_OPEN())
        self._fix.setAccessibleName(
            f"{(need.action or msg.HOME_OPEN()).rstrip('…')}: {self._title.text()}"
        )
        self._fix.setToolTip(self._title.text())
        self.setCursor(Qt.CursorShape.PointingHandCursor if opens else Qt.CursorShape.ArrowCursor)
        # A need without a button can still be reached and read from the keyboard.
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus if opens else Qt.FocusPolicy.TabFocus)
        self.setAccessibleName(
            ". ".join(text for text in (self._title.text(), need.due, why) if text)
        )
        _set_property(self, "failing", need.failing)
        self._arrange(narrow)

    def _arrange(self, narrow: bool) -> None:
        if narrow == self._narrow:
            self._due_note.setVisible(not narrow and bool(self._due_note.text()))
            return
        self._narrow = narrow
        grid = self._grid
        for widget in (self._tile, self._words, self._when, self._fix):
            grid.removeWidget(widget)
        for column in range(4):
            grid.setColumnStretch(column, 0)
        top = Qt.AlignmentFlag.AlignTop
        if narrow:
            self._when_layout.setDirection(QBoxLayout.Direction.LeftToRight)
            self._when_layout.setSpacing(5)
            grid.addWidget(self._tile, 0, 0, 2, 1, top)
            grid.addWidget(self._words, 0, 1, 1, 3)
            grid.addWidget(self._when, 1, 1, Qt.AlignmentFlag.AlignVCenter)
            if viewing_draft():
                grid.addWidget(self._fix, 2, 1, 1, 3, Qt.AlignmentFlag.AlignRight)
            else:
                grid.addWidget(self._fix, 1, 3, Qt.AlignmentFlag.AlignRight)
            grid.setColumnStretch(2, 1)
        else:
            self._when_layout.setDirection(QBoxLayout.Direction.TopToBottom)
            self._when_layout.setSpacing(1)
            grid.addWidget(self._tile, 0, 0, Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(self._words, 0, 1)
            grid.addWidget(self._when, 0, 2, Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(self._fix, 0, 3, Qt.AlignmentFlag.AlignVCenter)
            grid.setColumnStretch(1, 1)
        alignment = Qt.AlignmentFlag.AlignLeft if narrow else Qt.AlignmentFlag.AlignRight
        for widget in (self._when_icon, self._due, self._due_note):
            self._when_layout.setAlignment(widget, alignment | Qt.AlignmentFlag.AlignVCenter)
        self._due_note.setVisible(not narrow and bool(self._due_note.text()))

    def _open(self) -> None:
        if self._fact is not None and self._fact.destination:
            self.activated.emit(self._fact.destination)

    def _opens(self, event: QMouseEvent) -> bool:
        return (
            event.button() == Qt.MouseButton.LeftButton
            and self._fact is not None
            and bool(self._fact.destination)
        )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._opens(event):
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._opens(event) and self.rect().contains(event.position().toPoint()):
            self._open()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class _AllWorking(QFrame):
    """The calm line shown instead of the strip when nothing needs the user."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("homeConfigurationAllWorking")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(10)
        icon = HealthIcon("shield_check", 22, self)
        icon.set_tone("ok")
        layout.addWidget(icon)
        words = QVBoxLayout()
        words.setSpacing(0)
        title = QLabel(msg.HOME_WORKING(), self)
        title.setObjectName("homeConfigurationAllWorkingTitle")
        words.addWidget(title)
        self._caption = QLabel(self)
        self._caption.setObjectName("homeConfigurationAllWorkingCaption")
        self._caption.setWordWrap(True)
        words.addWidget(self._caption)
        layout.addLayout(words, 1)

    def show_summary(self, facts: tuple[StatusRow, ...], now: datetime) -> None:
        checked = [fact.checked_at for fact in facts if fact.checked_at is not None]
        parts = [msg.HOME_NO_NEEDS(), msg.HOME_CHECKS(n=len(facts))]
        if checked:
            parts.append(msg.HOME_LAST_CHECKED(age=freshness(max(checked), now=now).lower()))
        text = " · ".join(parts)
        self._caption.setText(text)
        self.setAccessibleName(f"{msg.HOME_WORKING()}. {text}")


class _Group(QWidget):
    """One group: its line (icon, name, counts) and its checks, indented under it. In a narrow
    card the line folds and opens the checks (``set_folded``)."""

    activated = Signal(str)
    # The group's name, when its line was used to open or fold it.
    fold_toggled = Signal(str)

    def __init__(self, name: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("homeConfigurationGroup")
        self._name = name
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._header = QFrame(self)
        self._header.setObjectName("homeConfigurationGroupHeader")
        line = QHBoxLayout(self._header)
        line.setContentsMargins(4, 8, 4, 3)
        line.setSpacing(8)
        line.addWidget(HealthIcon(GROUP_ICONS.get(name, "laptop"), 14, self._header))
        self._caption = _GROUP_NAMES[name]()
        title = QLabel(self._caption.upper(), self._header)
        title.setWordWrap(viewing_draft())
        title.setObjectName("homeConfigurationGroupTitle")
        title.setAccessibleName(self._caption)
        line.addWidget(title)
        line.addStretch(1)
        self._working = GlyphLabel("✓", "", self._header, gap=4)
        self._working.setObjectName("homeConfigurationGroupWorking")
        self._quiet = QLabel(self._header)
        self._quiet.setObjectName("homeConfigurationGroupQuiet")
        self._waiting = QLabel(self._header)
        self._waiting.setObjectName("homeConfigurationGroupNeeds")
        self._dots: list[QLabel] = []
        for index, part in enumerate((self._working, self._quiet, self._waiting)):
            if index:
                dot = QLabel("·", self._header)
                dot.setObjectName("homeConfigurationGroupDot")
                self._dots.append(dot)
                line.addWidget(dot)
            line.addWidget(part)
        # Narrow cards: the fold's sign at the end of the line.
        self._chevron: QLabel
        if viewing_draft():
            self._chevron = HomeGlyph(
                "chevron_right",
                name="homeConfigurationGroupChevron",
                side=16,
                share=0.9,
                parent=self._header,
            )
        else:
            self._chevron = QLabel("▸", self._header)
            self._chevron.setObjectName("homeConfigurationGroupChevron")
        self._chevron.hide()
        line.addWidget(self._chevron)
        layout.addWidget(self._header)
        self._rows_box = QWidget(self)
        self._rows_layout = QVBoxLayout(self._rows_box)
        self._rows_layout.setContentsMargins(0, 0, 0, 0)
        self._rows_layout.setSpacing(0)
        layout.addWidget(self._rows_box)
        self._rows: dict[tuple[str, str], _ConfigurationRow] = {}
        self._folded = False
        self._foldable = False
        self._summary = name
        self._header.installEventFilter(self)

    @property
    def folded(self) -> bool:
        return self._folded

    def line(self) -> QWidget:
        return self._header

    def line_focusable(self) -> bool:
        return self._foldable

    def focus_line(self) -> None:
        if self._foldable:
            self._header.setFocus(Qt.FocusReason.OtherFocusReason)

    def set_folded(self, folded: bool, *, foldable: bool) -> None:
        """Fold the checks under the line (a narrow card) or show them."""

        foldable = foldable and bool(self._rows)
        folded = folded and foldable
        self._folded, self._foldable = folded, foldable
        self._rows_box.setVisible(not folded)
        if self._quiet.wordWrap() != foldable:
            self._quiet.setWordWrap(foldable)
        self._chevron.setVisible(foldable)
        if isinstance(self._chevron, HomeGlyph):
            self._chevron.set_shape("chevron_right" if folded else "chevron_down")
        else:
            self._chevron.setText("▸" if folded else "▾")
        _set_property(self._header, "foldable", foldable)
        self._header.setFocusPolicy(
            Qt.FocusPolicy.StrongFocus if foldable else Qt.FocusPolicy.NoFocus
        )
        cursor = Qt.CursorShape.PointingHandCursor if foldable else Qt.CursorShape.ArrowCursor
        if self._header.cursor().shape() != cursor:
            self._header.setCursor(cursor)
        count = len(self._rows)
        checks = msg.HOME_CHECKS(n=count)
        hint = ""
        if folded:
            hint = "; " + msg.HOME_FOLDED(checks=checks)
        elif foldable:
            hint = "; " + msg.HOME_EXPANDED(checks=checks)
        self._header.setAccessibleName(f"{self._summary}{hint}")
        tip = ""
        if folded:
            tip = msg.HOME_SHOW_GROUP(checks=checks, group=self._caption)
        elif foldable:
            tip = msg.HOME_FOLD_GROUP(group=self._caption)
        self._header.setToolTip(tip)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._header and self._foldable:
            if (
                event.type() == QEvent.Type.MouseButtonRelease
                and isinstance(event, QMouseEvent)
                and event.button() == Qt.MouseButton.LeftButton
            ):
                self.fold_toggled.emit(self._name)
                return True
            if (
                event.type() == QEvent.Type.KeyPress
                and isinstance(event, QKeyEvent)
                and event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space}
            ):
                self.fold_toggled.emit(self._name)
                return True
        return super().eventFilter(watched, event)

    def rows(self) -> tuple[_ConfigurationRow, ...]:
        found = layout_widgets(self._rows_layout)
        return tuple(row for row in found if isinstance(row, _ConfigurationRow))

    def set_first(self, first: bool) -> None:
        _set_property(self._header, "first", first)

    def set_rows(
        self, listed: tuple[StatusRow, ...], members: tuple[StatusRow, ...], *, now: datetime
    ) -> None:
        working = sum(fact.tone == "ok" for fact in members)
        needs = sum(fact.tone == "attention" and not fact.ready_to_send for fact in members)
        quiet = [fact for fact in members if fact.tone == "neutral"]
        off = sum(fact.off for fact in quiet)
        self._working.setText(msg.HOME_WORKING_COUNT(count=working))
        self._working.setVisible(bool(working))
        if not quiet:
            quiet_text = ""
        elif off == len(quiet):
            quiet_text = msg.HOME_OFF_COUNT(n=off)
        elif not off:
            quiet_text = msg.HOME_INFO_COUNT(n=len(quiet))
        else:
            quiet_text = msg.HOME_QUIET_COUNT(count=len(quiet))
        self._quiet.setText(quiet_text)
        self._quiet.setVisible(bool(quiet_text))
        self._waiting.setText(f"{_needs_you(needs)} ↑" if needs else "")
        self._waiting.setVisible(bool(needs))
        parts = (self._working, self._quiet, self._waiting)
        shown = [not part.isHidden() for part in parts]
        for index, dot in enumerate(self._dots, start=1):
            dot.setVisible(shown[index] and any(shown[:index]))
        summary = ", ".join(
            text
            for text, visible in zip(
                (
                    msg.HOME_WORKING_COUNT(count=working),
                    quiet_text,
                    msg.HOME_ABOVE(status=_needs_you(needs)),
                ),
                shown,
                strict=True,
            )
            if visible
        )
        self._summary = f"{self._caption}: {summary}" if summary else self._caption
        self._header.setAccessibleName(self._summary)
        wanted = {_key(fact) for fact in listed}
        for key in self._rows.keys() - wanted:
            widget = self._rows.pop(key)
            self._rows_layout.removeWidget(widget)
            widget.hide()
            widget.deleteLater()
        for index, fact in enumerate(listed):
            row = self._rows.get(_key(fact))
            if row is None:
                row = _ConfigurationRow(fact, self._rows_box)
                row.activated.connect(self.activated)
                self._rows[_key(fact)] = row
            if self._rows_layout.indexOf(row) != index:
                self._rows_layout.removeWidget(row)
                self._rows_layout.insertWidget(index, row)
            row.show_fact(fact, now=now)
            row.show()


class _ElidedLabel(QLabel):
    """A one-line label that shortens its text with an ellipsis to the width it gets; the
    tooltip then gives the whole text."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._full = ""
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)

    def full_text(self) -> str:
        return self._full

    def set_full_text(self, text: str) -> None:
        if text != self._full:
            self._full = text
            self.updateGeometry()
        self._elide()

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        return QSize(self.fontMetrics().horizontalAdvance(self._full) + 2, hint.height())

    def minimumSizeHint(self) -> QSize:
        return QSize(24, super().minimumSizeHint().height())

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        shown = self.fontMetrics().elidedText(
            self._full, Qt.TextElideMode.ElideRight, self.contentsRect().width()
        )
        if shown != self.text():
            super().setText(shown)
        self.setToolTip(self._full if shown != self._full else "")


class _ConfigurationRow(QPushButton):
    """One check: its icon, name, detail and status. It opens its destination on a click,
    Enter or Space; one without a destination is shown but takes no focus.

    Wide, the detail sits between the name and the status on one line (the chosen board at
    760 px); narrow (``set_stacked``), it moves under the name, indented, so it is never cut."""

    activated = Signal(str)

    def __init__(self, fact: StatusRow, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("homeConfigurationRow")
        self.setProperty("actionIcon", NO_ACTION_ICON)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._guide_color = QColor(Qt.GlobalColor.transparent)
        outer = QVBoxLayout(self)
        outer.setSpacing(0)
        self._outer = outer
        line = QHBoxLayout()
        line.setSpacing(10)
        self._line = line
        self._icon = HealthIcon(fact.icon or "alert", 16, self)
        line.addWidget(self._icon)
        self._label = QLabel(check_name(fact), self)
        self._label.setObjectName("homeConfigurationLabel")
        self._label.setTextFormat(Qt.TextFormat.PlainText)
        line.addWidget(self._label)
        # The detail with its tag and meter, on the line or under it.
        self._details = QWidget(self)
        self._details.setObjectName("homeConfigurationDetails")
        details = QHBoxLayout(self._details)
        details.setContentsMargins(0, 0, 0, 0)
        details.setSpacing(8)
        self._details_layout = details
        self._detail = _ElidedLabel(self._details)
        self._detail.setObjectName("homeConfigurationDetail")
        details.addWidget(self._detail)
        self._tag: QLabel | None = None
        self._meter: QProgressBar | None = None
        details.addStretch(1)
        line.addWidget(self._details, 1)
        self._status = HealthIcon("state_ok", 16, self)
        line.addWidget(self._status)
        self._state = QLabel(self)
        self._state.setObjectName("homeConfigurationState")
        line.addWidget(self._state)
        self._age = QLabel(self)
        self._age.setObjectName("homeConfigurationAge")
        line.addWidget(self._age)
        self._arrow = HealthIcon("chevron", 12, self)
        self._arrow.set_tone("accent")
        policy = self._arrow.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self._arrow.setSizePolicy(policy)
        self._arrow.hide()
        line.addWidget(self._arrow)
        outer.addLayout(line)
        self._under = QHBoxLayout()
        self._under.setSpacing(0)
        outer.addLayout(self._under)
        self._stacked = False
        self._fact = fact
        self.clicked.connect(self._open)
        self._place_details()

    # The guide line on the left that ties a group's checks to its line (QSS
    # ``qproperty-guideColor``).
    def _get_guide_color(self) -> QColor:
        return self._guide_color

    def _set_guide_color(self, color: QColor) -> None:
        self._guide_color = QColor(color)
        self.update()

    guideColor = Property(QColor, _get_guide_color, _set_guide_color)

    @property
    def fact(self) -> StatusRow:
        return self._fact

    @property
    def stacked(self) -> bool:
        return self._stacked

    def label_width(self) -> int:
        self._label.ensurePolished()
        return self._label.fontMetrics().horizontalAdvance(self._label.text()) + 4

    def set_label_width(self, width: int | None) -> None:
        """One width for every check's name (wide), or the name's own width (``None``)."""

        if width is None:
            self._label.setMinimumWidth(0)
            self._label.setMaximumWidth(16_777_215)
        elif self._label.minimumWidth() != width or self._label.maximumWidth() != width:
            self._label.setFixedWidth(width)

    def set_stacked(self, stacked: bool) -> None:
        if stacked != self._stacked:
            self._stacked = stacked
            self._place_details()

    def _place_details(self) -> None:
        self._line.removeWidget(self._details)
        self._under.removeWidget(self._details)
        while self._under.count():
            self._under.takeAt(0)
        if is_spacer(self._line, 2):
            self._line.takeAt(2)
        if self._stacked:
            # Under the name: the icon's width and the gap after it.
            self._under.addSpacing(16 + self._line.spacing())
            self._under.addWidget(self._details, 1)
            self._line.insertStretch(2, 1)
            self._outer.setContentsMargins(24, 4, 8, 5)
            self._outer.setSpacing(0)
        else:
            self._line.insertWidget(2, self._details, 1)
            self._outer.setContentsMargins(24, 7, 8, 7)
            self._outer.setSpacing(0)
        self.updateGeometry()

    def show_fact(self, fact: StatusRow, *, now: datetime) -> None:
        self._fact = fact
        opens = bool(fact.destination)
        _set_property(self, "clickable", opens)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus if opens else Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor if opens else Qt.CursorShape.ArrowCursor)
        self._icon.set_key(fact.icon or "alert")
        self._label.setText(check_name(fact))
        self._detail.set_full_text(fact.detail)
        self._detail.setVisible(bool(fact.detail))
        self._show_tag(fact.tag)
        self._show_meter(fact.share)
        tone = "ok" if fact.tone == "ok" else "off" if fact.off else "info"
        self._status.set_key({"ok": "state_ok", "off": "state_off"}.get(tone, "state_info"))
        self._status.set_tone(tone)
        age = freshness(fact.checked_at, now=now) if fact.checked_at is not None else ""
        if tone == "ok" and age:
            self._state.hide()
            self._age.setText(msg.HOME_CHECKED(age=age.lower()))
        else:
            self._state.setText(fact.state)
            self._state.show()
            _set_property(self._state, "tone", tone)
            self._age.setText(f"· {age}" if age else "")
        self._age.setVisible(bool(age))
        self._age.setToolTip(
            (
                local_stamp(fact.checked_at, seconds=True)
                if viewing_draft()
                else fact.checked_at.astimezone().strftime("%c")
            )
            if fact.checked_at is not None
            else ""
        )
        self._status.setToolTip(fact.state)
        words = f"{check_name(fact)}. {fact.state}. {fact.detail}"
        if fact.tag:
            words += f" {fact.tag}."
        if age:
            words += f" {msg.HOME_CHECKED(age=age.lower()).capitalize()}."
        self.setAccessibleName(words)
        self.setToolTip(fact.detail)

    def _show_tag(self, text: str) -> None:
        if text and self._tag is None:
            self._tag = QLabel(self._details)
            self._tag.setObjectName("homeConfigurationTag")
            self._details_layout.insertWidget(1, self._tag)
        if self._tag is not None:
            self._tag.setText(text)
            self._tag.setVisible(bool(text))

    def _show_meter(self, share: float | None) -> None:
        if share is not None and self._meter is None:
            self._meter = QProgressBar(self._details)
            self._meter.setObjectName("homeConfigurationMeter")
            self._meter.setRange(0, 1000)
            self._meter.setTextVisible(False)
            self._meter.setFixedSize(64, 6)
            self._meter.setAccessibleName(msg.HOME_METER_LIMIT(name=check_name(self._fact)))
            position = self._details_layout.count() - 1  # before the stretch
            self._details_layout.insertWidget(
                position, self._meter, 0, Qt.AlignmentFlag.AlignVCenter
            )
        if self._meter is not None:
            self._meter.setVisible(share is not None)
            self._meter.setValue(round(min(max(share or 0.0, 0.0), 100.0) * 10))

    def sizeHint(self) -> QSize:
        layout = self.layout()
        hint = layout.sizeHint() if layout is not None else super().sizeHint()
        return QSize(hint.width(), max(32, hint.height()))

    def minimumSizeHint(self) -> QSize:
        layout = self.layout()
        hint = layout.minimumSize() if layout is not None else super().minimumSizeHint()
        return QSize(hint.width(), max(32, hint.height()))

    def _open(self) -> None:
        if self._fact.destination:
            self.activated.emit(self._fact.destination)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._fact.destination:
            self.click()
            event.accept()
            return
        super().keyPressEvent(event)

    def _set_hot(self, hot: bool) -> None:
        hot = hot and bool(self._fact.destination)
        _set_property(self._label, "hot", hot)
        self._arrow.setVisible(hot)

    def event(self, event: QEvent) -> bool:
        kind = event.type()
        if kind in (QEvent.Type.HoverEnter, QEvent.Type.FocusIn):
            self._set_hot(True)
        elif kind == QEvent.Type.HoverLeave:
            self._set_hot(self.hasFocus())
        elif kind == QEvent.Type.FocusOut:
            self._set_hot(self.underMouse())
        return super().event(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if self._guide_color.alpha():
            with widget_painter(self) as painter:
                painter.setPen(self._guide_color)
                painter.drawLine(11, 0, 11, self.height())
