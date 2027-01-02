"""Review arrivals in bounded pages. Data and write authority stay in the services."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, Final

import shiboken6
from PySide6.QtCore import QPoint, QRect, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QMouseEvent, QPaintEvent, QResizeEvent
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from beatneat.domain.inbox import InboxChoices, InboxFolder
from beatneat.messages import display_number, display_time
from beatneat.ui import messages_inbox as m
from beatneat.ui import messages_inbox_run as answer_words
from beatneat.ui.add_to_playlist import Service
from beatneat.ui.genres_time_style import tokens_of
from beatneat.ui.inbox_activity import InboxActivity
from beatneat.ui.inbox_answers import Album, Compare
from beatneat.ui.inbox_choices import QUICK, Choices, MenuContext, caption
from beatneat.ui.inbox_icons import Mark
from beatneat.ui.inbox_look import (
    Badge,
    Button,
    Card,
    Heading,
    Link,
    Pick,
    Plain,
    Scroll,
    SubPage,
    Words,
    bold,
    clear,
    column,
    fill,
    line,
    rule,
    scaled,
)
from beatneat.ui.inbox_media import read_covers
from beatneat.ui.inbox_permission import Rules, change_folder
from beatneat.ui.inbox_progress import Progress, RunCard, StateBox, badge_of, below, progress
from beatneat.ui.inbox_songs import about_of, albums, place_of, title_of
from beatneat.ui.inbox_table import COVER, SongTable
from beatneat.ui.page_controls import PageControls
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.widget_paint import widget_painter
from beatneat.ui.wrapping_row import EqualColumnsLayout

PAGE = 100
# More folders than this stand in a list instead of side by side.
CARDS: Final = 4
type Row = Mapping[str, Any]

CAPTIONS: Final = {
    "check_schedule": m.INBOX_HOW_OFTEN,
    "copies": m.INBOX_IF_HAVE,
    "copy_tags": m.INBOX_IF_STAYS,
    "loudness": m.INBOX_LOUDNESS,
    "destination": m.INBOX_GOES,
    "playlist": m.INBOX_LIST,
}


@dataclass
class Snapshot:
    folders: tuple[InboxFolder, ...]
    path: Path | None
    status: Row
    songs: Row
    offset: int
    # What the run says about every folder, for their cards.
    states: Mapping[Path, Row] = field(default_factory=dict)


def _place(info: Row) -> Path:
    return Path(str(info.get("path") or info.get("folder") or ""))


def read_page(rules: Rules, service: Service, selected: Path | None, offset: int) -> Snapshot:
    folders = rules.folders()
    path = (
        selected
        if any(f.path == selected for f in folders)
        else (folders[0].path if folders else None)
    )
    api = service()
    if hasattr(api, "list_intake_inbox"):
        from beatneat.automation.service import _CAPABILITIES

        if not any(op.name == "library.intake.status" for op in _CAPABILITIES):
            # The original index is paged across all folders. Never label its total as a
            # per-folder count or its matches as already filed.
            legacy = api.list_intake_inbox(limit=PAGE, offset=offset)
            items = [dict(row, state="waits", reason=row["comparison"]) for row in legacy["items"]]
            return Snapshot(
                folders, path, {"legacy": True}, {"items": items, "total": legacy["total"]}, offset
            )
    status = api.invoke("library.intake.status", {})
    states = {_place(info): info for info in status["folders"]}
    if path is None:
        return Snapshot(folders, None, {}, {"items": [], "total": 0}, offset)
    songs = api.invoke(
        "library.intake.arrivals.list", {"folder": str(path), "limit": PAGE, "offset": offset}
    )
    return Snapshot(folders, path, states.get(path, {}), songs, offset, states)


def _comparison(item: Row) -> str:
    """An older preview gave the other copy as library_path. Runs keep it separate."""
    return str(
        item.get("compare_path") or (item.get("library_path") if "folder" not in item else "") or ""
    )


def _today(item: Row) -> str:
    """Use the recorded time of filing in the person's local time zone."""
    try:
        instant = datetime.fromisoformat(str(item.get("changed_at") or "")).astimezone()
    except ValueError:
        return ""
    return display_time(instant) if instant.date() == datetime.now().date() else ""


def _stage(item: Row) -> str:
    if item.get("message"):
        return str(item["message"])
    if item.get("state") == "arriving":
        return m.INBOX_ARRIVED()
    return {
        "landed": m.INBOX_READING,
        "read": m.INBOX_IDENTIFYING,
        "name": m.INBOX_COMPARING,
        "write": m.INBOX_FILING,
        "file": m.INBOX_FINISHING,
        "tell": m.INBOX_FINISHING,
    }.get(item.get("step", ""), m.INBOX_PREPARING)()


