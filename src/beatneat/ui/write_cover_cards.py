"""The album cards of the Write a cover page (0.9.9).

One card for each album: the covers its tracks have now, the new cover, and what each track gets.
The places a cover can come from stand in the card itself (``CoverSources``), for one album at a
time; what an album's search found stays when another card opens. Choosing a cover writes nothing:
the page's Apply button plans and writes the ticked tracks.

The cards stand in the place of the results table and follow its rows. The hidden table keeps the
ticks and the selection of the shared page, so every rule of that page stays the same.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, Final, cast

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer, Signal, Slot
from PySide6.QtGui import (
    QDragEnterEvent,
    QDragMoveEvent,
    QDropEvent,
    QIcon,
    QImage,
    QKeySequence,
    QPixmap,
    QResizeEvent,
    QShortcut,
)
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.album_covers import grouped_covers
from beatneat.application.album_index import is_compilation_album
from beatneat.application.artwork_service import ArtworkDiscovery
from beatneat.application.cover_fact_reader import (
    read_front_picture as read_media_embedded_front_cover,
)
from beatneat.db.inventory_scope import normalize_path
from beatneat.domain.cover_facts import PictureFact
from beatneat.messages import display_date
from beatneat.providers.reviewer_artwork import refusal_kind
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import report_blocker, set_action_blocker
from beatneat.ui.cover_chooser import CoverChoice, CoverChooser, search_pictures
from beatneat.ui.cover_only_dialog import (
    COMPACT_COVER,
    CoverSourcePicker,
    candidate_caption,
    scaled_cover,
    see_through,
)
from beatneat.ui.cover_pictures import CoverPictures
from beatneat.ui.cover_tiles import CoverTile, show_touches
from beatneat.ui.cover_views import TABS as _SOURCES
from beatneat.ui.cover_views import large_view, picture_column, picture_scroll, thumbnail
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.image_decode import decode_image
from beatneat.ui.lastfm_cover_credit import LastFmCoverCredit
from beatneat.ui.service_task import Progress, TaskRunner, Work
from beatneat.ui.theme_restyle import restyle
from beatneat.ui.thread_lifetime import DestructionGuard, release_threads_before_destruction
from beatneat.ui.tool_model import starts_checked
from beatneat.ui.tool_run import ToolPicturePanel, ToolRow, ToolRunPage
from beatneat.ui.wrapping_row import WrappingRowLayout
from beatneat.ui.write_cover_page import (
    AuditedCover,
    ReviewedCover,
    WriteCoverTool,
    audit_text,
    current_words,
    reason_of,
    same_picture,
    size_words,
)

# A click shows this many more cards. A selection of 500 single tracks is as many albums.
CARDS_AT_ONCE: Final = 25
_TILE: Final = 110
_PICTURES: Final = 4
_TRACK_LINES: Final = 8
_REASONS: Final = 3


@dataclass(frozen=True, slots=True)
class _Picture:
    digest: str
    thumbnail: bytes


def _label(text: str = "", *, style: str = "caption") -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setProperty("typeStyle", style)
    label.setWordWrap(True)
    return label


def _button(text: str, name: str, *, kind: str = "") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(f"writeCover{name}")
    button.setProperty("actionIcon", "none")
    button.setMinimumHeight(24)
    if kind:
        button.setProperty("kind", kind)
    return button


def _plain(widget: QWidget) -> QWidget:
    widget.setObjectName("toolPageWhyActions")
    return widget


def saved_day(value: str) -> str:
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return ""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return display_date(moment.astimezone().date())


def _album_evidence(
    tracks: Sequence[AuditedCover],
) -> tuple[dict[str, Any], dict[str, bytes]]:
    """Use the tool's checked subset, which need not be a whole Library album."""
    pictures: list[PictureFact] = []
    previews: dict[str, bytes] = {}
    songs: dict[str, list[dict[str, Any]]] = {}
    missing = []
    complete = True
    for track in tracks:
        song: dict[str, Any] = {
            "path": str(track.path),
            "title": track.title,
            "kept": track.kept,
            "sha256": track.cover_digest,
        }
        if track.problem or (track.has_cover and not track.thumbnail):
            song["status"] = "unchecked"
            complete = False
            missing.append(song)
        elif track.cover_digest and track.thumbnail and track.cover_size:
            pictures.append(
                (track.cover_digest, track.fingerprint, *track.cover_size, track.cover_bytes)
            )
            songs.setdefault(track.cover_digest, []).append(song)
            previews[track.cover_digest] = track.thumbnail
        else:
            song["status"] = "no_picture"
            missing.append(song)
    head = tracks[0].track
    owner = (head.album_artist or head.artist) if head else ""
    return {
        "complete": complete,
        "compilation": is_compilation_album(owner or ""),
        "covers": grouped_covers(pictures, songs),
        "without_picture": missing,
    }, previews


