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
from PySide6.QtGui import QIcon, QImage, QPixmap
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
    QSizePolicy,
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
from beatneat.messages import Message, display_number, viewing_draft
from beatneat.providers.reviewer_artwork import (
    ReviewerArtworkError,
    read_reviewer_image_file,
    reviewer_image_url,
    reviewer_url_provider,
)
from beatneat.ui import review_messages as words
from beatneat.ui.image_decode import decode_image
from beatneat.ui.lastfm_cover_credit import LastFmCoverCredit, credit_links, preview_source
from beatneat.ui.messages_review import RUN_HISTORY_UNDO
from beatneat.ui.storage_sizes import storage_size
from beatneat.ui.wrapping_row import WrappingRowLayout
from beatneat.ui.write_confirmation import ChangeRow, ConfirmationCredit, WriteConfirmationSpec

_SHA256 = re.compile(r"[0-9a-fA-F]{64}")

_THUMBNAIL_SIZE = 120
COMPACT_COVER = 72


# (key, label shown in the source list, accessible description)
_SOURCES: tuple[tuple[str, Message, Message], ...] = (
    ("keep_current", words.COVERS_PICKER_KEEP, words.COVERS_PICKER_KEEP_TIP),
    ("file", words.COVERS_PICKER_FILE, words.COVERS_PICKER_FILE_TIP),
    ("url", words.COVERS_PICKER_URL, words.COVERS_PICKER_URL_TIP),
    ("store", words.COVERS_PICKER_SAVED, words.COVERS_PICKER_SAVED_TIP),
    ("discovered", words.COVERS_PICKER_FOUND, words.COVERS_PICKER_FOUND_TIP),
)
COVER_SOURCES = tuple((key, label.text, tip.text) for key, label, tip in _SOURCES)
_SOURCE_LABELS = {key: (label, tip) for key, label, tip in _SOURCES}
_REPRESENTATIVE = {
    "artist_album": words.COVERS_PICKER_ARTIST_ALBUM,
    "artist_photo": words.COVERS_PICKER_ARTIST_PHOTO,
    "keyword_image": words.COVERS_PICKER_KEYWORD_IMAGE,
    "generated_text_cover": words.COVERS_PICKER_GENERATED_TEXT_COVER,
    SHOW_POSTER_KIND: words.COVERS_PICKER_SHOW_POSTER,
    "unspecified": words.COVERS_PICKER_UNSPECIFIED,
}


def representative_label(kind: str) -> str:
    """Use the representative kind for decisions, and translate its current label for display."""

    raw = KIND_LABELS.get(kind, kind)
    label = _REPRESENTATIVE.get(kind)
    return label() if label and label.text == raw else raw


def _size(width: object, height: object) -> str:
    if viewing_draft() and type(width) is int and type(height) is int:
        return f"{display_number(width)} \u00d7 {display_number(height)}"
    return f"{width} \u00d7 {height}"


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

    kind = (
        str(preview.get("content_type") or "").rpartition("/")[2].upper()
        or words.COVERS_PICKER_PICTURE()
    )
    width = preview.get("embedded_width", preview.get("selected_width"))
    height = preview.get("embedded_height", preview.get("selected_height"))
    if width and height:
        return f"{_size(width, height)} {kind}"
    return kind


def _cover_size_notice(preview: Mapping[str, Any]) -> str:
    selected = (preview.get("selected_width"), preview.get("selected_height"))
    embedded = (preview.get("embedded_width"), preview.get("embedded_height"))
    if all(selected) and all(embedded) and selected != embedded:
        return words.COVERS_PICKER_SIZE(
            selected=_size(selected[0], selected[1]), embedded=_size(embedded[0], embedded[1])
        )
    return ""


