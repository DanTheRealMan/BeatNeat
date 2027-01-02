"""The check-up line and its expanding findings. The directory owns the only scroll area."""

from __future__ import annotations

import atexit
from collections.abc import Callable
from dataclasses import replace
from weakref import WeakSet

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import (
    QColor,
    QKeyEvent,
    QKeySequence,
    QPaintEvent,
    QPalette,
    QResizeEvent,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyleOptionButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.tool_findings import FindingLine, FindingPart, ToolFindings
from beatneat.db.engine import SessionFactory
from beatneat.db.ui_state_repository import ToolsView, ToolsViewRepository
from beatneat.messages import display_number
from beatneat.ui import messages_tools_findings as words
from beatneat.ui import review_messages as m
from beatneat.ui.action_availability import set_action_blocker
from beatneat.ui.action_icons import action_icon
from beatneat.ui.home_glyphs import HOME_GLYPHS, paint_home_glyph
from beatneat.ui.home_health_icons import HealthIcon
from beatneat.ui.home_running import eta_words
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.theme import THEME_TOKENS
from beatneat.ui.tool_words import open_words
from beatneat.ui.tools_checkup import LibraryCheckup, _check_name, _finds, _label, _tool
from beatneat.ui.tools_list import RowBadge, RowFacts, list_words, moment_words
from beatneat.ui.widget_paint import widget_painter

_TITLES = {
    "integrity": words.FINDING_DAMAGE,
    "folder_art": words.FINDING_FOLDERS,
    "genres": words.FINDING_GENRES,
    "content_mismatch": words.FINDING_WRONG,
    "release_ids": words.FINDING_IDS,
    "artist_names": words.FINDING_NAMES,
    "plex_artists": words.FINDING_PLEX,
    "duplicates": m.TOOLS_LIST_GROUPS,
}
_ACTIONS = {
    "integrity": words.FINDING_FILES,
    "decode_verify": words.FINDING_FILES,
    "backup_compare": words.FINDING_FILES,
    "genres": words.FINDING_SONGS,
    "content_mismatch": words.FINDING_FILES,
    "folder_art": words.FINDING_COMPARE,
    "plex_artists": words.FINDING_ARTISTS,
    "duplicates": words.FINDING_DECIDE,
}
_PAGES = {
    "activity": words.FINDING_ACTIVITY,
    "review": words.FINDING_REVIEW,
    "album_menu": words.FINDING_ALBUM,
}
_ICONS = {
    "folder_art": "artwork",
    "cover_only": "artwork",
    "duplicates": "copies",
    "artist_names": "artists",
    "backup_compare": "archive",
    "plex_artists": "layers",
    "release_ids": "history",
    "credits": "history",
    "comment_frames": "history",
    "genres": "tag",
    "rolled_back_approvals": "undo",
}


def _title(part: FindingPart) -> str:
    key, count, audit = part.key, part.count, part.audit
    if part.failed:
        return words.FINDING_FAILED()
    if not count:
        return m.DIR_BLOCKED() if part.blocked else m.TOOLS_CHECK_AGAIN()
    if audit and not audit.found:
        if key == "backup_compare" and audit.unsolved and not audit.unread:
            return m.BACKUPS_LIST_GONE(n=count)
        return open_words(audit.unread, audit.unsolved, audit.never)
    if key == "rolled_back_approvals":
        return m.TOOLS_BADGE_TO_FIX(count=count)
    if key in _TITLES:
        return _TITLES[key](n=count)
    return f"{display_number(count)} {_finds(key, count)}"


def _badge_title(part: FindingPart) -> str:
    if part.audit and part.audit.found and not part.failed:
        if part.key == "media_servers":
            return m.TOOLS_LIST_TO_REVIEW(n=part.count)
        if part.key == "credits":
            return m.TOOLS_BADGE_TO_FIX(count=part.count)
        if part.key == "integrity":
            return words.FINDING_DAMAGED_FILES(n=part.count)
        if part.key == "artist_names":
            return words.FINDING_DIFFERENT_NAMES(n=part.count)
    return _title(part)


def _action(line: FindingLine) -> str:
    part = line.lead
    if line.page == "activity":
        return words.FINDING_REPAIR()
    if line.page == "review":
        return words.FINDING_IN_REVIEW()
    if part.stale or not part.count or (part.audit and not part.audit.found):
        return m.TOOLS_HUB_OPEN()
    if part.key == "artist_names":
        return words.FINDING_CHOOSE()
    if part.key in _ACTIONS:
        return _ACTIONS[part.key](n=part.count)
    return m.TOOLS_CHECK_REVIEW(count=part.count)


def _note(line: FindingLine) -> str:
    part = line.lead
    notes = [words.FINDING_AND(what=_title(p)) for p in line.parts[1:]]
    if part.audit and part.audit.found:
        audit = part.audit
        notes.append(open_words(audit.unread, audit.unsolved, audit.never))
    if not any(notes):
        if part.key in {"duplicates", "look_alikes"}:
            return words.FINDING_COPIES()
        if part.key == "release_ids":
            return words.FINDING_OLD_IDS()
        if part.audit:
            return part.audit.summary
    return " · ".join(filter(None, notes))


class _Button(QPushButton):
    def __init__(self, text: str, name: str) -> None:
        super().__init__(text)
        self.setObjectName(name)
        self.setProperty("actionIcon", "none")
        self.setProperty("findingButton", True)
        self.setMinimumHeight(32)
        self.setStyleSheet(
            "QPushButton { padding-top: 3px; padding-bottom: 3px; font-weight: 600; }"
        )

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not event.isAutoRepeat():
                self.click()
            return
        super().keyPressEvent(event)


def _colors(widget: QWidget) -> dict[str, str]:
    dark = widget.palette().color(QPalette.ColorRole.WindowText).lightnessF() > 0.5
    return THEME_TOKENS["midnight" if dark else "light"]


class _Toggle(_Button):
    """The button keeps its full spoken label. Draw its count in a separate pill."""

    def paintEvent(self, event: QPaintEvent) -> None:
        option = QStyleOptionButton()
        self.initStyleOption(option)
        name, _, number = self.text().rpartition(" ")
        option.text = ""
        colors = _colors(self.parentWidget() or self)
        with widget_painter(self) as painter:
            self.style().drawControl(QStyle.ControlElement.CE_PushButton, option, painter, self)
            metrics = self.fontMetrics()
            height = metrics.height() + 2
            width = max(height, metrics.horizontalAdvance(number) + 12)
            left = (self.width() - metrics.horizontalAdvance(name) - width - 8) // 2
            painter.setPen(QColor(colors["text" if self.isChecked() else "accent_ink"]))
            painter.drawText(
                left, 0, self.width(), self.height(), Qt.AlignmentFlag.AlignVCenter, name
            )
            rect = self.rect()
            rect.setRect(self.width() - left - width, (self.height() - height) // 2, width, height)
            painter.setBrush(QColor(colors["accent_bg" if self.isChecked() else "surface"]))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, height / 2, height / 2)
            painter.setPen(QColor(colors["text" if self.isChecked() else "accent"]))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, number)


