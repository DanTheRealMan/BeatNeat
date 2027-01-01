"""The compare drawer of the Folder artwork page (0.9.9), beside its contact sheet.

It shows the selected folder's cover now and the best one found, large enough to compare, and
takes the person's decision: use it, keep the old one, skip, or look for another picture. A
decision writes nothing: the page's Apply button plans and writes what is chosen. Keys: A, N, S
and U decide, J and K go to the next and the previous folder.

The panel also puts the contact sheet (``ui/folder_art_sheet.py``) in the place of the results
table and gives the table back when another tool opens (``release``). The hidden table keeps the
ticks and the selection of the shared page.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any, Final, cast

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QIcon,
    QImage,
    QKeySequence,
    QPixmap,
    QResizeEvent,
    QShortcut,
)
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import report_blocker, set_action_blocker
from beatneat.ui.closing import accepted
from beatneat.ui.cover_pictures import CoverPictures
from beatneat.ui.cover_tiles import CoverTile, show_touches
from beatneat.ui.folder_art_review import (
    MAX_SIBLING_FOLDERS,
    FolderPicture,
    FolderReview,
    ReviewState,
    display_cover,
    find_album_images,
    read_folder_picture,
    review_of,
)
from beatneat.ui.folder_art_sheet import FolderSheet, card_covers, no_cover_words
from beatneat.ui.home_running import ElidedLabel
from beatneat.ui.image_decode import decode_image
from beatneat.ui.lastfm_cover_credit import LastFmCoverCredit
from beatneat.ui.messages_review import RUN_HISTORY_UNDO
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_widgets import attach_empty_state
from beatneat.ui.thread_lifetime import DestructionGuard, release_threads_before_destruction
from beatneat.ui.tool_adapters_folder_art import LANES, QUARANTINE, REPAIR, lane_of, review_row
from beatneat.ui.tool_common import entries
from beatneat.ui.tool_run import ApplyOutcome, ToolPicturePanel, ToolRow, ToolRunPage
from beatneat.ui.wrapping_row import WrappingRowLayout

_SMALL_TILE: Final = 96
_LARGE_TILE: Final = 192
# The albums of a shared folder that the drawer names; a dialog lists them all.
_ALBUM_LINES: Final = 6


def _label(text: str = "", *, style: str = "caption") -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setProperty("typeStyle", style)
    label.setWordWrap(True)
    return label


def _button(text: str, key: str, tip: str = "", parent: QWidget | None = None) -> QPushButton:
    button = QPushButton(text, parent)
    button.setObjectName(f"folderArt{key}")
    button.setToolTip(tip)
    button.setProperty("actionIcon", "none")
    return button


def _pixmap(data: bytes) -> QPixmap:
    # 0.8.65: decoded without the interpreter lock in Qt's image locks (ui/image_decode).
    return QPixmap.fromImage(decode_image(data))


class FolderArtworkPanel(ToolPicturePanel):
    """Compare a folder's covers and decide; the page's bar owns every write."""

    def __init__(
        self,
        page: ToolRunPage,
        *,
        recent_quarantine: Callable[[Any], ApplyOutcome | None],
        remember: Callable[[Mapping[str, FolderReview]], None] = lambda _changed: None,
        decided: Callable[[str], bool] = lambda _folder: True,
    ) -> None:
        super().__init__()
        self.page = page
        self._remember, self._decided = remember, decided
        self._recent_quarantine = recent_quarantine
        self._review: FolderReview | None = None
        self._loading_review: FolderReview | None = None
        # What the sheet lists now: the page's rows and the chip that narrows them.
        self._rows: tuple[ToolRow, ...] | None = None
        self._lane = ""
        self._only_open = False
        # The chip the panel chose itself (the first one that holds something).
        self._chosen_lane = LANES[0][0]
        self._staging = False
        self.setObjectName("folderArtworkPicturePanel")
        self.setAccessibleName(words.FOLDER_ART_PANEL())
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._loaded)
        self._runner.failed.connect(self._load_failed)
        self._pictures = CoverPictures(self)
        self._guard = DestructionGuard(self, self._release_threads)
        self.sheet = FolderSheet(self._pictures)
        self._width_timer = QTimer(self)
        self._width_timer.setSingleShot(True)
        self._width_timer.setInterval(0)
        self._width_timer.timeout.connect(self._fit_tiles)
        self._build()
        self._shortcuts: list[QShortcut] = []
        self._take_the_table()
        self._runner.busy_changed.connect(self._show_actions)
        page.busy_changed.connect(self._show_actions)
        self._show_review(None)
        QTimer.singleShot(0, self, self._load_history)

    # The parts --------------------------------------------------------------------------------

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame = QFrame()
        frame.setObjectName("toolPageWhy")
        outer.addWidget(frame)
        inside = QVBoxLayout(frame)
        inside.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setObjectName("toolPageWhyScroll")
        scroll.setAccessibleName(words.FOLDER_ART_THIS_FOLDER())
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inside.addWidget(scroll)
        body = QWidget()
        body.setObjectName("toolPageWhyBody")
        scroll.setWidget(body)
        # The pictures above the words; beside them where the drawer stands below the cards.
        self._sides = QGridLayout(body)
        self._sides.setContentsMargins(12, 10, 12, 12)
        self._sides.setHorizontalSpacing(16)
        self._sides.setVerticalSpacing(10)
        self._head_box, self._cover_box, self._word_box = QWidget(), QWidget(), QWidget()
        for box in (self._head_box, self._cover_box, self._word_box):
            box.setObjectName("toolPageWhyActions")
        self._build_head(QVBoxLayout(self._head_box))
        self._build_covers(QHBoxLayout(self._cover_box))
        self._build_words(QVBoxLayout(self._word_box))
        self._beside: bool | None = None
        self._arrange(beside=False)

    def _arrange(self, *, beside: bool) -> None:
        if beside == self._beside:
            return
        self._beside = beside
        self._sides.addWidget(self._head_box, 0, 0, 1, 2 if beside else 1)
        self._sides.addWidget(self._cover_box, 1, 0, Qt.AlignmentFlag.AlignTop)
        self._sides.addWidget(self._word_box, 1 if beside else 2, 1 if beside else 0)
        self._sides.setColumnStretch(0, 0 if beside else 1)
        self._sides.setColumnStretch(1, 1 if beside else 0)
        self._sides.setRowStretch(1, 1 if beside else 0)
        self._sides.setRowStretch(2, 0 if beside else 1)

    def _build_covers(self, row: QHBoxLayout) -> None:
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.now, self.now_words = self._cover_column(
            row, words.NOW(), "Now", words.FOLDER_ART_TILE_NOW(), marked=False
        )
        self.proposed, self.proposed_words = self._cover_column(
            row, words.FOLDER_ART_NEW(), "New", words.FOLDER_ART_TILE_NEW(), marked=True
        )
        row.addStretch(1)
        self.now.clicked.connect(lambda: self._view(self.now))
        self.proposed.clicked.connect(lambda: self._view(self.proposed))

    def _cover_column(
        self, row: QHBoxLayout, heading: str, name: str, tip: str, *, marked: bool
    ) -> tuple[CoverTile, QLabel]:
        column = QVBoxLayout()
        column.setSpacing(4)
        column.addWidget(_label(heading, style="label"))
        tile = CoverTile(
            f"folderArt{name}Picture", tip, self._pictures, marked=marked, side=_SMALL_TILE
        )
        column.addWidget(tile)
        facts = _label()
        column.addWidget(facts)
        column.addStretch(1)
        row.addLayout(column)
        return tile, facts

    def _build_head(self, column: QVBoxLayout) -> None:
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.heading = _label(style="bodyStrong")
        self.heading.setObjectName("toolPageWhyTitle")
        head.addWidget(self.heading, 1)
        self.tracks = _label()
        self.tracks.setWordWrap(False)
        head.addWidget(self.tracks, 0, Qt.AlignmentFlag.AlignTop)
        column.addLayout(head)
        self.path = ElidedLabel("toolPageWhyPath", style="mono", mode=Qt.TextElideMode.ElideMiddle)
        column.addWidget(self.path)

    def _build_words(self, column: QVBoxLayout) -> None:
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        self.reason = _label(style="body")
        self.reason.setObjectName("folderArtReason")
        self.reason.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        column.addWidget(self.reason)

        self._search = QWidget()
        self._search.setObjectName("toolPageWhyActions")
        searching = QHBoxLayout(self._search)
        searching.setContentsMargins(0, 0, 0, 0)
        self.search_words = _label()
        searching.addWidget(self.search_words, 1)
        self.stop = _button(words.FOLDER_ART_STOP(), "Stop")
        self.stop.clicked.connect(self._stop_search)
        searching.addWidget(self.stop)
        column.addWidget(self._search)

        self._choice = QWidget()
        self._choice.setObjectName("toolPageWhyActions")
        choice = WrappingRowLayout(self._choice)
        choice.setContentsMargins(0, 0, 0, 0)
        choice.setSpacing(8)
        self.use = _button(words.FOLDER_ART_USE_IT(), "Use", words.FOLDER_ART_USE_IT_TIP())
        self.use.setProperty("kind", "primary")
        self.use.clicked.connect(lambda: self._decide("approved"))
        self.use_small = _button("", "UseSmall")
        self.use_small.clicked.connect(self._accept_small)
        self.keep = _button(words.FOLDER_ART_KEEP_IT(), "Keep", words.FOLDER_ART_KEEP_IT_TIP())
        self.keep.clicked.connect(lambda: self._decide("kept"))
        self.skip = _button(words.FOLDER_ART_SKIP_IT(), "Skip", words.FOLDER_ART_SKIP_IT_TIP())
        self.skip.clicked.connect(lambda: self._decide("skipped"))
        self.reset = _button(words.FOLDER_ART_AGAIN(), "Reset", words.FOLDER_ART_AGAIN_TIP())
        self.reset.clicked.connect(lambda: self._decide("waiting"))
        self.others = _button(words.FOLDER_ART_OTHERS(), "Others", words.FOLDER_ART_OTHERS_TIP())
        self.others.setMenu(self._others_menu())
        for button in (self.use, self.use_small, self.keep, self.skip, self.reset, self.others):
            choice.addWidget(button)
        column.addWidget(self._choice)
        self.keys = _label(words.FOLDER_ART_KEYS())
        column.addWidget(self.keys)

        self._shared = QWidget()
        self._shared.setObjectName("toolPageWhyActions")
        shared = QVBoxLayout(self._shared)
        shared.setContentsMargins(0, 0, 0, 0)
        shared.setSpacing(8)
        self.albums = _label()
        shared.addWidget(self.albums)
        self.all_albums = _button("", "AllAlbums")
        self.all_albums.setProperty("kind", "quiet")
        self.all_albums.clicked.connect(self._show_albums)
        shared.addWidget(self.all_albums, 0, Qt.AlignmentFlag.AlignLeft)
        self.repair = _button(
            words.FOLDER_ART_REPAIR_BUTTON(), "Repair", words.FOLDER_ART_REPAIR_TIP()
        )
        self.repair.setProperty("kind", "write")
        self.repair.clicked.connect(lambda: self.page.run_action(REPAIR))
        shared.addWidget(self.repair, 0, Qt.AlignmentFlag.AlignLeft)
        column.addWidget(self._shared)

        self.effects = _label()
        self.effects.setAccessibleDescription(words.FOLDER_ART_THIS_FOLDER())
        column.addWidget(self.effects)
        self.lastfm_credit = LastFmCoverCredit()
        column.addWidget(self.lastfm_credit)
        self._also = QWidget()
        self._also.setObjectName("toolPageWhyActions")
        also = QVBoxLayout(self._also)
        also.setContentsMargins(0, 4, 0, 0)
        also.setSpacing(4)
        also.addWidget(_label(words.FOLDER_ART_ALSO_ALL(), style="label"))
        # The page reads these boxes; here they stand beside the covers they are written with.
        self.boxes = {
            key: box
            for key in ("folder_original", "plex")
            if (box := self.page.option_checkbox(key)) is not None
        }
        for box in self.boxes.values():
            also.addWidget(box)
        column.addWidget(self._also)
        column.addStretch(1)

    def _others_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.setToolTipsVisible(True)

        def entry(message: str, name: str, run: Callable[[], None], tip: str = "") -> QAction:
            action = menu.addAction(message)
            action.setObjectName(f"folderArt{name}")
            action.setToolTip(tip)
            action.triggered.connect(lambda _checked=False: run())
            return action

        self.pick = entry("", "Pick", self._show_pictures)
        self.find_original = entry(
            words.FOLDER_ART_LOOK_UP(), "FindOriginal", lambda: self._find(stand_in=False)
        )
        self.find_image = entry(
            words.FOLDER_ART_STAND_IN_FIND(),
            "Find",
            lambda: self._find(stand_in=True),
            words.FOLDER_ART_STAND_IN_TIP(),
        )
        self.own = entry(words.FOLDER_ART_OWN_IMAGE(), "Own", self._choose_file)
        menu.addSeparator()
        self.include_siblings = entry("", "SiblingFolders", self._choose_siblings)
        menu.aboutToShow.connect(self.refresh_menu)
        return menu

    def _take_the_table(self) -> None:
        """The cards stand where the results table does; it stays the page's, unseen."""

        page = self.page
        view = page._view
        if view is None:
            raise RuntimeError("Folder artwork needs the redesigned tool page.")
        # Both the comparison and the whole page can scroll. The action bar stays put.
        self.quarantine = _button(
            words.FOLDER_ART_SHARED_MOVE(), "Quarantine", words.FOLDER_ART_RECOVER_ONE_TIP()
        )
        self.quarantine.setProperty("kind", "danger")
        self.quarantine.setMinimumHeight(24)
        self.quarantine.clicked.connect(lambda: self.page.run_action(QUARANTINE))
        buttons = view.shell.bar.buttons.layout()
        if buttons is not None:
            buttons.addWidget(self.quarantine)
        page.set_body(self.sheet)
        page.table.setFocusProxy(self.sheet.view)
        page.options_row.hide()
        self._empty = attach_empty_state(
            self.sheet.view,
            page._empty_text,
            action_text=page._empty_action_text,
            action=page._empty_action,
        )
        page.busy_changed.connect(self._empty.refresh)
        self.sheet.moved.connect(self._go_to)
        self.sheet.clear_chosen.connect(self._choose_clear)
        self.sheet.view.activated.connect(lambda _index: self._view(self.proposed))
        view.shell.bar.all_button.clicked.connect(self._after_tick_all)
        for key, action in (
            # 0.9.8: A says why when the cover can't be used (a click on the disabled button
            # said nothing).
            ("A", lambda: self._decide("approved")),
            ("N", lambda: self._decide("kept")),
            ("S", lambda: self._decide("skipped")),
            ("U", lambda: self._decide("waiting")),
            ("J", lambda: self._move(1)),
            ("K", lambda: self._move(-1)),
            ("Ctrl+Return", page.apply_checked),
            ("Ctrl+Enter", page.apply_checked),
        ):
            shortcut = QShortcut(QKeySequence(key), page.results_splitter)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda action=action: self._shortcut(action))
            self._shortcuts.append(shortcut)

    def release(self) -> None:
        """Another tool opens: the page gets its table back."""

        for shortcut in self._shortcuts:
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        self._shortcuts.clear()
        self.quarantine.hide()
        self.quarantine.deleteLater()
        self._pictures.discard()
        self._runner.discard()
        page = self.page
        view = page._view
        page.table.setFocusProxy(None)  # type: ignore[arg-type]
        if view is not None and view.shell.body is self.sheet:
            view.shell.bar.all_button.clicked.disconnect(self._after_tick_all)
            page.set_body(None)
        self.sheet.hide()
        self.sheet.deleteLater()

    def _release_threads(self) -> None:
        self._pictures.discard()
        self._runner.discard()
        release_threads_before_destruction(
            self, workers=(self._runner.worker, self._pictures.worker), wait_ms=0
        )

    def sizeHint(self) -> QSize:
        # Its own scroll bar shows what does not fit: the page never grows for it.
        return QSize(290, 170)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._width_timer.start()

    def _fit_tiles(self) -> None:
        width = (
            self.width()
            - 24
            - self.style().pixelMetric(self.style().PixelMetric.PM_ScrollBarExtent)
        )
        beside = width >= 2 * _LARGE_TILE + 260
        self._arrange(beside=beside)
        side = 132 if beside else max(_SMALL_TILE, min(_LARGE_TILE, (width - 14) // 2))
        for tile, facts in ((self.now, self.now_words), (self.proposed, self.proposed_words)):
            tile.set_side(side)
            facts.setFixedWidth(side)

    # What it shows ----------------------------------------------------------------------------

    def show_row(self, row: ToolRow | None) -> None:
        """The page's selection or its rows changed."""

        page = self.page
        if (view := page._view) is not None:
            # A chosen folder stands in its own chip, whatever chip is listed: no filter hides it.
            view._shown |= {listed.key for listed in page.rows if lane_of(listed) == "approved"}
        if self._staging:
            return
        lane = str(page.filter_value("state") or "")
        if page.rows is not self._rows:
            best = self._first_lane()
            if best and best != lane and (lane == self._chosen_lane or not page.visible_rows()):
                # The chip holds nothing (any more): show the first one that does. The page
                # comes back here with its rows.
                self._chosen_lane = best
                page.set_filter_values({"state": best})
                return
            self._show_boxes()
            show_touches(page)
            if self._undecided():
                QTimer.singleShot(0, self, self._wait_again)
        only_open = view is not None and view.only_open
        if page.rows is not self._rows or (lane, only_open) != (self._lane, self._only_open):
            self._only_open = only_open
            self._list_rows()
        self.sheet.select(row.key if row is not None else "")
        self._show_review(row)

    def _undecided(self) -> dict[str, FolderReview]:
        """The folders listed as chosen although the choice was used: an Undo put them back as
        they were, and they could not be checked again. The person decides anew."""

        return {
            row.key: replace(review, decision="waiting", allow_small=False)
            for row in self.page.rows
            if (review := review_of(row)) is not None
            and review.lane == "approved"
            and not self._decided(row.key)
        }

    def _wait_again(self) -> None:
        self._replace(self._undecided())

    def _first_lane(self) -> str:
        held = {lane_of(row) for row in self.page.rows}
        return next((lane for lane, _name, _tip in LANES if lane in held), "")

    def _list_rows(self) -> None:
        page = self.page
        self._rows = page.rows
        self._lane = str(page.filter_value("state") or "")
        listed = page.visible_rows()
        selected = page._selected_row()
        self.sheet.show_rows(listed, selected.key if selected is not None else "")
        self.sheet.show_clear(len(listed) if self._lane == "clear" else 0)
        self._empty.refresh()

    def _show_boxes(self) -> None:
        """Show the choices the review carries, including any explicit poster request."""

        review = next(
            (
                row.payload
                for row in self.page.rows
                if isinstance(row.payload, FolderReview) and row.payload.can_choose
            ),
            None,
        )
        if review is None:
            return
        for key, value in (
            ("folder_original", review.preserve_original),
            ("plex", review.sync_plex),
        ):
            if (box := self.boxes.get(key)) is not None:
                blocked = box.blockSignals(True)
                box.setChecked(value)
                box.blockSignals(blocked)
        if (box := self.boxes.get("plex")) is not None:
            box.setVisible(review.plex_enabled)

    def _show_review(self, row: ToolRow | None) -> None:
        review = review_of(row)
        self._review = review
        self._cover_box.setVisible(review is not None)
        self.heading.setText(review.title if review else words.FOLDER_ART_NO_FOLDER())
        self.tracks.setVisible(review is not None)
        self.path.setVisible(review is not None)
        self.reason.setVisible(review is not None)
        if review is not None:
            self.tracks.setText(words.FOLDER_ART_DRAWER_TRACKS(n=len(review.paths)))
            self.path.set_path(str(review.folder))
            # First why the last Apply gave the folder back, while it waits for a decision.
            back = self.page.why_unticked(row.key) if row is not None and row.needs_choice else ""
            self.reason.setText(" ".join(filter(None, (back, review.reason))))
            self._show_covers(review)
        self.lastfm_credit.set_candidates(
            picture.offer
            for picture in (review.candidates if review else ())
            if picture.offer is not None
        )
        self._show_shared(review)
        self._show_actions()

    def _show_covers(self, review: FolderReview) -> None:
        now, new = card_covers(review)
        self.now.show_covers(now, no_cover_words(review, words.LIBRARY_NO_COVER))
        self.proposed.show_covers(new, no_cover_words(review, words.FOLDER_ART_CARD_NONE))
        if review.mixed_albums:
            missing = int(review.facts["albums_without_embedded_cover"])
            self.now_words.setText(_where(review.now))
            self.proposed_words.setText(
                "\n".join(
                    filter(
                        None,
                        (
                            words.FOLDER_ART_SHARED_OWN(),
                            words.FOLDER_ART_SHARED_WITHOUT(n=missing) if missing else "",
                        ),
                    )
                )
            )
            return
        if len(review.counts) > 1:
            lines = [
                words.FOLDER_ART_EMBEDDED(n=count, size=picture.size)
                for picture, count in review.counts[:4]
            ]
            if len(review.counts) > 4:
                lines.append(words.FOLDER_ART_OTHER(n=len(review.counts) - 4))
            self.now_words.setText("\n".join(lines))
        else:
            # Under "No cover" stands no size: a picture in the folder is not the songs' cover.
            self.now_words.setText(_where(review.now) if now else "")
        self.proposed_words.setText(_where(review.proposed))

    def _show_shared(self, review: FolderReview | None) -> None:
        shared = review is not None and review.mixed_albums and not review.left_out
        self._shared.setVisible(shared)
        self.quarantine.setVisible(
            bool(shared and review is not None and review.facts["eligible_for_quarantine"])
        )
        if review is None or not shared:
            return
        albums = entries(review.facts.get("albums"))
        self.albums.setText("\n".join(_album_line(album) for album in albums[:_ALBUM_LINES]))
        self.all_albums.setText(words.FOLDER_ART_SHARED_ALL(n=len(albums)))
        self.all_albums.setVisible(len(albums) > _ALBUM_LINES)
        # 0.9.8: not for a hand-managed folder, which the repair refuses.
        self.repair.setVisible(review.plex_enabled and not review.facts["manual_lane"])

    def _show_actions(self) -> None:
        review = self._review
        can_choose = bool(review and review.can_choose)
        decided = bool(review and review.decision in {"approved", "kept", "skipped"})
        waits = bool(review and can_choose and not decided and review.decision != "current")
        wait = self._page_busy_reason()
        small = bool(review and waits and review.below_size and not review.now_matches_all)
        self._choice.setVisible(can_choose)
        self.use.setVisible(waits and not small)
        set_action_blocker(self.use, wait, enabled=bool(review and review.can_approve))
        self.use_small.setVisible(small)
        set_action_blocker(self.use_small, wait)
        if review is not None and small and review.proposed is not None:
            self.use_small.setText(words.FOLDER_ART_USE_SMALL(size=review.proposed.sides))
        for button in (self.keep, self.skip):
            button.setVisible(waits)
            set_action_blocker(button, wait)
        self.reset.setVisible(can_choose and decided)
        set_action_blocker(self.reset, wait)
        set_action_blocker(self.others, wait or self._picture_busy_reason())
        self.keys.setVisible(can_choose)
        for button in (self.repair, self.quarantine):
            set_action_blocker(button, wait)
        effects = _effects(review)
        self.effects.setVisible(bool(effects))
        self.effects.setText("\n".join(effects))
        self._also.setVisible(can_choose and bool(self.boxes))
        searching = self._runner.phase if self._runner.phase in {"search", "image"} else ""
        self._search.setVisible(bool(searching))
        if searching == "image":
            self.search_words.setText(words.FOLDER_ART_READING_IMAGE())

    def refresh_menu(self) -> None:
        """What the menu offers for this folder, and why an entry is off."""

        review = self._review
        if review is None:
            return
        found = len(review.candidates)
        self.pick.setText(words.FOLDER_ART_PICK_FOUND(n=found))
        self.pick.setVisible(found > 1)
        set_action_blocker(
            self.find_original, "" if review.online_lookup else words.FOLDER_ART_LOOK_UP_OFF()
        )
        others = self._other_folders()
        self.include_siblings.setVisible(bool(others))
        self.include_siblings.setText(
            words.FOLDER_ART_COPY_TO(n=len({path.parent for path in others}))
        )
        off = ""
        if not review.copy_shared_images:
            off = words.FOLDER_ART_COPY_OFF()
        elif not review.has_new_companions:
            off = words.FOLDER_ART_COPY_NONE()
        set_action_blocker(self.include_siblings, off)

    # Dialogs ----------------------------------------------------------------------------------

    def _show_pictures(self) -> None:
        review = self._review
        if review is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(words.FOLDER_ART_PICK_TITLE())
        layout = QVBoxLayout(dialog)
        listing = QListWidget()
        listing.setAccessibleName(dialog.windowTitle())
        listing.setMinimumSize(480, 320)
        listing.setIconSize(QSize(72, 72))
        for picture in review.candidates:
            listing.addItem(QListWidgetItem(QIcon(_pixmap(picture.thumbnail)), _where(picture)))
        listing.setCurrentRow(review.picked)
        listing.itemActivated.connect(lambda _item: dialog.accept())
        layout.addWidget(listing)
        credit = LastFmCoverCredit()
        layout.addWidget(credit)
        credit.set_candidates(
            picture.offer for picture in review.candidates if picture.offer is not None
        )
        accepted = self._ask(dialog, layout, words.FOLDER_ART_CHOOSE_COVER(), "PickFromAll")
        if accepted and listing.currentRow() >= 0:
            self._pick(listing.currentRow())
        dialog.deleteLater()

    def _show_albums(self) -> None:
        review = self._review
        if review is None:
            return
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle(words.FOLDER_ART_LIST_ALBUMS())
        layout = QVBoxLayout(dialog)
        listing = QListWidget()
        listing.setAccessibleName(dialog.windowTitle())
        listing.setMinimumSize(480, 320)
        listing.addItems([_album_line(album) for album in entries(review.facts.get("albums"))])
        layout.addWidget(listing)
        close = _button(words.CLOSE(), "CloseAll", parent=dialog)
        close.clicked.connect(dialog.reject)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        dialog.open()

    @staticmethod
    def _ask(dialog: QDialog, layout: QVBoxLayout, answer: str, name: str) -> bool:
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = _button(words.CANCEL(), f"Cancel{name}", parent=dialog)
        cancel.clicked.connect(dialog.reject)
        row.addWidget(cancel)
        accept = _button(answer, name, parent=dialog)
        accept.setProperty("kind", "primary")
        accept.setDefault(True)
        accept.clicked.connect(dialog.accept)
        row.addWidget(accept)
        layout.addLayout(row)
        return accepted(dialog)

    # Decisions --------------------------------------------------------------------------------

    def _page_busy_reason(self) -> str:
        if not self.page.busy:
            return ""
        return (
            words.FOLDER_ART_WAIT_CHECK()
            if self.page._runner.phase == "audit"
            else words.FOLDER_ART_WAIT_JOB()
        )

    def _picture_busy_reason(self) -> str:
        if not self._runner.busy:
            return ""
        notice = {
            "image": words.FOLDER_ART_WAIT_IMAGE,
            "full_size": words.FOLDER_ART_WAIT_FULL,
            "search": words.COVERS_WRITE_WAIT_SEARCH,
            "history": words.FOLDER_ART_WAIT_HISTORY,
        }.get(self._runner.phase, words.FOLDER_ART_WAIT_READ)
        return notice()

    def _shortcut(self, action: Callable[[], object]) -> None:
        if self.page.picture_panel is not self or not self.isVisibleTo(self.page):
            return
        if report_blocker(self._page_busy_reason(), self.reason.setText):
            return
        action()

    def _go_to(self, key: str) -> None:
        """The person went to another card: the page's selection follows."""

        selected = self.page._selected_row()
        if not self._staging and (selected is None or selected.key != key):
            self.page.select_key(key, navigate=False)

    def _move(self, change: int) -> None:
        model = self.sheet.model
        at = self.sheet.view.currentIndex().row() + change
        if (row := model.row(at)) is not None:
            self._go_to(row.key)

    def _replace(self, changed: Mapping[str, FolderReview], *, lane: str = "") -> None:
        """Keep these decisions. A folder that leaves the listed chip hands the selection to the
        next one; ``lane`` lists that chip instead, with the selection where it is."""

        page = self.page
        if page.busy or not changed:
            return
        # A folder that a write may have changed takes no decision before it is checked again.
        changed = {key: review for key, review in changed.items() if not review.left_out}
        # 0.9.8: the tool keeps the decisions for the next check or the next opening.
        self._remember(changed)
        for key in changed:
            # What is chosen here is ticked, also when "none" cleared the tick before.
            page._checks.pop(key, None)
        selected = str(self._review.folder) if self._review is not None else ""
        following = selected if lane else self._following(selected, changed)
        if not following and selected in changed and changed[selected].decision == "approved":
            # Keep the last choice on screen, including when another lane still has issues.
            lane, following = "approved", selected
        self._staging = True
        try:
            page.update_review_rows(
                tuple(
                    review_row(changed[row.key]) if row.key in changed else row for row in page.rows
                )
            )
            if lane and lane != page.filter_value("state"):
                self._chosen_lane = ""
                page.set_filter_values({"state": lane})
            if following:
                page.select_key(following, navigate=False)
        finally:
            self._staging = False
        self._list_rows()
        self._show_review(page._selected_row())

    def _following(self, selected: str, changed: Mapping[str, FolderReview]) -> str:
        lane = self._lane
        if selected not in changed or changed[selected].lane == lane:
            return selected
        model = self.sheet.model
        at = model.index_of(selected)
        for index in (*range(at + 1, model.rowCount()), *range(at - 1, -1, -1)):
            row = model.row(index)
            if row is not None and (row.key not in changed or changed[row.key].lane == lane):
                return row.key
        return ""

    def _decide(self, decision: ReviewState) -> None:
        review = self._review
        reason = self._page_busy_reason()
        if review is None:
            reason = reason or words.FOLDER_ART_PICK_FIRST()
        elif not review.can_choose or (
            review.decision == "current" or (decision == "approved" and not review.can_approve)
        ):
            # 0.9.8: the cover's own reason (too small, already in every track...).
            reason = reason or review.reason
        if report_blocker(reason, self.reason.setText) or review is None:
            return
        if review.decision != decision:
            self._replace(
                {
                    str(review.folder): replace(
                        review,
                        decision=decision,
                        allow_small=review.allow_small and decision == "approved",
                    )
                }
            )

    def _accept_small(self) -> None:
        """A cover under the preferred size: the person says so for this one folder."""

        review = self._review
        if review is None or report_blocker(self._page_busy_reason(), self.reason.setText):
            return
        accepted = replace(review, allow_small=True, decision="approved")
        if accepted.can_approve:
            self._replace({str(review.folder): accepted})

    def _choose_clear(self) -> None:
        if report_blocker(self._page_busy_reason(), self.reason.setText):
            return
        self._replace(
            {
                row.key: replace(row.payload, decision="approved")
                for row in self.page.rows
                if isinstance(row.payload, FolderReview) and lane_of(row) == "clear"
            },
            lane="approved",
        )

    def _after_tick_all(self) -> None:
        """The page's bar took the ticks of the listed folders back: they wait again."""

        self._replace(
            {
                row.key: replace(row.payload, decision="waiting", allow_small=False)
                for row in self.page.rows
                if isinstance(row.payload, FolderReview)
                and lane_of(row) == "approved"
                and self.page._checks.get(row.key) is False
            }
        )

    def _pick(self, index: int) -> None:
        review = self._review
        reason = self._page_busy_reason()
        if review is None or not 0 <= index < len(review.candidates):
            reason = reason or words.FOLDER_ART_FROM_FOLDER()
        if report_blocker(reason, self.reason.setText) or review is None or index == review.picked:
            return
        current = review.candidates[index]
        matches = any(
            picture.digest == current.digest and count == len(review.paths)
            for picture, count in review.counts
        )
        picked = replace(
            review,
            picked=index,
            now_matches_all=matches,
            decision="current" if matches else "waiting",
            sibling_paths=(),
            allow_small=False,
        )
        self._replace({str(review.folder): picked}, lane=picked.lane)

    # The album's other folders ------------------------------------------------------------------

    def _other_folders(self) -> tuple[Path, ...]:
        """A track in each other folder of this album: from this check, and from the inventory
        when Settings look beyond it."""

        selected = self._review
        if selected is None or selected.album_identity is None:
            return ()
        paths = {
            row.payload.folder: row.payload.paths[0]
            for row in self.page.rows
            if isinstance(row.payload, FolderReview)
            and row.payload.folder != selected.folder
            and row.payload.album_identity == selected.album_identity
        }
        for path in selected.copy_candidates:
            paths.setdefault(path.parent, path)
        return tuple(paths.values())[:MAX_SIBLING_FOLDERS]

    def _sibling_paths(self) -> tuple[Path, ...]:
        """The folders the new album image can be copied to."""

        selected = self._review
        if (
            selected is None
            or not selected.can_choose
            or not selected.copy_shared_images
            or not selected.has_new_companions
        ):
            return ()
        return self._other_folders()

    def _choose_siblings(self) -> None:
        review = self._review
        paths = self._sibling_paths()
        if review is None or not paths:
            self.reason.setText(words.FOLDER_ART_NO_SIBLING())
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(words.FOLDER_ART_COPY_TITLE())
        layout = QVBoxLayout(dialog)
        layout.addWidget(_label(words.FOLDER_ART_COPY_HINT()))
        listing = QListWidget()
        listing.setAccessibleName(words.FOLDER_ART_COPY_TARGETS())
        listing.setMinimumSize(560, 240)
        for path in paths:
            item = QListWidgetItem(str(path.parent), listing)
            item.setCheckState(
                Qt.CheckState.Checked if path in review.sibling_paths else Qt.CheckState.Unchecked
            )
        layout.addWidget(listing)
        if self._ask(dialog, layout, words.FOLDER_ART_SAVE(), "ConfirmFolders"):
            chosen = tuple(
                path
                for index, path in enumerate(paths)
                if listing.item(index).checkState() == Qt.CheckState.Checked
            )
            self._replace({str(review.folder): replace(review, sibling_paths=chosen)})
        dialog.deleteLater()

    # Pictures read or found in the background ----------------------------------------------------

    def _load_history(self) -> None:
        if self.page.picture_panel is self and not self.page.busy:
            factory = self.page.service_factory
            self._runner.start("history", lambda _: self._recent_quarantine(factory()))

    def _choose_file(self) -> None:
        review = self._review
        reason = self._picture_busy_reason()
        if review is None or not review.can_choose:
            reason = reason or words.FOLDER_ART_NEEDS_IMAGE()
        if report_blocker(reason, self.reason.setText) or review is None:
            return
        name, _ = QFileDialog.getOpenFileName(
            self, words.COVERS_WRITE_SELECT_COVER(), str(review.folder), words.FOLDER_ART_FILTER()
        )
        if not name:
            return
        self._loading_review = review
        self._runner.start("image", lambda _: read_folder_picture(Path(name)))

    def _view(self, tile: CoverTile) -> None:
        picture = cast(FolderPicture, tile.covers[0]) if tile.covers else None
        reason = self._picture_busy_reason()
        if picture is None:
            reason = reason or words.FOLDER_ART_VIEW()
        if report_blocker(reason, self.reason.setText) or picture is None:
            return
        self._loading_review = self._review
        self._runner.start("full_size", lambda _: (display_cover(picture), picture))

    def _show_full_size(self, image: QImage, picture: FolderPicture) -> None:
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle(words.FOLDER_ART_FULL(width=image.width(), height=image.height()))
        layout = QVBoxLayout(dialog)
        scroll = QScrollArea()
        scroll.setAccessibleName(words.FOLDER_ART_FULL_IMAGE())
        scroll.setWidgetResizable(False)
        label = QLabel()
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setPixmap(QPixmap.fromImage(image))
        label.setAccessibleName(dialog.windowTitle())
        label.resize(image.size())
        scroll.setWidget(label)
        layout.addWidget(scroll)
        if picture.offer is not None:
            credit = LastFmCoverCredit()
            layout.addWidget(credit)
            credit.set_candidates((picture.offer,))
        close = _button(words.CLOSE(), "CloseView", parent=dialog)
        close.clicked.connect(dialog.reject)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        dialog.resize(min(920, image.width() + 48), min(760, image.height() + 88))
        dialog.open()

    def _find(self, *, stand_in: bool) -> None:
        review = self._review
        reason = self._picture_busy_reason()
        if review is None or not review.can_choose:
            reason = reason or words.FOLDER_ART_NEEDS_IMAGE()
        if report_blocker(reason, self.reason.setText) or review is None:
            return
        service_factory = self.page.service_factory
        self._loading_review = review
        self.search_words.setText(
            words.FOLDER_ART_STAND_IN() if stand_in else words.FOLDER_ART_SEARCHING()
        )
        self._runner.start(
            "search", lambda _: find_album_images(service_factory(), review, stand_in=stand_in)
        )

    def _stop_search(self) -> None:
        """Let go of the search at once; its answer is ignored."""

        self._runner.leave_read()
        self._loading_review = None
        self.reason.setText(words.FOLDER_ART_STOPPED())
        self._show_actions()

    def _loaded(self, phase: str, result: object) -> None:
        if self.page.picture_panel is not self or self.page.busy:
            return
        if phase == "history":
            if isinstance(result, ApplyOutcome):
                self.page.restore_recent_undo(result)
            return
        asked, self._loading_review = self._loading_review, None
        shown = self._review is not None and asked is self._review
        if phase == "full_size":
            if not shown:
                return
            if (
                isinstance(result, tuple)
                and len(result) == 2
                and isinstance(result[0], QImage)
                and isinstance(result[1], FolderPicture)
            ):
                self._show_full_size(result[0], result[1])
            else:
                self.reason.setText(words.FOLDER_ART_UNAVAILABLE())
            return
        if isinstance(result, tuple):
            choices = tuple(item for item in result if isinstance(item, FolderPicture))
        else:
            choices = (result,) if isinstance(result, FolderPicture) else ()
        if choices and asked is not None:
            self._offer(asked, choices, shown=shown)
        elif shown:
            self.reason.setText(
                words.FOLDER_ART_NOT_FOUND() if phase == "search" else words.FOLDER_ART_READABLE()
            )

    def _offer(
        self, asked: FolderReview, choices: tuple[FolderPicture, ...], *, shown: bool
    ) -> None:
        """The pictures found join the folder's own; the first one is compared next. A folder
        that was decided or read again meanwhile keeps what it has."""

        key = str(asked.folder)
        review = review_of(next((row for row in self.page.rows if row.key == key), None))
        if (
            review is None
            or review.left_out
            or review.candidates is not asked.candidates
            or (review.decision, review.picked) != (asked.decision, asked.picked)
        ):
            return
        digests = {picture.digest for picture in choices}
        offered = replace(
            review,
            candidates=(
                *choices,
                *(picture for picture in review.candidates if picture.digest not in digests),
            ),
            picked=0,
            decision="waiting",
            sibling_paths=(),
            allow_small=False,
            now_matches_all=bool(
                review.now and choices[0].digest == review.now.digest and review.now_matches_all
            ),
        )
        self._replace({key: offered}, lane=offered.lane if shown else "")
        if not shown:
            self.reason.setText(words.FOLDER_ART_FOUND_OTHER(folder=review.title))

    def _load_failed(self, _phase: str, message: str) -> None:
        if self.page.picture_panel is self:
            self.reason.setText(message)


def _where(picture: FolderPicture | None) -> str:
    """A picture's size and where it is: in the tracks, a file, or the service that has it."""

    if picture is None:
        return ""
    if picture.offer is not None:
        return words.FOLDER_ART_FROM(size=picture.size, source=picture.offer.image.provider_name)
    if picture.kind == "embedded":
        return words.FOLDER_ART_IN_TRACKS(size=picture.size)
    return words.FOLDER_ART_FROM(size=picture.size, source=picture.path.name)


def _album_line(album: Mapping[str, Any]) -> str:
    return words.FOLDER_ART_ALBUM_LINE(
        album=str(album.get("album") or words.FOLDER_ART_UNKNOWN()),
        artist=str(album.get("album_artist") or words.LIBRARY_UNKNOWN_ARTIST()),
    )


def _effects(review: FolderReview | None) -> tuple[str, ...]:
    """What Apply writes for this folder besides the Plex poster (its box says so)."""

    if review is None or not review.can_choose or review.proposed is None:
        return ()
    picture = review.proposed
    change = review.tracks_to_write
    if not change:
        return ()
    size = (
        words.FOLDER_ART_CAP(value=review.cap)
        if max(picture.fact[2:4]) > review.cap
        else picture.size
    )
    lines = [words.FOLDER_ART_UP_TO(n=change, size=size)]
    if review.preserve_original and max(picture.fact[2:4]) > review.cap:
        extension = ".jpg" if review.folder_jpeg else picture.suffix
        lines.append(words.FOLDER_ART_ORIGINAL(file=f"Folder{extension}"))
    if picture.offer is not None and picture.offer.image.provider_key == "coverartarchive":
        if review.save_back:
            lines.append(words.FOLDER_ART_BACK())
        if review.save_discs:
            lines.append(words.FOLDER_ART_DISCS())
    if review.sibling_paths:
        folders = sorted({path.parent for path in review.sibling_paths})
        lines.extend(words.FOLDER_ART_SIBLING(folder=folder.name) for folder in folders)
    if not review.keeps_backup:
        lines.append(RUN_HISTORY_UNDO())
    return tuple(lines)


__all__ = ["CoverTile", "FolderArtworkPanel"]