class CoverSources(QWidget):
    """Where an album's new cover comes from: found online, saved, a file or a web address.

    Every read runs on a worker and can be stopped; its late answer is dropped. ``chosen``
    carries the checked cover."""

    chosen = Signal(object)
    withdrawn = Signal()

    def __init__(
        self, tool: WriteCoverTool, current: AuditedCover, tracks: Sequence[AuditedCover]
    ) -> None:
        super().__init__()
        self.setObjectName("writeCoverSources")
        self.tool = tool
        self.current = current
        self.tracks = tuple(tracks)
        self._checked: ReviewedCover | None = None
        self._exact_main = False
        self._loaded_saved = False
        self._page_reason = ""
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._done)
        self._runner.failed.connect(self._failed)
        self._runner.show_elapsed(self._elapsed)
        self._guard = DestructionGuard(self, self._release_threads)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        self.chooser = CoverChooser(self, settings=tool.settings, source_forms=True)
        self.chooser.set_album(*_album_evidence(tracks), path=current.path)
        self.chooser.settings_changed.connect(self._settings_changed)
        if tool.open_cover_settings:
            self.chooser.all_settings.connect(tool.open_cover_settings)
        if tool.cover_activity:
            self.chooser.activity.connect(tool.cover_activity)
        self.tabs = self.chooser.tabs
        self.tabs.setObjectName("writeCoverTabs")
        column.addWidget(self.chooser)
        # 0.9.9: a source this window can't use now says why in its tab; it doesn't vanish.
        self.off = _label(words.COVER_CARDS_SERVER(), style="body")
        self.off.setObjectName("writeCoverSourceOff")
        forms = self.chooser.forms
        forms.addWidget(self.off)
        self.picker = CoverSourcePicker(
            tuple(key for key, _name in _SOURCES),
            track=current.track,
            select_recommended=tool.settings.artwork_selection == "ranked",
            defer_file_reads=True,
            compact=True,
            grid=self.chooser.grid,
        )
        self.picker.set_search_enabled(tool.settings.online_lookup_enabled)
        self.picker.search_requested.connect(self._search)
        self.chooser.grid.itemClicked.connect(self._picked)
        self.chooser.grid.itemActivated.connect(self._picked)
        self.chooser.accepted_picture.connect(self._accept_picture)
        self.chooser.grid.currentRowChanged.connect(self._withdraw)
        self.chooser.changed.connect(self._impact_changed)
        for edit in (self.picker.file_edit, self.picker.url_edit):
            edit.returnPressed.connect(self.review)
            edit.textChanged.connect(self._withdraw)
        forms.addWidget(self.picker)
        self.status = _label(style="body")
        self.status.setAccessibleName(words.COVERS_WRITE_STATUS())
        forms.addWidget(self.status)
        self._running = _plain(QWidget())
        running = QHBoxLayout(self._running)
        running.setContentsMargins(0, 0, 0, 0)
        running.setSpacing(10)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setAccessibleName(words.COVERS_WRITE_STATUS())
        running.addWidget(self.progress, 1)
        self.stop = _button(words.COVER_CARDS_STOP(), "StopSearch")
        self.stop.clicked.connect(self._stop)
        running.addWidget(self.stop)
        self._running.hide()
        forms.addWidget(self._running)
        self.use = _button(words.COVER_CARDS_USE(), "Use")
        self.use.clicked.connect(self.review)
        forms.addWidget(self.use, 0, Qt.AlignmentFlag.AlignLeft)
        self.tabs.currentChanged.connect(self._show_source)
        # A saved decision or a chosen file moves the source itself: the tabs follow it.
        self.picker.source_combo.currentIndexChanged.connect(self._follow_source)
        self._start_at_a_source()

    def _settings_changed(self, changes: dict[str, Any]) -> None:
        if self._runner.busy:
            self._stop()
        # The chooser reranks or clears the results after this signal.
        self._withdraw()
        if self.tool.save_cover_settings:
            reason = self.tool.save_cover_settings(changes)
            if reason:
                self.chooser.settings = self.tool.settings
                self._error(reason)
                return
        self.tool.settings = self.chooser.settings
        self.picker.set_search_enabled(self.tool.settings.online_lookup_enabled)

    def _elapsed(self, seconds: int) -> None:
        if self._runner.busy:
            self.chooser.activity.emit(f"{self.status.text()} {seconds // 60}:{seconds % 60:02}")

    # The source -------------------------------------------------------------------------------

    def _start_at_a_source(self) -> None:
        tool = self.tool
        prefill = tool.prefill_for(self.current.group)
        if tool.server_file_only():
            self.show_source("file")
            if prefill is not None and prefill.source == "file":
                self.picker.prefill(prefill)
        elif prefill is not None:
            self.picker.prefill(prefill)
        elif not tool.stand_in and self.chooser.album_choices:
            self._show_source()
            return
        else:
            key = "discovered" if tool.settings.online_lookup_enabled else "file"
            self.picker.set_source(key)
            self.show_source(key)
        self._follow_source()
        self._show_source()

    @property
    def source(self) -> str:
        return str(self.tabs.tabData(self.tabs.currentIndex()))

    def show_source(self, key: str) -> None:
        self.chooser.show_source(key)

    @Slot()
    def _follow_source(self) -> None:
        if self.picker.source() != self.source:
            self.show_source(self.picker.source())

    @Slot()
    def _show_source(self) -> None:
        if self._runner.busy:
            self._stop()
        self._withdraw()
        self.refresh()
        key = self.source
        if self._is_off(key) or key == "album":
            self.status.clear()
            return
        self.picker.set_source(key)
        if self._runner.busy:
            return
        if key == "discovered" and not self.tool.settings.online_lookup_enabled:
            self.status.setText(words.COVERS_WRITE_OFFLINE())
        elif key == "store" and not self._loaded_saved:
            self._read_saved()
        else:
            self.status.setText("")

    def _is_off(self, key: str) -> bool:
        return key != "file" and self.tool.server_file_only()

    def _withdraw(self) -> None:
        if self._checked is not None:
            self._checked = None
            self.withdrawn.emit()

    def refresh(self, page_reason: str | None = None) -> None:
        """What the person can use now. ``page_reason``: why the page itself has to wait."""

        if page_reason is not None:
            self._page_reason = page_reason
        off = self._is_off(self.source)
        busy = self._runner.busy
        # While covers are looked for there is nothing to pick: only the progress and Stop.
        looking = busy and self._runner.phase in {"search", "saved"}
        self.off.setVisible(off)
        self.picker.setVisible(not off and not looking and self.source not in {"album", "store"})
        self.chooser.grid.setVisible(
            not off and not looking and (self.source == "album" or bool(self.chooser.choices))
        )
        self.chooser.side.setVisible(not off)
        self.chooser.grid.setEnabled(not busy and not self._page_reason)
        self.chooser.side.setEnabled(not busy and not self._page_reason)
        self.picker.setEnabled(not busy and not self._page_reason)
        self._running.setVisible(busy)
        # A click on a cover uses it. A file or an address has nothing to click.
        self.use.setVisible(not off and self.covers() is None)
        set_action_blocker(self.use, self._blocker())

    def _blocker(self) -> str:
        if self._runner.busy:
            notice = {
                "saved": words.COVERS_WRITE_WAIT_SAVED,
                "search": words.COVERS_WRITE_WAIT_SEARCH,
            }.get(self._runner.phase, words.COVERS_WRITE_WAIT_CHECK)
            return notice()
        return self._page_reason

    # Reads ------------------------------------------------------------------------------------

    def _error(self, text: str) -> None:
        self.status.setText(text)
        self.status.setProperty("tone", "danger")
        restyle(self.status)

    def _start(self, phase: str, text: str, work: Work) -> None:
        focus = self.window().focusWidget()
        inside = focus is not None and self.isAncestorOf(focus)
        self.status.setProperty("tone", "")
        restyle(self.status)
        self.status.setText(text)
        self.chooser.activity.emit(text)
        self._runner.start(phase, work)
        self.refresh()
        if inside:
            self.stop.setFocus()

    def _ended(self) -> None:
        """The controls come back, and the keyboard to where it goes on."""

        held = self.window().focusWidget() is self.stop
        self.chooser.activity.emit("")
        self.refresh()
        if not held:
            return
        covers = self.covers()
        if covers is not None and covers.count():
            covers.setFocus()
        else:
            self.tabs.setFocus()

    def covers(self) -> QListWidget | None:
        """The covers to pick from in this tab; None where one is typed or browsed for."""

        return {
            "album": self.chooser.grid,
            "discovered": self.picker.discovered_list,
            "store": self.picker.saved_list,
        }.get(self.source)

    @Slot()
    def _stop(self) -> None:
        # 0.9.8: a search can always be ended; it only reads, and its answer is dropped.
        if not self._runner.busy:
            return
        if self._runner.phase == "saved":
            self._loaded_saved = False
        self._runner.leave_read()
        self.status.setText(words.COVER_CARDS_STOPPED())
        self._ended()

    @Slot(str, str)
    def _failed(self, _phase: str, error: str) -> None:
        if _phase == "saved":
            self._loaded_saved = False
        kind = refusal_kind(error)
        if kind:
            error = words.COVER_SITE() if kind == "site" else words.COVER_BAD_PICTURE()
        self._error(error)
        self._ended()

    def leave(self) -> None:
        """The card goes away: a read that still runs settles on its own. Qt ends the program
        when a widget is deleted with a thread that runs, and the guard above only hears of its
        own deletion, not of the card's."""

        if self._runner.busy:
            self.chooser.activity.emit("")
        self._runner.leave_read()
        self.chooser.stop()

    def _release_threads(self) -> None:
        self._runner.discard()
        release_threads_before_destruction(self, workers=(self._runner.worker,), wait_ms=0)

    def _side(self) -> int:
        return max(1, round(COMPACT_COVER * self.devicePixelRatioF()))

    def _read_saved(self) -> None:
        self._loaded_saved = True
        side = self._side()

        def work(_progress: Progress) -> object:
            store = self.tool.service()._reviewed_cover_store()
            return tuple(
                (
                    CoverChoice(
                        "store",
                        cover.sha256,
                        cover.image.width,
                        cover.image.height,
                        len(cover.image.data),
                        thumbnail(cover.image.data, 800) or b"",
                    ),
                    scaled_cover(cover.image.data, side),
                    saved_day(cover.stored_at),
                )
                for cover in (() if store is None else store.recent())
            )

        self._start("saved", words.COVERS_WRITE_SAVED(), work)

    def _search(self, values: object) -> None:
        if report_blocker(self._blocker(), self.status.setText) or not isinstance(values, Mapping):
            return
        if self.source != "discovered" or self._is_off(self.source):
            return
        if not self.tool.settings.online_lookup_enabled:
            self.status.setText(words.COVERS_WRITE_OFFLINE())
            return
        path, track, side = self.current.path, self.current.track, self._side()
        stand_in = bool(values.get("representative"))
        candidate = track.candidate_id if track and values.get("candidate") else None
        labels = (
            None if candidate else {k: str(v) for k, v in values.items() if k != "representative"}
        )
        album = self.chooser.album_choices
        self._withdraw()
        self.chooser.show_results(())
        self.chooser.status.hide()

        def work(_progress: Progress) -> object:
            choices, partial = search_pictures(
                self.tool.service(), path, candidate, labels, album, representative=stand_in
            )
            return (
                choices,
                None if stand_in else labels,
                stand_in,
                partial,
                [scaled_cover(c.data, side) for c in choices],
            )

        self._start("search", words.COVERS_WRITE_SEARCHING(), work)

    def _accept_picture(self) -> None:
        if item := self.chooser.grid.currentItem():
            self._picked(item)

    @Slot(QListWidgetItem)
    def _picked(self, _item: QListWidgetItem) -> None:
        reason = self._blocker() or (
            words.COVERS_WRITE_SERVER() if self._is_off(self.source) else ""
        )
        if report_blocker(reason, self.status.setText):
            return
        if self.source == "album":
            choice = self.chooser.choice
            if not choice:
                return
            donor = next(
                (
                    t
                    for t in self.tracks
                    if str(t.path) == choice.path and t.cover_digest == choice.sha256
                ),
                None,
            )
            if donor:
                targets = set(self.chooser.target_paths())
                target = next(
                    (t for t in self.tracks if str(t.path) in targets and self.tool.takes_cover(t)),
                    self.current,
                )
                self.use_embedded(donor, target)
        elif self.source in ("store", "discovered"):
            self.review()

    def _impact_changed(self) -> None:
        """Only the checked picture may take the exceptions the person just ticked."""
        if self._checked is None or self.chooser.choice is None or self._runner.busy:
            return
        if self._checked.digest != self.chooser.choice.sha256:
            return
        paths = set(self.chooser.target_paths())
        allowed = frozenset(normalize_path(Path(p)) for p in self.chooser.kept_checks if p in paths)
        if allowed != self._checked.change_kept:
            self._checked = replace(self._checked, change_kept=allowed)
            self.chosen.emit(self._checked)

    def use_embedded(
        self, donor: AuditedCover, target: AuditedCover, *, exact_main: bool = False
    ) -> None:
        """Recheck the picture on the same worker and follow the normal preview path."""
        if self._blocker():
            return

        self.show_source("album")
        self._exact_main = exact_main
        self.withdrawn.emit()
        for i, item in enumerate(self.chooser.choices):
            if item.sha256 == donor.cover_digest:
                self.chooser.grid.setCurrentRow(i)
                break
        else:
            self._error(words.COVERS_WRITE_CHANGED())
            return

        def work(_progress: Progress) -> ReviewedCover:
            from beatneat.ui.folder_art_review import FolderPicture
            from beatneat.ui.tool_adapters_folder_art import _cover_choice

            if not donor.cover_size or not donor.cover_digest or not donor.thumbnail:
                raise ValueError(words.COVERS_WRITE_CHANGED())
            picture = FolderPicture(
                donor.path,
                "embedded",
                (donor.cover_digest, None, *donor.cover_size, donor.cover_bytes),
                donor.thumbnail,
            )
            arguments = _cover_choice(self.tool.service(), target.path, picture)
            return self.tool.review_choice(target.path, arguments, donor.path.name)

        self._start("review", words.COVERS_WRITE_VALIDATING(), work)

    @Slot()
    def review(self) -> None:
        """Check the picture as a write would and hand it to the card."""

        if report_blocker(self._blocker(), self.status.setText):
            return
        problem = self.picker.problem()
        if problem:
            self._error(problem)
            return
        arguments, label = self.picker.cover_only_arguments(), self.picker.describe()
        path = self.current.path
        choice = self.chooser.choice if self.source == "discovered" else None

        def work(_progress: Progress) -> ReviewedCover:
            if choice:
                cached = self.tool.service().remembered_artwork_discovery(path, choice.context_id)
                if not cached or choice.candidate not in cached.candidates:
                    raise ValueError(words.COVERS_WRITE_CHANGED())
            return self.tool.review_choice(path, arguments, label)

        self._start("review", words.COVERS_WRITE_VALIDATING(), work)

    def _reviewed(self, result: ReviewedCover) -> None:
        self._checked = None
        view = self.chooser
        if self.source in ("file", "url"):
            view.show_results(
                [
                    CoverChoice(
                        self.source,
                        result.digest,
                        *result.size,
                        result.byte_count,
                        result.thumbnail,
                    )
                ]
            )
            view.grid.setCurrentRow(0)
        selected = view.choice
        if selected is None:
            self._error(words.COVERS_WRITE_CHANGED())
            self._ended()
            return
        change_kept = frozenset(
            path for path, check in view.kept_checks.items() if check.isChecked()
        )
        view.show_rendition(
            replace(
                selected,
                sha256=result.digest,
                width=result.size[0],
                height=result.size[1],
                data=result.thumbnail,
                size=result.byte_count,
            ),
            change_kept=change_kept,
        )
        paths = set(view.target_paths())
        self._checked = replace(
            result,
            change_kept=frozenset(normalize_path(Path(p)) for p in view.kept_checks if p in paths),
            same_picture=frozenset(
                normalize_path(Path(song["path"]))
                for song in selected.songs
                if not self._exact_main or song["sha256"] == selected.sha256
            ),
        )
        self.status.clear()
        self._ended()
        self.chosen.emit(self._checked)

    def show_checked(self, cover: ReviewedCover) -> None:
        """A fresh audit or another album's shared choice already supplied New."""
        if self._checked is cover:
            return
        self._checked = None
        view = self.chooser
        view.grid.setCurrentRow(-1)
        source = "store"
        for field, key in (
            ("image_path", "file"),
            ("_audited_embedded_sha256", "album"),
            ("provider_key", "discovered"),
            ("image_url", "url"),
        ):
            if cover.arguments.get(field):
                source = key
                break
        view.show_rendition(
            CoverChoice(source, cover.digest, *cover.size, cover.byte_count, cover.thumbnail),
            change_kept=frozenset(
                str(t.path) for t in self.tracks if normalize_path(t.path) in cover.change_kept
            ),
        )
        self._checked = cover

    @Slot(str, object)
    def _done(self, phase: str, result: object) -> None:
        if phase == "review" and isinstance(result, ReviewedCover):
            self._reviewed(result)
            return
        grid = self.chooser.grid
        if phase == "search" and isinstance(result, tuple):
            choices, values, stand_in, partial, pictures = result
            count = len(choices)
            text = (
                words.COVERS_WRITE_NOTHING()
                if not count
                else (
                    words.COVER_CARDS_PICK_STAND_IN(n=count)
                    if stand_in
                    else words.COVER_CARDS_PICK(n=count)
                )
            )
            self.chooser.show_results(choices, partial=partial)
            discovery = ArtworkDiscovery(
                None,
                tuple(c.candidate for c in choices),
                context_id=choices[0].context_id if choices else None,
            )
            self.picker.set_discovery(discovery, values, text)
            for i, (choice, picture) in enumerate(zip(choices, pictures, strict=True)):
                item = grid.item(i)
                item.setText(candidate_caption(choice.candidate, recommended=choice.recommended))
                if picture is not None:
                    item.setIcon(QIcon(QPixmap.fromImage(picture)))
            self.status.setText(text)
        elif phase == "saved" and isinstance(result, tuple):
            self.chooser.show_results([row[0] for row in result])
            for index, (_choice, image, day) in enumerate(result):
                item = grid.item(index)
                item.setToolTip(f"{item.text()} ? {day}")
                if image is not None:
                    item.setIcon(QIcon(QPixmap.fromImage(image)))
            self.status.setText(
                words.COVER_CARDS_PICK_SAVED() if result else words.COVERS_WRITE_NO_SAVED()
            )
            if result:
                grid.setCurrentRow(0)
        self._ended()


