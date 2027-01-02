"""Load the selected song's actual album and keep its view separate from proposals."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout
from sqlalchemy import select

from beatneat.application.album_index import read_album_index
from beatneat.automation.review_album_covers import save_album_choice, songs_by_path
from beatneat.automation.standing_decision_contract import MAX_STANDING_BATCH
from beatneat.db.models import InventoryRecordModel
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.ui import messages_review as words
from beatneat.ui import review_messages as shared
from beatneat.ui.action_availability import report_blocker
from beatneat.ui.cover_chooser import _read_album
from beatneat.ui.cover_views import scaled_cover
from beatneat.ui.page_parts import show_part
from beatneat.ui.review_album_covers import AlbumCoverView
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.wrapping_row import WrappingRowLayout

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.domain.identification import ReviewQueueItem
    from beatneat.ui.main_window import MainWindow

# Milliseconds of reading an album's covers after which the activity strip says so.
READING_SAID_AFTER: Final = 700


class ReviewAlbumController(QObject):
    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self.window = window
        self.service: AutomationService | None = None
        self.view: AlbumCoverView | None = None
        self.active = False
        self.item: ReviewQueueItem | None = None
        self.keys: tuple[str, ...] = ()
        self.index = 0
        self._activity_revision: int | None = None
        self._previous = ""
        self._reader = TaskRunner(window, asked=False)
        self._reader.succeeded.connect(self._loaded)
        self._reader.failed.connect(self._failed)
        self._save = TaskRunner(window)
        self._save.succeeded.connect(self._saved)
        self._save.failed.connect(self._failed)
        self._delay = QTimer(self)
        self._delay.setSingleShot(True)
        self._delay.setInterval(120)
        self._delay.timeout.connect(self._check)
        # A read of some milliseconds says nothing: its words took the place of the line before
        # ("Finished · Wrote 1 track", with Undo) each time the next song was selected.
        self._reading = QTimer(self)
        self._reading.setSingleShot(True)
        self._reading.setInterval(READING_SAID_AFTER)
        self._reading.timeout.connect(lambda: self._activity(shared.CHOOSER_CHECKING()))
        self.strip = QFrame()
        self.strip.setObjectName("reviewAlbumCoverStrip")
        layout = QVBoxLayout(self.strip)
        layout.setContentsMargins(10, 5, 10, 8)
        layout.setSpacing(4)
        row = QHBoxLayout()
        layout.addLayout(row)
        row.setSpacing(6)
        self.count = QLabel()
        self.count.setWordWrap(True)
        row.addWidget(self.count, 1)
        self.link = QPushButton(words.ALBUM_SEE())
        self.link.setAccessibleName(words.ALBUM_SEE())
        self.link.setProperty("kind", "quiet")
        self.link.setProperty("actionIcon", "none")
        self.link.setMinimumHeight(30)
        self.link.clicked.connect(self.open)
        row.addWidget(self.link)
        pictures = WrappingRowLayout()
        pictures.setSpacing(16)
        layout.addLayout(pictures)
        self._thumbnails: list[tuple[QFrame, QLabel, QLabel]] = []
        for _ in range(3):
            pair = QFrame()
            fields = QHBoxLayout(pair)
            fields.setContentsMargins(0, 0, 0, 0)
            fields.setSpacing(6)
            image = QLabel()
            image.setFixedSize(36, 36)
            image.setAlignment(Qt.AlignmentFlag.AlignCenter)
            number = QLabel()
            number.setObjectName("reviewCoverSongCount")
            fields.addWidget(image)
            fields.addWidget(number)
            pictures.addWidget(pair)
            self._thumbnails.append((pair, image, number))
        self.strip.hide()

    def _activity(self, text: str) -> None:
        self._reading.stop()
        if not text and self._activity_revision is None:
            return
        label = self.window.status_label
        if text:
            if label.revision != self._activity_revision:
                self._previous = label.text()
            label.setText(text)
            self._activity_revision = label.revision
        else:
            if label.revision == self._activity_revision:
                label.setText(self._previous)
            self._activity_revision = None

    def select(self, item: ReviewQueueItem | None) -> None:
        self._delay.stop()
        self._reader.discard()
        self.strip.hide()
        self.keys = ()
        self.item = item
        if self.active:
            self.back()
        if not self._save.busy:
            self._activity("")
        if item and item.current_album:
            self._delay.start()

    def _check(self) -> None:
        item = self.item
        if item is None or self.active or not self.window.review_workspace.isVisible():
            return
        if self.service is None:
            self.service = self.window._create_ui_automation_service()
        service = self.service
        rows = self.window.review_page.review_model.rows
        items = self.window.review_queue_controller.queue_rows_for_cohorts()

        def check(progress: Progress) -> object:
            index = read_album_index(service.session_factory)
            by_id = index.record_map()
            key = by_id.get(item.inventory_record_id)
            if not key:
                return None
            if index.by_key[key].tracks > MAX_STANDING_BATCH:
                return {"key": key, "tracks": index.by_key[key].tracks, "covers": []}, (key,), []
            album, pictures = _read_album(service, key, progress)
            song = songs_by_path(album).get(item.path)
            if song is None or song["record_id"] != item.inventory_record_id:
                return None
            keys = dict.fromkeys(
                by_id[items[i].inventory_record_id]
                for i in rows
                if items and i < len(items) and items[i].inventory_record_id in by_id
            )
            keys[key] = None
            icons = [
                scaled_cover(pictures[g["sha256"]], 72) if g["sha256"] in pictures else None
                for g in album["covers"][:3]
            ]
            return album, tuple(keys), icons

        self._reading.start()

        def start() -> None:
            self._reader.start("song", check)

        self._reader.replace_when_idle(start)

    def _loaded(self, phase: str, result: Any) -> None:
        self._activity("")
        if not result:
            return
        if phase == "song":
            album, self.keys, icons = result
            if self.item is None or self.window.review_selection.review_path != Path(
                self.item.path
            ):
                return
            self.index = self.keys.index(album["key"])
            count = len(album["covers"])
            self.count.setText(words.ALBUM_DIFFERENT(n=count) if count > 1 else words.ALBUM_WHICH())
            for i, (pair, label, number) in enumerate(self._thumbnails):
                label.clear()
                number.clear()
                icon = icons[i] if i < len(icons) else None
                show_part(pair, icon is not None)
                if icon is not None:
                    number.setText(words.ALBUM_SONGS(n=len(album["covers"][i]["songs"])))
                    label.setPixmap(
                        QPixmap.fromImage(icon).scaled(
                            label.size(),
                            Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.SmoothTransformation,
                        )
                    )
            show_part(self.strip, album["tracks"] > 1)
        elif self.view and self.active:
            album, pictures, tracks, year = result
            if album["key"] != self.keys[self.index]:
                return
            self.view.display(album, pictures, tracks=tracks, year=year)

    def open(self) -> None:
        if report_blocker(words.ALBUM_SAVING() if self._save.busy else "", self._activity):
            return
        if (
            not self.keys
            or self.item is None
            or self.service is None
            or self.window.review_selection.review_path != Path(self.item.path)
        ):
            self.window.status_label.setText(words.ALBUM_CHANGED())
            return
        workspace = self.window.review_workspace
        if self.view is None:
            service = self.service
            view = AlbumCoverView(
                workspace, service=lambda: service, settings=self.window._user_settings
            )
            self.view = view
            view.back.clicked.connect(self.back)
            view.navigate.connect(self.move)
            view.decide.connect(self._decide)
            view.chooser.activity.connect(self._activity)
            view.chooser.settings_changed.connect(self._settings)
            view.chooser.all_settings.connect(self.window._open_cover_facts_settings)
            workspace.add_album_page(view)
        self.active = True
        workspace.album_open = True
        workspace._show_rail()
        workspace.queue_toggle_button.hide()
        self.view.chooser.settings = self.window._user_settings
        show_part(self.view, True)
        self.move(0)
        self.view.back.setFocus()

    def move(self, step: int) -> None:
        view = self.view
        service = self.service
        if not view or not service or self._save.busy:
            return
        if not 0 <= self.index + step < len(self.keys):
            self.back()
            return
        self.index += step
        key = self.keys[self.index]
        view.clear_album()
        view.position.setText(words.ALBUM_POSITION(index=self.index + 1, total=len(self.keys)))
        view.previous.setEnabled(self.index > 0)
        view.next.setEnabled(self.index + 1 < len(self.keys))
        self._reading.start()

        def load(progress: Progress) -> object:
            entry = read_album_index(service.session_factory).by_key[key]
            if entry.tracks > MAX_STANDING_BATCH:
                return {"key": key, "album": entry.title, "tracks": entry.tracks}, {}, {}, None
            album, pictures = _read_album(service, key, progress)
            record = InventoryRecordModel
            ids = [s["record_id"] for s in songs_by_path(album).values()]
            with service.session_factory() as session:
                tracks = {
                    r.id: r.track_number
                    for r in session.execute(
                        select(record.id, record.track_number).where(record.id.in_(ids))
                    )
                }
            return (
                album,
                pictures,
                tracks,
                entry.year_min if entry.year_min == entry.year_max else None,
            )

        def start() -> None:
            self._reader.start("album", load)

        self._reader.replace_when_idle(start)

    def back(self) -> None:
        if not self.view or not self.active:
            self.window.status_label.setText(words.ALBUM_CHANGED())
            return
        self.active = False
        self._reader.discard()
        self.view.clear_album()
        self.view.hide()
        workspace = self.window.review_workspace
        workspace.album_open = False
        show_part(workspace.queue_toggle_button, True)
        workspace._show_rail()
        workspace.apply_split()
        if workspace.isVisible():
            self.window.review_page.review_table.setFocus()
        if self.item:
            self._delay.start()

    def _settings(self, changes: dict[str, Any]) -> None:
        if self.view:
            try:
                self.window.settings_form.save_setting_changes(changes)
            except (WriterLeaseUnavailableError, ValueError):
                self.view.note.setText(words.ALBUM_RETRY())
            self.view.chooser.settings = self.window._user_settings

    def _decide(self, keep: bool) -> None:
        view = self.view
        service = self.service
        if not self.active or not view or not service or self._save.busy or not view.album:
            return
        chooser = view.chooser
        targets = view._keep_paths if keep else chooser.target_paths()
        included = (
            ()
            if keep
            else tuple(p for p, check in chooser.kept_checks.items() if check.isChecked())
        )
        choice = None if keep else chooser.choice
        if not targets or (not keep and not choice):
            return
        snapshot = view._selection()
        blocker = self.window.reviewer_decisions_controller.review_decision_blocker(
            tuple(map(Path, targets)), ask=True
        )
        if blocker or snapshot != view._selection() or not self.active:
            view.note.setText(blocker or words.ALBUM_CHANGED())
            return
        album, path = view.album, view.search_path
        note = words.ALBUM_KEPT_NOTE() if keep else words.ALBUM_NOTE()
        view.setEnabled(False)
        self._activity(words.ALBUM_SAVING())

        def save(_: Progress) -> None:
            if service.derived_writes_gate is None or not service.derived_writes_gate():
                raise ValueError("Writer changed")
            save_album_choice(
                service, album, choice, targets, included, search_path=path, note=note
            )

        self._save.start("save", save)

    def _failed(self, phase: str, _error: str) -> None:
        self._activity("")
        if phase == "save" and not (self.active and self.view and self.view.isVisible()):
            # The next song's background check can clear its own progress line only.
            self.window.status_label.setText(words.ALBUM_RETRY())
        if phase != "song" and self.view:
            self.view.setEnabled(True)
            self.view.note.setText(words.ALBUM_RETRY() if phase == "save" else words.ALBUM_FAILED())

    def _saved(self, _phase: str, _result: object) -> None:
        self._activity("")
        if self.view:
            self.view.setEnabled(True)
        self.back()
        self.window.reviewer_decisions_controller.on_review_decision_recorded(words.ALBUM_SAVED())
        self.window.status_label.setText(words.ALBUM_SAVED())

    def shutdown(self) -> None:
        self._delay.stop()
        self._reader.leave_read()
        if self.view:
            self.view.chooser.stop()
        self._save.close(wait_ms=0)
