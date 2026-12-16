"""Picture review for the Folder artwork tool."""

from __future__ import annotations

from collections.abc import Callable, Sequence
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
from beatneat.ui.action_availability import report_blocker, set_action_blocker, waits_for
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
from beatneat.ui.tool_common import entries, plural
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
    label.setAccessibleName(f"{name} cover")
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
        compact={3: lambda font: state_badge_width(font, "Keeping as is") + 16},
    )

    def __init__(
        self, page: ToolRunPage, *, recent_quarantine: Callable[[Any], ApplyOutcome | None]
    ) -> None:
        super().__init__()
        self.page = page
        self._review: FolderReview | None = None
        self._side = 192
        self._width_timer = deferred_layout_timer(self, self._widths)
        self._loading_review: FolderReview | None = None
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._loaded)
        self._runner.failed.connect(self._load_failed)
        self._recent_quarantine = recent_quarantine
        self.setObjectName("folderArtworkPicturePanel")
        self.setAccessibleName("Compare artwork for the selected folder")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 0, 0)
        layout.setSpacing(8)

        head = QHBoxLayout()
        self.heading = _label("Select a folder", strong=True)
        head.addWidget(self.heading, 1)
        self.browse = _button("Browse…", "Browse")
        self.browse.clicked.connect(self._browse_scope)
        head.addWidget(self.browse)
        previous = _button("Previous", "Previous")
        previous.setToolTip("Previous folder (K)")
        previous.clicked.connect(lambda: self._move(-1))
        head.addWidget(previous)
        following = _button("Next", "Next")
        following.setToolTip("Next folder (J)")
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
        self.use = _button("Use this cover", "Use")
        self.use.setToolTip("Approve this cover for preview (A)")
        self.use.setProperty("kind", "primary")
        self.use.clicked.connect(lambda: self._decide("approved"))
        self.keep = _button("Keep as is", "Keep")
        self.keep.setToolTip("Keep the current artwork (N)")
        self.keep.clicked.connect(lambda: self._decide("kept"))
        self.skip = _button("Skip for now", "Skip")
        self.skip.setToolTip("Postpone the choice (S)")
        self.skip.clicked.connect(lambda: self._decide("skipped"))
        self.reset = _button("Undo choice", "Reset")
        self.reset.setToolTip("Clear this folder's decision (U)")
        self.reset.clicked.connect(lambda: self._decide("waiting"))
        self.similar = _button("", "Similar")
        self.similar.clicked.connect(self._approve_similar)
        self.include_siblings = _button("", "SiblingFolders")
        self.include_siblings.clicked.connect(self._choose_siblings)
        self.own = _button("Use your own image…", "Own")
        self.own.clicked.connect(self._choose_file)
        self.find_image = _button("Find a stand-in image…", "Find")
        self.find_image.clicked.connect(lambda: self._find(stand_in=True))
        self.find_original = _button("Look up album covers…", "FindOriginal")
        self.find_original.clicked.connect(lambda: self._find(stand_in=False))
        self.quarantine = _button("Quarantine images…", "Quarantine")
        self.quarantine.setProperty("kind", "danger")
        self.quarantine.clicked.connect(lambda: self.page.run_action(QUARANTINE))
        self.repair = _button("Repair Plex posters…", "Repair")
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
        self.also = _label("Also written", strong=True)
        self.effects = _label()
        self.effects.setAccessibleName("What the proposed cover will change")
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
        self.reason.setAccessibleName("Why this proposal")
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
        self.strip.setAccessibleName("Other covers or albums in the folder")
        self.strip.setWidgetResizable(True)
        self.strip.setFrameShape(QFrame.Shape.NoFrame)
        self.strip.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.strip.setFixedHeight(84)
        layout.addWidget(self.strip)
        layout.addStretch(1)
        self._candidate_buttons: list[QToolButton] = []
        self._shortcuts: list[QShortcut] = []
        for key, action in (
            ("A", self.use.click),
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
        header = _label(name, strong=True)
        box.addWidget(header)
        tile = _picture_label(name)
        box.addWidget(tile)
        facts = _label()
        facts.setAccessibleName(f"{name} cover size and source")
        facts.setMaximumWidth(340)
        box.addWidget(facts)
        view = _button(f"View {name.lower()} full size", f"View{name}")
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
            self.heading.setText("Select a folder")
            self.reason.setText("")
        else:
            self.heading.setText(review.folder.name or str(review.folder))
            self.heading.setToolTip(str(review.folder))
            self.reason.setText(review.reason)
        self._show_pictures()
        self._show_actions()
        if previous != review:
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
            self.now, self.now_words, self.now_view, review.now if review else None, "No cover"
        )
        self._show_tile(
            self.proposed,
            self.proposed_words,
            self.proposed_view,
            review.proposed if review else None,
            (
                f"{plural(review.facts['album_count'], 'album')} with their own Plex posters"
                if review and review.mixed_albums
                else "No usable cover"
            ),
        )
        if review and len(review.counts) > 1:
            self.now.setPixmap(_mosaic(tuple(picture for picture, _ in review.counts), self._side))
            self.now_words.setText(
                "\n".join(
                    f"{picture.size} on {plural(count, 'track')}"
                    for picture, count in review.counts[:4]
                )
                + (
                    f"\nAnd {len(review.counts) - 4:,} other covers"
                    if len(review.counts) > 4
                    else ""
                )
            )
        elif review and review.mixed_albums:
            self.now_words.setText(
                f"Shared folder image for {plural(review.facts['album_count'], 'album')}"
            )
            if review.poster_samples:
                self.proposed.setPixmap(_mosaic(review.poster_samples, self._side))
            self.proposed_words.setText(
                f"Separate Plex posters · "
                f"{plural(review.facts['albums_without_embedded_cover'], 'album')} need a cover"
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
        self.repair.setVisible(bool(review and review.mixed_albums and review.plex_enabled))
        similar = self._similar()
        self.similar.setVisible(bool(similar))
        self.similar.setText(f"Do the same for {plural(len(similar), 'similar folder')}")
        self.similar.setAccessibleName(self.similar.text())
        siblings = self._sibling_paths()
        sibling_count = len({path.parent for path in siblings})
        self.include_siblings.setVisible(bool(siblings))
        self.include_siblings.setEnabled(bool(siblings))
        chosen = len(review.sibling_paths) if review else 0
        self.include_siblings.setText(
            f"Copy to {plural(chosen, 'folder')}…"
            if chosen
            else f"Choose from {plural(sibling_count, 'same-album folder')}…"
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
            self.strip_title.setText(f"{plural(total, 'album')} in this folder")
            for album in albums[:8]:
                words = (
                    f"{album.get('album') or 'Unknown album'}\n"
                    f"{album.get('album_artist') or 'Unknown artist'}\n"
                    f"{plural(int(album['embedded_cover_track_count']), 'track')} with a cover"
                )
                label = _label(words)
                label.setFixedWidth(176)
                line.addWidget(label)
        elif review and review.candidates:
            total = len(review.candidates)
            self.strip_title.setText(
                f"{plural(len(review.candidates), 'cover rendition')} · "
                f"{plural(review.distinct_pictures, 'different picture')}"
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
                    f"Cover {index + 1}, {picture.size}, {picture.path.name}"
                )
                candidate.setToolTip(candidate.accessibleName())
                candidate.clicked.connect(lambda _checked, index=index: self._pick(index))
                self._candidate_buttons.append(candidate)
                line.addWidget(candidate)
        line.addStretch(1)
        self.strip.setWidget(content)
        self.strip.setVisible(bool(review and (review.mixed_albums or review.candidates)))
        self.strip_title.setVisible(self.strip.isVisibleTo(self))
        self.all_covers.setText(f"All {total:,}…")
        noun = "album" if review and review.mixed_albums else "cover"
        self.all_covers.setAccessibleName(f"Show all {plural(total, noun)}")
        self.all_covers.setVisible(total > 8)

    def _show_all(self) -> None:
        review = self._review
        if review is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Albums in this folder" if review.mixed_albums else "All covers")
        layout = QVBoxLayout(dialog)
        listing = QListWidget()
        listing.setAccessibleName(dialog.windowTitle())
        listing.setMinimumSize(480, 320)
        listing.setIconSize(QSize(48, 48))
        if review.mixed_albums:
            for album in entries(review.facts.get("albums")):
                listing.addItem(
                    f"{album.get('album') or 'Unknown album'} · "
                    f"{album.get('album_artist') or 'Unknown artist'}"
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
        close = _button("Close", "CloseAll", dialog)
        close.clicked.connect(dialog.reject)
        buttons.addWidget(close)
        if not review.mixed_albums:
            pick = _button("Choose this cover", "PickFromAll", dialog)
            pick.clicked.connect(dialog.accept)
            buttons.addWidget(pick)
        layout.addLayout(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted and listing.currentRow() >= 0:
            self._pick(listing.currentRow())
        dialog.deleteLater()

    def _page_busy_reason(self) -> str:
        if not self.page.busy:
            return ""
        job = (
            "the folder artwork audit"
            if self.page._runner.phase == "audit"
            else "the folder artwork job"
        )
        return waits_for(job)

    def _picture_busy_reason(self) -> str:
        if not self._runner.busy:
            return ""
        job = {
            "image": "reading the selected cover",
            "full_size": "opening the full-size cover",
            "search": "the cover search",
            "history": "the folder artwork history check",
        }.get(self._runner.phase, "the cover read")
        return waits_for(job)

    def _shortcut(self, action: Callable[[], None]) -> None:
        if self.page.picture_panel is not self or not self.isVisibleTo(self.page):
            return
        if report_blocker(self._page_busy_reason(), self.reason.setText):
            return
        if not self.isEnabled():
            self.reason.setText("Folder artwork controls are unavailable right now.")
            return
        action()

    def _move(self, delta: int) -> None:
        row = self.page.table.currentRow()
        if 0 <= row + delta < self.page.table.rowCount():
            self.page.table.selectRow(row + delta)

    def _replace(self, changed: dict[str, FolderReview]) -> None:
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
            reason = reason or "Choose a folder first."
        elif decision == "approved" and not review.can_approve:
            reason = reason or "Choose a cover before approving this folder."
        if report_blocker(reason, self.reason.setText) or review is None:
            return
        self._replace({str(review.folder): replace(review, decision=decision)})
        if decision == "skipped":
            self._move(1)

    def _pick(self, index: int) -> None:
        review = self._review
        reason = self._page_busy_reason()
        if review is None or not 0 <= index < len(review.candidates):
            reason = reason or "Choose a cover from the current folder."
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
            and row.payload.reason == selected.reason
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
            self.reason.setText("There are no eligible same-album folders to choose.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Copy images to the same album's other folders")
        layout = QVBoxLayout(dialog)
        layout.addWidget(_label("Check the folders that should receive the new album image files."))
        listing = QListWidget()
        listing.setAccessibleName("Same-album image copy destinations")
        listing.setMinimumSize(560, 240)
        for path in paths:
            item = QListWidgetItem(str(path.parent), listing)
            item.setCheckState(
                Qt.CheckState.Checked if path in review.sibling_paths else Qt.CheckState.Unchecked
            )
        layout.addWidget(listing)
        row = QHBoxLayout()
        cancel = _button("Cancel", "CancelFolders", dialog)
        cancel.clicked.connect(dialog.reject)
        row.addWidget(cancel)
        keep = _button("Keep these choices", "ConfirmFolders", dialog)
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
        selected = QFileDialog.getExistingDirectory(self, "Choose folder to audit")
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
            reason = reason or "Choose a folder that needs an image."
        if report_blocker(reason, self.reason.setText) or review is None:
            return
        name, _ = QFileDialog.getOpenFileName(
            self, "Choose a cover", str(review.folder), "Cover images (*.jpg *.jpeg *.png)"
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
            reason = reason or "Choose a folder with an image to view."
        if report_blocker(reason, self.reason.setText) or picture is None:
            return
        self._loading_review = review
        self._runner.start("full_size", lambda _: (display_cover(picture), picture))

    def _show_full_size(self, image: QImage, picture: FolderPicture) -> None:
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle(f"Cover · {image.width():,} by {image.height():,} px")
        layout = QVBoxLayout(dialog)
        scroll = QScrollArea()
        scroll.setAccessibleName("Full-size cover image")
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
        close = _button("Close", "CloseView", dialog)
        close.clicked.connect(dialog.reject)
        layout.addWidget(close)
        dialog.resize(min(920, image.width() + 48), min(760, image.height() + 88))
        dialog.open()

    def _find(self, *, stand_in: bool) -> None:
        review = self._review
        reason = self._picture_busy_reason()
        if review is None or not review.can_choose:
            reason = reason or "Choose a folder that needs an image."
        if report_blocker(reason, self.reason.setText) or review is None:
            return
        service_factory = self.page.service_factory
        self._loading_review = review
        self.reason.setText(
            "Looking for stand-in images…" if stand_in else "Looking up album covers…"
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
                self.reason.setText("The cover could not be drawn.")
            return
        if phase == "search":
            choices = (
                tuple(item for item in result if isinstance(item, FolderPicture))
                if isinstance(result, tuple)
                else ()
            )
            if not choices:
                self.reason.setText("No new cover was found. Choose your own image or skip.")
                return
        elif isinstance(result, FolderPicture):
            choices = (result,)
        else:
            self.reason.setText("Choose a readable JPEG or PNG image.")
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
    size = f"the {review.cap:,} px cap" if max(picture.fact[2:4]) > review.cap else picture.size
    lines = [f"Cover in up to {plural(change, 'track')} at {size}"]
    if review.preserve_original and max(picture.fact[2:4]) > review.cap:
        extension = ".jpg" if review.folder_jpeg else picture.suffix
        lines.append(f"Full-size Folder{extension} if the destination is available")
    if picture.offer is not None and picture.offer.image.provider_key == "coverartarchive":
        if review.save_back:
            lines.append("Back cover from the selected release, when available")
        if review.save_discs:
            lines.append("Disc images from the selected release, when available")
    if review.sibling_paths:
        folders = sorted({path.parent for path in review.sibling_paths})
        lines.extend(f"Same-album copy in {folder.name}" for folder in folders)
    if review.sync_plex:
        lines.append("Plex poster after the write")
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
