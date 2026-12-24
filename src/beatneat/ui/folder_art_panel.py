"""Picture review for the Folder artwork tool."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QImage, QKeySequence, QPainter, QPixmap, QResizeEvent, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.domain.cover_facts import MATCH_DISTANCE, hash_distance
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import report_blocker, set_action_blocker
from beatneat.ui.deferred_layout import deferred_layout_timer, width_with_scrollbar_room
from beatneat.ui.design_system import StateBadge, state_badge_width
from beatneat.ui.folder_art_review import (
    MAX_SIBLING_FOLDERS,
    FolderPicture,
    FolderReview,
    ReviewState,
    display_cover,
    find_album_images,
    read_folder_picture,
)
from beatneat.ui.image_decode import decode_image
from beatneat.ui.lastfm_cover_credit import LastFmCoverCredit
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_fit import TableFit
from beatneat.ui.tool_adapters_folder_art import QUARANTINE, REPAIR, review_row
from beatneat.ui.tool_common import entries
from beatneat.ui.tool_run import ApplyOutcome, ToolPicturePanel, ToolRow, ToolRunPage

_BADGE_KINDS: Final = {
    "waiting": "ready",
    "approved": "approved",
    "current": "up_to_date",
    "kept": "up_to_date",
    "skipped": "not_started",
}
_ASPECT = Qt.AspectRatioMode.KeepAspectRatio
_SCALE = Qt.TransformationMode.SmoothTransformation


def _label(text: str = "", *, strong: bool = False) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setProperty("typeStyle", "bodyStrong" if strong else "caption")
    label.setWordWrap(True)
    return label


def _button(text: str, key: str, parent: QWidget | None = None) -> QPushButton:
    button = QPushButton(text, parent)
    button.setObjectName(f"folderArt{key}")
    button.setMinimumHeight(28)
    button.setAccessibleName(text)
    button.setProperty("actionIcon", "none")
    return button


def _picture_label(name: str) -> QLabel:
    label = _label(strong=True)
    label.setObjectName(f"folderArt{name}Picture")
    label.setAccessibleName(
        words.FOLDER_ART_NOW() if name == "Now" else words.FOLDER_ART_PROPOSED()
    )
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    label.setFrameShape(QFrame.Shape.StyledPanel)
    label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    return label


def _pixmap(data: bytes) -> QPixmap:
    # 0.8.65: decoded without the interpreter lock in Qt's image locks (ui/image_decode).
    return QPixmap.fromImage(decode_image(data))


class FolderArtworkPanel(ToolPicturePanel):
    """Compare pictures and stage a decision; the shared footer owns every write."""

    results_fit = TableFit(
        elastic={1: 8, 2: 9},
        weights={1: 1.0, 2: 1.0},
        compact={3: lambda font: state_badge_width(font, words.FOLDER_ART_KEPT()) + 16},
    )

    def __init__(
        self,
        page: ToolRunPage,
        *,
        recent_quarantine: Callable[[Any], ApplyOutcome | None],
        remember: Callable[[Mapping[str, FolderReview]], None] = lambda _changed: None,
    ) -> None:
        super().__init__()
        self.page = page
        self._remember = remember
        self._review: FolderReview | None = None
        self._side = 192
        self._width_timer = deferred_layout_timer(self, self._widths)
        self._loading_review: FolderReview | None = None
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._loaded)
        self._runner.failed.connect(self._load_failed)
        self._recent_quarantine = recent_quarantine
        self.setObjectName("folderArtworkPicturePanel")
        self.setAccessibleName(words.FOLDER_ART_PANEL())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 0, 0)
        layout.setSpacing(8)

        head = QHBoxLayout()
        self.heading = _label(words.FOLDER_ART_PICK(), strong=True)
        head.addWidget(self.heading, 1)
        self.browse = _button(words.COVERS_PICKER_BROWSE(), "Browse")
        self.browse.clicked.connect(self._browse_scope)
        head.addWidget(self.browse)
        previous = _button(words.FOLDER_ART_PREVIOUS(), "Previous")
        previous.setToolTip(words.FOLDER_ART_PREV_TIP())
        previous.clicked.connect(lambda: self._move(-1))
        head.addWidget(previous)
        following = _button(words.FOLDER_ART_NEXT(), "Next")
        following.setToolTip(words.FOLDER_ART_NEXT_TIP())
        following.clicked.connect(lambda: self._move(1))
        head.addWidget(following)
        layout.addLayout(head)

        comparison = QHBoxLayout()
        comparison.setSpacing(8)
        self.now, self.now_words, self.now_view = self._picture_column(comparison, "Now")
        self.proposed, self.proposed_words, self.proposed_view = self._picture_column(
            comparison, "Proposed"
        )
        self.now_view.clicked.connect(lambda: self._view(current=True))
        self.proposed_view.clicked.connect(lambda: self._view(current=False))
        decision_box = QWidget()
        decision_box.setMaximumWidth(352)
        choice = QVBoxLayout(decision_box)
        choice.setContentsMargins(0, 0, 0, 0)
        choice.setSpacing(4)
        self.use = _button(words.FOLDER_ART_USE(), "Use")
        self.use.setToolTip(words.FOLDER_ART_USE_TIP())
        self.use.setProperty("kind", "primary")
        self.use.clicked.connect(lambda: self._decide("approved"))
        self.keep = _button(words.FOLDER_ART_KEEP(), "Keep")
        self.keep.setToolTip(words.FOLDER_ART_KEEP_TIP())
        self.keep.clicked.connect(lambda: self._decide("kept"))
        self.skip = _button(words.FOLDER_ART_SKIP(), "Skip")
        self.skip.setToolTip(words.FOLDER_ART_SKIP_TIP())
        self.skip.clicked.connect(lambda: self._decide("skipped"))
        self.reset = _button(words.FOLDER_ART_RESET(), "Reset")
        self.reset.setToolTip(words.FOLDER_ART_RESET_TIP())
        self.reset.clicked.connect(lambda: self._decide("waiting"))
        self.similar = _button("", "Similar")
        self.similar.clicked.connect(self._approve_similar)
        self.include_siblings = _button("", "SiblingFolders")
        self.include_siblings.clicked.connect(self._choose_siblings)
        self.own = _button(words.FOLDER_ART_OWN(), "Own")
        self.own.clicked.connect(self._choose_file)
        self.find_image = _button(words.FOLDER_ART_FIND(), "Find")
        self.find_image.clicked.connect(lambda: self._find(stand_in=True))
        self.find_original = _button(words.FOLDER_ART_SEARCH(), "FindOriginal")
        self.find_original.clicked.connect(lambda: self._find(stand_in=False))
        self.quarantine = _button(words.FOLDER_ART_QUARANTINE_BUTTON(), "Quarantine")
        self.quarantine.setProperty("kind", "danger")
        self.quarantine.clicked.connect(lambda: self.page.run_action(QUARANTINE))
        self.repair = _button(words.FOLDER_ART_REPAIR_BUTTON(), "Repair")
        self.repair.setProperty("kind", "write")
        self.repair.clicked.connect(lambda: self.page.run_action(REPAIR))
        for button in (
            self.use,
            self.keep,
            self.skip,
            self.reset,
            self.similar,
            self.include_siblings,
            self.own,
            self.find_image,
            self.find_original,
            self.quarantine,
            self.repair,
        ):
            choice.addWidget(button)
        self.also = _label(words.FOLDER_ART_ALSO(), strong=True)
        self.effects = _label()
        self.effects.setAccessibleName(words.FOLDER_ART_EFFECTS())
        choice.addWidget(self.also)
        choice.addWidget(self.effects)
        choice.addStretch(1)
        comparison.addWidget(decision_box, 1)
        comparison.addStretch(1)
        layout.addLayout(comparison)
        self.lastfm_credit = LastFmCoverCredit()
        layout.addWidget(self.lastfm_credit)

        self.reason = _label()
        self.reason.setObjectName("folderArtReason")
        self.reason.setAccessibleName(words.FOLDER_ART_WHY())
        layout.addWidget(self.reason)
        strip_header = QHBoxLayout()
        self.strip_title = _label(strong=True)
        strip_header.addWidget(self.strip_title, 1)
        self.all_covers = _button("", "AllCovers")
        self.all_covers.clicked.connect(self._show_all)
        strip_header.addWidget(self.all_covers)
        layout.addLayout(strip_header)
        self.strip = QScrollArea()
        self.strip.setObjectName("folderArtCandidates")
        self.strip.setAccessibleName(words.FOLDER_ART_MORE())
        self.strip.setWidgetResizable(True)
        self.strip.setFrameShape(QFrame.Shape.NoFrame)
        self.strip.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.strip.setFixedHeight(84)
        layout.addWidget(self.strip)
        layout.addStretch(1)
        self._candidate_buttons: list[QToolButton] = []
        self._shortcuts: list[QShortcut] = []
        for key, action in (
            # 0.9.8: A says why when the cover can't be approved (a click on the disabled
            # button said nothing).
            ("A", lambda: self._decide("approved")),
            ("N", self.keep.click),
            ("S", self.skip.click),
            ("U", self.reset.click),
            ("J", following.click),
            ("K", previous.click),
            ("Left", lambda: self._step_picture(-1)),
            ("Right", lambda: self._step_picture(1)),
            ("Ctrl+Return", self.page.apply),
            ("Ctrl+Enter", self.page.apply),
        ):
            shortcut = QShortcut(QKeySequence(key), page.results_splitter)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda action=action: self._shortcut(action))
            self._shortcuts.append(shortcut)
        self._runner.busy_changed.connect(self._show_actions)
        self.page._runner.busy_changed.connect(self._show_actions)
        self._widths()
        self.show_row(None)
        QTimer.singleShot(0, self, self._load_history)

    def release(self) -> None:
        for shortcut in self._shortcuts:
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        self._shortcuts.clear()

    @staticmethod
    def _picture_column(row: QHBoxLayout, name: str) -> tuple[QLabel, QLabel, QPushButton]:
        box = QVBoxLayout()
        box.setSpacing(4)
        header = _label(words.NOW() if name == "Now" else words.PROPOSED(), strong=True)
        box.addWidget(header)
        tile = _picture_label(name)
        box.addWidget(tile)
        facts = _label()
        facts.setAccessibleName(
            words.FOLDER_ART_NOW_INFO() if name == "Now" else words.FOLDER_ART_PROPOSED_INFO()
        )
        facts.setMaximumWidth(340)
        box.addWidget(facts)
        view = _button(
            words.FOLDER_ART_VIEW_NOW() if name == "Now" else words.FOLDER_ART_VIEW_PROPOSED(),
            f"View{name}",
        )
        view.setProperty("kind", "quiet")
        box.addWidget(view)
        box.addStretch(1)
        row.addLayout(box)
        return tile, facts, view

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._width_timer.start()

    def _widths(self) -> None:
        threshold = width_with_scrollbar_room(self, 940) if self._side == 192 else 940
        side = 340 if self.width() >= threshold else 192
        if self.now.minimumWidth() == side:
            return
        self._side = side
        for tile, facts in ((self.now, self.now_words), (self.proposed, self.proposed_words)):
            tile.setFixedSize(side, side)
            facts.setMaximumWidth(side)
        self._show_pictures()

    def show_row(self, row: ToolRow | None) -> None:
        previous = self._review
        review = row.payload if row is not None and isinstance(row.payload, FolderReview) else None
        self._review = review
        if review is None:
            self.heading.setText(words.FOLDER_ART_PICK())
            self.reason.setText("")
        else:
            self.heading.setText(review.folder.name or str(review.folder))
            self.heading.setToolTip(str(review.folder))
            self.reason.setText(review.reason)
        self._show_pictures()
        self._show_actions()
        # The first empty row still needs to hide the strip and its paging button.
        if self.strip.widget() is None or previous != review:
            self._show_strip()

    def decorate_row(self, row: ToolRow, cells: Sequence[QTableWidgetItem]) -> None:
        review = row.payload
        if not isinstance(review, FolderReview):
            return
        if review.now:
            cells[1].setData(
                Qt.ItemDataRole.DecorationRole,
                _pixmap(review.now.thumbnail).scaled(40, 40, _ASPECT, _SCALE),
            )
        label = row.cells[2]
        badge = StateBadge(_BADGE_KINDS[review.decision])
        badge.setText(label)
        badge.setAccessibleName(label)
        badge.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.page.table.setCellWidget(cells[3].row(), 3, badge)
        self.page.table.setRowHeight(cells[3].row(), 48)

    def _show_pictures(self) -> None:
        review = self._review
        candidates = review.candidates if review and not review.mixed_albums else ()
        self.lastfm_credit.set_candidates(
            picture.offer for picture in candidates if picture.offer is not None
        )
        self._show_tile(
            self.now,
            self.now_words,
            self.now_view,
            review.now if review else None,
            words.LIBRARY_NO_COVER(),
        )
        self._show_tile(
            self.proposed,
            self.proposed_words,
            self.proposed_view,
            review.proposed if review else None,
            (
                words.FOLDER_ART_OWN_POSTERS(n=review.facts["album_count"])
                if review and review.mixed_albums
                else words.FOLDER_ART_NO_COVER()
            ),
        )
        if review and len(review.counts) > 1:
            self.now.setPixmap(_mosaic(tuple(picture for picture, _ in review.counts), self._side))
            self.now_words.setText(
                "\n".join(
                    words.FOLDER_ART_EMBEDDED(n=count, size=picture.size)
                    for picture, count in review.counts[:4]
                )
                + (
                    "\n" + words.FOLDER_ART_OTHER(n=len(review.counts) - 4)
                    if len(review.counts) > 4
                    else ""
                )
            )
        elif review and review.mixed_albums:
            self.now_words.setText(words.FOLDER_ART_SHARED(n=review.facts["album_count"]))
            if review.poster_samples:
                self.proposed.setPixmap(_mosaic(review.poster_samples, self._side))
            self.proposed_words.setText(
                words.FOLDER_ART_SEPARATE(n=review.facts["albums_without_embedded_cover"])
            )

    def _show_tile(
        self,
        label: QLabel,
        facts: QLabel,
        view: QPushButton,
        picture: FolderPicture | None,
        empty: str,
    ) -> None:
        if picture is None:
            label.setPixmap(QPixmap())
            label.setText(empty)
            facts.setText("")
        else:
            label.setPixmap(
                _pixmap(picture.thumbnail).scaled(self._side, self._side, _ASPECT, _SCALE)
            )
            source = (
                picture.offer.image.provider_name
                if picture.offer is not None
                else picture.path.name
            )
            facts.setText(f"{picture.size} · {source}")
        view.setVisible(picture is not None)

    def _show_actions(self) -> None:
        review = self._review
        can_choose = bool(review and review.can_choose)
        self.use.setVisible(can_choose)
        wait = self._page_busy_reason()
        image_wait = self._picture_busy_reason()
        set_action_blocker(
            self.use,
            wait,
            enabled=bool(review and review.can_approve and review.decision != "approved"),
        )
        for button in (self.keep, self.skip):
            button.setVisible(bool(review))
            set_action_blocker(button, wait, enabled=review is not None)
        set_action_blocker(self.reset, wait, enabled=review is not None)
        for button in (self.own, self.find_image, self.find_original):
            set_action_blocker(button, image_wait, enabled=can_choose)
        self.own.setVisible(can_choose)
        self.find_image.setVisible(can_choose and bool(review and not review.can_approve))
        self.find_original.setVisible(can_choose and bool(review and review.online_lookup))
        self.reset.setVisible(bool(review and review.decision in {"kept", "skipped", "approved"}))
        self.quarantine.setVisible(bool(review and review.facts["eligible_for_quarantine"]))
        # 0.9.8: not for a hand-managed folder, which the repair refuses.
        self.repair.setVisible(
            bool(
                review
                and review.mixed_albums
                and review.plex_enabled
                and not review.facts["manual_lane"]
            )
        )
        similar = self._similar()
        self.similar.setVisible(bool(similar))
        self.similar.setText(words.FOLDER_ART_SIMILAR(n=len(similar)))
        self.similar.setAccessibleName(self.similar.text())
        siblings = self._sibling_paths()
        sibling_count = len({path.parent for path in siblings})
        self.include_siblings.setVisible(bool(siblings))
        self.include_siblings.setEnabled(bool(siblings))
        chosen = len(review.sibling_paths) if review else 0
        self.include_siblings.setText(
            words.FOLDER_ART_COPY(n=chosen)
            if chosen
            else words.FOLDER_ART_CHOOSE_SIBLING(n=sibling_count)
        )
        self.include_siblings.setAccessibleName(self.include_siblings.text())
        effects = _effects(review)
        self.also.setVisible(bool(effects))
        self.effects.setVisible(bool(effects))
        self.effects.setText("\n".join(effects))

    def _show_strip(self) -> None:
        review = self._review
        content = QWidget()
        line = QHBoxLayout(content)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(4)
        self._candidate_buttons.clear()
        total = 0
        if review and review.mixed_albums:
            albums = entries(review.facts.get("albums"))
            total = len(albums)
            self.strip_title.setText(words.FOLDER_ART_IN_FOLDER(n=total))
            for album in albums[:8]:
                summary = (
                    f"{album.get('album') or words.FOLDER_ART_UNKNOWN()}\n"
                    f"{album.get('album_artist') or words.LIBRARY_UNKNOWN_ARTIST()}\n"
                    + words.FOLDER_ART_WITH_COVER(n=int(album["embedded_cover_track_count"]))
                )
                label = _label(summary)
                label.setFixedWidth(176)
                line.addWidget(label)
        elif review and review.candidates:
            total = len(review.candidates)
            self.strip_title.setText(
                words.FOLDER_ART_RENDITIONS(n=total)
                + " · "
                + words.FOLDER_ART_DISTINCT(n=review.distinct_pictures)
            )
            for index, picture in enumerate(review.candidates[:8]):
                candidate = QToolButton()
                candidate.setObjectName(f"folderArtCandidate{index}")
                candidate.setIcon(QIcon(_pixmap(picture.thumbnail)))
                candidate.setIconSize(QSize(52, 52))
                candidate.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
                candidate.setText(picture.size)
                candidate.setCheckable(True)
                candidate.setAutoExclusive(True)
                candidate.setChecked(index == review.picked)
                candidate.setAccessibleName(
                    words.FOLDER_ART_CANDIDATE(
                        index=index + 1, size=picture.size, file=picture.path.name
                    )
                )
                candidate.setToolTip(candidate.accessibleName())
                candidate.clicked.connect(lambda _checked, index=index: self._pick(index))
                self._candidate_buttons.append(candidate)
                line.addWidget(candidate)
        line.addStretch(1)
        self.strip.setWidget(content)
        self.strip.setVisible(bool(review and (review.mixed_albums or review.candidates)))
        self.strip_title.setVisible(self.strip.isVisibleTo(self))
        self.all_covers.setText(words.FOLDER_ART_ALL(total=total))
        self.all_covers.setAccessibleName(
            words.FOLDER_ART_ALL_ALBUMS(n=total)
            if review and review.mixed_albums
            else words.FOLDER_ART_ALL_COVERS(n=total)
        )
        self.all_covers.setVisible(total > 8)

    def _show_all(self) -> None:
        review = self._review
        if review is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(
            words.FOLDER_ART_LIST_ALBUMS()
            if review.mixed_albums
            else words.FOLDER_ART_LIST_COVERS()
        )
        layout = QVBoxLayout(dialog)
        listing = QListWidget()
        listing.setAccessibleName(dialog.windowTitle())
        listing.setMinimumSize(480, 320)
        listing.setIconSize(QSize(48, 48))
        if review.mixed_albums:
            for album in entries(review.facts.get("albums")):
                listing.addItem(
                    f"{album.get('album') or words.FOLDER_ART_UNKNOWN()} · "
                    f"{album.get('album_artist') or words.LIBRARY_UNKNOWN_ARTIST()}"
                )
        else:
            for picture in review.candidates:
                listing.addItem(
                    QListWidgetItem(
                        QIcon(_pixmap(picture.thumbnail)), f"{picture.size} · {picture.path.name}"
                    )
                )
            listing.setCurrentRow(review.picked)
            listing.itemActivated.connect(lambda _item: dialog.accept())
        layout.addWidget(listing)
        if not review.mixed_albums:
            credit = LastFmCoverCredit()
            layout.addWidget(credit)
            credit.set_candidates(
                picture.offer for picture in review.candidates if picture.offer is not None
            )
        buttons = QHBoxLayout()
        close = _button(words.CLOSE(), "CloseAll", dialog)
        close.clicked.connect(dialog.reject)
        buttons.addWidget(close)
        if not review.mixed_albums:
            pick = _button(words.FOLDER_ART_CHOOSE_COVER(), "PickFromAll", dialog)
            pick.clicked.connect(dialog.accept)
            buttons.addWidget(pick)
        layout.addLayout(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted and listing.currentRow() >= 0:
            self._pick(listing.currentRow())
        dialog.deleteLater()

    def _page_busy_reason(self) -> str:
        if not self.page.busy:
            return ""
        return (
            words.FOLDER_ART_WAIT_AUDIT()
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

    def _shortcut(self, action: Callable[[], None]) -> None:
        if self.page.picture_panel is not self or not self.isVisibleTo(self.page):
            return
        if report_blocker(self._page_busy_reason(), self.reason.setText):
            return
        if not self.isEnabled():
            self.reason.setText(words.FOLDER_ART_BUSY())
            return
        action()

    def _move(self, delta: int) -> None:
        row = self.page.table.currentRow()
        if 0 <= row + delta < self.page.table.rowCount():
            self.page.table.selectRow(row + delta)

    def _replace(self, changed: dict[str, FolderReview]) -> None:
        # 0.9.8: the tool keeps the decisions for the next audit or the next opening.
        self._remember(changed)
        self.page.update_review_rows(
            tuple(
                review_row(changed[row.key]) if row.key in changed else row
                for row in self.page.rows
            )
        )

    def _decide(self, decision: ReviewState) -> None:
        review = self._review
        reason = self._page_busy_reason()
        if review is None:
            reason = reason or words.FOLDER_ART_PICK_FIRST()
        elif decision == "approved" and not review.can_approve:
            # 0.9.8: the cover's own reason (too small, already on every track...); "Choose a
            # cover" only when there is none.
            reason = reason or (
                review.reason if review.proposed is not None else words.FOLDER_ART_APPROVE_FIRST()
            )
        if report_blocker(reason, self.reason.setText) or review is None:
            return
        self._replace({str(review.folder): replace(review, decision=decision)})
        if decision == "skipped":
            self._move(1)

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
        self._replace(
            {
                str(review.folder): replace(
                    review,
                    picked=index,
                    now_matches_all=matches,
                    decision="current" if matches else "waiting",
                    sibling_paths=(),
                )
            }
        )
        if index < len(self._candidate_buttons):
            self._candidate_buttons[index].setFocus()
            self.strip.ensureWidgetVisible(self._candidate_buttons[index])
        elif self.all_covers.isVisibleTo(self):
            self.all_covers.setFocus()

    def _step_picture(self, change: int) -> None:
        review = self._review
        if review and 0 <= review.picked + change < len(review.candidates):
            self._pick(review.picked + change)

    def _similar(self) -> tuple[FolderReview, ...]:
        selected = self._review
        if (
            selected is None
            or selected.decision != "approved"
            or selected.picked
            or not _same_cover_upgrade(selected)
        ):
            return ()
        return tuple(
            row.payload
            for row in self.page.rows
            if isinstance(row.payload, FolderReview)
            and row.payload.decision == "waiting"
            and row.payload.can_approve
            and row.payload.picked == 0
            and row.payload.reason_key == selected.reason_key
            and _same_cover_upgrade(row.payload)
        )

    def _approve_similar(self) -> None:
        revisions = {
            str(review.folder): replace(review, decision="approved") for review in self._similar()
        }
        self._replace(revisions)

    def _sibling_paths(self) -> tuple[Path, ...]:
        selected = self._review
        if (
            selected is None
            or not selected.can_approve
            or not selected.copy_shared_images
            or not selected.has_new_companions
            or selected.album_identity is None
        ):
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
        row = QHBoxLayout()
        cancel = _button(words.CANCEL(), "CancelFolders", dialog)
        cancel.clicked.connect(dialog.reject)
        row.addWidget(cancel)
        keep = _button(words.FOLDER_ART_SAVE(), "ConfirmFolders", dialog)
        keep.clicked.connect(dialog.accept)
        row.addWidget(keep)
        layout.addLayout(row)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            chosen = tuple(
                path
                for index, path in enumerate(paths)
                if listing.item(index).checkState() == Qt.CheckState.Checked
            )
            self._replace({str(review.folder): replace(review, sibling_paths=chosen)})
        dialog.deleteLater()

    def _browse_scope(self) -> None:
        selected = QFileDialog.getExistingDirectory(self, words.FOLDER_ART_BROWSE())
        if selected:
            self.page.set_filter_values({"folder": selected})
            self.page.audit()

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

    def _view(self, *, current: bool) -> None:
        review = self._review
        picture = None if review is None else (review.now if current else review.proposed)
        reason = self._picture_busy_reason()
        if picture is None:
            reason = reason or words.FOLDER_ART_VIEW()
        if report_blocker(reason, self.reason.setText) or picture is None:
            return
        self._loading_review = review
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
        close = _button(words.CLOSE(), "CloseView", dialog)
        close.clicked.connect(dialog.reject)
        layout.addWidget(close)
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
        self.reason.setText(
            words.FOLDER_ART_STAND_IN() if stand_in else words.FOLDER_ART_SEARCHING()
        )
        self._runner.start(
            "search", lambda _: find_album_images(service_factory(), review, stand_in=stand_in)
        )

    def _loaded(self, phase: str, result: object) -> None:
        if phase == "history":
            if (
                self.page.picture_panel is self
                and not self.page.busy
                and isinstance(result, ApplyOutcome)
            ):
                self.page.restore_recent_undo(result)
            return
        review = self._review
        if (
            review is None
            or review is not self._loading_review
            or self.page.picture_panel is not self
            or self.page.busy
        ):
            return
        if phase == "full_size":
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
        if phase == "search":
            choices = (
                tuple(item for item in result if isinstance(item, FolderPicture))
                if isinstance(result, tuple)
                else ()
            )
            if not choices:
                self.reason.setText(words.FOLDER_ART_NOT_FOUND())
                return
        elif isinstance(result, FolderPicture):
            choices = (result,)
        else:
            self.reason.setText(words.FOLDER_ART_READABLE())
            return
        digests = {picture.digest for picture in choices}
        candidates = (
            *choices,
            *(picture for picture in review.candidates if picture.digest not in digests),
        )
        self._replace(
            {
                str(review.folder): replace(
                    review,
                    candidates=candidates,
                    picked=0,
                    decision="waiting",
                    sibling_paths=(),
                    now_matches_all=bool(
                        review.now
                        and choices[0].digest == review.now.digest
                        and review.now_matches_all
                    ),
                )
            }
        )

    def _load_failed(self, _phase: str, message: str) -> None:
        if self.page.picture_panel is self:
            self.reason.setText(message)


def _effects(review: FolderReview | None) -> tuple[str, ...]:
    if review is None or not review.can_choose or review.proposed is None:
        return ()
    picture = review.proposed
    identical = next((count for old, count in review.counts if old.digest == picture.digest), 0)
    change = len(review.paths) - identical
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
    if review.sync_plex:
        lines.append(words.FOLDER_ART_AFTER())
    return tuple(lines)


def _same_cover_upgrade(review: FolderReview) -> bool:
    current, proposed = review.now, review.proposed
    if current is None or proposed is None or proposed.pixels <= current.pixels:
        return False
    before, after = current.fact[1], proposed.fact[1]
    return (
        before is not None and after is not None and hash_distance(before, after) <= MATCH_DISTANCE
    )


def _mosaic(pictures: Sequence[FolderPicture], side: int) -> QPixmap:
    result = QPixmap(side, side)
    result.fill(Qt.GlobalColor.transparent)
    cell = (side - 4) // 2
    painter = QPainter(result)
    for index, picture in enumerate(pictures[:4]):
        image = _pixmap(picture.thumbnail).scaled(cell, cell, _ASPECT, _SCALE)
        x = index % 2 * (cell + 4) + (cell - image.width()) // 2
        y = index // 2 * (cell + 4) + (cell - image.height()) // 2
        painter.drawPixmap(x, y, image)
    painter.end()
    return result
