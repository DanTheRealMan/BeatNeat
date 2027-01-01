"""The answer of Compare with backup copies, above its files (0.9.10).

The tool asks one question: is any music missing since a backup copy was made? ``BackupAnswer``
stands on the shared tool page and answers it first: a large heading, the missing files by album
with a Restore button for each, or an all-clear. Songs that BeatNeat removed are not in the Library
any more: then the heading says "Nothing else is missing", is not green, and a line counts them. The
page's own table, one row for each file, is one click deeper ("Show the files").

It writes nothing and reads no file. An album's Restore button ticks that album's rows and
presses the page's Apply, so the plan, the one confirmation and the Undo are the page's.

``BackupFacts`` is what the last comparison read. It decides whether an all-clear may be shown: only
when every file of every backup copy was looked for and accounted for. A folder or file that
could not be read, a file that BeatNeat never saw, a backup folder that is probably the wrong one
or a check that stopped early is named instead.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final, cast

import shiboken6
from PySide6.QtCore import QEvent, Qt, QTimer, QUrl
from PySide6.QtGui import QCursor, QDesktopServices
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.backup_comparison import (
    EMPTY_COPY_NOTE,
    KEPT_UNPROVEN,
    LINK,
    NO_ORIGINAL,
    SAME_NAME,
    place_taken,
)
from beatneat.domain.naming import DISC_FOLDER
from beatneat.messages import display_date, display_number, display_time
from beatneat.ui import messages_tools_audio as audio_words
from beatneat.ui import review_messages as words
from beatneat.ui.theme_restyle import restyle
from beatneat.ui.tool_common import mapping
from beatneat.ui.tool_model import ToolRow
from beatneat.ui.tool_shell import bind_enter
from beatneat.ui.wrapping_row import WrappingRowLayout

if TYPE_CHECKING:
    from beatneat.ui.backup_compare_tool import BackupCompareTool
    from beatneat.ui.tool_page_view import ToolPageView
    from beatneat.ui.tool_run import ToolRunPage

# The class of the files nothing explains, of those that were gone or different before BeatNeat
# first saw them, and of what could not be compared. None of them may stand under an all-clear.
MISSING: Final = "unexpected"
BEFORE: Final = "before_first_scan"
UNREAD: Final = "not_compared"
OPEN: Final = (MISSING, BEFORE, UNREAD)
# The classes with a known reason.
REMOVED: Final = "removed_by_app"
EXPLAINED: Final = (REMOVED, "poorer_duplicate")
# Albums shown at first, and with each click on Show more albums.
ALBUMS: Final = 30
# Files of an Undo listed on the page; the rest is in "Show every step".
_NOT_UNDONE: Final = 8
# Folders and files that were not compared, named above the answer.
_UNREAD_NAMED: Final = 8


@dataclass(frozen=True, slots=True)
class WrongFolder:
    """A backup folder of which almost no file has a place in its Library folder."""

    folder: str
    library: str
    matched: int
    files: int


@dataclass(frozen=True, slots=True)
class BackupFacts:
    """What a comparison read, besides its rows."""

    complete: bool = True
    selected: bool = False
    listed: int = 0
    # Backup copies that were compared, and the Library folders they belong to.
    copies: int = 0
    library_roots: tuple[str, ...] = ()
    by_class: Mapping[str, int] = field(default_factory=dict)
    # A whole backup copy or Library folder was not compared (it is one of the rows).
    folders_away: bool = False
    # Recycle bins and the like at the top of a drive: nobody expects music there.
    system_folders: tuple[str, ...] = ()
    wrong: tuple[WrongFolder, ...] = ()
    # Only the sizes were compared, not the contents.
    by_size: bool = True
    # Rows the list holds, when it could not hold all of them.
    cut_at: int = 0
    next_manifest_check: datetime | None = None
    last_manifest_check: datetime | None = None
    knows_manifest: bool = False

    @property
    def all_compared(self) -> bool:
        """Whether every file of every backup copy was looked for, in the right folder."""

        return self.complete and self.listed > 0 and not self.folders_away and not self.wrong


@dataclass(frozen=True, slots=True)
class UndoLeft:
    """The files an Undo did not take back, and those it did not finish: each its name and why."""

    refused: tuple[tuple[str, str], ...] = ()
    unfinished: tuple[tuple[str, str], ...] = ()

    def lines(self) -> list[str]:
        lines: list[str] = []
        for heading, files in (
            (words.BACKUPS_NOT_UNDONE, self.refused),
            (words.BACKUPS_UNFINISHED, self.unfinished),
        ):
            if not files:
                continue
            lines.append(heading(n=len(files)))
            lines += [
                words.BACKUPS_NOT_UNDONE_ROW(file=file, reason=reason)
                for file, reason in files[:_NOT_UNDONE]
            ]
            if len(files) > _NOT_UNDONE:
                lines.append(words.BACKUPS_NOT_UNDONE_MORE(n=len(files) - _NOT_UNDONE))
        return lines


@dataclass(frozen=True, slots=True)
class MissingAlbum:
    """The missing, empty and changed files of one album folder, and those that were gone or
    different before BeatNeat first saw them."""

    folder: str
    title: str
    rows: tuple[ToolRow, ...]

    def of_kind(self, kind: str) -> int:
        return sum(
            item.get("kind") == kind and item.get("class") == MISSING
            for item in (mapping(row.payload) for row in self.rows)
        )

    @property
    def before(self) -> int:
        """The files that were gone or different before BeatNeat first saw them."""

        return sum(mapping(row.payload).get("class") == BEFORE for row in self.rows)

    @property
    def restorable(self) -> tuple[ToolRow, ...]:
        return tuple(row for row in self.rows if row.selectable)

    @property
    def unsure(self) -> int:
        """Files a write may have changed since they were compared."""

        return sum(bool(row.left_out) for row in self.rows)

    def _copies(self, *, changed: bool) -> tuple[tuple[str, ...], ...]:
        return tuple(
            copies
            for row in self.rows
            if not row.selectable
            and not row.left_out
            and (copies := backup_copies(mapping(row.payload)))
            and _differs(mapping(row.payload)) == changed
        )

    @property
    def by_hand(self) -> tuple[tuple[str, ...], ...]:
        """The backup copies of each file that only the person can copy back."""

        return self._copies(changed=False)

    @property
    def differing(self) -> tuple[tuple[str, ...], ...]:
        """The backup copies of each file whose place in the Library holds something else."""

        return self._copies(changed=True)

    @property
    def copy_folders(self) -> tuple[str, ...]:
        """The folders with those copies: one for each backup copy and disc."""

        return tuple(
            dict.fromkeys(
                str(PureWindowsPath(copy).parent)
                for copies in (*self.by_hand, *self.differing)
                for copy in copies
            )
        )


def _differs(item: Mapping[str, Any]) -> bool:
    """Whether a file at the place would be lost if the person copied the backup copy there."""

    return item.get("kind") == "changed" or place_taken(item)


def backup_copies(item: Mapping[str, Any]) -> tuple[str, ...]:
    """Where the comparison saw this file, one path for each backup copy that has it (a finding
    of the Library manifest check can have none)."""

    listed = item.get("copies")
    if isinstance(listed, list) and listed:
        return tuple(
            str(copy["mirror_path"])
            for copy in listed
            if isinstance(copy, Mapping) and copy.get("mirror_path")
        )
    if not item.get("mirror_path") or item.get("mirror_size") is None:
        return ()
    return (str(item["mirror_path"]),)


def unread_words(item: Mapping[str, Any]) -> str:
    """What of a finding could not be compared, and why."""

    path = str(item.get("unread_path") or item.get("library_path") or "")
    problem = str(item.get("problem") or "")
    if item.get("note") == EMPTY_COPY_NOTE:
        return words.BACKUPS_EMPTY_COPY_ROW(path=path)
    if problem == "no_copy":
        return audio_words.BACKUPS_NO_COPY_ROW(path=path)
    if problem == LINK:
        return words.BACKUPS_LINK_ROW(path=path)
    if problem == NO_ORIGINAL:
        return words.BACKUPS_NO_ORIGINAL_ROW(path=path)
    if problem == KEPT_UNPROVEN:
        return words.BACKUPS_KEPT_UNPROVEN_ROW(path=path)
    if problem == SAME_NAME:
        return words.BACKUPS_SAME_NAME_ROW(path=path)
    folder = {
        "backup": words.BACKUPS_LEFT_BACKUP,
        "library": words.BACKUPS_LEFT_LIBRARY,
        "no_backup": words.BACKUPS_NO_BACKUP,
        "nothing": words.BACKUPS_EMPTY_BACKUP,
    }.get(problem)
    if folder is not None:
        return folder(folder=path)
    if not problem or problem == "unreadable":
        return words.BACKUPS_NOT_READ_ROW(path=path)
    return words.BACKUPS_UNREAD_ROW(path=path, reason=problem)


def unread_places(rows: Sequence[ToolRow]) -> tuple[str, ...]:
    """Every folder and file that was not compared, named once."""

    items = (mapping(row.payload) for row in rows)
    return tuple(dict.fromkeys(unread_words(item) for item in items if item.get("class") == UNREAD))


def album_folder(path: str) -> PureWindowsPath:
    """The album folder of a file; the folder of one disc belongs to its album."""

    folder = PureWindowsPath(path).parent
    return folder.parent if DISC_FOLDER.match(folder.name) and folder.parent.name else folder


def album_title(folder: PureWindowsPath, library_roots: Sequence[str] = ()) -> str:
    """The album's folder and the folder above it, unless that is the Library folder itself."""

    above = folder.parent
    roots = {PureWindowsPath(root) for root in library_roots}
    if folder in roots or above in roots or not above.name:
        return folder.name or str(folder)
    return words.BACKUPS_ALBUM_TITLE(album=folder.name, artist=above.name)


