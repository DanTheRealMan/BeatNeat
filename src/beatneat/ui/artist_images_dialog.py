"""Artist image Gallery and exact destination confirmation for Review."""

from __future__ import annotations

import base64
from binascii import Error as Base64Error
from collections import deque
from collections.abc import Callable
from html import escape
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

from PySide6.QtCore import QSize, Qt, Signal, Slot
from PySide6.QtGui import QImage, QKeySequence, QPixmap, QResizeEvent, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.domain.release_identity import canonical_uuid
from beatneat.ui.action_availability import report_blocker, set_action_blocker, waits_for
from beatneat.ui.design_system import GlyphLabel
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.image_decode import decode_image
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.table_widgets import attach_empty_state
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

_DISCOVER = "artwork.artist_images.discover"
_THUMBNAIL = "artwork.artist_images.thumbnail"
_PREVIEW = "artwork.artist_images.preview"
_EXECUTE = "artwork.artist_images.execute"
_UNDO = "artwork.artist_images.undo"
_TILE_SIZE = QSize(194, 202)
_SOURCE_HOSTS = frozenset({"commons.wikimedia.org", "fanart.tv", "www.theaudiodb.com"})
_LICENCE_HOSTS = _SOURCE_HOSTS | {"creativecommons.org", "www.gnu.org", "gnu.org", "artlibre.org"}


class _Service(Protocol):
    def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]: ...