class FolderCard(Card):
    """A folder: its path, what it does and its state. The chosen one opens onto its menus."""

    chosen = Signal(object)

    def __init__(
        self, folder: InboxFolder, state: Progress, ctx: MenuContext, run: Callable[[], object]
    ) -> None:
        super().__init__("", (14, 9, 14, 9), 0)
        self.folder = folder.path
        permission = "none" if folder.choices.mode == "prepare_only" else folder.permission
        self.badge = badge_of(state, permission)
        mode = caption("mode", folder.choices, ctx)
        text = column(
            Words(str(folder.path), "monoStrong"), Words(below(state, mode), "hint"), spacing=1
        )
        self.choices = Button(m.INBOX_CHOICES(), run, size="small")
        self.choices.setAccessibleName(f"{m.INBOX_CHOICES()} · {folder.path}")
        self.choices.setCheckable(True)
        words = Plain(text)
        row = line(Mark("folder", 18, "text"), words, 1, self.badge, self.choices, spacing=12)
        row.let_shrink(words)
        self.column.addStretch(1)  # beside a higher card its words stay in the middle
        self.column.addLayout(row)
        self.column.addStretch(1)
        self.setAccessibleName(f"{folder.path}, {self.badge.text()}")

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(
            event.position().toPoint()
        ):
            self.chosen.emit(self.folder)
        super().mouseReleaseEvent(event)


class _Panel(Card):
    """The menus of the chosen folder, joined to its card: the line at its top stops there."""

    def __init__(self) -> None:
        super().__init__("panel", (15, 12, 15, 10), 8)
        self.tab: QWidget | None = None

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if self.tab is None or self.property("inboxCard") != "panel":
            return
        with widget_painter(self) as painter:
            painter.setPen(QColor(tokens_of(self)["accent"]))
            left = self.tab.mapToGlobal(QPoint(0, 0)).x() - self.mapToGlobal(QPoint(0, 0)).x()
            for start, end in ((0, left), (left + self.tab.width() - 1, self.width() - 1)):
                if end > start:
                    painter.drawLine(start, 0, end, 0)


