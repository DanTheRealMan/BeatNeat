"""Shared cover-source picker, image captions and write confirmations."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from html import escape
from pathlib import Path, PureWindowsPath
from typing import Any

from PySide6.QtCore import QSize, Qt, Signal, Slot
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscovery,
    recommended_artwork_candidate,
)
from beatneat.application.show_poster_evidence import (
    commons_poster_page_permitted,
    poster_license_link_permitted,
)
from beatneat.domain.representative_cover import (
    KIND_LABELS,
    SHOW_POSTER_KIND,
    representative_kind_of,
)
from beatneat.providers.reviewer_artwork import ReviewerArtworkError, read_reviewer_image_file
from beatneat.ui.image_decode import decode_image
from beatneat.ui.lastfm_cover_credit import LastFmCoverCredit, credit_links, preview_source
from beatneat.ui.write_confirmation import ChangeRow, ConfirmationCredit, WriteConfirmationSpec

_SHA256 = re.compile(r"[0-9a-fA-F]{64}")

_THUMBNAIL_SIZE = 120


# (key, label shown in the source list, accessible description)
COVER_SOURCES: tuple[tuple[str, str, str], ...] = (
    ("keep_current", "Keep the current cover", "Keep the cover the file has now"),
    ("file", "Image file", "A JPEG or PNG file on this PC or a network share"),
    ("url", "Image URL", "An HTTPS image on Cover Art Archive, Apple, Deezer or Discogs"),
    ("store", "Saved cover", "Choose a previously reviewed picture"),
    ("discovered", "Images discovered for this track", "Covers a search of this track offered"),
)
_SOURCE_LABELS = {key: label for key, label, _description in COVER_SOURCES}


@dataclass(frozen=True, slots=True)
class CoverOnlyTrack:
    """The track a cover-only write is for, as the Library or Review shows it."""

    path: Path
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    album_artist: str | None = None
    date: str | None = None
    # The Review candidate a discovery may search by (Review), with a short label.
    candidate_id: str | None = None
    candidate_label: str | None = None


@dataclass(frozen=True, slots=True)
class CoverPrefill:
    """A cover to start from: the Review gallery's selection or the track's cover decision."""

    source: str
    image_path: str | None = None
    image_url: str | None = None
    sha256: str | None = None
    description: str = ""
    decision_id: str | None = None
    representative_kind: str | None = None
    allow_small: bool = False


def _picture_words(preview: Mapping[str, Any]) -> str:
    """Describe the image that will be embedded."""

    kind = str(preview.get("content_type") or "").rpartition("/")[2].upper() or "image"
    width = preview.get("embedded_width", preview.get("selected_width"))
    height = preview.get("embedded_height", preview.get("selected_height"))
    if width and height:
        return f"{width} \u00d7 {height} {kind}"
    return kind


def _cover_size_notice(preview: Mapping[str, Any]) -> str:
    selected = (preview.get("selected_width"), preview.get("selected_height"))
    embedded = (preview.get("embedded_width"), preview.get("embedded_height"))
    if all(selected) and all(embedded) and selected != embedded:
        return (
            f"Selected cover: {selected[0]} \u00d7 {selected[1]} px. "
            f"Embedded cover: {embedded[0]} \u00d7 {embedded[1]} px after the size cap."
        )
    return ""


def _larger_cover_notices(preview: Mapping[str, Any], *, replacing: bool) -> list[str]:
    key = "replacing_larger_covers" if replacing else "skipped_covers"
    action = "Replace the larger cover" if replacing else "Keep the larger cover"
    proposed = _picture_words(preview)
    return [
        f"{action} in {entry['path']} ({entry['width']} \u00d7 {entry['height']} px, "
        f"proposed {proposed})."
        for entry in preview.get(key) or ()
        if entry.get("reason") == "larger_existing"
    ]


def _trim_notice(preview: Mapping[str, Any]) -> str:
    paths = preview.get("source_trim_paths") or ()
    if paths:
        return (
            "Trim the incomplete final MP3 frame before writing the cover. Undo restores "
            "both changes.\n" + "\n".join(str(path) for path in paths)
        )
    return ""


def _poster_confirmation_credit(value: object) -> ConfirmationCredit | None:
    if not isinstance(value, Mapping) or not isinstance(
        attribution := value.get("attribution"), str
    ):
        return None
    source, name, url = value.get("source"), value.get("license_name"), value.get("license_url")
    links = []
    if isinstance(name, str) and isinstance(url, str) and poster_license_link_permitted(url):
        links.append((name, url))
    if isinstance(source, str) and commons_poster_page_permitted(source):
        links.append(("Wikimedia Commons source page", source))
    notice = (
        "Keep this credit with any copy you share."
        if value.get("attribution_required") is True
        else ""
    )
    return ConfirmationCredit(attribution, tuple(links), notice)


def cover_backup_note(total: int, retained: int) -> str:
    """Describe Undo for a single cover or a batch with different backup promises."""

    if retained == total:
        return "Each cover write has its own Undo in Activity."
    if not retained:
        return "The old pictures are not kept. These cover writes cannot be undone."
    return (
        f"Undo can restore {retained:,} of {total:,} tracks. "
        "The other original pictures are not kept."
    )


def unreadable_cover_notices(preview: Mapping[str, Any]) -> tuple[str, ...]:
    """Explain skipped tracks even when their entire album was excluded."""
    return tuple(
        f"Skipped {entry['path']} · {entry['message']}"
        for entry in preview.get("skipped_covers") or ()
        if entry.get("reason") == "unreadable"
    )


def cover_write_spec(preview: Mapping[str, Any]) -> WriteConfirmationSpec:
    """Write a cover's one structured confirmation, from its preview (the files it binds)."""

    paths = [str(path) for path in preview.get("cohort_paths") or ()]
    count = len(paths)
    title = f"Write a cover to {count:,} track{'' if count == 1 else 's'}"
    after = _picture_words(preview)
    source = str(preview.get("source") or "")
    existing = int(preview.get("existing_artwork_count") or 0)
    rows = tuple(
        ChangeRow(
            PureWindowsPath(path).name,
            "Cover",
            (
                ("none" if existing == 0 else "its current front cover")
                if path == source
                else "its current front cover"
            ),
            after,
            tooltip=f"{path}: front cover → {after}",
        )
        for path in paths
    ) + tuple(
        ChangeRow(
            PureWindowsPath(str(image["path"])).name,
            "Album image",
            "No file",
            f"{image.get('width')} \u00d7 {image.get('height')} px",
            tooltip=str(image["path"]),
        )
        for image in preview.get("companion_images") or ()
    )
    problems = _larger_cover_notices(preview, replacing=True)
    problems.extend(unreadable_cover_notices(preview))
    if trim := _trim_notice(preview):
        problems.append(trim)
    small = preview.get("cover_below_preferred_size")
    if isinstance(small, Mapping):
        problems.append(
            f"The cover is {small.get('width')} \u00d7 {small.get('height')} px, under the "
            f"preferred {small.get('preferred_minimum')} px: no larger cover was offered, so it "
            "is written and marked for a later upgrade."
        )
    capacity = preview.get("recovery_capacity")
    if isinstance(capacity, Mapping) and capacity.get("warning"):
        problems.append(f"Backup space: {capacity.get('warning')}")
    summary = (
        f"The front cover is written into {count:,} file{'' if count == 1 else 's'}. Each file "
        "is backed up and verified first."
    )
    if size_notice := _cover_size_notice(preview):
        summary += f" {size_notice}"
    if preview.get("representative"):
        summary += (
            " The cover is a stand-in for an original that was not found, and is marked so a "
            "later check can look for one."
        )
    album = " · ".join(
        str(value) for value in (preview.get("cohort_album"), preview.get("cohort_artist")) if value
    )
    scope = (
        "This file only"
        if preview.get("scope") == "exact"
        else f"This album's files: {album}"
        if album
        else "This album's files"
    )
    credit = _poster_confirmation_credit(preview.get("show_poster_credit"))
    if lastfm_source := preview_source(preview):
        credit = ConfirmationCredit("", credit_links(lastfm_source))
    return WriteConfirmationSpec(
        title=title,
        summary=summary,
        rows=rows,
        steps=(
            "Check each file is exactly as it was in the preview.",
            "Back up each file and verify the copy.",
            "Write the cover into a copy of the file and verify it.",
            "Put the verified copy in place.",
            "Record the write in Activity.",
        ),
        confirm_label=title,
        problems=tuple(problems),
        unchanged=("tags", "complete audio frames", "file names", "folders"),
        reversibility=(
            "Undo this write here, or Undo in Activity, restores every file from its verified "
            "backup. A file that changed since the preview is refused, not written."
            if preview.get("backup_retained", True)
            else cover_backup_note(count, 0)
        ),
        scope=scope,
        credit=credit,
    )


