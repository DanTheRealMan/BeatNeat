from __future__ import annotations

from base64 import b64encode
from io import BytesIO
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QListView
from pytestqt.qtbot import QtBot

from beatneat.ui import artist_images_dialog
from beatneat.ui.artist_images_dialog import ArtistImagesDialog
from beatneat.ui.write_confirmation import WriteConfirmationSpec

_ARTIST = "01234567-0123-4123-8123-012345678901"
_SELECTION = "a" * 64
_CONFIRMATION = "b" * 32
_RECEIPT = "c" * 32


def test_artist_gallery_names_rights_and_confirms_exact_save_and_undo(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    messages: list[str] = []
    output = BytesIO()
    Image.new("RGB", (220, 220), "blue").save(output, format="PNG")
    encoded = b64encode(output.getvalue()).decode("ascii")
    target = "North Quay • Plex artist 22 • Library 1"
    candidate = {
        "provider_name": "Fanart.tv",
        "selection_id": _SELECTION,
        "license_label": "Licence not stated",
        "author": "Fixture Photographer",
        "title": "Harbour portrait",
        "license_url": "https://credentials@example.test/licence",
        "original_width": 880,
        "original_height": 880,
        "source_url": f"https://fanart.tv/artist/{_ARTIST}",
        "save_allowed": True,
        "requires_personal_use_confirmation": True,
    }

    class Service:
        def invoke(self, name: str, options: dict[str, Any]) -> dict[str, Any]:
            calls.append((name, options))
            action = name.split(".")[-1]
            if action == "discover":
                return {
                    "artist": {"name": "North Quay", "id": _ARTIST},
                    "images": [candidate],
                    "plex_available": True,
                    "kodi_available": True,
                }
            if action == "thumbnail":
                return {
                    "selection_id": _SELECTION,
                    "data_base64": encoded,
                    "width": 220,
                    "height": 220,
                }
            if action == "preview":
                return {
                    "status": "ready",
                    "confirmation_id": _CONFIRMATION,
                    "target": target,
                    "action": "replace",
                    "destination": "plex",
                    "existing": {"identity": {"sha256_hex": "2" * 64}},
                    "sha256": "1" * 64,
                    "preview_png_base64": encoded,
                    "current_preview_png_base64": encoded,
                    "personal_use_confirmed": True,
                    "source": candidate,
                }
            if action == "execute":
                return {
                    "status": "committed",
                    "operation_id": _RECEIPT,
                    "target": target,
                    "destination": "plex",
                }
            return {"status": "undone"}

    def confirm(
        _dialog: ArtistImagesDialog, spec: WriteConfirmationSpec, **_options: object
    ) -> bool:
        messages.append(spec.plain_text())
        return True

    monkeypatch.setattr(artist_images_dialog, "confirm_write", confirm)
    path = Path("Library/North Quay/Album/Track.mp3")
    dialog = ArtistImagesDialog(Service, path, write_blocker=lambda: None)
    qtbot.addWidget(dialog)
    dialog.show()

    assert not dialog.commons.isChecked()
    assert not dialog.apply.isEnabled()
    assert not dialog.undo.isEnabled()
    dialog._apply()
    dialog._undo()
    assert not calls and not messages
    dialog.search.click()
    qtbot.waitUntil(lambda: dialog.images.count() == 1 and dialog.search.isEnabled())
    assert calls[0] == (
        "artwork.artist_images.discover",
        {"path": str(path), "include_wikimedia": False},
    )
    assert dialog.images.viewMode() == QListView.ViewMode.IconMode
    qtbot.waitUntil(
        lambda: (
            "Original · 880 \N{MULTIPLICATION SIGN} 880 px"
            in dialog.images.item(0).data(Qt.ItemDataRole.AccessibleTextRole)
        )
    )
    assert dialog.credit["Title"].text() == "Harbour portrait"
    assert dialog.credit["Author"].text() == "Fixture Photographer"
    assert dialog.credit["Licence"].text() == "Licence not stated"
    assert "<a " in dialog.credit["Source page"].text()
    assert "Matched in MusicBrainz" in dialog.identity.text()
    assert _ARTIST not in dialog.identity.text().split(">")[1]
    assert all("&" not in button.text() for button in (dialog.search, dialog.preview, dialog.apply))
    assert dialog.search.shortcut().toString() == "Alt+F"
    assert not dialog.preview.isEnabled()
    assert "Confirm personal use" in dialog.status.text()
    assert "Fanart.tv" in dialog.personal.text()
    kodi = dialog.destination.findData("kodi")
    assert kodi >= 0
    assert dialog.destination.itemText(kodi) == "Kodi artist picture"
    dialog.destination.setCurrentIndex(kodi)
    assert "Kodi artist picture" in dialog.current_picture.accessibleName()
    dialog.destination.setCurrentIndex(dialog.destination.findData("plex"))
    dialog.personal.setChecked(True)
    dialog.preview.click()
    qtbot.waitUntil(dialog.apply.isEnabled)
    assert not dialog.current_picture.pixmap().isNull()
    assert not dialog.picture.pixmap().isNull()
    assert dialog.change.isVisible()
    assert dialog.change.text() == f"Replace the current image · {target}"
    dialog.destination.setCurrentIndex(0)
    assert not dialog.change.isVisible()
    assert not dialog.apply.isEnabled()
    assert dialog.current_picture.pixmap().isNull()
    dialog.destination.setCurrentIndex(dialog.destination.findData("plex"))
    dialog.preview.click()
    qtbot.waitUntil(dialog.apply.isEnabled)
    dialog.apply.click()
    qtbot.waitUntil(dialog.undo.isEnabled)
    assert calls[-1] == ("artwork.artist_images.execute", {"confirmation_id": _CONFIRMATION})
    assert "personal use in your own library" in messages[0]
    assert "Fanart.tv" in messages[0]
    assert target in messages[0]
    dialog.undo.click()
    qtbot.waitUntil(lambda: "Undo complete" in dialog.status.text())
    assert calls[-1] == ("artwork.artist_images.undo", {"operation_id": _RECEIPT})


def test_discovery_only_candidate_blocks_preview_and_save(qtbot: QtBot) -> None:
    calls: list[str] = []

    class ReadOnlyService:
        def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
            calls.append(operation)
            if operation.endswith(".discover"):
                return {
                    "artist": {"name": "North Quay", "id": _ARTIST},
                    "images": [
                        {
                            "provider_name": "Fanart.tv",
                            "selection_id": _SELECTION,
                            "license_label": "Licence not stated",
                            "save_allowed": False,
                            "requires_personal_use_confirmation": True,
                        }
                    ],
                }
            assert operation.endswith(".thumbnail")
            return {"selection_id": _SELECTION, "data_base64": ""}

    dialog = ArtistImagesDialog(
        ReadOnlyService, Path("Library/North Quay/Album/Track.mp3"), write_blocker=lambda: None
    )
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.search.click()
    qtbot.waitUntil(lambda: dialog.images.count() == 1 and dialog.search.isEnabled())
    assert "Discovery only · Licence not stated" in dialog.images.item(0).data(
        Qt.ItemDataRole.AccessibleTextRole
    )
    assert (
        dialog.images.itemWidget(dialog.images.item(0))
        .findChild(artist_images_dialog.GlyphLabel, "artistImageLicence")
        .glyph_shape
        is not None
    )
    assert "https://musicbrainz.org/artist/" in dialog.identity.text()
    assert not dialog.preview.isEnabled()
    assert not dialog.apply.isEnabled()
    dialog._preview()
    dialog._apply()
    qtbot.waitUntil(lambda: len(calls) == 2 and not dialog._thumbnail_runner.busy)


def test_artist_gallery_empty_state_offers_opt_in_search(qtbot: QtBot) -> None:
    sources: list[bool] = []

    class EmptyService:
        def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
            assert operation == "artwork.artist_images.discover"
            sources.append(arguments["include_wikimedia"])
            return {"artist": {"name": "North Quay", "id": _ARTIST}, "images": []}

    dialog = ArtistImagesDialog(
        EmptyService, Path("Library/North Quay/Album/Track.mp3"), write_blocker=lambda: None
    )
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog._empty.showing()
    dialog._empty.state.action.click()
    qtbot.waitUntil(lambda: dialog._empty.state.action.text() == "Search with Wikimedia Commons")
    dialog._empty.state.action.click()
    qtbot.waitUntil(lambda: dialog._empty.state.action.text() == "Search again")
    assert sources == [False, True]
    assert dialog.commons.isChecked()
    assert not dialog.preview.isEnabled()


def test_switching_sources_discards_an_in_flight_thumbnail(qtbot: QtBot) -> None:
    first_started, allow_first_to_finish = Event(), Event()
    alternate = "e" * 64

    def thumbnail(selection: str, color: str) -> dict[str, str]:
        output = BytesIO()
        Image.new("RGB", (50, 50), color).save(output, format="PNG")
        return {"selection_id": selection, "data_base64": b64encode(output.getvalue()).decode()}

    class Service:
        def invoke(self, operation: str, options: dict[str, Any]) -> dict[str, Any]:
            if operation.endswith(".discover"):
                return {
                    "artist": {"name": "North Quay", "id": _ARTIST},
                    "images": [
                        {
                            "selection_id": alternate
                            if options["include_wikimedia"]
                            else _SELECTION,
                            "provider_name": "Wikimedia Commons"
                            if options["include_wikimedia"]
                            else "Fanart.tv",
                            "license_label": "CC BY 4.0",
                            "save_allowed": True,
                        }
                    ],
                }
            if options["selection_id"] == _SELECTION:
                first_started.set()
                assert allow_first_to_finish.wait(3)
                return thumbnail(_SELECTION, "blue")
            assert options["selection_id"] == alternate
            return thumbnail(alternate, "red")

    dialog = ArtistImagesDialog(
        Service, Path("Library/North Quay/Album/Track.mp3"), write_blocker=lambda: None
    )
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.search.click()
    try:
        qtbot.waitUntil(first_started.is_set)
        assert dialog.search.isEnabled()
        dialog.commons.setChecked(True)
        dialog.search.click()
        qtbot.waitUntil(lambda: dialog.credit["Source"].text() == "Wikimedia Commons")
    finally:
        allow_first_to_finish.set()
    qtbot.waitUntil(lambda: not dialog.picture.pixmap().isNull())
    assert dialog.picture.pixmap().toImage().pixelColor(0, 0).name() == "#ff0000"
    assert "Preview · 50 \N{MULTIPLICATION SIGN} 50 px" in dialog.images.item(0).data(
        Qt.ItemDataRole.AccessibleTextRole
    )
    assert not dialog.apply.isEnabled()