class Folders(Plain):
    """The Inbox folders side by side, and the menus of the chosen one below them."""

    picked = Signal(object)
    LEAST: Final = 330

    def __init__(self, panel: _Panel) -> None:
        self._box = column(spacing=0)
        super().__init__(self._box)
        self.open = True
        self._cards: list[FolderCard] = []
        self._holders: list[Plain] = []
        self._path: Path | None = None
        self._host = Plain()
        self._row = EqualColumnsLayout(self._host, minimum=self.LEAST)
        self._row.setSpacing(14)
        self.others = Pick()
        self.others.setAccessibleName(m.INBOX_FOLDERS())
        self.others.activated.connect(self._other)
        self.panel = panel
        for widget in (self._host, self.others, panel):
            self._box.addWidget(widget)

    def show_folders(
        self,
        folders: Sequence[InboxFolder],
        path: Path | None,
        states: Mapping[Path, Progress],
        ctx: MenuContext,
    ) -> None:
        clear(self._row)
        self._path = path
        self._cards, self._holders = [], []
        many = len(folders) > CARDS
        for folder in folders:
            if many and folder.path != path:
                continue
            card = FolderCard(
                folder, states.get(folder.path, Progress()), ctx, partial(self._toggle, folder.path)
            )
            card.chosen.connect(self._pick)
            holder = Plain(column(card))
            self._cards.append(card)
            self._holders.append(holder)
            self._row.addWidget(holder)
        self.others.setVisible(many)
        if many:
            self.others.blockSignals(True)
            self.others.clear()
            for folder in folders:
                self.others.addItem(str(folder.path), folder.path)
            self.others.setCurrentIndex(self.others.findData(path))
            self.others.blockSignals(False)
        self._join()

    def _other(self, index: int) -> None:
        self._pick(self.others.itemData(index))

    def _pick(self, path: Path) -> None:
        if path != self._path:
            self.picked.emit(path)

    def _toggle(self, path: Path) -> None:
        self.open = True if path != self._path else not self.open
        self._pick(path)
        self._join()

    def _join(self) -> None:
        """Which card the panel hangs on. Only a card in the last line touches it."""

        shown = self.open and self._path is not None and bool(self._cards)
        self.panel.setVisible(shown)
        least = max((h.minimumSizeHint().width() for h in self._holders), default=0)
        least = max(self.LEAST, least)
        across = min(len(self._cards), (self.width() + 14) // (least + 14)) or 1
        last = (len(self._cards) - 1) // across * across
        many = not self.others.isHidden()
        joined = False
        for index, (card, holder) in enumerate(zip(self._cards, self._holders, strict=True)):
            mine = card.folder == self._path
            touches = mine and shown and index >= last and not many
            joined = joined or touches
            card.choices.setChecked(mine and shown)
            card.set_kind("tab" if touches else "accent" if mine and len(self._cards) > 1 else "")
            gap = 10 if shown and index >= last and not touches else 0
            layout = holder.layout()
            if layout is not None and layout.contentsMargins().bottom() != gap:
                layout.setContentsMargins(0, 0, 0, gap)
            if mine:
                self.panel.tab = holder
        self.panel.set_kind("panel" if joined else "accent")
        self._box.setSpacing(0 if joined else 8)
        self.panel.update()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._join()


class _Even(EqualColumnsLayout):
    """The six menus in one, two, three or six lines, so that no line has a gap at its end."""

    def _arrange(self, rect: QRect, *, apply: bool) -> int:
        least, space = self._minimum, self.spacing()
        fits = (rect.width() + space) // (self._cell() + space)
        across = next((count for count in (6, 3, 2) if count <= fits), 1)
        self._minimum = max(least, (rect.width() - space * (across - 1)) // across)
        try:
            return super()._arrange(rect, apply=apply)
        finally:
            self._minimum = least


class _List(Card):
    """A card with a heading, its number, a list and a line at the foot."""

    def __init__(self, title: str, tone: str, nothing: str, right: QWidget | None = None) -> None:
        super().__init__("", (16, 14, 16, 14), 8)
        self.title = Words(title, "section")
        self.title.setMinimumHeight(scaled(self, 32))  # one head has a button, one has none
        self.number = Badge("", "ok" if tone == "ok" else "count")
        head = line(self.title, self.number, 1)
        if right is not None:
            head.addWidget(right)
        self.column.addLayout(head)
        self.table = SongTable(
            title, (m.INBOX_SONG(), m.INBOX_STATE()), (3, 2), head=False, lines=False, pad=0
        )
        self.column.addWidget(self.table)
        self.nothing = Words(nothing, "soft")
        self.column.addWidget(self.nothing)
        self.line = rule()
        self.column.addWidget(self.line)
        self.foot = Words("", "hint")
        self.foot.setMinimumHeight(24)  # as high as a line with a link
        self.link = Link(m.INBOX_SHOW())
        self.column.addLayout(line(self.foot, self.link, spacing=4))
        self.column.addStretch(1)

    def show_rows(self, count: int, foot: str = "", *, link: bool = False) -> None:
        rows = self.table.rowCount()
        self.number.setText(display_number(count))
        self.number.setAccessibleName(self.number.text())
        self.number.setVisible(count > 0)
        self.table.setVisible(rows > 0)
        self.nothing.setVisible(rows == 0 and not count)
        self.foot.say(foot)
        for part in (self.line, self.foot):
            part.setVisible(bool(foot))
        self.link.setVisible(bool(foot) and link)
        self.table.fit()


class InboxPage(QWidget):
    """The Inbox in the place of Review: its folders, the run, what waits and what is done."""

    waits_changed = Signal(int)
    proposal_requested = Signal(str)
    library_requested = Signal(str)
    back_requested = Signal()

    def __init__(
        self,
        rules: Rules,
        ctx: MenuContext,
        service: Service,
        *,
        settings: Callable[[Path | None], None] | None = None,
        setup: Callable[[], None] | None = None,
        refresh_context: Callable[[], MenuContext] | None = None,
        open_choice: Callable[[Path, str], None] | None = None,
        activity: Callable[[Sequence[Row]], None] | None = None,
    ) -> None:
        super().__init__()
        self.setAccessibleName(m.INBOX_HEADING())
        self.setObjectName("reviewIntakeInbox")
        self.rules = rules
        self.ctx = ctx
        self.service = service
        self._settings = settings or (lambda path: ctx.open_setting("intake_folders"))
        self._setup = setup or (lambda: self._settings(None))
        self._refresh_context = refresh_context
        self._open_choice = open_choice
        self._activity = activity
        self.folder: Path | None = None
        self._folder: InboxFolder | None = None
        self._items: list[Row] = []
        self._runs: Sequence[Row] = ()
        self._page: SubPage | None = None
        self._came_from: QWidget | None = None
        self._reader = TaskRunner(self)
        self._reader.succeeded.connect(self._show)
        self._reader.failed.connect(self._error)
        self._action = TaskRunner(self)
        self._action.succeeded.connect(self._acted)
        self._offset = 0
        self._status: Row = {}
        self._saved_folders: tuple[InboxFolder, ...] = ()
        self._poll = QTimer(self)
        self._poll.setInterval(1500)
        self._poll.timeout.connect(self._refresh)
        self._poll.start()
        self._action.failed.connect(self._error)
        self._stop = TaskRunner(self)
        self._stop.succeeded.connect(self._acted)
        self._stop.failed.connect(self._error)
        self._covers = TaskRunner(self, asked=False)
        self._covers.succeeded.connect(self._show_covers)
        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(0, 0, 0, 0)
        self._outer.setSpacing(0)
        body = Plain()
        page = column(spacing=14)
        page.setContentsMargins(24, 14, 24, 18)
        body.setLayout(page)
        self.view = Scroll(body)
        self._outer.addWidget(self.view)

        self.heading = Heading(m.INBOX_HEADING(), m.INBOX_ARRIVALS(), m.INBOX_REVIEW())
        self.heading.back.connect(self.back_requested)
        self.manage = Button(m.INBOX_OPEN(), lambda: self._settings(None), mark="folder")
        self.check = Button(m.INBOX_CHECK(), lambda: self._run("run"), kind="primary", mark="again")
        self.check.setEnabled(False)
        self.note = Words("", "hint")
        self.heading.add(self.note, self.manage, self.check)
        page.addWidget(self.heading)

        self.menus = Choices(InboxChoices(), ctx, self._change)
        self.choices = _Panel()
        fields = _Even(minimum=160)
        fields.setSpacing(12)
        for key in QUICK:
            fields.addWidget(
                Plain(column(Words(CAPTIONS[key](), "label"), self.menus.buttons[key], spacing=4))
            )
        self.choices.column.addLayout(fields)
        self.all = Link(m.INBOX_ALL_FOLDER(), lambda: self._settings(self.folder))
        self.choices.column.addLayout(line(Words(m.INBOX_NEXT_RUN(), "hint"), 1, self.all))
        self.folders = Folders(self.choices)
        self.folders.picked.connect(self._choose)
        page.addWidget(self.folders)

        self.state = StateBox(
            {
                "try": lambda: self._run("run"),
                "choose": lambda: self._settings(self.folder),
                "go_on": lambda: self._run("resume"),
                "file": lambda: self._run("file"),
                "look": self._look,
            }
        )
        self.state.hide()
        page.addWidget(self.state)
        self.run = RunCard(lambda: self._run("pause"))
        self.pause = self.run.pause
        self.run.hide()
        page.addWidget(self.run)

        self.waiting_card = Card("", (1, 1, 1, 1), 0)
        self.wait_title = Words(m.INBOX_WAIT(), "section")
        self.wait_number = Badge("", "accent")
        head = line(self.wait_title, self.wait_number, 1, Words(m.INBOX_GOES_ON(), "hint"))
        head.setContentsMargins(14, 11, 14, 9)
        self.waiting_card.column.addLayout(head)
        self.waiting = SongTable(
            m.INBOX_WAIT(), (m.INBOX_SONG(), m.INBOX_WHY(), ""), (37, 63, 0), rows=PAGE
        )
        self.waiting.cellActivated.connect(lambda row, _column: self._open(row))
        self.waiting_card.column.addWidget(self.waiting)
        self.no_waits = Words(m.INBOX_NO_WAITS(), "soft")
        self.no_waits.setContentsMargins(14, 0, 14, 12)
        self.waiting_card.column.addWidget(self.no_waits)
        page.addWidget(self.waiting_card)

        lists = EqualColumnsLayout(minimum=380)
        lists.setSpacing(14)
        self.activity = Button(m.INBOX_ACTIVITY(), self._open_activity, kind="quiet")
        self.way_list = _List(m.INBOX_WORK(), "", m.INBOX_NO_WAY())
        self.filed_list = _List(m.INBOX_FILED(), "ok", m.INBOX_NO_FILED(), self.activity)
        self.working, self.filed = self.way_list.table, self.filed_list.table
        self.filed_list.link.clicked.connect(self._open_folder)
        lists.addWidget(self.way_list)
        lists.addWidget(self.filed_list)
        self.lists = Plain(lists)
        page.addWidget(self.lists)

        self.pager = PageControls()
        self.pager.page_requested.connect(lambda n: self.reload(n * PAGE))
        # The size of a page is fixed here.
        for part in (
            *self.pager.findChildren(QComboBox),
            *self.pager.findChildren(QLabel, "pageControlsSizeLabel"),
        ):
            part.hide()
        page.addWidget(self.pager, 0, Qt.AlignmentFlag.AlignHCenter)
        self.empty_title = Words("", "section")
        self.empty_words = Words("", "soft")
        self.first = Button(m.INBOX_CHOOSE_FOLDER(), lambda: self._setup(), kind="primary")
        self.open_folder = Button(m.INBOX_OPEN_FOLDER(), self._open_folder, kind="quiet")
        self.empty = Plain(self._nothing())
        page.addWidget(self.empty, 1)
        page.addStretch(1)
        for part in (self.folders, self.waiting_card, self.lists, self.pager, self.empty):
            part.hide()

    def _nothing(self) -> QVBoxLayout:
        """What stands in the middle while there is no folder or no song."""

        box = column(spacing=12)
        box.addStretch(1)
        for words in (self.empty_title, self.empty_words):
            words.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            words.setFixedWidth(340)
            # Between two stretches, so that the column knows how many lines these words take.
            row = QHBoxLayout()
            row.addStretch(1)
            row.addWidget(words)
            row.addStretch(1)
            box.addLayout(row)
        for button in (self.first, self.open_folder):
            box.addWidget(button, 0, Qt.AlignmentFlag.AlignHCenter)
        box.addStretch(1)
        return box

    # -- another page in the place of this one ---------------------------------------------------

    def show_page(self, page: SubPage) -> None:
        """Show ``page`` here until it is answered."""

        if self._page is not None:
            self._page.reject()
        self._came_from = self.focusWidget()
        self._page = page
        self.view.hide()
        self._outer.addWidget(page)
        page.finished.connect(self._page_done)
        page.show()
        page.heading.back_button.setFocus(Qt.FocusReason.OtherFocusReason)

    def _page_done(self, result: int) -> None:
        page, self._page = self._page, None
        self.view.show()
        if page is not None:
            page.hide()
            page.deleteLater()
        if self._came_from is not None and shiboken6.isValid(self._came_from):
            self._came_from.setFocus(Qt.FocusReason.OtherFocusReason)
        self._came_from = None
        if result:
            self.reload()

    # -- the folder and its choices --------------------------------------------------------------

    def _choose(self, path: Path) -> None:
        self.folder = path
        for table in (self.waiting, self.filed, self.working):
            table.setRowCount(0)
        self.reload()

    def _change(self, values: dict[str, Any]) -> None:
        if self.folder is None or self._folder is None or not self.ctx.writable:
            return
        try:
            changed = change_folder(
                self, self.rules, self.folder, values, writable=self.ctx.may_write
            )
        except (ValueError, RuntimeError, OSError):
            changed = False
        if changed:
            self.reload()
        else:
            self.menus.refresh(self._folder.choices)
            self._say(m.INBOX_NO_SAVE(), problem=True)

    def _always_better(self) -> None:
        if self.folder and self._folder and self.ctx.may_write() and not self._action.busy:
            try:
                saved = change_folder(
                    self, self.rules, self.folder, {"copies": "better"}, writable=self.ctx.may_write
                )
            except (ValueError, RuntimeError, OSError):
                saved = False
            if saved:
                if self._page:
                    self._page.reject()
                self._run("run")
            else:
                self._say(m.INBOX_NO_SAVE(), problem=True)

    # -- the run ---------------------------------------------------------------------------------

    def _say(self, text: str, *, problem: bool = False) -> None:
        self.note.set_style("danger" if problem else "hint")
        self.note.say(text)
        self.note.setVisible(bool(text))

    def _refresh(self) -> None:
        if self.isVisible() and not self._page and not self._reader.busy:
            api = self.service
            folder = self.folder

            def check() -> Snapshot | None:
                status = api().invoke("library.intake.status", {})
                current: Row = next((r for r in status["folders"] if _place(r) == folder), {})
                if current != previous or rules.folders() != saved:
                    return read_page(rules, api, folder, offset)
                return None

            rules, offset, previous = self.rules, self._offset, self._status
            saved = self._saved_folders
            self._reader.start("poll", lambda _: check())

    def _acted(self, phase: str, answer: Any) -> None:
        if phase == "preview":
            from beatneat.automation import inbox_run
            from beatneat.ui.inbox_activity import confirm_list
            from beatneat.ui.inbox_choices import program_name

            self.state.setEnabled(True)
            if not answer or answer.folder != self.folder or not self.ctx.may_write():
                self._say(m.INBOX_RECHECK(), problem=True)
                return
            lines = [m.INBOX_FILE_ONCE(), str(answer.folder)]
            for item in answer.items:
                lines.append(" · ".join(filter(None, (item["album"], item["path"]))))
                if item["target"]:
                    lines.append(f"{m.INBOX_GOES()} · {item['target']}")
            removed = [item["removed"] for item in answer.items if item["removed"]]
            if removed:
                lines.extend([m.INBOX_COPIES_LEAVING(), *removed])
            for program, target in answer.playlists:
                lines.append(f"{m.INBOX_LIST()} · {program_name(program)} · {target}")
            self._say("")
            if (
                confirm_list(self, m.INBOX_FILE_THEM(), "\n".join(lines))
                and self.ctx.may_write()
                and answer.folder == self.folder
                and self._status.get("can_file")
            ):
                api = self.service
                self.state.setEnabled(False)
                self._action.start("confirmed", lambda _: inbox_run.file_confirmed(api(), answer))
            return
        if phase == "confirmed" and answer.get("status") != "checked":
            self.state.setEnabled(True)
            self._say(m.INBOX_RECHECK(), problem=True)
            self._status = {}
            return
        self.reload(self._offset)

    def _run(self, verb: str) -> None:
        if verb == "pause" and self.folder and self.ctx.may_write():
            api = self.service
            folder = str(self.folder)
            self.pause.setEnabled(False)
            self._stop.start(
                verb, lambda _: api().invoke("library.intake.pause", {"folder": folder})
            )
            return
        if self._action.busy:
            self._say(m.INBOX_READING())
            return
        if not self.ctx.may_write() or self.folder is None:
            self._say(m.INBOX_UNAVAILABLE(), problem=True)
            return
        service = self.service
        params = {"folder": str(self.folder)}
        self.check.setEnabled(False)
        self.pause.setEnabled(False)
        self._say(m.INBOX_READING())
        if verb == "file":
            from beatneat.automation import inbox_run

            path = self.folder
            if self._status.get("can_file"):
                self.state.setEnabled(False)
                self._action.start("preview", lambda _: inbox_run.filing_preview(service(), path))
            return
        self._action.start(
            verb, lambda progress: service().invoke("library.intake." + verb, params)
        )

    def reload(self, offset: int = 0) -> None:
        if self._refresh_context is not None:
            self.ctx = self._refresh_context()
            self.menus.ctx = self.ctx
        self._say(m.INBOX_READING())
        # What is shown stays until the answer is here, but nothing in it acts any more.
        self._items = []
        self._runs = ()
        self._folder = None
        self.state.setEnabled(False)
        self.pause.setEnabled(False)
        self._status = {}
        self.choices.setEnabled(False)
        self.check.setEnabled(False)
        self.activity.setEnabled(False)
        self.pager.setEnabled(False)
        rules, service, path = self.rules, self.service, self.folder

        def read() -> None:
            self._reader.start("inbox", lambda progress: read_page(rules, service, path, offset))

        self._reader.replace_when_idle(read)

    def _error(self, phase: str, reason: str) -> None:
        self._say(m.INBOX_UNREAD(), problem=True)
        self.check.setEnabled(False)
        self.state.setEnabled(False)
        self._status = {}

    def _show(self, phase: str, result: Snapshot | None) -> None:
        if result is None:
            return
        self.state.setEnabled(True)
        self._offset = result.offset
        self._status = result.status
        self._saved_folders = result.folders
        self.folder = result.path
        self._folder = next((f for f in result.folders if f.path == result.path), None)
        info = result.status
        items = result.songs["items"][:PAGE]
        total = result.songs["total"]
        states = {path: progress(row) for path, row in result.states.items()}
        if result.states and all(state.waits is not None for state in states.values()):
            self.waits_changed.emit(sum(state.waits or 0 for state in states.values()))
        elif not result.folders:
            self.waits_changed.emit(0)
        now = progress(info)
        there = self._folder is not None
        if self._folder is not None:
            self.menus.permitted = (
                self._folder.permission == "given" and self._folder.choices.mode != "prepare_only"
            )
            self.menus.refresh(self._folder.choices)
            self.folders.show_folders(
                result.folders,
                result.path,
                states | {self._folder.path: now} if info else states,
                self.ctx,
            )
        self.folders.setVisible(there)
        self.choices.setEnabled(True)
        self.manage.setVisible(there)
        self.check.setVisible(there)
        self.check.setEnabled(
            bool(
                there
                and info
                and self.ctx.writable
                and not self._action.busy
                and not now.running
                and now.kind not in {"paused", "many"}
                and now.reason != "failures"
            )
        )
        self.state.show_state(now, writable=self.ctx.writable and not self._action.busy)
        running = (
            now.running
            if now.live
            else now.counted and now.kind in {"", "paused"} and now.total > 0
        )
        self.run.setVisible(running)
        if running:
            listed = self._folder.choices.playlist if self._folder else None
            self.run.show_run(
                now, playlist=bool(listed), writable=self.ctx.writable and not self._stop.busy
            )
        words = str(info.get("summary") or "")
        if info.get("legacy") and total:
            words = m.INBOX_ALL() + " · " + m.INBOX_PREPARE()
        if now.live and not now.kind and not now.running:
            words = now.message
        self._say(words if info or not there else m.INBOX_UNREAD())
        self._runs = info.get("runs", ())
        if now.live and any(item.get("run_id") for item in items):
            self._runs = ({"folder": str(result.path), "history": True},)
        self.activity.setEnabled(bool(self._runs))
        self.activity.setVisible(bool(self._runs))
        self.pager.setVisible(total > PAGE)
        self._rows(items, now)
        empty = total == 0 and not running and not now.kind and (not there or bool(info))
        self.waiting_card.setVisible(not empty)
        self.lists.setVisible(not empty and not info.get("legacy"))
        self.pager.set_state(result.offset // PAGE, PAGE, total)
        self.pager.setEnabled(True)
        self.empty.setVisible(empty)
        self.empty_title.say("" if there else m.INBOX_NONE_YET())
        self.empty_title.setVisible(not there)
        self.empty_words.say(m.INBOX_PUT_MUSIC() if there else m.INBOX_FIRST_TIME())
        self.first.setVisible(not there)
        self.open_folder.setVisible(there)
        self._read_covers()

    def _rows(self, items: Sequence[Row], now: Progress) -> None:
        held = self.waiting.focus_row()
        for table in (self.waiting, self.filed, self.working):
            table.setUpdatesEnabled(False)
            table.setRowCount(0)
        self._items = []
        way: list[Row] = []
        filed: list[Row] = []
        arriving: list[Row] = []
        left: list[Row] = []
        for item in items:
            state = item["state"]
            if state == "waits":
                self._wait(item)
            elif state == "filed":
                if now.live:
                    if time := _today(item):
                        filed.append(dict(item, time=time))
                elif item.get("today", True) is True:
                    filed.append(item)
            elif state == "working":
                way.append(dict(item, message=_stage(item)) if now.live else item)
            elif state == "arriving":
                arriving.append(item)
            elif state == "left":
                left.append(item)
        for table, rows in ((self.working, way), (self.filed, filed)):
            for item in albums(rows, self.folder):
                right = item.get("time") if table is self.filed else item.get("message")
                if not now.live:
                    right = right or item.get("reason")
                place = place_of(item)
                about = about_of(item)
                if now.live and table is self.filed and place:
                    target = str(Path(place).parent) if item.get("songs") else place
                    about = "\n".join(filter(None, (about, target)))
                row = table.add(((title_of(item), about, "song"), (str(right or ""), "", "end")))
                table.keep(row, 0, Qt.ItemDataRole.UserRole, place)
        waits = now.waits if now.waits is not None else len(self._items)
        self.wait_number.setText(display_number(waits))
        self.wait_number.setAccessibleName(self.wait_number.text())
        self.wait_number.setVisible(waits > 0)
        self.waiting.setVisible(bool(self._items))
        self.no_waits.setVisible(
            not self._items
            and not waits
            and not now.running
            and bool(self._status)
            and not now.kind
            and (not now.live or bool(self._status.get("last")))
        )
        counted = now.counted or now.live
        self.way_list.show_rows(now.way if counted else len(way), self._arriving(arriving))
        shown = self._left(left)
        filed_count = self._status.get("filed_today", now.filed if now.counted else len(filed))
        self.filed_list.show_rows(int(filed_count), shown, link=bool(shown))
        if now.live and (
            now.running or now.kind or not self._status.get("last") or not self.pager.isHidden()
        ):
            self.filed_list.nothing.hide()
            self.way_list.nothing.hide()
        self.waiting.fit()
        for table in (self.waiting, self.filed, self.working):
            table.setUpdatesEnabled(True)
        if held >= 0:
            self.waiting.focus_button(min(held, self.waiting.rowCount() - 1), 2)

    def _wait(self, item: Row) -> None:
        title = title_of(item)
        reason = str(item.get("message") or m.INBOX_UNKNOWN())
        row = self.waiting.add(((title, about_of(item), "song"), (reason, "", ""), ("", "", "")))
        self.waiting.keep(
            row, 0, Qt.ItemDataRole.UserRole, str(item.get("current_path") or item["path"])
        )
        self._items.append(item)
        words = m.INBOX_COMPARE if _comparison(item) else m.INBOX_CHOOSE
        if item.get("answer") == "name":
            words = m.INBOX_NAME_IT
        button = Button(words(), partial(self._open, row), size="small")
        button.setAccessibleName(title + " · " + words())
        button.setEnabled(
            bool(
                _comparison(item)
                or item.get("answer") == "name"
                or item.get("tracks")
                or item.get("review_state") in {"approved", "required"}
            )
        )
        if "folder" in item and (
            not button.isEnabled()
            or item.get("reason") in {"destination", "playlist_program", "playlist_folder"}
        ):
            button.deleteLater()
            caption, action = self._way_out(item)
            button = Button(caption, action, size="small")
            button.setAccessibleName(title + " · " + caption)
        self.waiting.set_button(row, 2, button)

    def _way_out(self, item: Row) -> tuple[str, Callable[[], object]]:
        reason = item.get("reason")
        path = str(item.get("current_path") or item["path"])
        if reason in {"playlist_program", "playlist_folder", "destination"}:
            key = "destination" if reason == "destination" else "playlist_programs"
            if self._open_choice and self.folder:
                return answer_words.ANSWER_SETTINGS(), partial(self._open_choice, self.folder, key)
            return answer_words.ANSWER_SETTINGS(), partial(self._settings, self.folder)
        if item.get("question") in {"same_delivery", "copy_check"}:
            return m.INBOX_CHECK(), lambda: self._run("run")
        if reason in {"review", "album", "cover", "prepared", "permission"}:
            return answer_words.ANSWER_OPEN(), lambda: self.proposal_requested.emit(path)
        if reason == "daily_limit" and self._status.get("can_file"):
            return m.INBOX_FILE_THEM(), lambda: self._run("file")
        if (
            reason in {"interrupted", "write_interrupted", "undo", "playlist_stays", "failures"}
            and self._activity
        ):
            return m.INBOX_ACTIVITY(), self._open_activity
        if reason in {"playlist", "large", "offline", "space"}:
            return answer_words.ANSWER_SETTINGS(), lambda: self._settings(self.folder)
        if reason == "person":
            return m.INBOX_RESUME(), lambda: self._run("resume")
        if reason in {
            "album_wait",
            "away",
            "playlist_retry",
            "source_retry",
            "screen",
            "arriving",
            "in_use",
            "unfinished",
            "together",
        }:
            return m.INBOX_CHECK(), lambda: self._run("run")
        return answer_words.ANSWER_LIBRARY(), lambda: self.library_requested.emit(path)

    def _arriving(self, items: Sequence[Row]) -> str:
        """The line about songs that are still being copied into the folder."""

        found = albums(items, self.folder)
        if not found:
            return ""
        minutes = str(self._folder.choices.settle_minutes if self._folder else 5)
        if len(found) > 1:
            count = sum(int(item.get("songs", 1)) for item in found)
            return fill(m.INBOX_ARRIVING_MANY, count=display_number(count), minutes=minutes)
        item = found[0]
        return fill(
            m.INBOX_ARRIVING,
            name=bold(title_of(item), ink=False),
            songs=m.INBOX_SONGS(n=int(item.get("songs", 1))),
            minutes=minutes,
        )

    @staticmethod
    def _left(items: Sequence[Row]) -> str:
        if not items:
            return ""
        archives = all(item.get("reason") == "archive" for item in items)
        words = m.INBOX_LEFT_ARCHIVES if archives else m.INBOX_LEFT_FILES
        return words(n=len(items))

    # -- covers ----------------------------------------------------------------------------------

    def _tables(self) -> tuple[SongTable, ...]:
        return (self.waiting, self.working, self.filed)

    def _read_covers(self) -> None:
        paths = [
            str(table.kept(row, 0, Qt.ItemDataRole.UserRole))
            for table in self._tables()
            for row in range(min(40, table.rowCount()))
        ]
        if paths:
            self._covers.replace_when_idle(partial(self._start_covers, paths))

    def _start_covers(self, paths: list[str]) -> None:
        self._covers.start("covers", lambda _progress: read_covers(paths))

    def _show_covers(self, _phase: str, found: Mapping[str, object]) -> None:
        for table in self._tables():
            for row in range(table.rowCount()):
                cover = found.get(str(table.kept(row, 0, Qt.ItemDataRole.UserRole)))
                if cover is not None:
                    table.keep(row, 0, COVER, cover)

    # -- what a row and a button open ------------------------------------------------------------

    def _open(self, row: int) -> None:
        if not 0 <= row < len(self._items):
            return
        item = self._items[row]
        choices = self._folder.choices if self._folder else InboxChoices()

        def proposal() -> None:
            if self._page:
                self._page.reject()
            self.proposal_requested.emit(item["path"])

        if other := _comparison(item):
            always = self._always_better if choices.copies != "better" else None
            self.show_page(
                Compare(
                    dict(
                        item, library_path=other, copies_waiting=self._status.get("copies_waiting")
                    ),
                    choices,
                    self.ctx,
                    always=always,
                    service=self.service,
                    proposal=proposal if item.get("compare_path") else None,
                )
            )
        elif item.get("answer") == "name":
            self.library_requested.emit(item["path"])
        elif item.get("tracks"):
            shown = {**item, "cover": self.waiting.kept(row, 0, COVER)}

            self.show_page(
                Album(
                    shown, None, self.ctx, show_filed=self._filed_of(item), open_proposal=proposal
                )
            )
        elif item.get("review_state") in {"approved", "required"}:
            self.proposal_requested.emit(item["path"])

    def _filed_of(self, item: Row) -> Callable[[], object] | None:
        """Library with the first song of the album that is filed, when its place is known."""

        for song in item.get("tracks", ()):
            if song.get("state") == "filed" and song.get("path"):
                return partial(self.library_requested.emit, place_of(song))
        return None

    def _look(self) -> None:
        """The songs that wait: the first of them has the keys."""

        self.view.ensureWidgetVisible(self.waiting_card)
        self.waiting.focus_button(0, 2)

    def _open_folder(self) -> None:
        if self.folder is not None and self.folder.is_absolute():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder)))

    def _open_activity(self) -> None:
        if self._activity:
            self._activity(self._runs)


__all__ = [
    "Album",
    "Compare",
    "InboxActivity",
    "InboxPage",
    "Snapshot",
    "about_of",
    "albums",
    "read_page",
    "title_of",
]