def cover_undo_spec(operations: int) -> WriteConfirmationSpec:
    """Undo a cover write: the one structured confirmation, like every Undo."""

    noun = f"{operations:,} file{'' if operations == 1 else 's'}"
    return WriteConfirmationSpec(
        title=f"Undo the cover write ({noun})",
        summary=(f"The {noun} this cover write changed are restored from their verified backups."),
        rows=(ChangeRow("", "Files", f"{noun} with the new cover", "restored from backups"),),
        steps=(
            "Check each file is still as the write left it.",
            "Restore each file from its verified backup and verify it.",
            "Record the Undo in Activity.",
        ),
        confirm_label="Undo the cover write",
        unchanged=("every other file", "tags written before the cover"),
        reversibility="A restored file can be written again with Write a cover.",
    )


def scaled_pixmap(data: bytes, size: int, device_pixel_ratio: float) -> QPixmap | None:
    """Decode ``data`` and scale it to ``size`` logical pixels (high-DPI safe), or None."""

    # 0.8.65: decoded without the interpreter lock in Qt's image locks (ui/image_decode).
    pixmap = QPixmap.fromImage(decode_image(data))
    if pixmap.isNull():
        return None
    ratio = max(1.0, float(device_pixel_ratio))
    target = max(1, round(size * ratio))
    scaled = pixmap.scaled(
        QSize(target, target),
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    scaled.setDevicePixelRatio(ratio)
    return scaled


def candidate_caption(candidate: ArtworkCandidate, *, recommended: bool = False) -> str:
    """One discovered image as the picker lists it: provider, type, preview size, marks."""

    image = candidate.image
    parts = [image.provider_name]
    kind = candidate_representative_kind(candidate)
    kinds = ", ".join(image.types) if image.types else ("Front" if image.front else "Image")
    parts.append("Show poster" if kind == SHOW_POSTER_KIND else kinds)
    if recommended:
        parts.append("recommended")
    if candidate.another_act:
        parts.append("another act's album")
    if candidate.non_original == "store_graphic":
        parts.append("store graphic")
    if kind == SHOW_POSTER_KIND and image.comment:
        parts.append(image.comment)
    elif kind is not None:
        # 0.7.86: a stand-in, never the release's original front.
        parts.append(f"representative: {KIND_LABELS.get(kind, kind)}")
    return " · ".join(parts)


def candidate_representative_kind(candidate: ArtworkCandidate) -> str | None:
    """A discovered image's representative kind (0.7.86), or None for a possible original."""

    image = candidate.image
    return representative_kind_of(image.types, image.provider_key, image.image_url)


class CoverSourcePicker(QWidget):
    """Choose a cover: keep the current one, an image file, a URL, a store pin or a discovery.

    ``sources`` lists the offered kinds (``COVER_SOURCES`` keys). ``require_url_sha256`` (a cover
    decision) makes the SHA-256 of an image URL required. ``changed`` is emitted on every input
    change; ``search_requested(values)`` asks the dialog that holds it to discover covers
    (``values`` is ``{"candidate": True}`` or the reviewer's album values).
    """

    changed = Signal()
    search_requested = Signal(object)

    def __init__(
        self,
        sources: Sequence[str],
        *,
        track: CoverOnlyTrack | None = None,
        require_url_sha256: bool = False,
        defer_file_reads: bool = False,
        name: str = "coverSource",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName(f"{name}Picker")
        self._name = name
        self._sources = tuple(key for key, _label, _text in COVER_SOURCES if key in sources)
        self._require_url_sha256 = require_url_sha256
        self._defer_file_reads = defer_file_reads
        self._track = track
        self._file_sha256: str | None = None
        self._file_problem: str | None = None
        # The SHA-256 a prefilled file (a cover decision) was reviewed with.
        self._file_expected_sha256: str | None = None
        self._discovery: ArtworkDiscovery | None = None
        self._discovery_values: dict[str, str] | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        label = QLabel("Cover from")
        self.source_combo = QComboBox()
        self.source_combo.setObjectName(f"{name}Combo")
        self.source_combo.setAccessibleName("Where the cover comes from")
        for key in self._sources:
            self.source_combo.addItem(_SOURCE_LABELS[key], key)
            index = self.source_combo.count() - 1
            description = next(text for k, _label, text in COVER_SOURCES if k == key)
            self.source_combo.setItemData(index, description, Qt.ItemDataRole.ToolTipRole)
        label.setBuddy(self.source_combo)
        row.addWidget(label)
        row.addWidget(self.source_combo, 1)
        layout.addLayout(row)
        # One page per source; only the chosen one is shown (a hidden page takes no room,
        # unlike a stacked widget's pages, whose word-wrapped labels all set its height).
        self.pages = QWidget()
        self.pages.setObjectName(f"{name}Pages")
        pages_layout = QVBoxLayout(self.pages)
        pages_layout.setContentsMargins(0, 0, 0, 0)
        self._pages: dict[str, QWidget] = {}
        for key in self._sources:
            page = self._build_page(key)
            page.setObjectName(f"{name}Page_{key}")
            pages_layout.addWidget(page)
            self._pages[key] = page
        layout.addWidget(self.pages)
        self.source_combo.currentIndexChanged.connect(self._source_changed)
        self._source_changed()

    # -- pages ---------------------------------------------------------------------------------

    def _build_page(self, key: str) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(0, 4, 0, 0)
        if key == "keep_current":
            note = QLabel(
                "The cover the file has now is the reviewed one: Full Auto leaves it as it is."
            )
            note.setWordWrap(True)
            form.addRow(note)
        elif key == "file":
            self.file_edit = QLineEdit()
            self.file_edit.setObjectName(f"{self._name}FileEdit")
            self.file_edit.setAccessibleName("Cover image file path")
            self.file_edit.setPlaceholderText("A JPEG or PNG file (local or a network share)")
            self.file_edit.setClearButtonEnabled(True)
            self.file_edit.textEdited.connect(self._file_edited)
            self.file_edit.editingFinished.connect(self._read_file)
            self.browse_button = QPushButton("Browse…")
            self.browse_button.setObjectName(f"{self._name}BrowseButton")
            self.browse_button.setAccessibleName("Choose a cover image file")
            self.browse_button.setToolTip("Choose a JPEG or PNG file.")
            self.browse_button.setMinimumSize(24, 28)
            self.browse_button.clicked.connect(self._browse)
            file_row = QHBoxLayout()
            file_row.addWidget(self.file_edit, 1)
            file_row.addWidget(self.browse_button)
            form.addRow("Image file", file_row)
            self.file_info = QLabel("Choose a file to see its size.")
            self.file_info.setObjectName(f"{self._name}FileInfo")
            self.file_info.setAccessibleName("The chosen image file's size")
            self.file_info.setWordWrap(True)
            self.file_info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow("", self.file_info)
        elif key == "url":
            self.url_edit = QLineEdit()
            self.url_edit.setObjectName(f"{self._name}UrlEdit")
            self.url_edit.setAccessibleName("Cover image URL")
            self.url_edit.setPlaceholderText(
                "https:// on Cover Art Archive, Apple, Deezer or Discogs image hosts"
            )
            self.url_edit.setClearButtonEnabled(True)
            self.url_edit.textChanged.connect(self.changed)
            form.addRow("Image URL", self.url_edit)
            self.url_sha_edit = QLineEdit()
            self.url_sha_edit.setObjectName(f"{self._name}UrlShaEdit")
            self.url_sha_edit.setAccessibleName(
                "Cover code for the downloaded image"
                + ("" if self._require_url_sha256 else " (optional)")
            )
            self.url_sha_edit.setPlaceholderText(
                "64 hexadecimal characters" + ("" if self._require_url_sha256 else " (optional)")
            )
            self.url_sha_edit.setClearButtonEnabled(True)
            self.url_sha_edit.textChanged.connect(self.changed)
            form.addRow("Cover code", self.url_sha_edit)
        elif key == "store":
            self.saved_list = QListWidget()
            self.saved_list.setAccessibleName("Saved cover pictures")
            self.saved_list.setIconSize(QSize(80, 80))
            self.saved_list.currentItemChanged.connect(self.changed)
            form.addRow(self.saved_list)
        elif key == "discovered":
            self.search_mode_combo = QComboBox()
            self.search_mode_combo.setObjectName(f"{self._name}SearchModeCombo")
            self.search_mode_combo.setAccessibleName("Search covers of")
            track = self._track
            if track is not None and track.candidate_id is not None:
                self.search_mode_combo.addItem(
                    f"Proposed album ({track.candidate_label or 'selected'})", "candidate"
                )
            self.search_mode_combo.addItem("The album values below", "values")
            self.search_mode_combo.currentIndexChanged.connect(self._search_mode_changed)
            form.addRow("Search covers of", self.search_mode_combo)
            self.album_edit = QLineEdit("" if track is None else (track.album or ""))
            self.album_edit.setObjectName(f"{self._name}AlbumEdit")
            self.album_edit.setAccessibleName("Album to search covers of")
            form.addRow("Album", self.album_edit)
            self.album_artist_edit = QLineEdit(
                "" if track is None else (track.album_artist or track.artist or "")
            )
            self.album_artist_edit.setObjectName(f"{self._name}AlbumArtistEdit")
            self.album_artist_edit.setAccessibleName("Album artist to search covers of")
            form.addRow("Album artist", self.album_artist_edit)
            self.date_edit = QLineEdit("" if track is None else (track.date or ""))
            self.date_edit.setObjectName(f"{self._name}DateEdit")
            self.date_edit.setAccessibleName("Album date to search covers of")
            self.date_edit.setPlaceholderText("YYYY, YYYY-MM or YYYY-MM-DD (optional)")
            form.addRow("Date", self.date_edit)
            self.search_button = QPushButton("Search covers")
            self.search_button.setObjectName(f"{self._name}SearchButton")
            self.search_button.setAccessibleName("Search covers for this track (online lookup)")
            self.search_button.setToolTip(
                "Search the artwork providers for this track's covers (online lookup); nothing "
                "is written."
            )
            self.search_button.setMinimumSize(24, 28)
            self.search_button.clicked.connect(self._request_search)
            # 0.7.86: images that stand in for a cover the release does not have.
            self.representative_button = QPushButton("Find a Representative Image")
            self.representative_button.setObjectName(f"{self._name}RepresentativeButton")
            self.representative_button.setAccessibleName(
                "Find images representative of this track's title, album or artist (online lookup)"
            )
            self.representative_button.setToolTip(
                "For a release without any cover: the act's own album closest in time, a photo "
                "of the act, a free-licensed image of what the words name, or a generated text "
                "cover. Each is marked representative; nothing is written."
            )
            self.representative_button.setMinimumSize(24, 28)
            self.representative_button.clicked.connect(self._request_representative)
            search_row = QHBoxLayout()
            search_row.addWidget(self.search_button)
            search_row.addWidget(self.representative_button)
            search_row.addStretch(1)
            form.addRow("", search_row)
            self.discovered_list = QListWidget()
            self.discovered_list.setObjectName(f"{self._name}DiscoveredList")
            self.discovered_list.setAccessibleName("Discovered cover images")
            self.discovered_list.setViewMode(QListWidget.ViewMode.IconMode)
            self.discovered_list.setIconSize(QSize(_THUMBNAIL_SIZE, _THUMBNAIL_SIZE))
            self.discovered_list.setResizeMode(QListWidget.ResizeMode.Adjust)
            self.discovered_list.setWordWrap(True)
            self.discovered_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            self.discovered_list.setMinimumHeight(170)
            self.discovered_list.currentRowChanged.connect(self._discovered_row_changed)
            form.addRow(self.discovered_list)
            self.lastfm_credit = LastFmCoverCredit()
            form.addRow(self.lastfm_credit)
            self.discovered_status = QLabel("Search to list the covers offered for this track.")
            self.discovered_status.setObjectName(f"{self._name}DiscoveredStatus")
            self.discovered_status.setAccessibleName("Cover search status")
            self.discovered_status.setWordWrap(True)
            form.addRow(self.discovered_status)
            self.poster_source_link = QLabel()
            self.poster_source_link.setObjectName(f"{self._name}PosterSource")
            self.poster_source_link.setAccessibleName("Wikimedia Commons source page")
            self.poster_source_link.setTextFormat(Qt.TextFormat.RichText)
            self.poster_source_link.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextBrowserInteraction
            )
            self.poster_source_link.setOpenExternalLinks(True)
            self.poster_source_link.setMinimumHeight(24)
            form.addRow(self.poster_source_link)
            self.poster_source_link.hide()
            for edit in (self.album_edit, self.album_artist_edit, self.date_edit):
                edit.textChanged.connect(self._values_changed)
            self._search_mode_changed()
        return page

    # -- state ---------------------------------------------------------------------------------

    def has_source(self, key: str) -> bool:
        return key in self._sources

    def source(self) -> str:
        value = self.source_combo.currentData()
        return str(value) if isinstance(value, str) else ""

    def set_source(self, key: str) -> None:
        index = self.source_combo.findData(key)
        if index >= 0:
            self.source_combo.setCurrentIndex(index)

    def set_search_enabled(self, enabled: bool) -> None:
        if "discovered" in self._sources:
            self.search_button.setEnabled(enabled)
            self.representative_button.setEnabled(enabled)

    def file_sha256(self) -> str | None:
        return self._file_sha256

    def _source_changed(self) -> None:
        key = self.source()
        for page_key, page in self._pages.items():
            page.setVisible(page_key == key)
        self.changed.emit()

    def _file_edited(self) -> None:
        self._file_sha256 = None
        self._file_problem = None
        self._file_expected_sha256 = None
        self.file_info.setText("Press Enter or leave the field to read the file.")
        self.changed.emit()

    def _browse(self) -> None:
        start = "" if self._track is None else str(self._track.path.parent)
        filename, _filter = QFileDialog.getOpenFileName(
            self, "Choose cover image", start, "Images (*.jpg *.jpeg *.png)"
        )
        if filename:
            self.set_file(filename)

    def set_file(self, filename: str, *, expected_sha256: str | None = None) -> None:
        self.set_source("file")
        self.file_edit.setText(filename)
        self._file_expected_sha256 = None if not expected_sha256 else expected_sha256.lower()
        self._read_file()

    @Slot()
    def _read_file(self) -> None:
        text = self.file_edit.text().strip()
        self._file_sha256 = None
        self._file_problem = None
        if not text:
            self.file_info.setText("Choose a file to see its size.")
            self.changed.emit()
            return
        if self._defer_file_reads:
            self.file_info.setText("The file is checked when you choose it.")
            self.changed.emit()
            return
        try:
            image = read_reviewer_image_file(Path(text))
        except (ReviewerArtworkError, OSError, ValueError) as exc:
            self._file_problem = str(exc) or type(exc).__name__
            self.file_info.setText(f"Not usable: {self._file_problem}")
            self.file_info.setProperty("tone", "danger")
        else:
            expected = self._file_expected_sha256
            if expected is not None and image.sha256 != expected:
                self._file_problem = "the file changed since it was reviewed"
                self.file_info.setText(f"Not usable: {self._file_problem}")
                self.file_info.setProperty("tone", "danger")
            else:
                self._file_sha256 = image.sha256
                self.file_info.setText(
                    f"{image.image.width} \u00d7 {image.image.height} px · "
                    f"{image.image.content_type} · {len(image.image.data):,} bytes"
                )
                self.file_info.setProperty("tone", None)
        style = self.file_info.style()
        style.unpolish(self.file_info)
        style.polish(self.file_info)
        self.changed.emit()

    def prefill(self, prefill: CoverPrefill) -> None:
        if prefill.source == "file" and prefill.image_path and "file" in self._sources:
            self.set_file(prefill.image_path, expected_sha256=prefill.sha256)
        elif prefill.source == "url" and prefill.image_url and "url" in self._sources:
            self.set_source("url")
            self.url_edit.setText(prefill.image_url)
            self.url_sha_edit.setText(prefill.sha256 or "")
        elif prefill.source == "store" and "store" in self._sources:
            self.set_source("store")
        elif prefill.source == "keep_current" and "keep_current" in self._sources:
            self.set_source("keep_current")

    # -- discovery -----------------------------------------------------------------------------

    def _search_mode_changed(self) -> None:
        values = self.search_mode_combo.currentData() == "values"
        for edit in (self.album_edit, self.album_artist_edit, self.date_edit):
            edit.setEnabled(values)
        self.changed.emit()

    def _values_changed(self) -> None:
        self.changed.emit()

    def search_values(self) -> dict[str, Any]:
        if self.search_mode_combo.currentData() == "candidate":
            return {"candidate": True}
        values = {
            "album": self.album_edit.text().strip(),
            "album_artist": self.album_artist_edit.text().strip(),
            "date": self.date_edit.text().strip(),
        }
        return {key: value for key, value in values.items() if value}

    def _request_search(self) -> None:
        values = self.search_values()
        if not values.get("candidate") and not values.get("album"):
            self.discovered_status.setText("Name the album to search its covers.")
            return
        self.search_requested.emit(values)

    def representative_values(self) -> dict[str, Any]:
        """The texts a representative search represents (0.7.86): the album values shown and
        the track's title and artist."""

        track = self._track
        values = {
            "title": "" if track is None else (track.title or ""),
            "artist": "" if track is None else (track.artist or ""),
            "album": self.album_edit.text().strip(),
            "album_artist": self.album_artist_edit.text().strip(),
            "date": self.date_edit.text().strip(),
        }
        return {key: value for key, value in values.items() if value}

    def _request_representative(self) -> None:
        values = self.representative_values()
        if not any(values.get(key) for key in ("title", "artist", "album", "album_artist")):
            self.discovered_status.setText("Name the album or the track to search.")
            return
        self.search_requested.emit({"representative": True, **values})

    def set_discovery(
        self, discovery: ArtworkDiscovery | None, values: Mapping[str, Any] | None, text: str
    ) -> None:
        """List a discovery's images (``values``: the album values it searched, else None)."""

        self._discovery = discovery
        self._discovery_values = (
            None if values is None else {str(key): str(value) for key, value in values.items()}
        )
        self.discovered_list.clear()
        candidates = () if discovery is None else discovery.candidates
        self.lastfm_credit.set_candidates(candidates)
        recommended = None if discovery is None else recommended_artwork_candidate(candidates)
        if recommended is None and candidates and candidate_representative_kind(candidates[0]):
            # 0.7.86: representative candidates are ranked nearest first; none is "recommended".
            recommended = candidates[0]
        ratio = self.devicePixelRatioF()
        for candidate in candidates:
            caption = candidate_caption(candidate, recommended=candidate is recommended)
            item = QListWidgetItem(caption)
            source = (
                candidate.image.provider_url
                if candidate_representative_kind(candidate) == SHOW_POSTER_KIND
                else candidate.image.image_url
            )
            item.setToolTip(f"{caption}\n{source or candidate.image.image_url}")
            item.setData(Qt.ItemDataRole.AccessibleTextRole, caption)
            if candidate.thumbnail is not None:
                pixmap = scaled_pixmap(candidate.thumbnail.data, _THUMBNAIL_SIZE, ratio)
                if pixmap is not None:
                    item.setIcon(QIcon(pixmap))
            self.discovered_list.addItem(item)
        if recommended is not None:
            self.discovered_list.setCurrentRow(candidates.index(recommended))
        self.discovered_status.setText(text)
        self.changed.emit()

    def selected_candidate(self) -> ArtworkCandidate | None:
        if self._discovery is None:
            return None
        row = self.discovered_list.currentRow()
        candidates = self._discovery.candidates
        return candidates[row] if 0 <= row < len(candidates) else None

    @Slot(int)
    def _discovered_row_changed(self, _row: int) -> None:
        candidate = self.selected_candidate()
        source = (
            candidate.image.provider_url
            if candidate is not None
            and candidate_representative_kind(candidate) == SHOW_POSTER_KIND
            else None
        )
        link = (
            f'<a href="{escape(source, quote=True)}">Wikimedia Commons source page</a>'
            if source is not None and commons_poster_page_permitted(source)
            else ""
        )
        self.poster_source_link.setText(link)
        self.poster_source_link.setVisible(bool(link))
        self.changed.emit()

    # -- the choice ----------------------------------------------------------------------------

    def problem(self) -> str | None:
        """What is missing before the chosen cover can be previewed or recorded, or None."""

        key = self.source()
        if key == "file":
            if not self.file_edit.text().strip():
                return "Choose an image file."
            if self._file_problem is not None:
                return f"The image file is not usable: {self._file_problem}"
            if self._file_sha256 is None and not self._defer_file_reads:
                return "Read the image file first (press Enter in the path)."
        elif key == "url":
            if not self.url_edit.text().strip().startswith("https://"):
                return "Enter the image's HTTPS URL."
            sha = self.url_sha_edit.text().strip()
            if sha and not _SHA256.fullmatch(sha):
                return "The cover code must be 64 hexadecimal characters."
            if self._require_url_sha256 and not sha:
                return "Enter the image URL and its cover code for this decision."
        elif key == "store":
            if self.saved_list.currentItem() is None:
                return "Choose a saved cover picture."
        elif key == "discovered":
            if self.selected_candidate() is None:
                return "Search covers and select one."
        elif key != "keep_current":
            return "Choose where the cover comes from."
        return None

    def cover_only_arguments(self) -> dict[str, Any]:
        """Keyword arguments for ``AutomationService.preview_cover_only`` (path excluded)."""

        key = self.source()
        if key == "file":
            return {
                "image_path": self.file_edit.text().strip(),
                "sha256": self._file_sha256 or self._file_expected_sha256,
            }
        if key == "url":
            sha = self.url_sha_edit.text().strip().lower()
            return {"image_url": self.url_edit.text().strip(), "sha256": sha or None}
        if key == "store":
            return {"sha256": self.saved_list.currentItem().data(Qt.ItemDataRole.UserRole)}
        if key == "discovered":
            candidate = self.selected_candidate()
            if candidate is None:
                raise AssertionError("a discovered cover is chosen only with a selected image")
            arguments: dict[str, Any] = {
                "provider_key": candidate.image.provider_key,
                "image_id": candidate.image.image_id,
            }
            if self._discovery_values is not None:
                arguments["reviewer_values"] = dict(self._discovery_values)
            kind = candidate_representative_kind(candidate)
            if kind is not None and kind in KIND_LABELS and kind != "unspecified":
                arguments["representative_kind"] = kind
            if kind == SHOW_POSTER_KIND and candidate.thumbnail is not None:
                arguments["sha256"] = hashlib.sha256(candidate.thumbnail.data).hexdigest()
            return arguments
        raise ValueError("Keep the current cover writes nothing.")

    def decision_cover(self) -> dict[str, Any]:
        """The ``cover`` object of a ``review.decisions.record`` kind ``cover``."""

        key = self.source()
        if key == "keep_current":
            return {"keep_current": True}
        if key == "file":
            return {"image_path": self.file_edit.text().strip(), "sha256": self._file_sha256}
        if key == "url":
            return {
                "image_url": self.url_edit.text().strip(),
                "sha256": self.url_sha_edit.text().strip().lower(),
            }
        raise ValueError("A cover decision names an image file, an image URL or keeps the cover.")

    def describe(self) -> str:
        """The chosen cover in one line (for confirmations)."""

        key = self.source()
        if key == "keep_current":
            return "keep the current cover"
        if key == "file":
            return f"image file {self.file_edit.text().strip()}"
        if key == "url":
            return f"image URL {self.url_edit.text().strip()}"
        if key == "store":
            return "a saved cover"
        candidate = self.selected_candidate()
        if candidate is None:
            return "a discovered image"
        return f"discovered image {candidate_caption(candidate)} ({candidate.image.image_url})"


__all__ = [
    "COVER_SOURCES",
    "CoverOnlyTrack",
    "CoverPrefill",
    "CoverSourcePicker",
    "candidate_caption",
    "cover_backup_note",
    "cover_undo_spec",
    "cover_write_spec",
    "scaled_pixmap",
]