def missing_albums(
    rows: Sequence[ToolRow], library_roots: Sequence[str] = ()
) -> tuple[MissingAlbum, ...]:
    """The files nothing explains and those from before BeatNeat's first scan, by album. The
    albums that miss most come first."""

    found: dict[PureWindowsPath, list[ToolRow]] = {}
    # The files of one folder share an album: its path is read once.
    folders: dict[str, list[ToolRow]] = {}
    for row in rows:
        item = mapping(row.payload)
        if item.get("class") not in (MISSING, BEFORE):
            continue
        path = str(item.get("library_path") or "")
        folder = path[: max(path.rfind("\\"), path.rfind("/")) + 1]
        if (files := folders.get(folder)) is None:
            files = folders[folder] = found.setdefault(album_folder(path), [])
        files.append(row)
    albums = [
        MissingAlbum(str(folder), album_title(folder, library_roots), tuple(files))
        for folder, files in found.items()
    ]
    return tuple(sorted(albums, key=lambda album: (-len(album.rows), album.title.casefold())))


def _sentence(parts: Sequence[str]) -> str:
    text = " · ".join(part for part in parts if part)
    return text[:1].upper() + text[1:]


@dataclass(frozen=True, slots=True)
class ListedAnswer:
    """What the rows of a comparison say, read once for all of them (a check does it before it
    ends, so the window never waits for 10,000 rows)."""

    rows: tuple[ToolRow, ...] = ()
    albums: tuple[MissingAlbum, ...] = ()
    unread: tuple[str, ...] = ()
    files: int = 0
    back: int = 0
    only_backup: int = 0
    differ: int = 0
    nowhere: int = 0
    unsure: int = 0
    before: int = 0

    @classmethod
    def of(cls, rows: tuple[ToolRow, ...], library_roots: Sequence[str] = ()) -> ListedAnswer:
        albums = missing_albums(rows, library_roots)
        files = [row for album in albums for row in album.rows]
        before = sum(mapping(row.payload).get("class") == BEFORE for row in files)
        left = [
            mapping(row.payload)
            for row in files
            if not row.selectable
            and not row.left_out
            # Beside missing files, those from before BeatNeat have a part of their own.
            and (before == len(files) or mapping(row.payload).get("class") != BEFORE)
        ]
        kept = [item for item in left if backup_copies(item)]
        differ = sum(item.get("kind") == "changed" for item in kept)
        return cls(
            rows=rows,
            albums=albums,
            unread=unread_places(rows),
            files=len(files),
            back=sum(row.selectable for row in files),
            only_backup=len(kept) - differ,
            differ=differ,
            nowhere=len(left) - len(kept),
            unsure=sum(bool(row.left_out) for row in files),
            before=before,
        )

    def summary(self) -> str:
        """The line under the heading: in how many albums, and what can come back."""

        return _sentence(
            (
                words.BACKUPS_IN_ALBUMS(n=len(self.albums)),
                words.BACKUPS_INCLUDED(n=self.before) if 0 < self.before < self.files else "",
                words.BACKUPS_COME_BACK(n=self.back) if self.back else "",
                words.BACKUPS_ONLY_BACKUP(n=self.only_backup) if self.only_backup else "",
                words.BACKUPS_DIFFER(n=self.differ) if self.differ else "",
                words.BACKUPS_NOWHERE(n=self.nowhere) if self.nowhere else "",
                words.BACKUPS_UNSURE(n=self.unsure) if self.unsure else "",
            )
        )