class AlbumCard(QFrame):
    """An album's covers now and new, what its tracks get, and its sources when it is open."""

    # The person asks for the sources, for both covers in full size, or ticks a track.
    asked = Signal(str)
    compared = Signal(str)
    ticked = Signal(str, str, bool)

    def __init__(self, group: str, pictures: CoverPictures) -> None:
        super().__init__()
        self.group = group
        self.rows: tuple[ToolRow, ...] = ()
        # Why a track came back from the last Apply without its tick, by row key.
        self._told: Mapping[str, str] = {}
        self.sources: CoverSources | None = None
        self._beside: tuple[bool, bool] | None = None
        self._takes_cover = False
        self.setObjectName("toolPageWhy")
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(14, 12, 14, 12)
        self._grid.setHorizontalSpacing(24)
        self._grid.setVerticalSpacing(10)

        self._head = _plain(QWidget())
        head = QVBoxLayout(self._head)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(2)
        self.title = _label(style="bodyStrong")
        head.addWidget(self.title)
        self.who = _label()
        head.addWidget(self.who)
        self.note = _label()
        head.addWidget(self.note)

        self._covers = _plain(QWidget())
        self._covers.setFixedWidth(2 * _TILE + 30)
        covers = QGridLayout(self._covers)
        covers.setContentsMargins(0, 0, 0, 0)
        covers.setHorizontalSpacing(8)
        covers.setVerticalSpacing(4)
        covers.addWidget(_label(words.NOW(), style="label"), 0, 0)
        self.new_name = _label(words.COVERS_WRITE_NEW(), style="label")
        covers.addWidget(self.new_name, 0, 2)
        self.now = CoverTile(
            "writeCoverNow", words.COVER_CARDS_TILE_NOW(), pictures, marked=False, side=_TILE
        )
        self.new = CoverTile(
            "writeCoverNew", words.COVER_CARDS_TILE_NEW(), pictures, marked=True, side=_TILE
        )
        self.now.clicked.connect(lambda: self.compared.emit(self.group))
        self.new.clicked.connect(self._new_clicked)
        covers.addWidget(self.now, 1, 0)
        self.arrow = QLabel("\N{RIGHTWARDS ARROW}")
        self.arrow.setAccessibleName("")
        covers.addWidget(self.arrow, 1, 1)
        covers.addWidget(self.new, 1, 2)
        self.now_detail, self.new_detail = _label(), _label()
        for detail in (self.now_detail, self.new_detail):
            detail.setFixedWidth(_TILE)
        covers.addWidget(self.now_detail, 2, 0, Qt.AlignmentFlag.AlignTop)
        covers.addWidget(self.new_detail, 2, 2, Qt.AlignmentFlag.AlignTop)
        self.counts = _label(style="body")
        self.counts.setAccessibleName(words.COVERS_WRITE_SELECTED())
        covers.addWidget(self.counts, 3, 0, 1, 3)
        self.show_tracks = _button("", "ShowTracks", kind="quiet")
        self.show_tracks.setCheckable(True)
        self.show_tracks.toggled.connect(self._show_tracks)
        covers.addWidget(self.show_tracks, 4, 0, 1, 3, Qt.AlignmentFlag.AlignLeft)
        covers.setRowStretch(5, 1)

        self._side = _plain(QWidget())
        side = QVBoxLayout(self._side)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(8)
        self.hint = _label(style="body")
        side.addWidget(self.hint)
        self.choose = _button(words.COVERS_WRITE_SELECT_COVER(), "Choose")
        self.choose.clicked.connect(lambda: self.asked.emit(self.group))
        side.addWidget(self.choose, 0, Qt.AlignmentFlag.AlignLeft)
        self.lastfm_credit = LastFmCoverCredit()
        side.addWidget(self.lastfm_credit)
        side.addStretch(1)
        self._side_column = side

        self._pictures = pictures
        self._pending_icons: dict[int, _Picture] = {}
        self.main_picture: AuditedCover | None = None
        self.use_main = _button(words.COVER_USE_MAIN(), "UseMain")
        self.use_main.hide()
        pictures.ready.connect(self._track_icons)
        self.tracks = QListWidget()
        self.tracks.setIconSize(QSize(32, 32))
        self.tracks.setObjectName("writeCoverTracks")
        self.tracks.setWordWrap(True)
        see_through(self.tracks)
        self.tracks.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tracks.itemChanged.connect(self._item_changed)
        self.tracks.hide()
        self._settle = deferred_layout_timer(self, self._arrange)
        self._arrange()

    def _arrange(self) -> None:
        opened = self.sources is not None and not self.sources.isHidden()
        cover_width = 150 if opened else 2 * _TILE + 30
        gap = 10 if opened else 24
        if opened:
            # Leave the chooser 660 pixels beside the current cover and the gap.
            margins = self._grid.contentsMargins()
            room = self.width() - margins.left() - margins.right()
            beside = room >= cover_width + gap + 660
        else:
            beside = self.width() >= cover_width + 44 * self.fontMetrics().averageCharWidth()
        if (beside, opened) == self._beside:
            return
        self._beside = (beside, opened)
        grid = self._grid
        grid.setHorizontalSpacing(gap)
        self._covers.setFixedWidth(cover_width)
        self._head.setMaximumWidth(cover_width if opened and beside else 16777215)
        self._show_new()
        grid.addWidget(
            self._head, 0, 0, 1, 1 if opened and beside else 2, Qt.AlignmentFlag.AlignTop
        )
        grid.setRowStretch(1, 1)
        grid.addWidget(self._covers, 1, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        if beside and opened:
            grid.addWidget(self._side, 0, 1, 2, 1)
        elif beside:
            grid.addWidget(self._side, 1, 1)
        else:
            grid.addWidget(self._side, 2, 0, 1, 2)
        grid.addWidget(self.tracks, 3, 0, 1, 2)
        grid.addWidget(self.use_main, 4, 0, 1, 2, Qt.AlignmentFlag.AlignLeft)
        grid.setColumnStretch(0, 0)
        grid.setColumnStretch(1, 1)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._settle.start()

    def _new_clicked(self) -> None:
        (self.asked if self.new.asks else self.compared).emit(self.group)

    # What it shows ----------------------------------------------------------------------------

    def show_album(
        self,
        rows: Sequence[ToolRow],
        cover: ReviewedCover | None,
        checked: frozenset[str],
        *,
        takes_cover: bool,
        told: Mapping[str, str],
    ) -> None:
        """The album's tracks, its new cover and the ticks. ``takes_cover`` is False when no
        track can get one (unreadable files, a policy that keeps every cover). ``told``: why a
        track came back from the last Apply without its tick."""

        self._told = told
        if not takes_cover:
            self.hint.setText("\n".join(dict.fromkeys(reason_of(row) for row in rows)))
        else:
            self.hint.setText(words.COVER_CARDS_HINT() if cover is None else "")
        listed = tuple(rows)
        relist = listed != self.rows
        self.rows = listed
        first: AuditedCover = rows[0].payload
        self.title.setText(first.album)
        track = first.track
        owner = (track.album_artist or track.artist) if track is not None else None
        single = first.title if len(rows) == 1 else ""
        self.who.setText(
            " · ".join(filter(None, (owner, single, words.COVER_CARDS_TRACKS(n=len(rows)))))
        )
        note = first.scope_note
        self.note.setText(audit_text(note) if note else "")
        self.note.setVisible(bool(note))
        self._show_covers(cover, takes_cover=takes_cover)
        self.show_ticks(checked, has_cover=cover is not None)
        self.show_tracks.setText(
            words.COVER_CARDS_HIDE()
            if self.show_tracks.isChecked()
            else words.COVER_CARDS_SHOW(n=len(rows))
        )
        self.choose.setText(
            words.COVERS_WRITE_SELECT_COVER() if cover is None else words.COVER_CARDS_ANOTHER()
        )
        self._show_side(takes_cover=takes_cover)
        self.lastfm_credit.set_source(cover.lastfm_source if cover else None)
        self.setAccessibleName(
            ". ".join(filter(None, (first.album, self.who.text(), self.counts.text())))
        )
        if relist:
            self.tracks.clear()
        if self.show_tracks.isChecked():
            self.fill_tracks(checked)

    def _show_side(self, *, takes_cover: bool) -> None:
        self._takes_cover = takes_cover
        opened = self.sources is not None and not self.sources.isHidden()
        self.hint.setVisible(bool(self.hint.text()) and not opened)
        self.choose.setVisible(takes_cover and not opened)

    def _show_new(self) -> None:
        # Only one New preview. Folded cards keep their clickable comparison.
        closed = self.sources is None or self.sources.isHidden()
        for widget in (self.new, self.new_name, self.arrow):
            widget.setVisible(self._takes_cover and closed)
        self.new_detail.setVisible(self._takes_cover and closed and bool(self.new.covers))

    def _show_covers(self, cover: ReviewedCover | None, *, takes_cover: bool) -> None:
        tracks: list[AuditedCover] = [row.payload for row in self.rows]
        different = {
            track.cover_digest: _Picture(track.cover_digest, track.thumbnail)
            for track in tracks
            if track.cover_digest and track.thumbnail
        }
        self.now.show_covers(
            tuple(different.values())[:_PICTURES], current_words(tracks[0]) if tracks else ""
        )
        # A picture that can't be read has no size: its tile says so.
        lines = [size_words(max(sizes))] if (sizes := _sizes(tracks)) else []
        if len(different) > 1:
            lines.append(
                f"{words.COVER_MIXED()} · {words.COVER_CARDS_NOW_SEVERAL(n=len(different))}"
            )
        without = sum(not track.has_cover for track in tracks if not track.problem)
        if 0 < without < len(tracks):
            lines.append(words.COVER_CARDS_WITHOUT(n=without))
        self.now_detail.setText("\n".join(lines))
        self.now_detail.setVisible(bool(lines))
        self._takes_cover = takes_cover
        self.new.show_covers(
            () if cover is None else (_Picture(cover.digest, cover.thumbnail),),
            words.COVERS_WRITE_SELECT_COVER(),
            asks=cover is None,
        )
        self._show_new()
        tip = words.COVER_CARDS_TILE_ASK if cover is None else words.COVER_CARDS_TILE_NEW
        self.new.setToolTip(tip())
        self.new.setAccessibleName(tip())
        detail = ""
        if cover is not None:
            detail = size_words(cover.size)
            if cover.selected_size is not None and cover.selected_size != cover.size:
                detail = words.COVER_CARDS_SCALED(
                    size=detail, source=size_words(cover.selected_size)
                )
        self.new_detail.setText(detail)

    def show_ticks(self, checked: frozenset[str], *, has_cover: bool) -> None:
        """What the ticks come to: who gets the cover, who has it, who keeps a larger one, and why
        the last Apply gave a track back."""

        rows = self.rows
        gets = sum(row.key in checked for row in rows)
        have = sum(same_picture(row) for row in rows)
        open_rows = [row for row in rows if row.selectable and row.key not in checked]
        larger = sum(row.needs_choice for row in open_rows)
        out = sum(not row.selectable and not same_picture(row) for row in rows)
        trim = sum(row.key in checked and row.payload.trim for row in rows)
        parts = (
            (words.COVER_CARDS_GET, gets),
            (words.COVER_CARDS_HAVE, have),
            (words.COVER_CARDS_LARGER, larger),
            (words.COVER_CARDS_NOT_TICKED, len(open_rows) - larger),
            (words.COVER_CARDS_OUT, out),
            (words.COVER_CARDS_TRIM, trim),
        )
        text = " · ".join(name(n=count) for name, count in parts if count) if has_cover else ""
        back = dict.fromkeys(self._told[row.key] for row in open_rows if row.key in self._told)
        self.counts.setText("\n".join(filter(None, (text, *tuple(back)[:_REASONS]))))
        self.counts.setVisible(bool(self.counts.text()))

    # The tracks -------------------------------------------------------------------------------

    def _show_tracks(self, shown: bool) -> None:
        self.tracks.setVisible(shown)
        self.use_main.setVisible(shown and self.main_picture is not None)
        self.show_tracks.setText(
            words.COVER_CARDS_HIDE() if shown else words.COVER_CARDS_SHOW(n=len(self.rows))
        )
        if shown and not self.tracks.count():
            # The page fills in the ticks.
            self.ticked.emit(self.group, "", False)

    def fill_tracks(self, checked: frozenset[str]) -> None:
        listing = self.tracks
        blocked = listing.blockSignals(True)
        listing.setAccessibleName(words.COVER_CARDS_TRACK_LIST(album=self.title.text()))
        listing.clear()
        self._pending_icons.clear()
        counts = Counter(
            row.payload.cover_digest for row in self.rows if row.payload.cover_digest
        ).most_common()
        frequent = (
            counts[0][0]
            if len(counts) > 1
            and counts[0][1] > counts[1][1]
            and not any(row.payload.problem for row in self.rows)
            else None
        )
        self.main_picture = next(
            (
                row.payload
                for row in self.rows
                if frequent and row.payload.cover_digest == frequent and row.payload.thumbnail
            ),
            None,
        )
        self.use_main.setVisible(self.show_tracks.isChecked() and self.main_picture is not None)
        for row in self.rows:
            current: AuditedCover = row.payload
            text = f"{current.path.name} · {current_words(current)}"
            if len(counts) > 1 and current.thumbnail and current.cover_digest:
                self._pending_icons[listing.count()] = _Picture(
                    current.cover_digest, current.thumbnail
                )
                if current.cover_digest == frequent:
                    text += f" · {words.COVER_FREQUENT()}"
            explained = (
                row.needs_choice or row.starts_unchecked or not row.selectable or current.trim
            )
            if row.selectable and row.key not in checked and (back := self._told.get(row.key)):
                text += f"\n{back}"
            if explained and (why := reason_of(row)):
                text += f"\n{why}"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, row.key)
            item.setToolTip(reason_of(row))
            item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{text}. {row.cells[-1]}")
            flags = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
            if row.selectable:
                item.setFlags(flags | Qt.ItemFlag.ItemIsUserCheckable)
                ticked = row.key in checked
                item.setCheckState(Qt.CheckState.Checked if ticked else Qt.CheckState.Unchecked)
            else:
                item.setFlags(flags)
            listing.addItem(item)
        listing.blockSignals(blocked)
        self._track_icons()
        height = sum(
            max(listing.sizeHintForRow(index), 36 if len(counts) > 1 else 24)
            for index in range(min(_TRACK_LINES, listing.count()))
        )
        listing.setFixedHeight(height + 2 * listing.frameWidth() + 4)

    @Slot()
    def _track_icons(self) -> None:
        if not self._pending_icons or not self.tracks.count():
            return
        blocked = self.tracks.blockSignals(True)
        try:
            # Only queue a small group per pass, sharing the album preview worker.
            waiting = 0
            for i in tuple(self._pending_icons):
                picture = self._pending_icons[i]
                pixmap = self._pictures.pixmap(picture.digest, picture.thumbnail, 64)
                if pixmap is None:
                    waiting += 1
                    if waiting >= 32:
                        break
                else:
                    self.tracks.item(i).setIcon(QIcon(pixmap))
                    del self._pending_icons[i]
        finally:
            self.tracks.blockSignals(blocked)

    def _item_changed(self, item: QListWidgetItem) -> None:
        ticked = item.checkState() == Qt.CheckState.Checked
        self.ticked.emit(self.group, str(item.data(Qt.ItemDataRole.UserRole)), ticked)

    # The sources ------------------------------------------------------------------------------

    def open_sources(self, build: Callable[[], CoverSources]) -> CoverSources:
        if self.sources is None:
            self.sources = build()
            self._side_column.insertWidget(0, self.sources)
        self.sources.show()
        self.hint.hide()
        self.choose.hide()
        self._settle.start()
        return self.sources

    def leave(self) -> None:
        """The card is about to be deleted."""

        if self.sources is not None:
            self.sources.leave()

    def close_sources(self) -> None:
        """Keep finished results on this album and discard unfinished reads."""

        if self.sources is not None:
            if self.sources._runner.busy:
                self.sources._stop()
            self.sources.hide()
            self._settle.start()
        self._show_side(takes_cover=self._takes_cover)