class ArtistImagesDialog(QDialog):
    """Select a portrait, review its credit and save it only after exact confirmation."""

    changed = Signal()

    def __init__(
        self,
        service_factory: Callable[[], _Service],
        path: Path,
        *,
        write_blocker: Callable[[], str | None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("artistImagesDialog")
        self.setWindowTitle("Artist images")
        screen = self.screen().availableGeometry()
        wide = screen.width() >= 1600
        self.resize(
            min(1460 if wide else 1180, screen.width() - 32), min(830, screen.height() - 20)
        )
        self._factory = service_factory
        self._path = path
        self._write_blocker = write_blocker
        self._review: dict[str, Any] | None = None
        self._receipt: dict[str, Any] | None = None
        self._tiles: dict[str, _GalleryTile] = {}
        self._pending_thumbnails: deque[str] = deque()
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._complete)
        self._runner.failed.connect(self._failed)
        self._runner.busy_changed.connect(self._buttons)
        self._thumbnail_runner = TaskRunner(self)
        self._thumbnail_runner.succeeded.connect(self._show_thumbnail)
        self._thumbnail_runner.failed.connect(self._thumbnail_failed)

        body = QVBoxLayout(self)
        header = QHBoxLayout()
        header.setSpacing(14)
        self.artist = _label("Artist images", "MusicBrainz artist", self)
        self.artist.setProperty("typeStyle", "title")
        header.addWidget(self.artist)
        self.identity = _label(
            "Search for the scanned track's album artist.", "Matched MusicBrainz artist", self
        )
        self.identity.setOpenExternalLinks(True)
        self.identity.setTextInteractionFlags(
            Qt.TextInteractionFlag.LinksAccessibleByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByKeyboard
        )
        header.addWidget(self.identity, 1)
        body.addLayout(header)
        toolbar = QHBoxLayout()
        self.commons = QCheckBox("Include Wikimedia Commons", self)
        self.commons.setMinimumHeight(24)
        self.commons.setToolTip("Also look up the image linked to this artist in Wikidata.")
        self.search = _button("Find artist images", self)
        toolbar.addWidget(self.commons)
        toolbar.addStretch(1)
        toolbar.addWidget(self.search)
        body.addLayout(toolbar)

        gallery = QHBoxLayout()
        self.images = QListWidget(self)
        self.images.setObjectName("artistImageResults")
        self.images.setAccessibleName("Artist image results")
        self.images.setViewMode(QListView.ViewMode.IconMode)
        self.images.setMovement(QListView.Movement.Static)
        self.images.setResizeMode(QListView.ResizeMode.Adjust)
        self.images.setGridSize(_TILE_SIZE)
        self.images.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.images.setMinimumWidth(408)
        gallery.addWidget(self.images, 3)
        self._empty = attach_empty_state(
            self.images,
            "Find images for this track's MusicBrainz album artist.",
            action_text="Find artist images",
            action=self._search,
        )
        panel = QFrame(self)
        panel.setObjectName("artistImageDetailPanel")
        selected = QVBoxLayout(panel)
        comparison = QHBoxLayout()
        self.current_picture = _picture_column(comparison, panel, "Current image")
        self.picture = _picture_column(comparison, panel, "Proposed image")
        self.picture.set_empty("Choose an image to compare.")
        selected.addLayout(comparison, 1)
        credit_scroll = QScrollArea(panel)
        credit_scroll.setObjectName("artistImageCredit")
        credit_scroll.setAccessibleName("Image source, licence and attribution")
        credit_scroll.setWidgetResizable(True)
        credit_scroll.setFixedHeight(126)
        credit_panel = QWidget(credit_scroll)
        credit_panel.setObjectName("artistImageCreditPanel")
        credit_form = QFormLayout(credit_panel)
        credit_form.setContentsMargins(8, 6, 8, 6)
        credit_form.setVerticalSpacing(3)
        self.credit = {
            name: _label("", name, credit_panel)
            for name in (
                "Source",
                "Title",
                "Author",
                "Licence",
                "Source page",
                "Credit",
                "Restrictions",
            )
        }
        self._credit_form = credit_form
        for name, value in self.credit.items():
            credit_form.addRow(name, value)
        credit_scroll.setWidget(credit_panel)
        selected.addWidget(credit_scroll)
        self._show_credit({})
        gallery.addWidget(panel, 4)
        body.addLayout(gallery, 1)

        form = QFormLayout()
        self.destination = QComboBox(self)
        self.destination.setAccessibleName("Artist image destination")
        self.destination.setMinimumHeight(24)
        self.destination.addItem("Artist folder", "folder")
        form.addRow("Save to", self.destination)
        self.personal = QCheckBox(self)
        self.personal.setMinimumHeight(24)
        self.personal.hide()
        form.addRow(self.personal)
        body.addLayout(form)

        self.change = _label("", "Reviewed image change", self)
        self.change.setProperty("typeStyle", "bodyStrong")
        self.change.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.change.hide()
        body.addWidget(self.change)
        self.status = _label(
            "Find images to see their source and licence.", "Artist image status", self
        )
        self.status.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        body.addWidget(self.status)
        actions = QHBoxLayout()
        self.preview = _button("Preview save", self)
        self.preview.setProperty("kind", "primary")
        self.apply = _button("Save image", self)
        self.apply.setProperty("kind", "write")
        self.undo = _button("Undo", self)
        self.close_button = _button("Close", self)
        for button, key in (
            (self.commons, "W"),
            (self.search, "F"),
            (self.preview, "P"),
            (self.apply, "S"),
            (self.undo, "U"),
            (self.close_button, "C"),
        ):
            button.setShortcut(QKeySequence(f"Alt+{key}"))
        self._destination_shortcut = QShortcut(QKeySequence("Alt+T"), self)
        self._destination_shortcut.activated.connect(self.destination.setFocus)
        actions.addWidget(self.preview)
        actions.addWidget(self.apply)
        actions.addWidget(self.undo)
        actions.addStretch(1)
        actions.addWidget(self.close_button)
        body.addLayout(actions)

        self.commons.toggled.connect(self._clear_gallery)
        self.search.clicked.connect(self._search)
        self.images.currentItemChanged.connect(self._selection_changed)
        self.destination.currentIndexChanged.connect(self._clear_review)
        self.personal.toggled.connect(self._clear_review)
        self.preview.clicked.connect(self._preview)
        self.apply.clicked.connect(self._apply)
        self.undo.clicked.connect(self._undo)
        self.close_button.clicked.connect(self.reject)
        self._buttons()
        self.search.setFocus()
        self._clear_review()

    @Slot()
    def _clear_gallery(self) -> None:
        self._thumbnail_runner.discard()
        self._pending_thumbnails.clear()
        self._tiles.clear()
        self.images.clear()
        self._empty.set_action(self._search)
        self._empty.set_message(
            "Find images for this track's MusicBrainz album artist.",
            action_text="Find artist images",
        )
        self._show_credit({})
        self.picture.set_empty("Choose an image to compare.")
        self.artist.setText("Artist images")
        self.identity.setTextFormat(Qt.TextFormat.PlainText)
        self.identity.setText("Search for the scanned track's album artist.")
        self._clear_review()
        self.status.setText("Find images with the selected sources.")

    @Slot()
    def _search(self) -> None:
        if report_blocker(self._busy_reason(), self.status.setText):
            return
        self._clear_gallery()
        self._empty.set_message("")
        self._start(_DISCOVER, self._source_arguments(), "Checking the exact MusicBrainz artist…")

    def _search_with_commons(self) -> None:
        self.commons.setChecked(True)
        self._search()

    def _source_arguments(self) -> dict[str, Any]:
        return {"path": str(self._path), "include_wikimedia": self.commons.isChecked()}

    def _selected(self) -> dict[str, Any] | None:
        item = self.images.currentItem()
        data = None if item is None else item.data(Qt.ItemDataRole.UserRole)
        return data if isinstance(data, dict) else None

    @Slot()
    def _selection_changed(self) -> None:
        selected = self._selected()
        self.personal.setChecked(False)
        self.personal.setVisible(
            bool(
                selected
                and selected.get("save_allowed")
                and selected.get("requires_personal_use_confirmation")
            )
        )
        self._clear_review()
        if selected is None:
            self.picture.set_empty("Choose an image to compare.")
            return
        provider = str(selected["provider_name"])
        self.personal.setText(f"I have permission to use this {provider} image in my own library.")
        if selected.get("license_restricted"):
            self.status.setText("The licence restricts saving this image. Choose another image.")
        elif not selected.get("save_allowed"):
            self.status.setText("Discovery only. Choose an image with a stated reuse licence.")
        elif selected.get("requires_personal_use_confirmation"):
            self.status.setText("Confirm personal use before previewing this image.")
        else:
            self.status.setText("Preview the selected artist image before saving.")

    @Slot()
    def _clear_review(self) -> None:
        if self._review is not None:
            self.status.setText("Preview the updated choice before saving.")
        self._review = None
        self.change.hide()
        destination = {
            "plex": "Plex artist poster",
            "navidrome": "Navidrome artist picture",
            "kodi": "Kodi artist picture",
        }.get(self.destination.currentData(), "artist-folder image")
        self.current_picture.setAccessibleName(f"Current {destination}")
        self.current_picture.set_empty(f"Preview save to compare the current {destination}.")
        if selected := self._selected():
            self._show_proposed_thumbnail(selected)
            self._show_credit(selected)
        self._buttons()

    @Slot()
    def _preview(self) -> None:
        selected = self._selected()
        if report_blocker(self._preview_blocker(selected), self.status.setText) or selected is None:
            return
        self._clear_review()
        self._start(
            _PREVIEW,
            {
                **self._source_arguments(),
                "selection_id": selected["selection_id"],
                "destination": self.destination.currentData(),
                "replace_existing": self.destination.currentData()
                in {"folder", "navidrome", "kodi"},
                "personal_use_confirmed": self.personal.isChecked(),
            },
            "Preparing the exact image and checking the destination…",
        )

    @Slot()
    def _apply(self) -> None:
        preview = self._review
        reason = self._preview_blocker(self._selected())
        if preview is None and not reason:
            reason = "Preview the image before saving."
        if (
            report_blocker(reason or self._write_blocker() or "", self.status.setText)
            or preview is None
        ):
            return
        if confirm_write(self, _save_confirmation(preview)):
            if self._review is not preview:
                self.status.setText("The image choice changed. Preview it again before saving.")
                return
            self._start(
                _EXECUTE,
                {"confirmation_id": preview["confirmation_id"]},
                "Saving the reviewed image…",
            )

    @Slot()
    def _undo(self) -> None:
        receipt = self._receipt
        reason = self._busy_reason()
        if receipt is None and not reason:
            reason = "There is no saved artist image to undo."
        if (
            report_blocker(reason or self._write_blocker() or "", self.status.setText)
            or receipt is None
        ):
            return
        spec = WriteConfirmationSpec(
            "Undo artist image",
            "Restore the artist image that was here before this write.",
            (),
            ("Verify the current image.", "Save a recovery copy and restore the previous state."),
            scope=str(receipt["target"]),
            kind="change" if receipt["destination"] == "plex" else "write",
            eyebrow="Changes Plex" if receipt["destination"] == "plex" else "Changes files",
        )
        if confirm_write(self, spec):
            self._start(
                _UNDO, {"operation_id": receipt["operation_id"]}, "Restoring the artist image…"
            )

    def _start(self, operation: str, arguments: dict[str, Any], message: str) -> None:
        if report_blocker(self._busy_reason(), self.status.setText):
            return
        if operation in {_PREVIEW, _EXECUTE, _UNDO} and (blocked := self._write_blocker()):
            self.status.setText(blocked)
            return
        factory = self._factory

        def work(_progress: Progress) -> object:
            return _invoke_service(factory, operation, arguments)

        if self._runner.start(operation, work):
            self.status.setText(message)

    def _busy_reason(self) -> str:
        if not self._runner.busy:
            return ""
        job = {
            _DISCOVER: "the artist image search",
            _PREVIEW: "the artist image preview",
            _EXECUTE: "saving the artist image",
            _UNDO: "restoring the artist image",
        }.get(self._runner.phase, "the artist image job")
        return waits_for(job)

    def _preview_blocker(self, selected: dict[str, Any] | None) -> str:
        if reason := self._busy_reason():
            return reason
        if selected is None:
            return "Choose an artist image to preview."
        if not selected.get("save_allowed"):
            return "Choose an image with a stated reuse licence."
        if selected.get("requires_personal_use_confirmation") and not self.personal.isChecked():
            return "Confirm personal use before previewing this image."
        return ""

    @Slot()
    def _buttons(self) -> None:
        busy = self._busy_reason()
        selected = self._selected()
        reason = self._preview_blocker(selected)
        for control in (self.search, self.commons, self.images, self.personal, self.close_button):
            set_action_blocker(control, busy)
        set_action_blocker(
            self.destination, busy or ("Choose an artist image first." if selected is None else "")
        )
        set_action_blocker(self.preview, reason)
        set_action_blocker(
            self.apply,
            reason or ("Preview the image before saving." if self._review is None else ""),
        )
        set_action_blocker(
            self.undo,
            busy or ("There is no saved artist image to undo." if self._receipt is None else ""),
        )

    @Slot(str, object)
    def _complete(self, operation: str, result: object) -> None:
        if not isinstance(result, dict):
            self._failed(operation, "The artist image operation returned an unexpected response.")
            return
        if operation == _DISCOVER:
            self._show_results(result)
        elif operation == _PREVIEW and result.get("status") == "ready":
            selected = self._selected()
            source = result["source"]
            if (
                selected is None
                or result["destination"] != self.destination.currentData()
                or source["selection_id"] != selected["selection_id"]
            ):
                self._failed(operation, "The image or destination changed. Preview it again.")
                return
            proposed = _image_data(result.get("preview_png_base64"))
            if proposed.isNull():
                self._failed(operation, "The exact save preview could not be displayed.")
                return
            self.picture.set_image(QPixmap.fromImage(proposed))
            current = _image_data(result.get("current_preview_png_base64"))
            if not current.isNull():
                self.current_picture.set_image(QPixmap.fromImage(current))
            else:
                message = (
                    "The current image could not be displayed."
                    if result.get("existing") is not None
                    else "No current image"
                )
                self.current_picture.set_empty(message)
            self._show_credit(source)
            self._review = result
            action = (
                "Replace the current image" if result["action"] == "replace" else "Save a new image"
            )
            self.change.setText(f"{action} · {result['target']}")
            self.change.show()
            self.status.setText("Preview ready. Save image opens the confirmation.")
        elif operation == _EXECUTE and result.get("status") == "committed":
            self._clear_review()
            self._receipt = result
            self.status.setText(f"Saved and verified the artist image at {result['target']}.")
            self.changed.emit()
        elif operation == _UNDO and result.get("status") == "undone":
            self._receipt = None
            self._clear_review()
            self.status.setText("Undo complete. The previous state was verified.")
            self.changed.emit()
        else:
            self._review = None
            self.change.hide()
            self.status.setText("The change stopped. Check the artist image receipt in Activity.")
            self.changed.emit()
        self._buttons()

    def _show_results(self, result: dict[str, Any]) -> None:
        artist = result["artist"]
        self.artist.setText(str(artist["name"]))
        artist_id = canonical_uuid(artist["id"])
        if artist_id is not None:
            _set_credit_value(
                self.identity,
                "Matched in MusicBrainz",
                f"https://musicbrainz.org/artist/{artist_id}",
            )
        self.destination.clear()
        self.destination.addItem("Artist folder", "folder")
        if result.get("navidrome_available"):
            self.destination.addItem("Navidrome artist picture", "navidrome")
        if result.get("kodi_available"):
            self.destination.addItem("Kodi artist picture", "kodi")
        if result.get("plex_available"):
            self.destination.addItem("Plex artist poster", "plex")
        for image in result["images"]:
            selection_id = str(image["selection_id"])
            item = QListWidgetItem()
            item.setSizeHint(_TILE_SIZE - QSize(4, 4))
            item.setData(Qt.ItemDataRole.UserRole, image)
            self.images.addItem(item)
            tile = _GalleryTile(item, image, self.images)
            self.images.setItemWidget(item, tile)
            self._tiles[selection_id] = tile
            self._pending_thumbnails.append(selection_id)
        count = self.images.count()
        outcome = (
            f"Found {count} artist {'image' if count == 1 else 'images'}."
            if count
            else "The selected sources returned no images for this artist."
        )
        if result.get("unavailable_sources"):
            outcome += " Some sources could not be reached."
        self.status.setText(outcome)
        if count:
            self.images.setCurrentRow(0)
            self.images.setFocus()
            self._thumbnail_runner.replace_when_idle(self._load_next_thumbnail)
        elif not self.commons.isChecked():
            self._empty.set_action(self._search_with_commons)
            self._empty.set_message(
                "The selected sources returned no images for this artist.",
                action_text="Search with Wikimedia Commons",
            )
        else:
            self._empty.set_action(self._search)
            self._empty.set_message(outcome, action_text="Search again")

    def _load_next_thumbnail(self) -> None:
        if not self._pending_thumbnails:
            return
        selection_id = self._pending_thumbnails.popleft()
        args = {**self._source_arguments(), "selection_id": selection_id}
        factory = self._factory

        def work(_progress: Progress) -> object:
            result = _invoke_service(factory, _THUMBNAIL, args)
            if result.get("selection_id") != selection_id:
                raise ValueError("The thumbnail did not match the requested artist image.")
            image = _image_data(result.get("data_base64"))
            if image.isNull():
                return image, ""
            dimensions = f"{image.width():,} \N{MULTIPLICATION SIGN} {image.height():,} px"
            scaled = image.scaled(
                380,
                380,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            return scaled, dimensions

        self._thumbnail_runner.start(selection_id, work)

    @Slot(str, object)
    def _show_thumbnail(self, selection_id: str, result: object) -> None:
        if not isinstance(result, tuple):
            self._set_thumbnail(selection_id, QPixmap(), "")
            return
        image, dimensions = result
        self._set_thumbnail(selection_id, QPixmap.fromImage(image), dimensions)

    @Slot(str, str)
    def _thumbnail_failed(self, selection_id: str, _message: str) -> None:
        self._set_thumbnail(selection_id, QPixmap(), "")

    def _set_thumbnail(self, selection_id: str, image: QPixmap, dimensions: str) -> None:
        if tile := self._tiles.get(selection_id):
            tile.set_thumbnail(image, dimensions)
            selected = self._selected()
            if (
                selected is not None
                and selected["selection_id"] == selection_id
                and self._review is None
            ):
                self._show_proposed_thumbnail(selected)
        self._load_next_thumbnail()

    def _show_proposed_thumbnail(self, selected: dict[str, Any]) -> None:
        tile = self._tiles.get(str(selected["selection_id"]))
        if tile is None or not tile.thumbnail_loaded:
            self.picture.set_empty("Loading the selected image…")
        elif tile.image.isNull():
            self.picture.set_empty("The thumbnail is unavailable.")
        else:
            self.picture.set_image(tile.image)

    def _show_credit(self, image: dict[str, Any]) -> None:
        provider = image.get("provider_name")
        licence = _public_link(image.get("license_url"), _LICENCE_HOSTS)
        source = _public_link(image.get("source_url"), _SOURCE_HOSTS)
        values = {
            "Source": (provider, None),
            "Title": (image.get("title"), None),
            "Author": (image.get("author"), None),
            "Licence": (image.get("license_label"), licence),
            "Source page": (f"Open {provider} source page" if source else None, source),
            "Credit": (image.get("credit"), None),
            "Restrictions": (image.get("restrictions"), None),
        }
        for name, (text, url) in values.items():
            label = self.credit[name]
            self._credit_form.setRowVisible(
                label, name not in {"Credit", "Restrictions"} or bool(text)
            )
            _set_credit_value(label, text, url)

    @Slot(str, str)
    def _failed(self, operation: str, message: str) -> None:
        if operation == _DISCOVER:
            self._empty.set_action(self._search)
            self._empty.set_message(message, action_text="Search again")
        self.status.setText(message)
        self._buttons()

    def reject(self) -> None:
        if report_blocker(self._busy_reason(), self.status.setText):
            return
        self._pending_thumbnails.clear()
        self._thumbnail_runner.replace_when_idle(super().reject)


class _GalleryTile(QWidget):
    def __init__(self, item: QListWidgetItem, image: dict[str, Any], parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._item = item
        self.image = QPixmap()
        self.thumbnail_loaded = False
        provider = str(image["provider_name"])
        self._title = str(image.get("title") or provider)
        self._provider = provider
        licence = str(image["license_label"])
        discovery_only = not image.get("save_allowed")
        self._licence = licence
        if discovery_only:
            reason = "Reuse restricted" if image.get("license_restricted") else "Licence not stated"
            self._licence = f"Discovery only · {reason}"
        width, height = image.get("original_width"), image.get("original_height")
        self._original_size = (
            f"Original · {width:,} \N{MULTIPLICATION SIGN} {height:,} px"
            if type(width) is int and type(height) is int and width > 0 and height > 0
            else ""
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 5)
        layout.setSpacing(2)
        self._thumbnail = _label("Loading thumbnail…", "Artist image thumbnail", self)
        self._thumbnail.setObjectName("artistImageThumbnail")
        self._thumbnail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._thumbnail.setFixedHeight(98)
        layout.addWidget(self._thumbnail)
        source = _label(provider, "Image source", self)
        source.setProperty("typeStyle", "bodyStrong")
        layout.addWidget(source)
        self._dimensions = _label(self._original_size or "Checking size…", "Image dimensions", self)
        self._dimensions.setProperty("typeStyle", "caption")
        layout.addWidget(self._dimensions)
        needs_review = discovery_only or not image.get("license_name")
        chip = GlyphLabel("!" if needs_review else "", self._licence, self)
        chip.setObjectName("artistImageLicence")
        chip.setProperty("typeStyle", "caption")
        chip.setProperty("tone", "neutral" if needs_review else "ok")
        chip.setProperty("emphasis", "solid")
        chip.setTextFormat(Qt.TextFormat.PlainText)
        chip.setWordWrap(True)
        chip.setAccessibleName(self._licence)
        layout.addWidget(chip, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addStretch()
        self._describe(self._dimensions.text())

    def _describe(self, dimensions: str) -> None:
        description = f"{self._title}. {self._provider}. {dimensions}. {self._licence}."
        self._item.setData(Qt.ItemDataRole.AccessibleTextRole, description)
        self._item.setToolTip(description)

    def set_thumbnail(self, pixmap: QPixmap, dimensions: str) -> None:
        self.image = pixmap
        self.thumbnail_loaded = True
        if pixmap.isNull():
            self._thumbnail.setText("Thumbnail unavailable")
        else:
            self._thumbnail.setPixmap(
                pixmap.scaled(
                    174,
                    94,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        self._dimensions.setText(
            self._original_size or (f"Preview · {dimensions}" if dimensions else "Size unavailable")
        )
        self._describe(self._dimensions.text())


class _ComparisonPicture(QLabel):
    def __init__(self, title: str, parent: QWidget) -> None:
        super().__init__(parent)
        self._image = QPixmap()
        self.setObjectName("artistImageComparison")
        self.setAccessibleName(title)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumHeight(230)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)

    def set_empty(self, message: str) -> None:
        self._image = QPixmap()
        self.setText(message)

    def set_image(self, pixmap: QPixmap) -> None:
        self._image = pixmap
        self._fit()

    def _fit(self) -> None:
        if not self._image.isNull():
            box = self.contentsRect()
            self.setPixmap(
                self._image.scaled(
                    min(box.width(), 370),
                    min(box.height(), 370),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit()


def _picture_column(row: QHBoxLayout, parent: QWidget, title: str) -> _ComparisonPicture:
    column = QVBoxLayout()
    heading = _label(title, title, parent)
    heading.setProperty("typeStyle", "heading")
    column.addWidget(heading)
    picture = _ComparisonPicture(title, parent)
    column.addWidget(picture, 1)
    row.addLayout(column, 1)
    return picture


def _image_data(encoded: object) -> QImage:
    if not isinstance(encoded, str) or len(encoded) > 2_700_000 or not encoded:
        return QImage()
    try:
        # 0.8.65: also on the thumbnail worker (ui/image_decode).
        return decode_image(base64.b64decode(encoded, validate=True))
    except Base64Error:
        return QImage()


def _invoke_service(
    factory: Callable[[], _Service], operation: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    service = factory()
    try:
        return service.invoke(operation, arguments)
    finally:
        close = getattr(service, "close", None)
        if callable(close):
            close()


def _public_link(value: object, hosts: frozenset[str]) -> str | None:
    if (
        not isinstance(value, str)
        or len(value) > 2048
        or not value.isascii()
        or any(ord(character) < 33 or character == "\\" for character in value)
    ):
        return None
    try:
        url = urlsplit(value)
        if (
            url.scheme == "https"
            and url.hostname in hosts
            and url.username is None
            and url.password is None
            and url.port in {None, 443}
        ):
            return value
    except ValueError:
        pass
    return None


def _set_credit_value(label: QLabel, text: object, url: str | None) -> None:
    if url and text:
        label.setTextFormat(Qt.TextFormat.RichText)
        label.setTextInteractionFlags(
            Qt.TextInteractionFlag.LinksAccessibleByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByKeyboard
        )
        label.setOpenExternalLinks(True)
        label.setMinimumHeight(24)
        label.ensurePolished()
        accent = theme_tokens(label)["accent2"]
        label.setText(
            f'<a href="{escape(url, quote=True)}" style="color: {accent}">{escape(str(text))}</a>'
        )
    else:
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        label.setOpenExternalLinks(False)
        label.setMinimumHeight(0)
        label.setText(str(text or "—"))


def _save_confirmation(preview: dict[str, Any]) -> WriteConfirmationSpec:
    source = preview["source"]
    target = str(preview["target"])
    existing = preview.get("existing")
    previous = None if existing is None else str(existing["identity"]["sha256_hex"])
    personal = bool(preview.get("personal_use_confirmed"))
    provider = str(source["provider_name"])
    summary = (
        f"Save this {provider} image for personal use in your own library."
        if personal
        else f"Save the artist image from {provider}."
    )
    return WriteConfirmationSpec(
        "Save artist image",
        summary,
        (
            ChangeRow(target, "Image SHA-256", previous, str(preview["sha256"])),
            ChangeRow(target, "Source licence", None, str(source["license_label"])),
        ),
        (
            "Verify the exact artist and image.",
            "Save any previous image for Undo.",
            "Read back the result.",
        ),
        scope=target,
        kind="change" if preview["destination"] == "plex" else "write",
        eyebrow="Changes Plex" if preview["destination"] == "plex" else "Changes files",
        reversibility="Undo is available from the artist image receipt in Activity.",
        extra_details=_credit_text(source),
        extra_details_name="Source and attribution",
    )


def _credit_text(image: dict[str, Any]) -> str:
    return "\n".join(
        str(value)
        for value in (
            image.get("provider_name"),
            image.get("title"),
            image.get("license_label"),
            image.get("author"),
            image.get("credit"),
            image.get("source_url"),
            image.get("original_source_url"),
            image.get("license_url"),
            image.get("restrictions"),
        )
        if value
    )


def _label(text: str, name: str, parent: QWidget) -> QLabel:
    label = QLabel(text, parent)
    label.setAccessibleName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _button(text: str, parent: QWidget) -> QPushButton:
    button = QPushButton(text, parent)
    button.setMinimumHeight(24)
    button.setAutoDefault(False)
    return button