def _larger_cover_notices(preview: Mapping[str, Any], *, replacing: bool) -> list[str]:
    key = "replacing_larger_covers" if replacing else "skipped_covers"
    action = words.COVERS_PICKER_REPLACE() if replacing else words.COVERS_PICKER_KEEP_LARGER()
    proposed = _picture_words(preview)
    return [
        words.COVERS_PICKER_LARGER(
            action=action,
            path=str(entry["path"]),
            size=_size(entry["width"], entry["height"]),
            proposed=proposed,
        )
        for entry in preview.get(key) or ()
        if entry.get("reason") == "larger_existing"
    ]


def _trim_notice(preview: Mapping[str, Any]) -> str:
    paths = preview.get("source_trim_paths") or ()
    if paths:
        return words.COVERS_PICKER_TRIM() + "\n" + "\n".join(str(path) for path in paths)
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
        links.append((words.COVERS_PICKER_COMMONS(), source))
    notice = words.COVERS_PICKER_CREDIT() if value.get("attribution_required") is True else ""
    return ConfirmationCredit(attribution, tuple(links), notice)


def cover_backup_note(total: int, retained: int) -> str:
    """Describe Undo for a single cover or a batch with different backup promises."""

    if retained == total:
        return words.TOOL_PAGE_CAN_UNDO_TIP()
    return RUN_HISTORY_UNDO()


def unreadable_cover_notices(preview: Mapping[str, Any]) -> tuple[str, ...]:
    """Explain skipped tracks even when their entire album was excluded."""
    return tuple(
        words.COVERS_PICKER_SKIPPED(path=str(entry["path"]), reason=str(entry["message"]))
        for entry in preview.get("skipped_covers") or ()
        if entry.get("reason") in {"unreadable", "field_policy"}
    )


