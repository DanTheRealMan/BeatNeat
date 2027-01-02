"""A read-only album cover chooser. Only the host can decide, preview or write."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from PySide6.QtCore import QRect, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import (
    QCloseEvent,
    QColor,
    QImage,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QResizeEvent,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscovery,
    recommended_artwork_candidate,
)
from beatneat.application.cover_fact_reader import facts_from_picture, read_front_picture
from beatneat.application.provider_runtime import create_artwork_discovery_service
from beatneat.config import UserSettings
from beatneat.domain.cover_facts import matching_hashes
from beatneat.messages import display_number
from beatneat.providers.reviewer_artwork import ReviewerImageChoice, read_reviewer_image_file
from beatneat.ui import review_messages as w
from beatneat.ui.action_icons import action_icon
from beatneat.ui.cover_pictures import CoverPictures
from beatneat.ui.cover_views import (
    TABS,
    cover_size,
    dimensions,
    large_view,
    thumbnail,
)
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.lastfm_cover_credit import LastFmCoverCredit
from beatneat.ui.page_parts import show_part
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.thread_lifetime import DestructionGuard, release_threads_before_destruction

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService


@dataclass(frozen=True, slots=True)
class CoverChoice:
    """A display candidate. A thumbnail digest never authorizes writing an original."""

    source: str
    sha256: str
    width: int = 0
    height: int = 0
    size: int = 0
    data: bytes = field(default=b"", repr=False)
    songs: tuple[Mapping[str, Any], ...] = ()
    path: str = ""
    candidate: ArtworkCandidate | None = None
    context_id: str = ""
    recommended: bool = False
    same: bool = False

    @property
    def caption(self) -> str:
        if self.candidate:
            return self.candidate.image.provider_name
        if self.source == "album":
            return w.CHOOSER_FROM()
        return dict(TABS)[self.source]()

    def measure(self) -> str:
        return dimensions(self.width, self.height) if self.width else w.LIBRARY_NO_COVER()


def looks_enlarged(image: QImage) -> bool:
    """A display-only hint for repeated pixels in a large, seemingly enlarged raster."""
    if image.width() < 400 or image.height() < 400:
        return False
    # A nearest-neighbour enlargement repeats the same pattern of edges on many scan lines.
    edges = [0, 0]
    for y in range(16, image.height(), max(1, image.height() // 12)):
        previous = image.pixel(0, y)
        for x in range(1, min(161, image.width())):
            pixel = image.pixel(x, y)
            if previous != pixel:
                edges[x % 2] += 1
            previous = pixel
    return max(edges) > 50 and min(edges) * 12 < max(edges)


def _picture(
    source: str,
    data: bytes,
    *,
    path: str = "",
    candidate: ArtworkCandidate | None = None,
    context_id: str = "",
    recommended: bool = False,
    hashes: Sequence[str] = (),
) -> CoverChoice:
    facts = facts_from_picture(data, "")
    if not facts.covered or not facts.sha256:
        raise ValueError(w.CHOOSER_FAILED())
    fp = facts.fingerprint
    return CoverChoice(
        source,
        facts.sha256,
        facts.width or 0,
        facts.height or 0,
        len(data),
        thumbnail(data, 800) or b"",
        path=path,
        candidate=candidate,
        context_id=context_id,
        recommended=recommended,
        same=fp is not None and any(matching_hashes(fp, item) for item in hashes),
    )


def _read_album(
    service: AutomationService, key: str, progress: Progress
) -> tuple[dict[str, Any], dict[str, bytes]]:
    album = service.album_covers(key=key)
    images = {}
    covers = album["covers"]
    for i, row in enumerate(covers):
        progress(i, len(covers), w.CHOOSER_CHECKING())
        try:
            front = read_front_picture(row["source_path"])
            if front is not None and hashlib.sha256(front.data).hexdigest() == row["sha256"]:
                preview = thumbnail(front.data, 800)
                if preview:
                    images[row["sha256"]] = preview
        except (OSError, ValueError):
            continue
    if len(images) != len(covers):
        album["complete"] = False
    return album, images


def search_pictures(
    service: AutomationService,
    path: Path,
    candidate_id: str | None,
    values: dict[str, str] | None,
    album: tuple[CoverChoice, ...],
    *,
    representative: bool = False,
) -> tuple[list[CoverChoice], bool]:
    document = (
        service.discover_representative_artwork(path, reviewer_values=values or {})
        if representative
        else service.discover_artwork(path, candidate_id, reviewer_values=values)
    )
    context = str(document.get("context_id") or candidate_id or "")
    discovery = service.remembered_artwork_discovery(path, context)
    if discovery is None:
        raise ValueError(w.CHOOSER_FAILED())
    recommended = recommended_artwork_candidate(discovery.candidates)
    hashes = [
        fp for item in album if item.data and (fp := facts_from_picture(item.data, "").fingerprint)
    ]
    choices: list[CoverChoice] = []
    partial = document.get("status") == "incomplete"
    for candidate in discovery.candidates:
        if candidate.thumbnail is None:
            partial = True
            continue
        choices.append(
            _picture(
                "discovered",
                candidate.thumbnail.data,
                candidate=candidate,
                context_id=context,
                recommended=candidate is recommended or (representative and not choices),
                hashes=hashes,
            )
        )
    return choices, partial


def _address(service: AutomationService, url: str) -> CoverChoice:
    image = ReviewerImageChoice.for_url(url).cover_image()
    candidate = ArtworkCandidate(image, None)
    discovery = ArtworkDiscovery(None, (candidate,), context_id=url)
    settings = service._settings()
    if not settings.online_lookup_enabled:
        raise ValueError(w.COVERS_WRITE_OFFLINE())
    client = create_artwork_discovery_service(service.session_factory, settings)
    result = client.fetch_full_resolution(discovery, candidate)
    return _picture("url", result.data, path=url, candidate=candidate)


class _Tiles(QStyledItemDelegate):
    """Paint only visible cells. Native list items keep keyboard and screen reader navigation."""

    def __init__(self, owner: CoverChooser) -> None:
        super().__init__(owner)
        self.owner = owner

    def sizeHint(self, option: QStyleOptionViewItem, index: Any) -> QSize:
        return self.owner.grid.gridSize()

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: Any) -> None:
        owner = self.owner
        if index.row() >= len(owner.choices):
            return
        choice = owner.choices[index.row()]
        colors = theme_tokens(owner)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        rect = option.rect.adjusted(0, 0, -10, -10)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(colors["accent" if selected else "line"]), 1))
        painter.setBrush(QColor(colors["accent_bg" if selected else "surface"]))
        painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 10, 10)
        side = owner.tile
        x, y = rect.x() + 11, rect.y() + 11
        pic = owner.pixmap(choice, side)
        if pic and not pic.isNull():
            target = pic.size().scaled(side, side, Qt.AspectRatioMode.KeepAspectRatio)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawPixmap(
                QRect(
                    x + (side - target.width()) // 2,
                    y + (side - target.height()) // 2,
                    target.width(),
                    target.height(),
                ),
                pic,
            )
        if selected:
            painter.setBrush(QColor(colors["accent"]))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(QRect(x + side - 26, y + 6, 20, 20), 6, 6)
            painter.setPen(QPen(QColor(colors["accent_ink"]), 2))
            painter.drawLine(x + side - 21, y + 16, x + side - 17, y + 19)
            painter.drawLine(x + side - 17, y + 19, x + side - 11, y + 12)
        y += side + 7
        first, second = owner.captions(choice)
        font = option.font
        for line, bold in ((first, True), (second, False)):
            font.setPixelSize(13 if bold else 12)
            font.setBold(bold)
            painter.setFont(font)
            painter.setPen(QColor(colors["text" if bold else "text2"]))
            painter.drawText(
                x, y + 14, painter.fontMetrics().elidedText(line, Qt.TextElideMode.ElideRight, side)
            )
            y += 18
        if owner.tile == 130 and choice.songs:
            names = ", ".join(str(s.get("title") or Path(s["path"]).stem) for s in choice.songs)
            painter.drawText(QRect(x, y, side, 34), Qt.TextFlag.TextWordWrap, names)
            y += 34
        font.setBold(True)
        painter.setFont(font)
        y += 5
        for tag in owner.tags(choice):
            width = min(side, painter.fontMetrics().horizontalAdvance(tag) + 18)
            if x + width > rect.right() - 6:
                break
            painter.setBrush(Qt.BrushStyle.NoBrush)
            kept = any(song.get("kept") for song in choice.songs)
            painter.setPen(QColor(colors["accent" if kept else "line_strong"]))
            chip = QRect(x, y, width, 20)
            painter.drawRoundedRect(chip, 10, 10)
            painter.setPen(QColor(colors["accent" if kept else "text2"]))
            painter.drawText(
                chip,
                Qt.AlignmentFlag.AlignCenter,
                painter.fontMetrics().elidedText(tag, Qt.TextElideMode.ElideRight, width - 6),
            )
            x += width + 5
        painter.restore()


def _label(text: str = "") -> QLabel:
    result = QLabel(text)
    result.setTextFormat(Qt.TextFormat.PlainText)
    result.setWordWrap(True)
    result.setMinimumWidth(0)
    return result


class CoverChooser(QWidget):
    """The host supplies a service factory and settings. Selection is ephemeral."""

    changed = Signal()
    accepted_picture = Signal()
    activity = Signal(str)
    settings_changed = Signal(dict)
    all_settings = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        service: Callable[[], AutomationService] | None = None,
        settings: UserSettings | None = None,
        source_forms: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("coverChooser")
        self.setAccessibleName(w.CHOOSER_CHOOSER())
        self.service = service
        self._source_forms = source_forms
        self.settings = settings or UserSettings()
        self._album: dict[str, Any] = {}
        self._album_choices: tuple[CoverChoice, ...] = ()
        self._results: dict[str, tuple[CoverChoice, ...]] = {}
        self._partial: set[str] = set()
        self._generation = 0
        self._active: int | None = None
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._done)
        self._runner.failed.connect(self._failed)
        self._pictures = CoverPictures(self)
        self._pictures.ready.connect(self._draw)
        self._runner.progress.connect(self._progress)
        self._runner.show_elapsed(self._elapsed)
        self._guard = DestructionGuard(self, self._release)
        self.choices: tuple[CoverChoice, ...] = ()
        self.choice: CoverChoice | None = None
        self.kept_checks: dict[str, QCheckBox] = {}
        self._target: tuple[str, ...] = ()
        self._already = 0
        self._candidate_id: str | None = None
        self._path: Path | None = None
        self.comparison: QDialog | None = None
        self.tile = 150
        # On an album card the translated source names need the width above
        # both the search results and the preview.
        card = QVBoxLayout(self) if source_forms else None
        row = QHBoxLayout() if card is not None else QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        panel = QFrame()
        panel.setObjectName("coverPanel")
        row.addWidget(panel, 1)
        column = QVBoxLayout(panel)
        column.setSpacing(0)
        column.setContentsMargins(5, 1, 5, 10)
        header = QHBoxLayout()
        header.setSpacing(0)
        self.tabs = QTabBar()
        self.tabs.setAccessibleName(w.COVERS_PICKER_SOURCE())
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setMinimumWidth(0)
        self.tabs.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._tabs = (("album", w.CHOOSER_ALBUM), *TABS)
        for key, label in self._tabs:
            self.tabs.setTabData(self.tabs.addTab(label()), key)
        header.addWidget(self.tabs, 1)
        self.more = QPushButton(w.CHOOSER_MORE())
        extra = QMenu(self.more)
        for key, label in TABS[-2:]:
            extra.addAction(label()).triggered.connect(
                lambda checked=False, k=key: self.show_source(k)
            )
        self.more.setMenu(extra)
        header.addWidget(self.more)
        self.options = QPushButton(w.SETTINGS())
        self.options.setAccessibleName(w.CHOOSER_SETTINGS())
        self.options.setToolTip(w.CHOOSER_SETTINGS())
        self.options.clicked.connect(self.open_settings)
        header.addWidget(self.options)
        if card is not None:
            card.setContentsMargins(0, 0, 0, 0)
            card.setSpacing(0)
            card.addLayout(header)
            card.addLayout(row, 1)
        else:
            column.addLayout(header)
        self.forms = QVBoxLayout()
        column.addLayout(self.forms)
        controls = QHBoxLayout()
        self.input = QLineEdit()
        self.input.textEdited.connect(self._edited)
        self.input.returnPressed.connect(self._request)
        controls.addWidget(self.input)
        self.browse = QPushButton(w.COVERS_PICKER_BROWSE())
        self.browse.clicked.connect(self._browse)
        controls.addWidget(self.browse)
        self.action = QPushButton()
        self.action.clicked.connect(self._request)
        controls.addWidget(self.action)
        self.status = _label()
        self.status.setAccessibleName(w.CHOOSER_CHOOSER())
        controls.addWidget(self.status, 1)
        self.cancel = QPushButton(w.CHOOSER_STOP())
        self.cancel.clicked.connect(self.stop)
        controls.addWidget(self.cancel)
        column.addLayout(controls)
        self.grid = QListWidget()
        self.grid.setObjectName("artworkThumbnailList")
        self.grid.setAccessibleName(w.CHOOSER_CHOOSER())
        self.grid.setViewMode(QListWidget.ViewMode.IconMode)
        self.grid.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.grid.setMovement(QListWidget.Movement.Static)
        self.grid.setUniformItemSizes(True)
        self.grid.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.grid.setItemDelegate(_Tiles(self))
        self.grid.currentRowChanged.connect(self._selected)
        self.grid.itemDoubleClicked.connect(self._compare)
        column.addWidget(self.grid, 1)
        self._credit = LastFmCoverCredit()
        column.addWidget(self._credit)
        self.side = QScrollArea()
        self.side.setObjectName("coverPreview")
        self.side.setWidgetResizable(True)
        self.side.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.side.setAccessibleName(w.COVERS_WRITE_NEW())
        row.addWidget(self.side)
        body = QWidget()
        self.side.setWidget(body)
        right = QVBoxLayout(body)
        right.setContentsMargins(14, 12, 14, 12)
        right.setSpacing(7)
        right.addWidget(_label(w.COVERS_WRITE_NEW()))
        self.preview = _label()
        self.preview.setAccessibleName(w.COVERS_WRITE_NEW())
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        right.addWidget(self.preview, 0, Qt.AlignmentFlag.AlignLeft)
        self.measure = _label()
        self.measure.setObjectName("coverMeasure")
        right.addWidget(self.measure)
        self.origin = _label()
        self.origin.setObjectName("coverOrigin")
        right.addWidget(self.origin)
        self.compare = QPushButton(w.CHOOSER_COMPARE())
        self.compare.clicked.connect(self._compare)
        right.addWidget(self.compare, 0, Qt.AlignmentFlag.AlignLeft)
        line = QFrame()
        line.setObjectName("coverDivider")
        line.setFixedHeight(1)
        line.setFrameShape(QFrame.Shape.HLine)
        right.addWidget(line)
        self.summary = _label()
        self.summary.setObjectName("coverImpact")
        right.addWidget(self.summary)
        self._checks = QVBoxLayout()
        right.addLayout(self._checks)
        self.extra = QVBoxLayout()
        right.addLayout(self.extra)
        right.addStretch()
        self.tabs.currentChanged.connect(self._switch)
        self._arrange()
        self._switch()

    def _arrange(self) -> None:
        narrow = self.width() < (820 if self._source_forms else 900)
        if self._source_forms:
            self.setMinimumHeight(368 if narrow else 450)
        self.tile = 130 if narrow else 150
        self.grid.setGridSize(QSize(self.tile + 32, self.tile + (136 if narrow else 102)))
        self.side.setFixedWidth((214 if self._source_forms else 226) if narrow else 266)
        side = (100 if narrow else 176) if self._source_forms else (140 if narrow else 236)
        self.preview.setFixedSize(side, side)
        self.options.setText("" if narrow else w.SETTINGS())
        self.options.setFixedWidth(
            34
            if narrow
            else min(150, self.options.fontMetrics().horizontalAdvance(w.SETTINGS()) + 38)
        )
        needed = sum(
            self.tabs.fontMetrics().horizontalAdvance(self.tabs.tabText(i)) + 20 for i in range(5)
        )
        preview = 0 if self._source_forms else self.side.width()
        compact = self.width() < 790 or needed > self.width() - preview - self.options.width() - 36
        with QSignalBlocker(self.tabs):
            for i in (3, 4):
                self.tabs.setTabVisible(i, not compact or i == self.tabs.currentIndex())
        show_part(self.more, compact)
        self._draw()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._arrange()

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        self.apply_theme()

    def apply_theme(self) -> None:
        c = theme_tokens(self)
        for button, key in ((self.options, "settings"), (self.compare, "search")):
            button.setIcon(action_icon(key, size=15, color=QColor(c["accent"])))
            button.setIconSize(QSize(15, 15))
        self.setStyleSheet(f"""
        QFrame#coverPanel,QScrollArea#coverPreview {{
            background:{c["surface"]};border:1px solid {c["line"]}; border-radius:10px; }}
        QScrollArea#coverPreview QWidget, QFrame#coverPanel QWidget {{background:transparent;}}
        QTabBar::tab {{font-size:13px;color:{c["text2"]};background:transparent;
            padding:0 {5 if self._source_forms else 9}px;
            height:40px;border:none;border-bottom:1px solid {c["line"]};font-weight:600;}}
        QTabBar::tab:selected {{color:{c["accent"]};border-bottom:2px solid {c["accent"]};}}
        QListWidget#artworkThumbnailList {{
            border:none;padding:12px 0 0 9px;background:transparent;}}
        QFrame#coverPanel,QScrollArea#coverPreview QLabel,QScrollArea#coverPreview QCheckBox {{
            font-size:13px;}}
        QLabel#coverMeasure {{font-weight:600;}}
        QFrame#coverDivider {{border:none;background:{c["line"]};}}
        QScrollArea#coverPreview QPushButton {{font-weight:600;}}
        QLabel#coverImpact {{padding-top:4px;}}
        QLabel#coverOrigin {{font-size:12px;color:{c["text2"]};}}
        QPushButton {{color:{c["accent"]};border:none; padding:0 5px;min-height:28px;}}
        QPushButton:focus,QPushButton:hover {{border:1px solid {c["accent"]};}}
        """)

    @property
    def source(self) -> str:
        return str(self.tabs.tabData(self.tabs.currentIndex()))

    def show_source(self, key: str) -> None:
        for i, (name, _) in enumerate(self._tabs):
            if name == key:
                self.tabs.setTabVisible(i, True)
                self.tabs.setCurrentIndex(i)
                return
        raise ValueError(key)

    def load_album(
        self, key: str, *, path: Path | None = None, candidate_id: str | None = None
    ) -> None:
        self.set_album({}, {}, path=path, candidate_id=candidate_id)
        if self.service:
            factory = self.service
            self._run("album", lambda progress: _read_album(factory(), key, progress))

    def set_album(
        self,
        album: dict[str, Any],
        pictures: Mapping[str, bytes],
        *,
        path: Path | None = None,
        candidate_id: str | None = None,
    ) -> None:
        self.stop()
        self._album = album.copy()
        self._candidate_id = candidate_id
        self._album_choices = tuple(
            CoverChoice(
                "album",
                r["sha256"],
                r["width"],
                r["height"],
                r["bytes"],
                pictures.get(r["sha256"], b""),
                tuple(r["songs"]),
                r.get("source_path", ""),
            )
            for r in album.get("covers", ())
        )
        if any(not c.data for c in self._album_choices):
            self._album["complete"] = False
        self._results = {"album": self._album_choices}
        self._partial = set() if self._album.get("complete") else {"album"}
        self._path = path or next((Path(s["path"]) for s in self._songs()), None)
        with QSignalBlocker(self.tabs):
            self.tabs.setCurrentIndex(0)
        self._switch()

    def _songs(self) -> list[Mapping[str, Any]]:
        return [s for c in self._album_choices for s in c.songs] + list(
            self._album.get("without_picture", ())
        )

    def _switch(self) -> None:
        self.stop()
        self.input.clear()
        key = self.source
        self.input.setAccessibleName(self.tabs.tabText(self.tabs.currentIndex()))
        self.action.setText(
            w.COVERS_PICKER_SEARCH() if key == "discovered" else w.CHOOSER_PREVIEW()
        )
        self._display()
        if not self._source_forms and key == "store" and key not in self._results:
            self._request()

    @property
    def album_choices(self) -> tuple[CoverChoice, ...]:
        return self._album_choices

    def show_results(self, items: Sequence[CoverChoice], *, partial: bool = False) -> None:
        """Install results from a host's source form in the same grid and comparison."""
        self._partial.discard(self.source)
        if partial:
            self._partial.add(self.source)
        self._results[self.source] = tuple(items)
        self._display()

    def _display(self) -> None:
        key = self.source
        self.choices = self._results.get(key, ())
        if self.comparison:
            self.comparison.close()
        self._credit.set_candidates(tuple(c.candidate for c in self.choices if c.candidate))
        with QSignalBlocker(self.tabs):
            for i, (name, label) in enumerate(self._tabs):
                count = len(self._results.get(name, ()))
                self.tabs.setTabText(i, label() + ("  " + display_number(count) if count else ""))
        initial = -1
        with QSignalBlocker(self.grid):
            self.grid.clear()
            for i, c in enumerate(self.choices):
                lines = (*self.captions(c), *self.tags(c))
                item = QListWidgetItem("\n".join(lines))
                if c.source == "store":
                    item.setData(Qt.ItemDataRole.UserRole, c.sha256)
                item.setToolTip("\n".join(lines))
                self.grid.addItem(item)
                if self._recommended(c):
                    initial = i
            self.grid.setCurrentRow(initial)
        self._selected(initial)
        message = ""
        if key in self._partial:
            message = w.CHOOSER_PARTIAL()
        elif key in self._results and not self.choices:
            message = w.CHOOSER_NONE() if key == "album" else w.CHOOSER_EMPTY()
        self._status(message)
        self._arrange()

    def _common(self, c: CoverChoice) -> bool:
        return (
            c.source == "album"
            and bool(self._album.get("complete"))
            and self._album_choices[0] is c
            and (len(self._album_choices) == 1 or len(c.songs) > len(self._album_choices[1].songs))
        )

    def _recommended(self, c: CoverChoice) -> bool:
        if self._album.get("compilation", True) or self.settings.artwork_selection != "ranked":
            return False
        return bool(c.data and (self._common(c) or c.recommended))

    def captions(self, c: CoverChoice) -> tuple[str, str]:
        if c.source == "album":
            detail = c.measure() if self.tile == 130 else f"{c.measure()} · {cover_size(c.size)}"
            return w.CHOOSER_ON(n=len(c.songs)), detail
        return c.measure(), f"{cover_size(c.size)} · {c.caption}"

    def tags(self, c: CoverChoice) -> list[str]:
        tags = []
        if self._common(c):
            tags.append(w.CHOOSER_COMMON())
        if any(song.get("kept") for song in c.songs):
            tags.append(w.CHOOSER_KEPT())
        if 0 < min(c.width, c.height) < self.settings.albums_small_cover_min_pixels:
            tags.append(w.CHOOSER_SMALL())
        if c.same:
            tags.append(w.CHOOSER_SAME())
        if c.candidate and c.candidate.non_original:
            tags.append(w.CHOOSER_EDITION())
        if c.data:
            picture = self.pixmap(c, 256)
            if picture and looks_enlarged(picture.toImage()):
                tags.append(w.CHOOSER_ENLARGED())
        return tags

    def pixmap(self, c: CoverChoice, side: int) -> QPixmap | None:
        if not c.data:
            return None
        return self._pictures.pixmap(
            c.sha256, c.data, max(512, round(side * self.devicePixelRatioF()))
        )

    def _selected(self, row: int) -> None:
        self.show_rendition(
            self.choices[row] if 0 <= row < len(self.choices) and self.choices[row].data else None
        )

    def show_rendition(
        self, picture: CoverChoice | None, *, change_kept: frozenset[str] = frozenset()
    ) -> None:
        """Show a checked preview or grid selection, rebuilding the affected song list."""
        self.choice = picture
        if self.comparison:
            self.comparison.close()
        for check in self.kept_checks.values():
            self._checks.removeWidget(check)
            check.hide()
            check.deleteLater()
        self.kept_checks.clear()
        selected = self.choice
        self._already = 0
        self._target = ()
        if selected:
            same = {song["path"] for song in selected.songs}
            self._already = len(same)
            targets = []
            for song in self._songs():
                path = song["path"]
                if path in same:
                    continue
                if song.get("sha256") == selected.sha256:
                    self._already += 1
                    continue
                if song.get("status", "picture") not in ("picture", "no_picture"):
                    continue
                if song.get("kept", True) or song.get("reviewed"):
                    if not song.get("kept"):
                        continue
                    check = QCheckBox(w.CHOOSER_CHANGE(title=song.get("title") or Path(path).stem))
                    title = check.text()
                    check.setAccessibleName(title)
                    check.setToolTip(title)
                    lines = [""]
                    for word in title.split():
                        combined = (lines[-1] + " " + word).strip()
                        if lines[-1] and check.fontMetrics().horizontalAdvance(combined) > 145:
                            lines.append(word)
                        else:
                            lines[-1] = combined
                    check.setText("\n".join(lines).replace("&", "&&"))
                    check.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                    check.setMinimumHeight(26)
                    check.setChecked(path in change_kept)
                    check.toggled.connect(self._summary)
                    self.kept_checks[path] = check
                    self._checks.addWidget(check)
                else:
                    targets.append(path)
            self._target = tuple(targets)
        self._draw()
        self._summary()

    def target_paths(self) -> tuple[str, ...]:
        return self._target + tuple(
            path for path, check in self.kept_checks.items() if check.isChecked()
        )

    def _summary(self) -> None:
        kept = sum(not check.isChecked() for check in self.kept_checks.values())
        lines = []
        if self.choice:
            lines.append("→  " + w.CHOOSER_GETS(n=len(self.target_paths())))
            if self._already:
                lines.append("✓  " + w.CHOOSER_HAVE(n=self._already))
            if kept:
                lines.append(w.CHOOSER_STAYS(n=kept))
        self.summary.setText("\n".join(lines))
        self.summary.setMinimumHeight(21 * len(lines))
        self.changed.emit()

    def _draw(self) -> None:
        self.grid.viewport().update()
        self.preview.clear()
        c = self.choice
        self.measure.setText(c.measure() if c else w.CHOOSER_CHOOSER())
        self.origin.setText(f"{cover_size(c.size)} · {c.caption}" if c else "")
        self.compare.setEnabled(bool(c and self._album_choices))
        if c:
            picture = self.pixmap(c, self.preview.width())
            if picture:
                self._fit(self.preview, picture)

    @staticmethod
    def _fit(label: QLabel, picture: QPixmap) -> None:
        ratio = label.devicePixelRatioF()
        pix = picture.scaled(
            label.size() * ratio,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        pix.setDevicePixelRatio(ratio)
        label.setPixmap(pix)

    def _edited(self) -> None:
        self.stop()
        self._results.pop(self.source, None)
        self._display()

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            w.COVERS_PICKER_CHOOSE_IMAGE(),
            "",
            w.COVERS_PICKER_FILE_TYPES() + " (*.jpg *.jpeg *.png)",
        )
        if path:
            self.input.setText(path)
            self._request()

    def _request(self) -> None:
        key = self.source
        value = self.input.text().strip()
        factory = self.service
        if key == "file":
            self._run(
                key,
                lambda _: (
                    [
                        _picture(
                            "file", read_reviewer_image_file(Path(value)).image.data, path=value
                        )
                    ],
                    False,
                ),
            )
        elif not factory:
            self._status(w.CHOOSER_FAILED())
        elif key == "store":

            def saved(_: Progress) -> object:
                store = factory()._reviewed_cover_store()
                return (
                    [_picture("store", item.image.data) for item in store.recent()] if store else []
                ), False

            self._run(key, saved)
        elif not self.settings.online_lookup_enabled:
            self._status(w.COVERS_WRITE_OFFLINE())
        elif key == "url":
            self._run(key, lambda _: ([_address(factory(), value)], False))
        elif key == "discovered" and self._path:
            path, candidate_id, album = self._path, self._candidate_id, self._album_choices
            values = (
                None
                if candidate_id
                else {
                    k: str(self._album[k]) for k in ("album", "album_artist") if self._album.get(k)
                }
            )
            self._run(key, lambda _: search_pictures(factory(), path, candidate_id, values, album))
        else:
            self._status(w.CHOOSER_FAILED())

    def _status(self, text: str) -> None:
        busy = self._active is not None
        manual = not self._source_forms and self.source in ("url", "file")
        self.status.setText(text)
        show_part(self.status, bool(text))
        show_part(self.input, manual)
        show_part(self.browse, manual and self.source == "file")
        show_part(self.cancel, busy)
        show_part(
            self.action,
            not self._source_forms and not busy and self.source in ("discovered", "file", "url"),
        )
        if not self._source_forms:
            self.activity.emit(text if busy else "")

    def begin_search(self) -> int:
        self.stop()
        self._results.pop(self.source, None)
        self._partial.discard(self.source)
        self._display()
        self._active = self._generation
        self._status(
            w.COVERS_WRITE_SEARCHING() if self.source == "discovered" else w.CHOOSER_CHECKING()
        )
        return self._generation

    def _run(self, key: str, work: Callable[[Progress], object]) -> None:
        token = self.begin_search()

        def start() -> None:
            if token == self._active:
                self._runner.start(key, work)

        self._runner.replace_when_idle(start)

    def stop(self) -> None:
        self._generation += 1
        self._active = None
        self._runner.discard()
        self._status("")

    def finish_search(
        self,
        token: int,
        items: Sequence[CoverChoice],
        *,
        failed: bool = False,
        partial: bool = False,
    ) -> None:
        if token != self._active:
            return
        self._active = None
        if failed:
            self._status(w.CHOOSER_FAILED())
            return
        self.show_results(items, partial=partial)

    def _done(self, key: str, result: object) -> None:
        if key == "album":
            document, images = cast(tuple[dict[str, Any], dict[str, bytes]], result)
            self.set_album(document, images, path=self._path, candidate_id=self._candidate_id)
        else:
            choices, partial = cast(tuple[list[CoverChoice], bool], result)
            self.finish_search(self._generation, choices, partial=partial)

    def _failed(self, key: str, message: str) -> None:
        self.finish_search(self._generation, [], failed=True)

    def _elapsed(self, seconds: int) -> None:
        if self._active is not None:
            self.activity.emit(f"{self.status.text()} {seconds // 60}:{seconds % 60:02}")

    def _progress(self, phase: str, done: int, total: int, text: str) -> None:
        if self._active is not None:
            self._status(f"{text} {display_number(done)}/{display_number(total)}")

    def _release(self) -> None:
        self._runner.discard()
        self._pictures.discard()
        release_threads_before_destruction(
            self, workers=(self._runner.worker, self._pictures.worker), wait_ms=0
        )

    def closeEvent(self, event: QCloseEvent) -> None:
        self.stop()
        super().closeEvent(event)

    def _compare(self) -> None:
        if not self.choice or not self._album_choices:
            return
        if self.comparison:
            self.comparison.close()
        dialog = large_view(self, w.CHOOSER_COMPARISON(), "compareAlbumCovers")
        _style_dialog(dialog)
        self.comparison = dialog
        dialog.finished.connect(self._closed)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(28, 22, 28, 22)
        layout.setSpacing(16)
        header = QHBoxLayout()
        header.addWidget(_heading(w.CHOOSER_COMPARISON()), 1)
        hint = _label(w.CHOOSER_SPACE())
        hint.setWordWrap(False)
        header.addWidget(hint)
        layout.addLayout(header)
        pair = QHBoxLayout()
        pair.setSpacing(24)
        layout.addLayout(pair)
        side = 360 if self.window().width() >= 1200 else 280
        cards = []
        current = self._album_choices[0]
        for c, title in (
            (current, w.NOW()),
            (self.choice, self.tabs.tabText(self.tabs.currentIndex())),
        ):
            card = QWidget()
            cards.append(card)
            box = QVBoxLayout(card)
            box.addWidget(_label(title))
            label = _label()
            label.setAccessibleName(title)
            label.setFixedSize(side, side)
            box.addWidget(label)

            def draw(item: CoverChoice = c, target: QLabel = label) -> None:
                pic = self.pixmap(item, side)
                if pic:
                    self._fit(target, pic)

            draw()
            self._pictures.ready.connect(draw)
            dialog.finished.connect(
                lambda _code, callback=draw: self._pictures.ready.disconnect(callback)
            )
            box.addWidget(_label(c.measure()))
            box.addWidget(_label(f"{cover_size(c.size)} · {c.caption}"))
            box.addWidget(_label(" · ".join(self.tags(c))))
            pair.addWidget(card)
        shortcut = QShortcut(QKeySequence(Qt.Key.Key_Space), dialog)

        def flip() -> None:
            # Fix the dialog size so the images alternate in the same place.
            dialog.setFixedSize(dialog.size())
            first = cards[0].isHidden()
            show_part(cards[0], first)
            show_part(cards[1], not first)

        shortcut.activated.connect(flip)
        footer = QHBoxLayout()
        footer.addStretch()
        close = QPushButton(w.CLOSE())
        close.clicked.connect(dialog.reject)
        footer.addWidget(close)
        choose = QPushButton(w.CHOOSER_CHOOSE())
        choose.setObjectName("coverAccept")

        def choose_visible() -> None:
            if cards[1].isHidden():
                self.show_source("album")
                self.grid.setCurrentRow(0)
            dialog.accept()
            self.accepted_picture.emit()

        choose.clicked.connect(choose_visible)
        footer.addWidget(choose)
        layout.addLayout(footer)
        dialog.open()

    def _closed(self) -> None:
        self.comparison = None

    def open_settings(self) -> None:
        dialog = CoverSettings(self, self.settings)
        dialog.changed.connect(self._settings_changed)
        dialog.all_settings.connect(self.all_settings)
        dialog.open()

    def _settings_changed(self, changes: dict[str, Any]) -> None:
        if changes:
            self.settings = self.settings.model_copy(update=changes)
            self.settings_changed.emit(changes)
            self._results.pop("discovered", None)
            self._switch()