def album_badge(album: MissingAlbum) -> str:
    """ "9 missing", or each kind with its number."""

    kinds = (
        ("missing", words.BACKUPS_ALBUM_MISSING),
        ("zero_length", words.BACKUPS_ALBUM_EMPTY),
        ("changed", words.BACKUPS_ALBUM_CHANGED),
    )
    parts = [text(n=count) for kind, text in kinds if (count := album.of_kind(kind))]
    if before := album.before:
        parts.append(words.BACKUPS_ALBUM_BEFORE(n=before))
    return " · ".join(parts)


def album_words(album: MissingAlbum) -> str:
    """Which of an album's files can come back, and where the others are."""

    back, by_hand, unsure = len(album.restorable), album.by_hand, album.unsure
    differing = len(album.differing)
    copy_it = ""
    if any(len(copies) > 1 for copies in by_hand):
        copy_it = words.BACKUPS_COPY_FROM_ANY(n=len(by_hand))
    elif by_hand:
        folder = str(PureWindowsPath(by_hand[0][0]).parent)
        copy_it = words.BACKUPS_COPY_YOURSELF(n=len(by_hand), folder=folder)
    return _sentence(
        (
            words.BACKUPS_ALL_BACK()
            if back == len(album.rows)
            else words.BACKUPS_SOME_BACK(n=back)
            if back
            else "",
            copy_it,
            words.BACKUPS_DIFFER(n=differing) if differing else "",
            words.BACKUPS_NOT_CHECKED() if unsure else "",
            words.BACKUPS_NO_COPY_HERE() if not (back or by_hand or differing or unsure) else "",
        )
    )