class _Tile(QLabel):
    def __init__(self, key: str) -> None:
        super().__init__()
        self.setFixedSize(36, 36)
        self._icon = _ICONS.get(key, "shield")
        self._tone = "danger" if key in {"integrity", "decode_verify"} else "accent"

    def paintEvent(self, event: QPaintEvent) -> None:
        colors = _colors(self)
        with widget_painter(self) as painter:
            painter.setBrush(QColor(colors[self._tone + "_bg"]))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(self.rect(), 8, 8)
            color = QColor(colors[self._tone])
            if self._icon in HOME_GLYPHS:
                paint_home_glyph(
                    painter,
                    self._icon,
                    self.rect().adjusted(9, 9, -9, -9).toRectF(),
                    color,
                    stroke=0.08,
                )
            else:
                action_icon(self._icon, color=color, size=18).paint(painter, 9, 9, 18, 18)


class _Row(QFrame):
    def __init__(self, key: str, open_part: Callable[[str], None]) -> None:
        super().__init__()
        self.setProperty("toolsFinding", True)
        self.setMinimumHeight(56)
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 6, 8, 6)
        row.setSpacing(12)
        row.addWidget(_Tile(key))
        text = QVBoxLayout()
        text.setSpacing(1)
        text.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.title = _label("", "toolsFindingWhat", wrap=True)
        self.note = _label("", "toolsFindingName", wrap=True)
        for label in (self.title, self.note):
            label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        text.addWidget(self.title)
        text.addWidget(self.note)
        row.addLayout(text, 1)
        self.source = _label("", "toolsFindingName", wrap=True)
        self.source.setFixedWidth(max(176, self.source.fontMetrics().averageCharWidth() * 22))
        row.addWidget(self.source)
        self.action = _Button("", f"toolsFindingOpen_{key}")
        self.action.clicked.connect(lambda: open_part(self.key))
        row.addWidget(self.action)

    def display(self, line: FindingLine, when: str, primary: bool) -> None:
        part = line.lead
        self.key = part.key
        title, note = _title(part), _note(line)
        source = m.TOOLS_LIST_DUPLICATES() if self.key == "duplicates" else _tool(self.key)
        if line.page in _PAGES:
            source += "\n" + _PAGES[line.page]()
        if when:
            source += "\n" + when
        self.source.setText(source)
        self.title.setText(title)
        self.note.setText(note)
        self.note.setVisible(bool(note))
        self.action.setText(_action(line))
        self.action.setAccessibleName(f"{self.action.text()} · {title} · {source}")
        self.action.setAccessibleDescription(note)
        _primary(self.action, primary)