def _heading(text: str, *, small: bool = False) -> QLabel:
    label = _label(text)
    label.setObjectName("coverSection" if small else "coverHeading")
    return label


def _style_dialog(dialog: QDialog) -> None:
    # The native dialog has not been polished yet. Use the visible page's palette.
    c = theme_tokens(dialog.parentWidget() or dialog)
    dialog.setStyleSheet(f"""
        QDialog {{background:{c["bg"]};}}
        QDialog QLabel,QDialog QWidget {{background:transparent;color:{c["text"]};}}
        QDialog QFrame#coverGroup {{background:{c["surface"]};
            border:1px solid {c["line"]};border-radius:10px;}}
        QLabel#coverHeading {{font-size:23px;font-weight:600;}}
        QLabel#coverSection {{font-size:17px;font-weight:600;}}
        QPushButton {{min-height:34px;padding:0 12px;border:1px solid {c["line_strong"]};
            border-radius:8px;}}
        QPushButton#coverAccept {{background:{c["accent"]};color:{c["accent_ink"]};
            font-weight:600;border:none;}}
        QPushButton:focus {{border:2px solid {c["accent"]};}}
        QDialog QComboBox,QDialog QSpinBox {{background:{c["raised"]};}}
    """)


class CoverSettings(QDialog):
    """Only change existing preferences. Persistence belongs to the host."""

    changed = Signal(dict)
    all_settings = Signal()

    def __init__(self, parent: QWidget, settings: UserSettings) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(w.CHOOSER_SETTINGS())
        _style_dialog(self)
        self.setMinimumWidth(640)
        self._settings = settings
        self._values: dict[str, Callable[[], Any]] = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 20)
        outer.setSpacing(12)
        outer.addWidget(_heading(w.CHOOSER_SETTINGS()))
        outer.addWidget(_label(w.CHOOSER_SHARED()))

        def group(title: str) -> QGridLayout:
            frame = QFrame()
            frame.setObjectName("coverGroup")
            grid = QGridLayout(frame)
            grid.setContentsMargins(16, 14, 16, 12)
            grid.addWidget(_heading(title, small=True), 0, 0, 1, 3)
            outer.addWidget(frame)
            return grid

        sources = group(w.CHOOSER_WHERE())
        for i, (name, key, active) in enumerate(
            (
                ("Cover Art Archive", "", True),
                ("Apple", "", True),
                ("Deezer", "deezer_enabled", False),
                ("Discogs", "discogs_search_enabled", False),
                ("Wikimedia Commons", "representative_cover_kinds", False),
            )
        ):
            check = QCheckBox(name)
            check.setMinimumHeight(28)
            check.setEnabled(bool(key))
            if key == "representative_cover_kinds":
                original = settings.representative_cover_kinds
                check.setChecked("keyword_image" in original)

                def kinds(box: QCheckBox = check, original: list[str] = original) -> list[str]:
                    if box.isChecked():
                        return (
                            original
                            if "keyword_image" in original
                            else [*original, "keyword_image"]
                        )
                    return [kind for kind in original if kind != "keyword_image"]

                self._values[key] = kinds
            else:
                check.setChecked(bool(getattr(settings, key, active)))
                if key:
                    self._values[key] = check.isChecked
            sources.addWidget(check, 1 + i // 3, i % 3)
        fields = group(w.CHOOSER_HOW())
        fields.setVerticalSpacing(10)

        def add(key: str, label: str, tip: str, options: dict[str, str] | None = None) -> None:
            row = fields.rowCount()
            fields.addWidget(_label(label + ("\n" + tip if tip else "")), row, 0, 1, 2)
            field_widget: QWidget
            if options:
                combo = QComboBox()
                for value, text in options.items():
                    combo.addItem(text, value)
                combo.setCurrentIndex(combo.findData(getattr(settings, key)))
                self._values[key] = combo.currentData
                field_widget = combo
            else:
                spin = QSpinBox()
                spin.setRange(0 if key == "reviewed_cover_min_pixels" else 50, 3000)
                spin.setSuffix(" px")
                spin.setValue(getattr(settings, key))
                self._values[key] = spin.value
                field_widget = spin
            field_widget.setObjectName(key)
            field_widget.setAccessibleName(label)
            field_widget.setMinimumSize(170, 32)
            fields.addWidget(field_widget, row, 2)

        add(
            "artwork_selection",
            w.CHOOSER_BEST(),
            w.CHOOSER_RANK(),
            {
                "ranked": w.CHOOSER_ENABLED(),
                "manual": w.CHOOSER_DISABLED(),
                "high_confidence": w.CHOOSER_CONFIDENT(),
            },
        )
        add("reviewed_cover_min_pixels", w.CHOOSER_MINIMUM(), w.CHOOSER_SIDE())
        add("albums_small_cover_min_pixels", w.CHOOSER_BELOW(), w.CHOOSER_LABEL())
        add(
            "mixed_covers_ties",
            w.CHOOSER_TIES(),
            "",
            {"ask": w.CHOOSER_ASK(), "leave": w.CHOOSER_LEAVE()},
        )
        add(
            "mixed_covers_compilations",
            w.CHOOSER_COMPILATIONS(),
            "",
            {"leave": w.CHOOSER_LEAVE(), "include": w.CHOOSER_INCLUDE()},
        )
        footer = QHBoxLayout()
        more = QPushButton(w.CHOOSER_ALL())
        more.clicked.connect(self.accept)
        more.clicked.connect(self.all_settings)
        footer.addWidget(more)
        footer.addStretch()
        close = QPushButton(w.CLOSE())
        close.setObjectName("coverAccept")
        close.clicked.connect(self.accept)
        footer.addWidget(close)
        outer.addLayout(footer)
        self.accepted.connect(self._emit)

    def _emit(self) -> None:
        self.changed.emit(
            {k: read() for k, read in self._values.items() if read() != getattr(self._settings, k)}
        )
