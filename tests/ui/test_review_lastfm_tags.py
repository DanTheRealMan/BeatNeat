"""Personal Last.fm Review lookup stays passive until requested and links its attribution."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import QCheckBox, QDialog, QLabel, QPlainTextEdit, QPushButton
from pytestqt.qtbot import QtBot
from tests.ui.test_v08xr_track_menus import _review_window

from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.config import UserSettings
from beatneat.db.inventory_scope import normalize_path
from beatneat.providers import lastfm_top_tags
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.ui.cover_only_dialog import CoverSourcePicker, cover_write_spec
from beatneat.ui.genre_settings import GenreSettingsGroup

_SOURCE = "https://www.last.fm/music/Synthetic+Artist/Synthetic+Album"


def test_lastfm_stays_disabled_while_attribution_is_pending(qtbot: QtBot, tmp_path: Path) -> None:
    opted_in = UserSettings(genre_lastfm_tags=True)
    group = GenreSettingsGroup(opted_in)
    checkbox = group.controls["genre_lastfm_tags"]
    assert isinstance(checkbox, QCheckBox)
    qtbot.addWidget(checkbox)
    assert not checkbox.isEnabled()
    assert not checkbox.isChecked()
    assert "approves the attribution badge" in checkbox.toolTip()
    assert group.values()["genre_lastfm_tags"] is True
    group.set_values(UserSettings())
    assert group.values()["genre_lastfm_tags"] is False

    window, _paths = _review_window(qtbot, tmp_path)
    window._user_settings = opted_in
    window.review_page.review_table.selectRow(0)
    window.review_selection_controller.sync_review_menu_actions()
    assert not window.review_page.review_lastfm_tags_action.isVisible()


def test_review_lastfm_requires_a_click_and_shows_linked_attribution(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lastfm_top_tags, "_ATTRIBUTION_APPROVED", True)
    window, _paths = _review_window(qtbot, tmp_path)
    calls: list[tuple[str, dict[str, Any]]] = []
    opened: list[str] = []

    class ServiceStub:
        def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
            calls.append((operation, arguments))
            return {
                "path": arguments["path"],
                "scope": arguments["scope"],
                "source_url": _SOURCE,
                "attribution": {
                    "text": "Powered by AudioScrobbler and Last.fm",
                    "url": "https://www.last.fm/",
                },
                "tags": [{"name": "<b>shoegaze</b>", "weighted_count": 63, "genre": "shoegaze"}],
            }

    def open_url(url: QUrl) -> bool:
        opened.append(url.toString())
        return True

    monkeypatch.setattr(window, "_create_ui_automation_service", ServiceStub)
    monkeypatch.setattr(QDesktopServices, "openUrl", open_url)
    page = window.review_page
    action = page.review_lastfm_tags_action
    assert not action.isVisible()
    window._user_settings = window._user_settings.model_copy(update={"genre_lastfm_tags": True})
    page.review_table.selectAll()
    window.review_selection_controller.sync_review_menu_actions()
    assert not action.isEnabled()
    page.review_table.selectRow(0)
    window.review_selection_controller.sync_review_menu_actions()
    assert action.isVisible() and action.isEnabled()
    action.trigger()
    dialog = window.findChild(QDialog, "reviewLastfmTagsDialog")
    assert dialog is not None and dialog.isVisible()
    assert calls == []
    lookup = dialog.findChild(QPushButton, "lookupLastfmAlbumButton")
    results = dialog.findChild(QPlainTextEdit, "lastfmGenreEvidence")
    assert lookup is not None and results is not None and results.isReadOnly()
    lookup.click()
    qtbot.waitUntil(lambda: "MusicBrainz genre" in results.toPlainText())
    assert len(calls) == 1 and calls[0][0] == "library.genres.lastfm.review"
    assert calls[0][1]["scope"] == "album"
    assert "<b>shoegaze</b>" in results.toPlainText()
    buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
    buttons["Powered by AudioScrobbler and Last.fm"].click()
    buttons["Data from Last.fm"].click()
    assert opened == ["https://www.last.fm/", _SOURCE]
    assert "Apply" not in buttons
    dialog.reject()


def _lastfm_candidate() -> ArtworkCandidate:
    image = CoverArtImage(
        image_id=12,
        image_url="https://lastfm.freetls.fastly.net/i/u/600x600/front.jpg",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
        provider_key="lastfm",
        provider_name="Last.fm",
        provider_url=_SOURCE,
    )
    return ArtworkCandidate(image=image, thumbnail=None)


def test_gallery_and_cover_picker_link_only_the_lastfm_catalog(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _paths = _review_window(qtbot, tmp_path)
    picker = CoverSourcePicker(["discovered"])
    qtbot.addWidget(picker)
    picker.show()
    opened: list[str] = []

    def capture(url: QUrl) -> bool:
        opened.append(url.toString())
        return True

    monkeypatch.setattr(QDesktopServices, "openUrl", capture)
    page = window.review_page
    controller = window.artwork_lookup_controller

    candidate = _lastfm_candidate()
    discovery = ArtworkDiscovery(release=None, candidates=(candidate,))
    controller._render_artwork_candidate_gallery(discovery.candidates)
    picker.set_discovery(discovery, None, "Found a cover")
    credits = [page.lastfm_strip_credit, page.lastfm_gallery_credit, picker.lastfm_credit]
    assert not opened
    for credit in credits:
        assert isinstance(credit, QLabel) and not credit.isHidden()
        assert "Data from Last.fm" in credit.text() and _SOURCE in credit.text()
        assert "Powered by AudioScrobbler and Last.fm" in credit.text()
        credit.linkActivated.emit("https://example.org/music/Other")
        credit.linkActivated.emit(_SOURCE)
        credit.linkActivated.emit("https://www.last.fm/")
    assert opened == [_SOURCE, "https://www.last.fm/"] * len(credits)
    controller.show_artwork_pixmap_dialog(
        QPixmap(32, 32), title="Selected cover", status_text="Cover", candidate=candidate
    )
    dialog = window.findChild(QDialog, "fullResolutionArtworkDialog")
    assert dialog is not None
    label = dialog.findChild(QLabel, "lastfmCoverCredit")
    assert label is not None and _SOURCE in label.text()
    dialog.close()
    page.artwork_thumbnail_list.clear()
    picker.set_discovery(None, None, "Search again")
    for credit in credits:
        assert credit.isHidden() and not credit.text()
        credit.linkActivated.emit(_SOURCE)
    assert len(opened) == 2 * len(credits)


def test_cover_confirmation_ignores_untrusted_credit_text_and_links() -> None:
    malicious = {"text": "<img>", "url": "https://example.org/music/A/B"}
    result = cover_write_spec(
        {"provider_key": "lastfm", "credit": malicious, "attribution": malicious}
    )
    assert result.credit is not None
    assert result.credit.links == (
        ("Data from Last.fm", "https://www.last.fm/"),
        ("Powered by AudioScrobbler and Last.fm", "https://www.last.fm/"),
    )
    assert cover_write_spec({"provider_key": "itunes", "credit": malicious}).credit is None


def test_lastfm_credit_follows_the_reviewed_cover_and_batch_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.application.test_v0743_folder_art import cover_image

    from beatneat.ui.write_cover_page import _confirmation, _reviewed

    document = {
        "provider_key": "lastfm",
        "credit": {"url": _SOURCE},
        "cohort_count": 1,
        "cohort_paths": ["example.mp3"],
    }
    old = {"provider_key": "deezer", "cohort_count": 1, "cohort_paths": ["other.mp3"]}
    reviewed = _reviewed({}, document, cover_image(42, size=150), tmp_path / "example.mp3", "Cover")
    assert reviewed.lastfm_source == _SOURCE
    # The question names the album of each cover, as its page shows it.
    album = SimpleNamespace(payload=SimpleNamespace(album="Tide", group="tide"))
    shown: Any = {normalize_path(Path(name)): album for name in ("example.mp3", "other.mp3")}
    monkeypatch.setattr("beatneat.ui.write_cover_page._with_current", lambda _doc, rows, _s: rows)
    batch = _confirmation((old, document), 2, shown)
    assert batch.credit is not None
    assert ("Data from Last.fm", _SOURCE) in batch.credit.links


def test_folder_artwork_credits_visible_lastfm_pictures_only(qtbot: QtBot, tmp_path: Path) -> None:
    from dataclasses import replace

    from tests.unit.application.test_v0743_folder_art import cover_image

    from beatneat.ui.folder_art_panel import FolderArtworkPanel
    from beatneat.ui.folder_art_review import FolderReview, _picture
    from beatneat.ui.tool_adapters_folder_art import FolderArtworkTool, review_row
    from beatneat.ui.tool_run import ToolRunPage

    page = ToolRunPage(lambda: None)
    qtbot.addWidget(page)
    page.open_tool(FolderArtworkTool(), last_audit=None)
    panel = page.picture_panel
    assert isinstance(panel, FolderArtworkPanel)
    picture = _picture(
        tmp_path / "sample.mp3", "discovered", cover_image(3, size=300), "image/jpeg"
    )
    assert picture is not None
    offer = replace(picture, offer=_lastfm_candidate())
    review = FolderReview(
        tmp_path,
        {
            "album_count": 1,
            "classification": "single_album",
            "manual_lane": False,
            "untitled_track_count": 0,
            "unread_track_count": 0,
        },
        (picture.path,),
        None,
        (offer,),
        (),
        1,
        300,
        500,
        False,
        False,
        False,
        False,
    )
    panel._show_review(review_row(review))
    assert _SOURCE in panel.lastfm_credit.text()
    panel._show_review(None)
    assert panel.lastfm_credit.isHidden()