class _CardList(QWidget):
    """The cards below each other. The page scrolls, so the list is as high as its cards."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPageBelow")
        self.setAccessibleName(words.COVER_CARDS_LIST())
        self._settle = deferred_layout_timer(self, self._fit)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        # The shell scrolls vertically only. The scope controls can ask for more width
        # than the viewport, but the track ticks and their reasons must stay in reach.
        if isinstance(event, QResizeEvent):
            self.setMaximumWidth(event.size().width())
        return super().eventFilter(watched, event)

    def event(self, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.Resize) and hasattr(
            self, "_settle"
        ):
            self._settle.start()
        return super().event(event)

    def _fit(self) -> None:
        layout = self.layout()
        if layout is None:
            return
        height = (
            layout.totalHeightForWidth(self.width())
            if layout.hasHeightForWidth()
            else layout.totalMinimumSize().height()
        )
        if (height := max(140, height)) != self.minimumHeight():
            self.setMinimumHeight(height)


class SongList(QListWidget):
    """Drop local song names. Only Check will open them."""

    dropped = Signal(object)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        self.dragMoveEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        urls = event.mimeData().urls()
        if urls and all(url.isLocalFile() for url in urls):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        urls = event.mimeData().urls()
        if not urls or not all(url.isLocalFile() for url in urls):
            event.ignore()
            return
        self.dropped.emit([Path(url.toLocalFile()) for url in urls])
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()


class CoverCards(ToolPicturePanel):
    """Puts the cards in the place of the page's table and connects them with its rows.

    The page sees it as the picture pane of the tool; it takes no room of its own."""

    def __init__(self, page: ToolRunPage, tool: WriteCoverTool) -> None:
        super().__init__(page)
        self.setObjectName("writeCoverPicturePanel")
        self.page = page
        self.tool = tool
        from beatneat.ui.main_window import MainWindow

        window = page.window()
        if isinstance(window, MainWindow):
            from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD

            setting = SETTINGS_BY_FIELD["reviewed_cover_min_pixels"]
            tool.open_cover_settings = lambda: window._open_documented_setting(
                setting.tab, setting.control
            )
            tool.save_cover_settings = window.settings_form.save_choices
            tool.cover_activity = window.status_label.setText
        self.cards: dict[str, AlbumCard] = {}
        self._groups: dict[str, tuple[ToolRow, ...]] = {}
        self._rows: tuple[ToolRow, ...] | None = None
        self._limit = CARDS_AT_ONCE
        self._open = ""
        self._pictures = CoverPictures(self)
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._show_full_size)
        self._runner.failed.connect(self._compare_failed)
        self._guard = DestructionGuard(self, self._release_threads)
        self._shortcuts: list[QShortcut] = []
        self._build()
        self._take_the_table()
        page.busy_changed.connect(self._update_actions)
        self._runner.busy_changed.connect(self._update_actions)

    def setVisible(self, _visible: bool) -> None:
        """The cards are the results; this pane itself is never seen."""

        super().setVisible(False)

    def _build(self) -> None:
        self.list = _CardList()
        column = QVBoxLayout(self.list)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(10)
        self._chooser = QWidget()
        choices = QVBoxLayout(self._chooser)
        choices.setContentsMargins(0, 0, 0, 0)
        line = WrappingRowLayout()
        self.choose_library = _button(words.COVER_CHOOSE_LIBRARY(), "Library")
        self.browse = _button(words.COVERS_PICKER_BROWSE(), "Browse")
        self.browse.clicked.connect(self._browse)
        if self.tool.choose_library:
            self.choose_library.clicked.connect(self.tool.choose_library)
        self.drop_hint = _label(words.COVER_DROP(), style="body")
        for widget in (self.choose_library, self.browse, self.drop_hint):
            line.addWidget(widget)
        choices.addLayout(line)
        self.song_list = SongList()
        self.song_list.setAccessibleName(words.COVER_SONGS())
        self.song_list.setUniformItemSizes(True)
        self.song_list.setFixedHeight(max(90, self.song_list.fontMetrics().height() * 5))
        self.song_list.dropped.connect(self.choose_songs)
        self.song_list.setAcceptDrops(True)
        choices.addWidget(self.song_list)
        column.addWidget(self._chooser)
        self.empty = _label(style="body")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setMinimumHeight(120)
        column.addWidget(self.empty)
        self._card_column = QVBoxLayout()
        self._card_column.setSpacing(10)
        column.addLayout(self._card_column)
        self._more = _plain(QWidget())
        more = WrappingRowLayout(self._more)
        more.setContentsMargins(0, 0, 0, 0)
        self.more = _button("", "MoreAlbums")
        self.more.clicked.connect(self._show_more)
        more.addWidget(self.more)
        self.more_words = _label()
        self.more_words.setWordWrap(False)
        more.addWidget(self.more_words)
        column.addWidget(self._more)
        # The page reads these boxes; here they stand below the covers they are written with.
        self._also = _plain(QWidget())
        also = WrappingRowLayout(self._also)
        also.setContentsMargins(0, 0, 0, 0)
        also.setSpacing(18)
        self.boxes = {
            key: box
            for key in ("folder_original", "plex", "all_albums")
            if (box := self.page.option_checkbox(key)) is not None
        }
        for box in self.boxes.values():
            also.addWidget(box)
        if (box := self.boxes.get("folder_original")) is not None:
            maximum = words.COVERS_WRITE_MAXIMUM(value=self.tool.settings.artwork_max_dimension)
            box.setToolTip(f"{box.toolTip()} {maximum}".strip())
        column.addWidget(self._also)
        column.addStretch(1)

    def _browse(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self.list, words.COVER_SONGS())
        if files:
            self.choose_songs([Path(f) for f in files])

    def choose_songs(self, paths: Sequence[Path]) -> None:
        if self.page.busy or not paths or not isinstance(self._field, QLineEdit):
            return
        self.page.set_filter_values({"path": "\n".join(str(p) for p in dict.fromkeys(paths))})

    def _songs(self) -> None:
        songs = self.tool.selected_songs(self.page.query())
        editable = isinstance(self._field, QLineEdit)
        self._chooser.setVisible(editable or bool(songs))
        self.choose_library.setVisible(editable)
        self.browse.setVisible(editable)
        self.drop_hint.setVisible(editable)
        self.song_list.clear()
        self.song_list.addItems([path.name for path in songs])
        for i, path in enumerate(songs):
            self.song_list.item(i).setToolTip(str(path))
        if isinstance(self._field, QLineEdit) and self.page._view is not None:
            # A single-line path field cannot display several songs. Keep the chooser
            # available so the person can change that selection after Check.
            if (field_box := self._field.parentWidget()) is not None:
                field_box.setVisible(len(songs) <= 1)
            whole = self.page._view.scope_row.widgets.get("whole_album")
            if whole is not None:
                if len(songs) > 1:
                    self.page.set_filter_values({"whole_album": False})
                if (parent := whole.parentWidget()) is not None:
                    parent.setVisible(len(songs) <= 1)

    def _take_the_table(self) -> None:
        page, view = self.page, self.page._view
        if view is None:
            raise RuntimeError("Write a cover needs the redesigned tool page.")
        self._field = view.scope_row.widgets.get("path")
        if isinstance(self._field, QLineEdit):
            self._field.setMaxLength(2147483647)
            self._field.textChanged.connect(self._songs)
        self._songs()
        viewport = view.shell.page_scroll.viewport()
        self.list.setMaximumWidth(viewport.width())
        viewport.installEventFilter(self.list)
        page.set_body(self.list)
        page.table.setFocusProxy(self.list)
        page.options_row.hide()
        if not view.scope_row.widgets:
            view.shell.scope.hide()
        view.shell.bar.all_button.clicked.connect(self._ticks_changed)
        for key in ("Ctrl+Return", "Ctrl+Enter"):
            shortcut = QShortcut(QKeySequence(key), page.results_splitter)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(page.apply_checked)
            self._shortcuts.append(shortcut)

    def release(self) -> None:
        """Another tool opens: the page gets its table back, and every read here ends."""

        for shortcut in self._shortcuts:
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        self._shortcuts.clear()
        for card in self.cards.values():
            card.leave()
        self._pictures.discard()
        self._runner.discard()
        page, view = self.page, self.page._view
        page.table.setFocusProxy(None)  # type: ignore[arg-type]
        if view is not None and view.shell.body is self.list:
            view.shell.bar.all_button.clicked.disconnect(self._ticks_changed)
            page.set_body(None)
        self.list.hide()
        self.list.deleteLater()

    def _release_threads(self) -> None:
        self._pictures.discard()
        self._runner.discard()
        release_threads_before_destruction(
            self, workers=(self._runner.worker, self._pictures.worker), wait_ms=0
        )

    # What it lists ----------------------------------------------------------------------------

    def show_row(self, _row: ToolRow | None) -> None:
        """The page's rows or their choices changed."""

        self.empty.setText(self.page._empty_text())
        self.empty.setVisible(not self.page.rows and self._field is None)
        self._chooser.setVisible(
            self._field is not None or (not self.page.rows and self.song_list.count() > 0)
        )
        if self.page.rows is not self._rows:
            self._rows = self.page.rows
            show_touches(self.page)
            self._group_rows()
            if any(row.selectable and self._cover(row.payload.group) is None for row in self._rows):
                # An Undo put these rows back as they were, and its check did not end. The cover
                # the person took back is no longer chosen.
                QTimer.singleShot(0, self, self._follow_choices)
        self._update_actions()

    def _follow_choices(self) -> None:
        self.page.update_review_rows(self.tool.adjust_rows(self.page.rows, self.page.query()))

    def _group_rows(self) -> None:
        groups: dict[str, list[ToolRow]] = {}
        for row in self.page.rows:
            groups.setdefault(row.payload.group, []).append(row)
        self._groups = {group: tuple(rows) for group, rows in groups.items()}
        self._show_cards()
        if self._open not in self._groups:
            self._open = ""
            if (group := self._first_open()) and self.tool.prepared_reason() is None:
                self.open_card(group)

    def _first_open(self) -> str:
        """The album to begin with: the one the person came from, else the first that has no
        cover to write yet."""

        anchor = self.tool.anchor
        takers = [group for group in self._groups if self._takes_cover(group)]
        if anchor is not None:
            for group in takers:
                if any(row.payload.path == anchor.path for row in self._groups[group]):
                    return group
        return next((group for group in takers if self._cover(group) is None), "") or next(
            iter(takers), ""
        )

    def _cover(self, group: str) -> ReviewedCover | None:
        return self.tool.cover_for(group, shared=self.page.option("all_albums"))

    def _takes_cover(self, group: str) -> bool:
        return any(
            (not row.left_out or row.payload.kept) and self.tool.takes_cover(row.payload)
            for row in self._groups[group]
        )

    def _checked(self) -> frozenset[str]:
        return frozenset(row.key for row in self.page.checked_rows())

    def _show_cards(self) -> None:
        shown = list(self._groups)[: self._limit]
        for group in [group for group in self.cards if group not in shown]:
            former = self.cards.pop(group)
            self._card_column.removeWidget(former)
            former.leave()
            former.hide()
            former.deleteLater()
        checked = self._checked()
        for place, group in enumerate(shown):
            card = self.cards.get(group)
            if card is None:
                card = self.cards[group] = AlbumCard(group, self._pictures)
                card.asked.connect(self._asked)
                card.use_main.clicked.connect(partial(self._use_main, group))
                card.compared.connect(self._full_size)
                card.ticked.connect(self._tick)
            if self._card_column.indexOf(card) != place:
                self._card_column.insertWidget(place, card)
            if card.sources is not None and card.sources.tracks != tuple(
                row.payload for row in self._groups[group]
            ):
                card.sources.leave()
                card.sources.hide()
                card.sources.deleteLater()
                card.sources = None
                if self._open == group:
                    self._open = ""
            card.show_album(
                self._groups[group],
                self._cover(group),
                checked,
                takes_cover=self._takes_cover(group),
                told={
                    row.key: why
                    for row in self._groups[group]
                    if (why := self.page.why_unticked(row.key))
                },
            )
        left = len(self._groups) - len(shown)
        self._more.setVisible(left > 0)
        self.more.setText(words.COVER_CARDS_MORE(n=min(left, CARDS_AT_ONCE)))
        self.more_words.setText(words.COVER_CARDS_NOT_SHOWN(n=left))
        self._also.setVisible(bool(self._groups))
        if (box := self.boxes.get("all_albums")) is not None:
            box.setVisible(len(self._groups) > 1)

    @Slot()
    def _show_more(self) -> None:
        first = self._limit
        self._limit += CARDS_AT_ONCE
        self._show_cards()
        self._update_actions()
        cards = list(self.cards.values())
        if first < len(cards):
            cards[first].now.setFocus()

    @Slot()
    def _ticks_changed(self) -> None:
        checked = self._checked()
        for group, card in self.cards.items():
            card.show_ticks(checked, has_cover=self._cover(group) is not None)
            if card.show_tracks.isChecked():
                card.fill_tracks(checked)

    @Slot(str, str, bool)
    def _tick(self, group: str, key: str, checked: bool) -> None:
        """A track of a card was ticked or its list opened (no key)."""

        keys = set(self._checked())
        if key:
            (keys.add if checked else keys.discard)(key)
            self.page.set_checked(tuple(keys))
        now, card = self._checked(), self.cards[group]
        card.show_ticks(now, has_cover=self._cover(group) is not None)
        if not key:
            card.fill_tracks(now)

    # Actions ----------------------------------------------------------------------------------

    def _blocker(self) -> str:
        if self.page.busy:
            return words.COVERS_WRITE_WAIT_JOB()
        return ""

    @Slot()
    def _update_actions(self) -> None:
        reason = self._blocker()
        self._chooser.setEnabled(not reason)
        prepared = self.tool.prepared_reason() or ""
        self.empty.setText(self.page._empty_text())
        for card in self.cards.values():
            set_action_blocker(card.choose, reason or prepared)
            set_action_blocker(
                card.use_main,
                reason
                or prepared
                or (words.COVERS_WRITE_SERVER() if self.tool.server_file_only() else ""),
            )
            card.tracks.setEnabled(not reason)
            if card.sources is not None:
                card.sources.refresh(reason)

    def _use_main(self, group: str) -> None:
        card = self.cards.get(group)
        if (
            card is None
            or self._blocker()
            or self.tool.server_file_only()
            or self.tool.prepared_reason()
        ):
            return
        donor = card.main_picture
        if donor is None or not self._takes_cover(group):
            return
        target = next(
            (
                row.payload
                for row in card.rows
                if row.payload.cover_digest != donor.cover_digest
                and self.tool.takes_cover(row.payload)
            ),
            None,
        )
        if target is None:
            return
        self.open_card(group)
        if card.sources is not None:
            card.sources.use_embedded(donor, target, exact_main=True)

    @Slot(str)
    def _asked(self, group: str) -> None:
        """The person asks for this album's sources: the keyboard goes there too."""

        self.open_card(group)
        if self._open == group and (sources := self.cards[group].sources) is not None:
            sources.tabs.setFocus()

    def open_card(self, group: str) -> None:
        """Show the sources in this card, and fold them away in the card that had them."""

        card = self.cards.get(group)
        if card is None:
            return
        reason = self._blocker() or self.tool.prepared_reason() or ""
        if report_blocker(reason, card.hint.setText):
            card.hint.show()
            return
        if (former := self.cards.get(self._open)) is not None and former is not card:
            former.close_sources()
        self._open = group
        current = self._head(group)
        self.page.select_key(self._groups[group][0].key)

        def build() -> CoverSources:
            sources = CoverSources(self.tool, current, [row.payload for row in self._groups[group]])
            sources.chosen.connect(lambda cover: self._assign(group, cover))
            sources.withdrawn.connect(lambda: self._withdraw(group))
            return sources

        sources = card.open_sources(build)
        if sources.chooser.settings != self.tool.settings:
            sources.chooser.settings = self.tool.settings
            sources.picker.set_search_enabled(self.tool.settings.online_lookup_enabled)
            sources.chooser.show_source("album")
            sources.chooser.show_results(sources.chooser.album_choices)
        sources.refresh(self._blocker())
        if checked := self._cover(group):
            sources.show_checked(checked)
        view = self.page._view
        if view is not None:

            def reveal() -> None:
                if self._open == group and sources.isVisible():
                    view.shell.page_scroll.ensureWidgetVisible(sources, 0, 4)

            QTimer.singleShot(0, sources, reveal)

    def _head(self, group: str) -> AuditedCover:
        """The track an album's search starts from: the one the person came from, else the first
        that can be read."""

        tracks: list[AuditedCover] = [row.payload for row in self._groups[group]]
        anchor = self.tool.anchor
        return next(
            (track for track in tracks if anchor is not None and track.path == anchor.path),
            next((track for track in tracks if self.tool.takes_cover(track)), tracks[0]),
        )

    def _withdraw(self, group: str) -> None:
        if self.page.adapter is self.tool and self._open == group and not self.page.busy:
            self.tool.withdraw(group, shared=self.page.option("all_albums"))
            self._follow_choices()

    def _assign(self, group: str, cover: ReviewedCover) -> None:
        """The checked picture becomes the album's new cover. Nothing is written yet."""

        page, tool = self.page, self.tool
        card = self.cards.get(group)
        if page.adapter is not tool or card is None or self._open != group:
            return
        reason = self._blocker() or tool.prepared_reason()
        if reason:
            if card.sources is not None:
                card.sources.status.setText(
                    words.COVERS_WRITE_NOT_APPLIED(name=self._head(group).path.name, reason=reason)
                )
            return
        shared = page.option("all_albums")
        previous = self._cover(group)
        exceptions_only = (
            previous is not None
            and previous.digest == cover.digest
            and previous.change_kept != cover.change_kept
        )
        checked = {
            row.key
            for row in page.checked_rows()
            if exceptions_only or (not shared and row.payload.group != group)
        }
        tool.assign(group, cover, shared=shared)
        rows = tool.adjust_rows(page.rows, page.query())
        checked.update(
            row.key
            for row in rows
            if (shared or row.payload.group == group)
            and row.selectable
            and starts_checked(row)
            and (not exceptions_only or row.key in cover.change_kept)
        )
        checked.intersection_update(row.key for row in rows if row.selectable)
        page.update_review_rows(rows)
        page.set_checked(tuple(checked))
        page.select_key(self._groups[group][0].key)
        self._show_cards()

    # Both covers in full size -----------------------------------------------------------------

    @Slot(str)
    def _full_size(self, group: str) -> None:
        card = self.cards.get(group)
        if card is None or self._runner.busy or group not in self._groups:
            return
        cover = self._cover(group)
        paths = list(
            {
                row.payload.cover_digest: row.payload.path
                for row in reversed(self._groups[group])
                if row.payload.cover_digest
            }.values()
        )[::-1][:_PICTURES]
        tool = self.tool

        def work(_progress: Progress) -> object:
            now = [
                decode_image(front.data)
                for path in paths
                if (front := read_media_embedded_front_cover(path)) is not None
            ]
            data = None if cover is None else tool.full_picture(cover)
            # 0.8.65: decoded without the interpreter lock in Qt's image locks (ui/image_decode).
            new = [] if data is None else [decode_image(data)]
            return group, now, new, cover.lastfm_source if cover else None

        self._runner.start("compare", work)

    @Slot(str, str)
    def _compare_failed(self, _phase: str, error: str) -> None:
        self.page._set_message(error, "danger")

    @Slot(str, object)
    def _show_full_size(self, _phase: str, result: object) -> None:
        group, now, new, credit_source = cast(
            "tuple[str, list[QImage], list[QImage], str | None]", result
        )
        if group not in self._groups:
            return
        window = self.list.window()
        dialog = large_view(self.list, words.COVERS_WRITE_FULL_TITLE(), "writeCoverFullSize")
        columns = QHBoxLayout(dialog)
        for caption, images in ((words.NOW(), now), (words.COVERS_WRITE_NEW(), new)):
            column = QVBoxLayout()
            column.addWidget(QLabel(caption))
            name = words.COVERS_WRITE_FULL_IMAGE(label=caption)
            scroll = picture_scroll(dialog, picture_column(images, name), name)
            column.addWidget(scroll)
            if images is new and credit_source is not None:
                credit = LastFmCoverCredit()
                column.addWidget(credit)
                credit.set_source(credit_source)
            columns.addLayout(column, 1)
        dialog.resize(min(1100, window.width()), min(680, window.height()))
        dialog.open()


def _sizes(tracks: Sequence[AuditedCover]) -> set[tuple[int, int]]:
    return {track.cover_size for track in tracks if track.cover_size is not None}


__all__ = ["CARDS_AT_ONCE", "AlbumCard", "CoverCards", "CoverSources"]