def _day_time(moment: datetime) -> str:
    local = moment.astimezone()
    return f"{display_date(local.date())} {display_time(local)}"


def manifest_words(facts: BackupFacts) -> str:
    """When the Library manifest check runs next, and when it last ran."""

    following, last = facts.next_manifest_check, facts.last_manifest_check
    return " · ".join(
        (
            words.BACKUPS_SCHEDULE(when=_day_time(following))
            if following is not None
            else words.BACKUPS_NO_SCHEDULE(),
            words.BACKUPS_LAST(when=_day_time(last)) if last is not None else words.BACKUPS_NEVER(),
        )
    )


def _label(name: str = "", style: str = "", *, wrap: bool = True) -> QLabel:
    label = QLabel()
    if name:
        label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    if style:
        label.setProperty("typeStyle", style)
    return label


def _button(name: str, text: str, run: Callable[[], object], *, kind: str = "") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    button.setAccessibleName(text)
    button.setProperty("actionIcon", "none")
    if kind:
        button.setProperty("kind", kind)
    if kind == "write":
        button.setProperty("writeAction", True)
    button.clicked.connect(lambda _checked=False: run())
    bind_enter(button)
    return button


def _card(name: str) -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName(name)
    column = QVBoxLayout(card)
    column.setContentsMargins(12, 8, 12, 8)
    column.setSpacing(4)
    return card, column


def _dispose(widget: QWidget) -> None:
    widget.hide()
    widget.setParent(None)
    widget.deleteLater()