def cover_write_spec(preview: Mapping[str, Any]) -> WriteConfirmationSpec:
    """Write a cover's one structured confirmation, from its preview (the files it binds)."""

    paths = [str(path) for path in preview.get("cohort_paths") or ()]
    count = len(paths)
    title = words.COVERS_PICKER_TITLE(n=count)
    after = _picture_words(preview)
    source = str(preview.get("source") or "")
    existing = int(preview.get("existing_artwork_count") or 0)
    rows = tuple(
        ChangeRow(
            PureWindowsPath(path).name,
            words.LIBRARY_COVER(),
            (
                (words.COVERS_PICKER_NONE() if existing == 0 else words.COVERS_PICKER_CURRENT())
                if path == source
                else words.COVERS_PICKER_CURRENT()
            ),
            after,
            tooltip=words.COVERS_PICKER_FRONT_TIP(path=path, after=after),
        )
        for path in paths
    ) + tuple(
        ChangeRow(
            PureWindowsPath(str(image["path"])).name,
            words.COVERS_PICKER_ALBUM_IMAGE(),
            words.COVERS_PICKER_NO_FILE(),
            f"{_size(image.get('width'), image.get('height'))} px",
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
            words.COVERS_PICKER_SMALL(
                size=_size(small.get("width"), small.get("height")),
                minimum=str(small.get("preferred_minimum")),
            )
        )
    capacity = preview.get("recovery_capacity")
    if isinstance(capacity, Mapping) and capacity.get("warning"):
        problems.append(words.COVERS_PICKER_CAPACITY(warning=str(capacity.get("warning"))))
    summary = words.COVERS_PICKER_SUMMARY(n=count)
    if size_notice := _cover_size_notice(preview):
        summary += f" {size_notice}"
    if preview.get("representative"):
        summary += words.COVERS_PICKER_SUBSTITUTE()
    album = " · ".join(
        str(value) for value in (preview.get("cohort_album"), preview.get("cohort_artist")) if value
    )
    scope = (
        words.COVERS_PICKER_EXACT()
        if preview.get("scope") == "exact"
        else words.COVERS_PICKER_ALBUM(album=album)
        if album
        else words.COVERS_PICKER_SCOPE()
    )
    credit = _poster_confirmation_credit(preview.get("show_poster_credit"))
    if lastfm_source := preview_source(preview):
        credit = ConfirmationCredit("", credit_links(lastfm_source))
    return WriteConfirmationSpec(
        title=title,
        summary=summary,
        rows=rows,
        steps=(
            words.COVERS_PICKER_VERIFY(),
            words.TOOL_ADAPTER_BACKUP(),
            words.COVERS_PICKER_WRITE(),
            words.COVERS_PICKER_INSTALL(),
            words.COVERS_PICKER_RECORD(),
        ),
        confirm_label=title,
        problems=tuple(problems),
        unchanged=(
            words.TOOL_ADAPTER_TAGS(),
            words.COVERS_PICKER_COMPLETE(),
            words.COVERS_PICKER_NAMES(),
            words.TOOL_ADAPTER_FOLDERS(),
        ),
        reversibility=cover_backup_note(
            count, count if preview.get("backup_retained", True) else 0
        ),
        scope=scope,
        credit=credit,
    )


def cover_undo_spec(operations: int) -> WriteConfirmationSpec:
    """Undo a cover write: the one structured confirmation, like every Undo."""

    noun = words.COVERS_PICKER_FILES(n=operations)
    return WriteConfirmationSpec(
        title=words.COVERS_PICKER_UNDO(files=noun),
        summary=(words.COVERS_PICKER_RESTORE(n=operations)),
        rows=(
            ChangeRow(
                "",
                words.TOOL_ADAPTER_FILES(),
                words.COVERS_PICKER_NEW(files=noun),
                words.COVERS_PICKER_RESTORED(),
            ),
        ),
        steps=(
            words.COVERS_PICKER_RECHECK(),
            words.COVERS_PICKER_RECOVER(),
            words.COVERS_PICKER_RECORD_UNDO(),
        ),
        confirm_label=words.COVERS_PICKER_UNDO_BUTTON(),
        unchanged=(words.COVERS_PICKER_OTHERS(), words.COVERS_PICKER_TAGS()),
        reversibility=words.COVERS_PICKER_AGAIN(),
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


def scaled_cover(data: bytes, side: int) -> QImage | None:
    """``data`` decoded and no larger than ``side`` pixels, for a worker; None: not readable."""

    image = decode_image(data)
    if image.isNull():
        return None
    if max(image.width(), image.height()) <= side:
        return image
    return image.scaled(
        QSize(side, side),
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def see_through(*widgets: QWidget) -> None:
    """Let the card below show: the theme gives such a widget no background and no border."""

    for widget in widgets:
        widget.setProperty("actionOverflowLayout", True)


def _lay_out_covers(covers: QListWidget) -> None:
    """Small covers in a row with their words below, as many to a line as fit. The list is as
    high as its covers, up to two lines."""

    covers.setViewMode(QListWidget.ViewMode.IconMode)
    covers.setResizeMode(QListWidget.ResizeMode.Adjust)
    covers.setMovement(QListWidget.Movement.Static)
    covers.setIconSize(QSize(COMPACT_COVER, COMPACT_COVER))
    covers.setWordWrap(True)
    covers.setSpacing(4)
    line = covers.fontMetrics().height()
    height = COMPACT_COVER + 6 * line + 14
    covers.setGridSize(QSize(COMPACT_COVER + 84, height))
    covers.setMinimumHeight(height + 8)
    covers.setMaximumHeight(2 * height + 8)
    covers.setSizeAdjustPolicy(QListWidget.SizeAdjustPolicy.AdjustToContents)
    covers.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Maximum)
    see_through(covers)


def candidate_caption(candidate: ArtworkCandidate, *, recommended: bool = False) -> str:
    """One discovered image as the picker lists it: provider, type, preview size, marks."""

    image = candidate.image
    parts = [image.provider_name]
    kind = candidate_representative_kind(candidate)
    kinds = (
        ", ".join(image.types)
        if image.types
        else (words.COVERS_PICKER_FRONT() if image.front else words.COVERS_PICKER_IMAGE())
    )
    if kind in {"artist_album", "artist_photo"}:
        parts = [words.COVER_OTHER_ARTIST_IMAGE()]
    elif kind == "generated_text_cover":
        parts = [words.COVER_TITLE_IMAGE()]
    elif kind:
        parts.append(representative_label(kind))
    else:
        parts.append(kinds)
    if candidate.thumbnail is not None:
        parts.append(f"{_size(candidate.thumbnail.width, candidate.thumbnail.height)} px")
    if recommended:
        parts.append(words.COVERS_PICKER_RECOMMENDED())
    if candidate.another_act:
        parts.append(words.COVERS_PICKER_OTHER())
    if candidate.non_original == "store_graphic":
        parts.append(words.COVERS_PICKER_STORE())
    if kind == SHOW_POSTER_KIND and image.comment:
        parts.append(image.comment)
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

    ``compact`` (0.9.9, the album cards of Write a cover): the holder shows the sources as tabs,
    so the list of sources is hidden; the covers found stand first, and what is searched for is
    one line with its fields folded away.
    """

    changed = Signal()
    search_requested = Signal(object)

    def __init__(
        self,
        sources: Sequence[str],
        *,
        track: CoverOnlyTrack | None = None,
        require_url_sha256: bool = False,
        select_recommended: bool = True,
        defer_file_reads: bool = False,
        name: str = "coverSource",
        compact: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName(f"{name}Picker")
        self._name = name
        self._compact = compact
        self._sources = tuple(key for key, _label, _text in COVER_SOURCES if key in sources)
        self._select_recommended = select_recommended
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
        chooser = QWidget()
        chooser.setVisible(not compact)
        row = QHBoxLayout(chooser)
        row.setContentsMargins(0, 0, 0, 0)
        label = QLabel(words.COVERS_PICKER_FROM())
        self.source_combo = QComboBox()
        self.source_combo.setObjectName(f"{name}Combo")
        self.source_combo.setAccessibleName(words.COVERS_PICKER_SOURCE())
        for key in self._sources:
            caption, tip = _SOURCE_LABELS[key]
            self.source_combo.addItem(caption(), key)
            index = self.source_combo.count() - 1
            description = tip()
            self.source_combo.setItemData(index, description, Qt.ItemDataRole.ToolTipRole)
        label.setBuddy(self.source_combo)
        row.addWidget(label)
        row.addWidget(self.source_combo, 1)
        layout.addWidget(chooser)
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
        if compact:
            see_through(self, self.pages)
        self.source_combo.currentIndexChanged.connect(self._source_changed)
        self._source_changed()

    # -- pages ---------------------------------------------------------------------------------

    def _build_page(self, key: str) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(0, 4, 0, 0)
        if self._compact:
            see_through(page)
        if key == "keep_current":
            note = QLabel(words.COVERS_PICKER_RETAINED())
            note.setWordWrap(True)
            form.addRow(note)
        elif key == "file":
            self.file_edit = QLineEdit()
            self.file_edit.setObjectName(f"{self._name}FileEdit")
            self.file_edit.setAccessibleName(words.COVERS_PICKER_PATH())
            self.file_edit.setPlaceholderText(words.COVERS_PICKER_HINT())
            self.file_edit.setClearButtonEnabled(True)
            self.file_edit.textEdited.connect(self._file_edited)
            self.file_edit.editingFinished.connect(self._read_file)
            self.browse_button = QPushButton(words.COVERS_PICKER_BROWSE())
            self.browse_button.setObjectName(f"{self._name}BrowseButton")
            self.browse_button.setAccessibleName(words.COVERS_PICKER_CHOOSE())
            self.browse_button.setToolTip(words.COVERS_PICKER_CHOOSE_TIP())
            self.browse_button.setMinimumSize(24, 28)
            self.browse_button.clicked.connect(self._browse)
            file_row = QHBoxLayout()
            file_row.addWidget(self.file_edit, 1)
            file_row.addWidget(self.browse_button)
            form.addRow(words.COVERS_PICKER_FILE(), file_row)
            self.file_info = QLabel(words.COVERS_PICKER_FILE_SIZE())
            self.file_info.setObjectName(f"{self._name}FileInfo")
            self.file_info.setAccessibleName(words.COVERS_PICKER_SIZE_TIP())
            self.file_info.setWordWrap(True)
            self.file_info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow("", self.file_info)
        elif key == "url":
            self.url_edit = QLineEdit()
            self.url_edit.setObjectName(f"{self._name}UrlEdit")
            self.url_edit.setAccessibleName(words.COVERS_PICKER_IMAGE_URL())
            self.url_edit.setPlaceholderText(words.COVERS_PICKER_URL_HINT())
            self.url_edit.setClearButtonEnabled(True)
            self.url_edit.textChanged.connect(self.changed)
            form.addRow(words.COVERS_PICKER_URL(), self.url_edit)
            self.url_sha_edit = QLineEdit()
            self.url_sha_edit.setObjectName(f"{self._name}UrlShaEdit")
            self.url_sha_edit.setAccessibleName(
                words.COVERS_PICKER_DOWNLOADED()
                + ("" if self._require_url_sha256 else words.COVERS_PICKER_OPTIONAL())
            )
            self.url_sha_edit.setPlaceholderText(
                words.COVERS_PICKER_HEX()
                + ("" if self._require_url_sha256 else words.COVERS_PICKER_OPTIONAL())
            )
            self.url_sha_edit.setClearButtonEnabled(True)
            self.url_sha_edit.textChanged.connect(self.changed)
            form.addRow(words.COVERS_PICKER_CODE(), self.url_sha_edit)
            if self._compact and not self._require_url_sha256:
                form.setRowVisible(self.url_sha_edit, False)
        elif key == "store":
            self.saved_list = QListWidget()
            self.saved_list.setAccessibleName(words.COVERS_PICKER_PICTURES())
            self.saved_list.setIconSize(QSize(80, 80))
            self.saved_list.currentItemChanged.connect(self.changed)
            if self._compact:
                _lay_out_covers(self.saved_list)
            form.addRow(self.saved_list)
        elif key == "discovered":
            self._search_form = form
            if self._compact:
                # The covers found stand above what was searched for.
                self._build_found(form)
                self._build_search_line(form)
            self.search_mode_combo = QComboBox()
            self.search_mode_combo.setObjectName(f"{self._name}SearchModeCombo")
            self.search_mode_combo.setAccessibleName(words.COVERS_PICKER_SEARCH_OF())
            track = self._track
            if track is not None and track.candidate_id is not None:
                self.search_mode_combo.addItem(
                    words.COVERS_PICKER_PROPOSED(
                        label=track.candidate_label or words.COVERS_PICKER_SELECTED()
                    ),
                    "candidate",
                )
            self.search_mode_combo.addItem(words.COVERS_PICKER_ALBUM_VALUES(), "values")
            self.search_mode_combo.currentIndexChanged.connect(self._search_mode_changed)
            form.addRow(words.COVERS_PICKER_SEARCH_OF(), self.search_mode_combo)
            self.album_edit = QLineEdit("" if track is None else (track.album or ""))
            self.album_edit.setObjectName(f"{self._name}AlbumEdit")
            self.album_edit.setAccessibleName(words.COVERS_PICKER_ALBUM_SEARCH())
            form.addRow(words.FIELD_ALBUM(), self.album_edit)
            self.album_artist_edit = QLineEdit(
                "" if track is None else (track.album_artist or track.artist or "")
            )
            self.album_artist_edit.setObjectName(f"{self._name}AlbumArtistEdit")
            self.album_artist_edit.setAccessibleName(words.COVERS_PICKER_ARTIST_SEARCH())
            form.addRow(words.FIELD_ALBUM_ARTIST(), self.album_artist_edit)
            self.date_edit = QLineEdit("" if track is None else (track.date or ""))
            self.date_edit.setObjectName(f"{self._name}DateEdit")
            self.date_edit.setAccessibleName(words.COVERS_PICKER_DATE_SEARCH())
            self.date_edit.setPlaceholderText(words.COVERS_PICKER_DATE())
            form.addRow(words.ACTIVITY_TRACK_DATE(), self.date_edit)
            self.search_button = QPushButton(words.COVERS_PICKER_SEARCH())
            self.search_button.setObjectName(f"{self._name}SearchButton")
            self.search_button.setAccessibleName(words.COVERS_PICKER_SEARCH_SPOKEN())
            self.search_button.setToolTip(words.COVERS_PICKER_SEARCH_TIP())
            self.search_button.setMinimumSize(24, 28)
            self.search_button.clicked.connect(self._request_search)
            # 0.7.86: images that stand in for a cover the release does not have.
            self.representative_button = QPushButton(words.COVERS_PICKER_FIND())
            self.representative_button.setObjectName(f"{self._name}RepresentativeButton")
            self.representative_button.setAccessibleName(words.COVERS_PICKER_FIND_SPOKEN())
            self.representative_button.setToolTip(words.COVERS_PICKER_FIND_TIP())
            self.representative_button.setMinimumSize(24, 28)
            self.representative_button.clicked.connect(self._request_representative)
            # Long words (French, a large text size) put the second button on its own line.
            search_row = WrappingRowLayout()
            search_row.addWidget(self.search_button)
            search_row.addWidget(self.representative_button)
            self._search_row = search_row
            if self._compact:
                form.addRow(search_row)
            else:
                form.addRow("", search_row)
            if not self._compact:
                self._build_found(form)
            for edit in (self.album_edit, self.album_artist_edit, self.date_edit):
                edit.textChanged.connect(self._values_changed)
            self._search_mode_changed()
            if self._compact:
                self._fold_search(folded=bool(self.album_edit.text().strip()))
        return page

    def _build_found(self, form: QFormLayout) -> None:
        """The covers a search found, their credit and what the search came to."""

        self.discovered_list = QListWidget()
        self.discovered_list.setObjectName(f"{self._name}DiscoveredList")
        self.discovered_list.setAccessibleName(words.COVERS_PICKER_DISCOVERIES())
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
        self.discovered_status = QLabel(words.COVERS_PICKER_PROMPT())
        self.discovered_status.setObjectName(f"{self._name}DiscoveredStatus")
        self.discovered_status.setAccessibleName(words.COVERS_PICKER_SEARCH_STATUS())
        self.discovered_status.setWordWrap(True)
        form.addRow(self.discovered_status)
        self.poster_source_link = QLabel()
        self.poster_source_link.setObjectName(f"{self._name}PosterSource")
        self.poster_source_link.setAccessibleName(words.COVERS_PICKER_COMMONS())
        self.poster_source_link.setTextFormat(Qt.TextFormat.RichText)
        self.poster_source_link.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextBrowserInteraction
        )
        self.poster_source_link.setOpenExternalLinks(True)
        self.poster_source_link.setMinimumHeight(24)
        form.addRow(self.poster_source_link)
        self.poster_source_link.hide()
        if self._compact:
            _lay_out_covers(self.discovered_list)
            self.discovered_list.hide()
            self.discovered_status.hide()

    def _build_search_line(self, form: QFormLayout) -> None:
        line = QHBoxLayout()
        line.setSpacing(8)
        self.search_words = QLabel()
        self.search_words.setTextFormat(Qt.TextFormat.PlainText)
        self.search_words.setProperty("typeStyle", "caption")
        self.search_words.setWordWrap(True)
        line.addWidget(self.search_words, 1)
        self.change_search = QPushButton(words.COVER_CARDS_CHANGE_SEARCH())
        self.change_search.setObjectName(f"{self._name}ChangeSearch")
        self.change_search.setProperty("kind", "quiet")
        self.change_search.setProperty("actionIcon", "none")
        self.change_search.setCheckable(True)
        self.change_search.toggled.connect(lambda shown: self._fold_search(folded=not shown))
        line.addWidget(self.change_search)
        form.addRow(line)

    def _fold_search(self, *, folded: bool) -> None:
        """Show what is searched for as one line, or its fields."""

        self.change_search.setChecked(not folded)
        for field in (
            self.search_mode_combo,
            self.album_edit,
            self.album_artist_edit,
            self.date_edit,
        ):
            shown = not folded and (
                field is not self.search_mode_combo or self.search_mode_combo.count() > 1
            )
            self._search_form.setRowVisible(field, shown)
        # With covers to pick from, a new search is one click further away.
        self._search_form.setRowVisible(
            self._search_row, not folded or not self.discovered_list.count()
        )
        self._show_search_words()

    def _show_search_words(self) -> None:
        if not self._compact:
            return
        if self.search_mode_combo.currentData() == "candidate":
            what = self.search_mode_combo.currentText()
        else:
            values = self.search_values()
            what = ", ".join(
                values[key] for key in ("album", "album_artist", "date") if values.get(key)
            )
        self.search_words.setText(words.COVER_CARDS_SEARCHES(what=what) if what else "")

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
        self.file_info.setText(words.COVERS_PICKER_ENTER())
        self.changed.emit()

    def _browse(self) -> None:
        start = "" if self._track is None else str(self._track.path.parent)
        filename, _filter = QFileDialog.getOpenFileName(
            self,
            words.COVERS_PICKER_CHOOSE_IMAGE(),
            start,
            words.COVERS_PICKER_FILE_TYPES() + " (*.jpg *.jpeg *.png)",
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
            self.file_info.setText(words.COVERS_PICKER_FILE_SIZE())
            self.changed.emit()
            return
        if self._defer_file_reads:
            self.file_info.setText(words.COVERS_PICKER_CHECKED())
            self.changed.emit()
            return
        try:
            image = read_reviewer_image_file(Path(text))
        except (ReviewerArtworkError, OSError, ValueError) as exc:
            self._file_problem = str(exc) or type(exc).__name__
            self.file_info.setText(words.COVERS_PICKER_INVALID(error=str(self._file_problem)))
            self.file_info.setProperty("tone", "danger")
        else:
            expected = self._file_expected_sha256
            if expected is not None and image.sha256 != expected:
                self._file_problem = words.COVERS_PICKER_CHANGED()
                self.file_info.setText(words.COVERS_PICKER_INVALID(error=str(self._file_problem)))
                self.file_info.setProperty("tone", "danger")
            else:
                self._file_sha256 = image.sha256
                self.file_info.setText(
                    words.COVERS_PICKER_INFO(
                        size=_size(image.image.width, image.image.height),
                        kind=image.image.content_type,
                        storage=storage_size(len(image.image.data)),
                    )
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
        self._show_search_words()
        self.changed.emit()

    def _values_changed(self) -> None:
        self._show_search_words()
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
            self.discovered_status.setText(words.COVERS_PICKER_REQUEST_ALBUM())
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
            self.discovered_status.setText(words.COVERS_PICKER_REQUEST_NAME())
            return
        self.search_requested.emit({"representative": True, **values})

    def set_discovery(
        self,
        discovery: ArtworkDiscovery | None,
        values: Mapping[str, Any] | None,
        text: str,
        pictures: Mapping[int, QImage] | None = None,
    ) -> None:
        """List a discovery's images (``values``: the album values it searched, else None).
        ``pictures`` (0.9.9): the thumbnails by their place, already decoded off the window's
        thread (``scaled_cover``)."""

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
        for place, candidate in enumerate(candidates):
            caption = candidate_caption(candidate, recommended=candidate is recommended)
            item = QListWidgetItem(caption)
            source = (
                candidate.image.provider_url
                if candidate_representative_kind(candidate) == SHOW_POSTER_KIND
                else candidate.image.image_url
            )
            item.setToolTip(
                caption
                if candidate_representative_kind(candidate)
                else f"{caption}\n{source or candidate.image.image_url}"
            )
            item.setData(Qt.ItemDataRole.AccessibleTextRole, caption)
            if pictures is not None:
                if (image := pictures.get(place)) is not None:
                    item.setIcon(QIcon(QPixmap.fromImage(image)))
            elif candidate.thumbnail is not None:
                pixmap = scaled_pixmap(candidate.thumbnail.data, _THUMBNAIL_SIZE, ratio)
                if pixmap is not None:
                    item.setIcon(QIcon(pixmap))
            self.discovered_list.addItem(item)
        if recommended is not None and self._select_recommended:
            self.discovered_list.setCurrentRow(candidates.index(recommended))
        self.discovered_status.setText(text)
        if self._compact:
            self.discovered_list.setVisible(bool(candidates))
            self._fold_search(folded=bool(candidates) or not self.change_search.isChecked())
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
            f'<a href="{escape(source, quote=True)}">{escape(words.COVERS_PICKER_COMMONS())}</a>'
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
                return words.COVERS_PICKER_REQUEST_FILE()
            if self._file_problem is not None:
                return words.COVERS_PICKER_UNUSABLE(error=self._file_problem)
            if self._file_sha256 is None and not self._defer_file_reads:
                return words.COVERS_PICKER_READ_FIRST()
        elif key == "url":
            if not self.url_edit.text().strip().startswith("https://"):
                return words.COVERS_PICKER_REQUEST_URL()
            if self._compact:
                try:
                    reviewer_url_provider(reviewer_image_url(self.url_edit.text().strip()))
                except (ReviewerArtworkError, ValueError):
                    return words.COVER_SITE()
            sha = self.url_sha_edit.text().strip()
            if sha and not _SHA256.fullmatch(sha):
                return words.COVERS_PICKER_INVALID_CODE()
            if self._require_url_sha256 and not sha:
                return words.COVERS_PICKER_NEED_CODE()
        elif key == "store":
            if self.saved_list.currentItem() is None:
                return words.COVERS_PICKER_REQUEST_SAVED()
        elif key == "discovered":
            if self.selected_candidate() is None:
                return words.COVERS_PICKER_REQUEST_FOUND()
        elif key != "keep_current":
            return words.COVERS_PICKER_REQUEST_SOURCE()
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
            return words.COVERS_PICKER_KEEP_NOW()
        if key == "file":
            return words.COVERS_PICKER_CHOSEN_FILE(path=self.file_edit.text().strip())
        if key == "url":
            return words.COVERS_PICKER_CHOSEN_URL(url=self.url_edit.text().strip())
        if key == "store":
            return words.COVERS_PICKER_CHOSEN_SAVED()
        candidate = self.selected_candidate()
        if candidate is None:
            return words.COVERS_PICKER_CHOSEN_FOUND()
        if self._compact:
            return candidate_caption(candidate)
        return words.COVERS_PICKER_CHOSEN(
            label=candidate_caption(candidate), url=candidate.image.image_url
        )


__all__ = [
    "COMPACT_COVER",
    "COVER_SOURCES",
    "CoverOnlyTrack",
    "CoverPrefill",
    "CoverSourcePicker",
    "candidate_caption",
    "cover_backup_note",
    "cover_undo_spec",
    "cover_write_spec",
    "representative_label",
    "scaled_cover",
    "scaled_pixmap",
    "see_through",
]