def _primary(button: QPushButton, on: bool) -> None:
    kind = "primary" if on else ""
    if button.property("kind") != kind:
        button.setProperty("kind", kind)
        button.style().unpolish(button)
        button.style().polish(button)
        button.update()


class _ViewTask(TaskRunner):
    """A single local preference read or save must finish before Qt deletes its thread."""

    @Slot()
    def finish(self) -> None:
        self.close(wait_ms=2**31 - 1)


_view_tasks: WeakSet[_ViewTask] = WeakSet()


@atexit.register
def _finish_views() -> None:
    # An embedder may build a window without ever running or quitting Qt's event loop.
    for task in list(_view_tasks):
        task.finish()


class ToolsFindingsCard(QFrame):
    """Install in place of the old check-up panel. Forward the two queue counts to the page."""

    folded_changed = Signal(object)

    def __init__(
        self,
        page: LibraryCheckup,
        *,
        show_checks: Callable[[], None],
        open_duplicates: Callable[[], None] | None = None,
        add_folder: Callable[[], None] | None = None,
        search: QLineEdit | None = None,
        scope: QWidget | None = None,
        view: ToolsView | None = None,
        save_view: Callable[[ToolsView], None] | None = None,
        writable: Callable[[], bool] = lambda: False,
    ) -> None:
        super().__init__()
        self.setObjectName("toolsCheckupHeader")
        self.setAccessibleName(m.TOOLS_CHECK_TITLE())
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.page = page
        self._duplicates = open_duplicates
        self.view = view or ToolsView()
        self._view_task = _ViewTask(self)
        _view_tasks.add(self._view_task)
        self.destroyed.connect(self._view_task.finish)
        application = QApplication.instance()
        if application is not None:
            application.aboutToQuit.connect(self._view_task.finish)
        self._view_task.succeeded.connect(self._view_done)
        self._view_task.failed.connect(self._view_failed)
        self._factory: SessionFactory | None = None
        self._waiting = False
        self._chosen_open = self._chosen_groups = False
        self._save_view = save_view
        self._writable = writable
        self._search = search
        self._has_query = bool(search and search.text())
        self._all = False
        self._before: ToolFindings | None = None
        self.rows: dict[str, _Row] = {}
        self.badges: dict[str, RowFacts] = {}

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        header = QHBoxLayout()
        header.setContentsMargins(14, 7, 8, 7)
        header.setSpacing(10)
        column.addLayout(header)
        self.icon = HealthIcon("shield_check")
        self.icon.set_tone("info")
        header.addWidget(self.icon)
        self.heading = _label(m.TOOLS_CHECK_TITLE(), "toolsCheckupTitle", wrap=True)
        self._words = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        header.addLayout(self._words, 1)
        self._words.addWidget(self.heading)
        self.status = _label("", "toolsCheckupLine", wrap=True)
        self._words.addWidget(self.status, 1)
        self.check_button = _Button(m.TOOLS_CHECK_AGAIN(), "toolsCheckupAgain")
        self.check_button.setMinimumWidth(123)
        self.menu = QMenu(self.check_button)
        self.check_button.setMenu(self.menu)
        self._checks = [
            self.menu.addAction(words.FINDING_CHANGES(), page.check_changes),
            self.menu.addAction(words.FINDING_EVERYTHING(), page.check_again),
            self.menu.addAction(m.CHECKUP_DEEP_TITLE(), page._ask_deep),
        ]
        self.menu.addAction(words.FINDING_CHECKS(), show_checks)
        header.addWidget(self.check_button)
        self.pause = _Button(m.TOOLS_CHECK_PAUSE(), "toolsFindingsPause")
        self.resume = _Button(m.TOOLS_CHECK_RESUME(), "toolsFindingsResume")
        self.cancel = _Button(m.TOOLS_CHECK_CANCEL(), "toolsFindingsCancel")
        if page._job:
            self.pause.clicked.connect(page._job.pause)
            self.resume.clicked.connect(page._job.resume)
            self.cancel.clicked.connect(page._cancel_checkup)
        for button in (self.pause, self.resume, self.cancel):
            header.addWidget(button)
        self.toggle = _Toggle("", "toolsShowFindings")
        self.toggle.setCheckable(True)
        self.toggle.setChecked(self.view.open)
        self.toggle.toggled.connect(self._toggle)
        header.addWidget(self.toggle)
        self.folder_button = _Button(m.TOOLS_LIST_ADD_FOLDER(), "toolsAddFolder")
        self._can_add = add_folder is not None
        if add_folder is not None:
            self.folder_button.clicked.connect(add_folder)
        _primary(self.folder_button, True)
        header.addWidget(self.folder_button)
        self.progress = QProgressBar()
        self.progress.setAccessibleName(m.TOOLS_CHECK_TITLE())
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(3)
        column.addWidget(self.progress)
        self.body = QFrame()
        self.body.setObjectName("toolsGroupRows")
        column.addWidget(self.body)
        self._list = QVBoxLayout(self.body)
        self._list.setContentsMargins(0, 0, 0, 0)
        self._list.setSpacing(0)
        self.empty = _label("", "toolsFindingName", wrap=True)
        self.empty.setMargin(14)
        self._list.addWidget(self.empty)
        self.more = _Button("", "toolsShowAllFindings")
        self.more.setProperty("kind", "quiet")
        self.more.clicked.connect(self._expand)
        self._list.addWidget(self.more, 0, Qt.AlignmentFlag.AlignLeft)
        owner = scope or (search.parentWidget() if search is not None else None) or self
        self._escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), owner)
        self._escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._escape.activated.connect(self.escape)
        if search is not None:
            search.textChanged.connect(self._query_changed)
        page.changed.connect(self.refresh)
        self.refresh()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        stacked = event.size().width() < 680
        self._words.setDirection(
            QBoxLayout.Direction.TopToBottom if stacked else QBoxLayout.Direction.LeftToRight
        )
        self._words.setSpacing(2 if stacked else 10)

    def shutdown(self) -> None:
        self._waiting = False
        self._view_task.finish()

    def bind_view(self, factory: SessionFactory) -> None:
        """Read one preference in the background. A choice made during the read wins."""
        self._factory = factory
        self._save_view = self._schedule_save

        def read(_progress: object) -> ToolsView:
            with factory() as session:
                return ToolsViewRepository(session).load()

        self._view_task.start("read", read)

    @property
    def saving(self) -> bool:
        return self._waiting or self._view_task.busy

    def _view_done(self, phase: str, result: object) -> None:
        if phase == "read" and isinstance(result, ToolsView):
            self.view = ToolsView(
                self.view.open if self._chosen_open else result.open,
                self.view.folded if self._chosen_groups else result.folded,
            )
            self.toggle.setChecked(self.view.open)
            self.folded_changed.emit(self.view.folded)
        if self._waiting:
            self._waiting = False
            self._schedule_save(self.view)

    def _view_failed(self, _phase: str, _reason: str) -> None:
        # Keep the choices in this window if the preference could not be read or saved.
        self._waiting = False
        self._save_view = None

    def _schedule_save(self, view: ToolsView) -> None:
        factory = self._factory
        if factory is None or not self._writable():
            return

        def save(_progress: object) -> None:
            with factory.begin() as session:
                ToolsViewRepository(session).save(view)

        self._waiting = not self._view_task.start("save", save)

    def set_folded(self, groups: tuple[str, ...]) -> None:
        self._chosen_groups = True
        self._remember(replace(self.view, folded=groups))

    def _remember(self, view: ToolsView) -> None:
        if self.view != view:
            self.view = view
            if self._save_view is not None and self._writable():
                self._save_view(view)

    def _toggle(self, opened: bool) -> None:
        self._chosen_open = True
        self._remember(replace(self.view, open=opened))
        if not opened:
            self._all = False
        self.refresh()

    def _query_changed(self, query: str) -> None:
        self._has_query = bool(query)
        self._enable_escape()

    def _enable_escape(self) -> None:
        self._escape.setEnabled(self.view.open or self._has_query)

    def escape(self) -> None:
        popup = QApplication.activePopupWidget()
        if popup is not None:
            popup.close()
        elif self._search is not None and self._has_query:
            self._search.clear()
        elif self.view.open:
            self.toggle.setChecked(False)
            self.toggle.setFocus()

    def _expand(self) -> None:
        self._all = not self._all
        self._limit()

    def _limit(self) -> None:
        count = len(self.rows)
        if count <= 5:
            self._all = False
        for index, row in enumerate(self.rows.values()):
            row.setVisible(self.view.open and (count <= 5 or self._all or index < 4))
        self.more.setVisible(count > 5)
        arrow = (
            QStyle.StandardPixmap.SP_ArrowUp if self._all else QStyle.StandardPixmap.SP_ArrowDown
        )
        self.more.setIcon(self.style().standardIcon(arrow))
        self.more.setText(words.FINDING_FEWER() if self._all else words.FINDING_ALL(n=count))

    def _open(self, key: str) -> None:
        if key == "duplicates" and self._duplicates is not None:
            self._duplicates()
        else:
            self.page._review(key)

    def _status(self, running: bool) -> None:
        page, job = self.page, self.page._job
        controls = job.run.get("controls") or {} if job and running else {}
        for button, name in (
            (self.pause, "pause"),
            (self.resume, "resume"),
            (self.cancel, "cancel"),
        ):
            button.setVisible(bool(controls.get(name)))
            button.setEnabled(bool(job and not job.command_pending))
        empty = (
            page.tracks == 0
            and not running
            and not page.findings.lines
            and not page.unreadable
            and not (job and job.error)
        )
        self.folder_button.setVisible(empty and self._can_add)
        self.toggle.setVisible(not empty)
        self.check_button.setVisible(not empty and (not running or not any(controls.values())))
        for action in self._checks:
            set_action_blocker(action, page.start_blocker)
        self.heading.setText(m.TOOLS_CHECK_TITLE())
        self.progress.hide()
        if running and job:
            progress = job.run.get("progress") or {}
            total = int(progress.get("total") or 0)
            done = max(0, min(total, int(progress.get("done") or 0)))
            message = progress.get("message") if job.deep else ""
            self.heading.setText(
                message
                or (m.TOOLS_CHECK_TITLE() if total and job.active else page.progress_words())
            )
            parts = []
            if total:
                unit = words.FINDING_ITEMS if job.deep else words.FINDING_STEP
                if job.job.unit == "songs":
                    unit = words.FINDING_SONG_PROGRESS
                parts.extend([unit(done=done, total=total), f"{done * 100 // total} %"])
                self.progress.setRange(0, total)
                self.progress.setValue(done)
                self.progress.show()
                left = eta_words(job.job.progress.eta_seconds(), None) if job.active else None
                if left:
                    parts.append(left)
            text = " · ".join(parts)
        elif job and job.error:
            text = job.error
        elif page.unreadable:
            text = m.CHECKUP_UNREADABLE()
        elif empty:
            self.heading.setText(m.TOOLS_LIST_SCAN_FIRST())
            text = m.TOOLS_LIST_SCAN_NOTE()
        elif page.last_checked is not None:
            text = moment_words(page.last_checked)
            text = text[:1].upper() + text[1:]
            if page.checked_tracks is not None:
                text += " · " + words.FINDING_READ(n=page.checked_tracks)
        else:
            text = m.TOOLS_CHECK_EMPTY() if page.has_results else m.TOOLS_CHECK_READING()
        self.status.setText(text)

    def _when(self, part: FindingPart) -> str:
        job = self.page._job
        if self._before and job:
            progress = job.run.get("progress") or {}
            if progress.get("tool") == part.key:
                return words.FINDING_CHECKING()
            if part.audit and self._before.audits.get(part.key) != (part.audit, part.stale):
                return words.FINDING_JUST()
        if part.audit:
            when = moment_words(part.audit.at)
            if part.stale:
                return m.CHECKUP_OUT_OF_DATE(when=when)
            if self._before:
                return words.FINDING_FROM(when=when)
        return ""

    def _no_findings(self, result: ToolFindings) -> str:
        if self.page.unreadable:
            return m.CHECKUP_UNREADABLE_NOTE()
        clear, total = self.page.coverage
        missing = [_check_name(key) for key in result.covering if key not in result.covered]
        text = m.CHECKUP_ALL_GOOD() if result.clear else m.TOOLS_LIST_FOUND_SO_FAR()
        text += " · " + m.TOOLS_LIST_COVERED(checked=clear, total=total)
        if missing:
            text += "\n" + words.FINDING_MISSING(tools=list_words(missing))
        return text

    def refresh(self) -> None:
        result = self.page.findings
        running = bool(self.page.progress_words())
        if running and self._before is None:
            self._before = result
        elif not running:
            self._before = None
        self._status(running)
        self._enable_escape()
        count = len(result.lines)
        self.toggle.setText((words.FINDING_HIDE if self.view.open else words.FINDING_SHOW)(n=count))
        self.toggle.setAccessibleName(self.toggle.text())
        _primary(self.toggle, not self.view.open)
        metrics = self.toggle.fontMetrics()
        width = max(
            168,
            *(
                metrics.horizontalAdvance(label(n=99)) + 48
                for label in (words.FINDING_SHOW, words.FINDING_HIDE)
            ),
        )
        self.toggle.setFixedWidth(width)
        self.badges = {}
        previous, self.rows = self.rows, {}
        for index, line in enumerate(result.lines):
            trouble = line.lead.failed or line.lead.blocked or line.lead.priority == 0
            self.badges[line.row] = RowFacts(
                RowBadge(
                    "failed" if line.lead.failed else "blocked" if trouble else "ready",
                    _badge_title(line.lead),
                    _note(line),
                ),
                attention=True,
                trouble=trouble,
                checked=True,
            )
            if not self.view.open:
                continue
            row = previous.pop(line.row, None) or _Row(line.row, self._open)
            self.rows[line.row] = row
            if self._list.indexOf(row) != index:
                self._list.insertWidget(index, row)
            row.display(line, self._when(line.lead), index == 0)
            width = max(width, row.action.sizeHint().width())
        for row in previous.values():
            if row.action.hasFocus():
                self.toggle.setFocus()
            self._list.removeWidget(row)
            row.hide()
            row.deleteLater()
        last: QWidget = self.toggle
        for row in self.rows.values():
            row.action.setFixedWidth(width)
            QWidget.setTabOrder(last, row.action)
            last = row.action
        QWidget.setTabOrder(last, self.more)
        self.empty.setVisible(not count)
        if not count:
            self.empty.setText(self._no_findings(result))
        self._limit()
        self.body.setVisible(self.view.open and not self.toggle.isHidden())