class BackupAnswer(QWidget):
    """What the comparison found, on the page that made it. The page removes it with the tool's
    filters when it opens another tool."""

    def __init__(self, page: ToolRunPage, tool: BackupCompareTool) -> None:
        super().__init__()
        self.setObjectName("backupAnswer")
        self._page = page
        self._tool = tool
        self._view = cast("ToolPageView", page._view)  # a redesigned page has one
        # The files are listed instead of the albums.
        self.files_shown = False
        self.listed = ListedAnswer()
        self._album_count = ALBUMS
        self._built: object = None
        self._ticks: tuple[str, ...] | None = None
        self._column: QVBoxLayout
        self.album_cards: list[QFrame] = []
        self.restore_buttons: list[QPushButton] = []
        self.folder_menu = QMenu(self)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        self._build_not_undone(column)
        self._build_left_out(column)
        self._build_top(column)
        self._albums_box = QWidget()
        self._albums_box.setObjectName("toolPageBelow")  # only holds its parts
        self._album_column = QVBoxLayout(self._albums_box)
        self._album_column.setContentsMargins(0, 0, 0, 0)
        self._album_column.setSpacing(8)
        column.addWidget(self._albums_box)
        self.more_albums = _button("backupMoreAlbums", "", self._show_more, kind="quiet")
        column.addWidget(self.more_albums, 0, Qt.AlignmentFlag.AlignLeft)
        self._build_clear(column)
        self._build_explained(column)
        self._build_foot(column)
        column.addStretch(1)

    # Its parts ---------------------------------------------------------------------------------

    def _build_not_undone(self, column: QVBoxLayout) -> None:
        """The files whose Undo was refused, failed or did not finish, with the reason."""

        self.not_undone, inner = _card("toolPageOutcome")
        self.not_undone.setProperty("outcome", "danger")
        self.not_undone_label = _label("toolPageMessage")
        self.not_undone_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(self.not_undone_label, 1)
        self.hide_button = _button(
            "backupHideNotUndone", words.BACKUPS_HIDE(), self._forget_not_undone, kind="quiet"
        )
        row.addWidget(self.hide_button, 0, Qt.AlignmentFlag.AlignTop)
        inner.addLayout(row)
        column.addWidget(self.not_undone)

    def _build_left_out(self, column: QVBoxLayout) -> None:
        """The folders and files that were not compared, or that are probably the wrong ones:
        with one of them there is no all-clear."""

        self.left_out, inner = _card("toolPageOutcome")
        self.left_out.setProperty("outcome", "danger")
        self.left_out_label = _label("toolPageMessage")
        inner.addWidget(self.left_out_label)
        column.addWidget(self.left_out)

    def _build_top(self, column: QVBoxLayout) -> None:
        self._top = QWidget()
        self._top.setObjectName("toolPageBelow")
        row = QHBoxLayout(self._top)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        texts = QVBoxLayout()
        texts.setSpacing(0)
        self.found_label = _label("backupFoundWords", "body")
        texts.addWidget(self.found_label)
        self.note_label = _label("toolPageNote")
        texts.addWidget(self.note_label)
        row.addLayout(texts, 1)
        self.folder_button = _button(
            "backupRowFolder", words.BACKUPS_FOLDER_ROW(), self._show_row_folder
        )
        row.addWidget(self.folder_button, 0, Qt.AlignmentFlag.AlignTop)
        self.files_button = _button("backupShowFiles", "", self._toggle_files, kind="quiet")
        row.addWidget(self.files_button, 0, Qt.AlignmentFlag.AlignTop)
        column.addWidget(self._top)

    def _build_clear(self, column: QVBoxLayout) -> None:
        self.clear_label = _label("backupClearWords", "body")
        column.addWidget(self.clear_label)
        self._tiles = QWidget()
        self._tiles.setObjectName("toolPageBelow")
        row = QHBoxLayout(self._tiles)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.tile_numbers: dict[str, QLabel] = {}
        for key, text in zip(
            EXPLAINED,
            (words.BACKUPS_TILE_REMOVED, words.BACKUPS_TILE_BETTER),
            strict=True,
        ):
            tile, inner = _card("toolPageWhy")
            number = _label(f"backupTile_{key}", "title")
            inner.addWidget(number)
            caption = _label("toolPageNote")
            caption.setText(text())
            inner.addWidget(caption)
            self.tile_numbers[key] = number
            row.addWidget(tile, 1)
        column.addWidget(self._tiles)

    def _build_explained(self, column: QVBoxLayout) -> None:
        self._explained = QFrame()
        self._explained.setObjectName("toolPageSummary")
        row = QHBoxLayout(self._explained)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(12)
        self.explained_label = _label("toolPageNote")
        row.addWidget(self.explained_label, 1)
        self.explained_button = _button(
            "backupShowExplained", "", self._show_explained, kind="quiet"
        )
        row.addWidget(self.explained_button)
        column.addWidget(self._explained)
        self.depth_label = _label("toolPageNote")
        self.depth_label.setText(words.BACKUPS_BY_SIZE())
        column.addWidget(self.depth_label)
        self.system_label = _label("toolPageNote")
        column.addWidget(self.system_label)

    def _build_foot(self, column: QVBoxLayout) -> None:
        self._foot = QWidget()
        self._foot.setObjectName("toolPageBelow")
        row = WrappingRowLayout(self._foot)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        self.manifest_label = _label("toolPageNote", wrap=False)
        row.addWidget(self.manifest_label)
        self.manifest_button = _button(
            "backupCheckManifest", words.BACKUPS_CHECK_MANIFEST(), self._check_manifest
        )
        self.manifest_button.setToolTip(words.BACKUPS_CHECK_MANIFEST_TIP())
        row.addWidget(self.manifest_button)
        column.addWidget(self._foot)

    # On the page -------------------------------------------------------------------------------

    def attach(self) -> None:
        """Stand between the page's heading and its table, and follow what the page lists."""

        page, view = self._page, self._view
        view._scope_widgets.append(self)
        content = cast(QWidget, view.shell.page_scroll.widget())
        self._column = cast(QVBoxLayout, content.layout())
        self._column.insertWidget(self._column.indexOf(view.shell.filters), self)
        page.table.model().modelReset.connect(self.refresh)
        page.table.itemSelectionChanged.connect(self._row_selected)
        page.busy_changed.connect(self._busy_changed)
        page.confirmation_closed.connect(self._later)
        view.options_row.changed.connect(self._later)
        self.refresh()

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ParentChange and self.parent() is None:
            self._leave()
        return super().event(event)

    def _leave(self) -> None:
        """Another tool opens: the page gets its table and its usual heading back."""

        page, view = self._page, self._view
        page.table.model().modelReset.disconnect(self.refresh)
        page.table.itemSelectionChanged.disconnect(self._row_selected)
        page.busy_changed.disconnect(self._busy_changed)
        page.confirmation_closed.disconnect(self._later)
        view.options_row.changed.disconnect(self._later)
        view.shell.splitter.show()
        self._dress("")

    def _later(self, *_args: object) -> None:
        QTimer.singleShot(0, self, self._settled)

    def _busy_changed(self, busy: bool) -> None:
        self.refresh()
        if not busy:
            self._later()  # the page reports idle just before it takes the step's result

    def _settled(self) -> None:
        page = self._page
        if self._ticks is not None and not page.busy and not page.confirming:
            # One album was restored or its question declined: the other ticks come back.
            ticks, self._ticks = set(self._ticks), None
            page.set_checked([row.key for row in page.rows if row.key in ticks])
        self.refresh()

    def _checking(self) -> bool:
        page = self._page
        return page._runner.phase == "audit" and page._refresh

    @property
    def albums(self) -> tuple[MissingAlbum, ...]:
        return self.listed.albums

    @property
    def unread(self) -> tuple[str, ...]:
        return self.listed.unread

    # What it shows -----------------------------------------------------------------------------

    def refresh(self) -> None:
        """Show what the page lists now. It counts the rows only when they changed."""

        page, view = self._page, self._view
        if not shiboken6.isValid(view.shell.splitter):
            return  # the page is being deleted: its table empties itself last
        if view.shell.inspector is None:
            # The page takes a tool's own panel instead of its usual pane, and this has none.
            view.shell.set_inspector(view.why)
        facts = self._tool.facts if page._audit_summary is not None else None
        if view.only_open and not self.files_shown:
            self.files_shown = True  # "Show only what is left open", beside the heading
        if self.listed.rows is not page.rows:
            read = self._tool.listed
            self.listed = (
                read
                if read.rows is page.rows
                else ListedAnswer.of(page.rows, facts.library_roots if facts else ())
            )
        self._show_not_undone()
        shown = facts is not None and not self._checking()
        files = self.files_shown or not shown
        # Every number here is of the whole check; the rows can be the first of many.
        held = {key: self._count(facts, key) if facts else 0 for key in OPEN}
        listed = len(self.albums) > 0
        missing = held[MISSING] > 0
        # Nothing is missing, but for the songs that BeatNeat removed: they are named.
        ended = (
            shown
            and facts is not None
            and facts.all_compared
            and not listed
            and not page.left_open.unread
            and not self.unread
            and not any(held.values())
        )
        clear = ended and not (facts and self._count(facts, REMOVED))
        self._show_left_out(facts if shown else None)
        self._top.setVisible(shown and (listed or bool(self.unread) or self.files_shown))
        self.found_label.setText(self.listed.summary() if listed else "")
        self.found_label.setVisible(listed)
        self.note_label.setText(
            words.BACKUPS_MISSING_TIP() if missing else words.BACKUPS_BEFORE_TIP()
        )
        self.note_label.setVisible(listed and not self.files_shown)
        text = words.BACKUPS_SHOW_ANSWER() if self.files_shown else words.BACKUPS_SHOW_FILES()
        self.files_button.setText(text)
        self.files_button.setAccessibleName(text)
        self._show_albums(visible=shown and listed and not self.files_shown)
        self._show_explained_part(facts if shown and not self.files_shown else None, ended=ended)
        self.manifest_label.setText(manifest_words(facts) if facts and facts.knows_manifest else "")
        self.depth_label.setVisible(
            shown and facts is not None and facts.by_size and facts.listed > 0
        )
        system = facts.system_folders if shown and facts is not None else ()
        self.system_label.setText(
            words.BACKUPS_SYSTEM_FOLDERS(folders=", ".join(system)) if system else ""
        )
        self.system_label.setVisible(bool(system))
        self._foot.setVisible(
            shown and not self.files_shown and facts is not None and facts.knows_manifest
        )
        view.shell.splitter.setVisible(files)
        # Without the table the room below it is the answer's.
        self._column.setStretchFactor(self, 0 if files else 1)
        for chips in view.chips.values():
            chips.setVisible(files)
        self._row_selected()
        ready = not page.busy and not page.confirming
        for button in self.restore_buttons:
            button.setEnabled(ready and not page.out_of_date())
        self.manifest_button.setEnabled(ready)
        # Green is for a comparison that ended and is still true.
        whole = page.audit_run.state == "finished" and not page.out_of_date()
        self._dress(
            "" if not shown else "danger" if missing else "ok" if clear and whole else "neutral"
        )

    def _dress(self, tone: str) -> None:
        """The page's own heading as the answer: large, in a red or a green frame."""

        summary = self._view.shell.summary
        for widget, name in (
            (summary, "toolPageOutcome" if tone else "toolPageSummary"),
            (summary.headline_label, "toolPageTitle" if tone else "toolPageHeadline"),
        ):
            if widget.objectName() != name or widget.property("outcome") != tone:
                widget.setObjectName(name)
                widget.setProperty("outcome", tone)
                restyle(widget)

    def _show_not_undone(self) -> None:
        left = self._tool.undo_left
        lines = left.lines()
        if lines and self._page._undo_operation is not None:
            lines.append(words.BACKUPS_UNDO_LATER())
        self.not_undone_label.setText("\n".join(lines))
        self.not_undone.setVisible(bool(lines) and not self._page.busy)

    def _forget_not_undone(self) -> None:
        self._tool.undo_left = UndoLeft()
        self.refresh()

    def _show_left_out(self, facts: BackupFacts | None) -> None:
        lines: list[str] = []
        if facts is not None:
            lines += [
                words.BACKUPS_WRONG_FOLDER(
                    n=item.matched, total=item.files, folder=item.folder, library=item.library
                )
                for item in facts.wrong
            ]
            lines += self.unread[:_UNREAD_NAMED]
            if (more := len(self.unread) - _UNREAD_NAMED) > 0:
                lines.append(words.BACKUPS_UNREAD_MORE(n=more))
            if facts.cut_at:
                lines.append(words.BACKUPS_MORE_ROWS(n=facts.cut_at))
        self.left_out_label.setText("\n".join(lines))
        self.left_out.setVisible(bool(lines))

    def _count(self, facts: BackupFacts, key: str) -> int:
        """How many files a class holds: as the chips count them, which follow a restore."""

        chips = self._view.chips.get("class")
        counted = chips.count(key) if chips is not None else None
        return facts.by_class.get(key, 0) if counted is None else counted

    def _show_explained_part(self, facts: BackupFacts | None, *, ended: bool) -> None:
        counts = {key: self._count(facts, key) if facts else 0 for key in EXPLAINED}
        removed, better = (counts[key] for key in EXPLAINED)
        for key, number in self.tile_numbers.items():
            number.setText(display_number(counts[key]))
        answer = ended and facts is not None  # not beside the list of files
        self._tiles.setVisible(answer)
        there = words.BACKUPS_CLEAR_ELSE_TEXT if removed else words.BACKUPS_CLEAR_TEXT
        self.clear_label.setText(
            audio_words.BACKUPS_SELECTED_CLEAR()
            if answer and facts and facts.selected
            else there(copies=words.BACKUPS_COPIES(n=facts.copies))
            if answer and facts
            else ""
        )
        self.clear_label.setVisible(answer)
        self.explained_label.setText(
            words.BACKUPS_EXPLAINED(removed=removed, better=better)
            if not ended
            else words.BACKUPS_REMOVED_COUNT(n=removed)
            if removed
            else words.BACKUPS_EXPLAINED_CLEAR(n=better)
        )
        text = words.BACKUPS_SHOW_EXPLAINED(n=removed or better)
        self.explained_button.setText(text)
        self.explained_button.setAccessibleName(text)
        self._explained.setVisible(facts is not None and removed + better > 0)

    def _show_albums(self, *, visible: bool) -> None:
        self._albums_box.setVisible(visible)
        shown = self.albums[: self._album_count] if visible else ()
        left = len(self.albums) - len(shown) if visible else 0
        more = words.BACKUPS_MORE_ALBUMS(n=min(left, ALBUMS))
        self.more_albums.setText(more)
        self.more_albums.setAccessibleName(more)
        self.more_albums.setVisible(left > 0)
        wanted = (self.albums, len(shown))
        if not visible or self._built == wanted:
            return
        first = len(self.album_cards)
        before = self._built
        if not (isinstance(before, tuple) and before[0] is self.albums and first <= len(shown)):
            for card in self.album_cards:
                self._album_column.removeWidget(card)
                _dispose(card)
            self.album_cards, self.restore_buttons, first = [], [], 0
        for album in shown[first:]:
            card = self._album_card(album)
            self.album_cards.append(card)
            self._album_column.addWidget(card)
        self._built = wanted

    def _album_card(self, album: MissingAlbum) -> QFrame:
        card = QFrame()
        card.setObjectName("toolPageWhy")
        card.setAccessibleName(album.title)
        card.setToolTip(album.folder)
        row = QHBoxLayout(card)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(12)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        title = _label("backupAlbumTitle", "bodyStrong")
        title.setText(album.title)
        texts.addWidget(title)
        note = _label("toolPageNote")
        note.setText(album_words(album))
        texts.addWidget(note)
        row.addLayout(texts, 1)
        badge = _label("toolPageTouch", wrap=False)
        badge.setProperty("touch", "no_undo")
        badge.setText(album_badge(album))
        row.addWidget(badge, 0, Qt.AlignmentFlag.AlignVCenter)
        if folders := album.copy_folders:
            button = _button(
                "backupAlbumFolder", words.BACKUPS_FOLDER(), partial(self.show_copy, folders)
            )
            button.setAccessibleName(words.BACKUPS_FOLDER_SPOKEN(album=album.title))
            row.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
        if back := album.restorable:
            count, _ = self._tool.restore_count(back)
            button = _button(
                "backupAlbumRestore",
                words.BACKUPS_RESTORE(n=count) if count else words.BACKUPS_REVIEW_SCOPE(),
                partial(self.restore, back),
                kind="write",
            )
            button.setAccessibleName(
                words.BACKUPS_RESTORE_SPOKEN(n=count, album=album.title)
                if count
                else f"{words.BACKUPS_REVIEW_SCOPE()} {album.title}"
            )
            self.restore_buttons.append(button)
            row.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
        return card

    # What its buttons do -----------------------------------------------------------------------

    def restore(self, rows: Sequence[ToolRow]) -> None:
        """Restore these files only: tick them and press the page's Apply, which plans, asks
        once and writes. The other ticks come back when that has ended."""

        page = self._page
        if page.busy or page.confirming:
            return
        if page.filling:
            QTimer.singleShot(50, self, lambda: self.restore(rows))
            return
        if self._ticks is None:
            self._ticks = tuple(row.key for row in page.checked_rows())
        page.set_checked([row.key for row in rows])
        page.apply_checked()
        if not page.busy:
            self._later()

    def _show_more(self) -> None:
        self._album_count += ALBUMS
        self.refresh()

    def _toggle_files(self) -> None:
        facts = self._tool.facts
        if self.files_shown or facts is None:
            self.show_files(None)
            return
        # The first of the lists that has something to look at.
        self.show_files(next((key for key in OPEN if self._count(facts, key)), MISSING))

    def _show_explained(self) -> None:
        facts = self._tool.facts
        if facts is None:
            return
        self.show_files(next((key for key in EXPLAINED if self._count(facts, key)), REMOVED))

    def show_files(self, chip: str | None) -> None:
        """List the files of a chip one by one, or go back to the answer (None)."""

        self.files_shown = chip is not None
        if self._view.only_open:
            self._view._toggle_open()
        # Only what the answer counts stays ticked under it.
        self._view.chips["class"].set_value(chip or MISSING)
        self.refresh()
        if chip is not None:
            self._page.table.setFocus(Qt.FocusReason.OtherFocusReason)

    def _check_manifest(self) -> None:
        page = self._page
        if page.busy:
            return
        if (box := page.option_checkbox("manifest_check")) is not None:
            box.setChecked(True)
        page.restart_or_audit()

    def _selected_copies(self) -> tuple[str, ...]:
        """The folders that hold the selected file, one for each backup copy that has it."""

        row = self._page._selected_row() if self.files_shown else None
        copies = backup_copies(mapping(row.payload)) if row is not None else ()
        return tuple(dict.fromkeys(str(PureWindowsPath(copy).parent) for copy in copies))

    def _row_selected(self) -> None:
        self.folder_button.setVisible(self.files_shown)
        self.folder_button.setEnabled(bool(self._selected_copies()))

    def _show_row_folder(self) -> None:
        self.show_copy(self._selected_copies())

    def show_copy(self, folders: Sequence[str]) -> None:
        """Open the folder of a backup copy; with more than one the person chooses."""

        if len(folders) < 2:
            for path in folders:
                self._open_folder(path)
            return
        self.folder_menu.clear()
        for path in folders[:ALBUMS]:
            self.folder_menu.addAction(path.replace("&", "&&"), partial(self._open_folder, path))
        button = self.focusWidget()
        self.folder_menu.popup(
            QCursor.pos()
            if button is None
            else button.mapToGlobal(button.rect().bottomLeft())  # also from the keyboard
        )

    def _open_folder(self, path: str) -> None:
        """Open the folder of a backup copy in the file manager."""

        folder = Path(path)
        if not folder.is_dir() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            self._view.message(words.BACKUPS_NO_FOLDER(folder=str(folder)), "danger")


def manifest_facts(schedule: Mapping[str, Any], latest: Mapping[str, Any]) -> dict[str, Any]:
    """The facts of the Library manifest check: when it runs next and when it last ran."""

    return {
        "knows_manifest": True,
        "next_manifest_check": _moment(schedule.get("next_check_at")),
        "last_manifest_check": _moment(latest.get("created_at")),
    }


def _moment(value: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


__all__ = [
    "ALBUMS",
    "BEFORE",
    "EXPLAINED",
    "MISSING",
    "OPEN",
    "UNREAD",
    "BackupAnswer",
    "BackupFacts",
    "ListedAnswer",
    "MissingAlbum",
    "UndoLeft",
    "WrongFolder",
    "album_badge",
    "album_folder",
    "album_title",
    "album_words",
    "backup_copies",
    "manifest_facts",
    "manifest_words",
    "missing_albums",
]
