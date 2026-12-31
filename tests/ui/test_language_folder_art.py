"""Folder artwork keeps decisions, destinations and verification scoped to recorded facts."""

from dataclasses import replace
from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.folder_art_panel import FolderArtworkPanel, _effects
from beatneat.ui.folder_art_review import FolderPicture, FolderReview
from beatneat.ui.tool_adapters_folder_art import (
    FolderArtworkTool,
    _plex_preview,
    _quarantine_preview,
    review_row,
)
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_run_labels import adapter_text


def _approved() -> FolderReview:
    folder = Path("Approved")
    track = folder / "Up to date.mp3"
    current = FolderPicture(track, "embedded", ("old", "0", 300, 300, 20), b"")
    cover = FolderPicture(folder / "Folder.jpg", "file", ("new", "0", 1800, 1800, 500), b"")
    return FolderReview(
        folder=folder,
        facts={
            "classification": "single_album",
            "album_count": 1,
            "manual_lane": False,
            "untitled_track_count": 0,
            "unread_track_count": 0,
            "eligible_for_quarantine": False,
        },
        paths=(track,),
        now=current,
        candidates=(cover,),
        counts=((current, 1),),
        distinct_pictures=1,
        preferred_pixels=600,
        cap=1200,
        preserve_original=True,
        save_back=False,
        save_discs=False,
        plex_enabled=False,
        decision="approved",
    )


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_folder_filter_and_picture_ids_survive_the_draft(qtbot: QtBot, language: str) -> None:
    review = _approved()
    english = review_row(review)
    assert english.cells == ("Approved",)
    with using_catalog(load_catalog(language)):
        tool = FolderArtworkTool()
        row = review_row(review)
        assert row.cells[0] == row.key == "Approved" and row.payload is review
        assert row.why != english.why
        assert row.selectable and not row.needs_choice
        match = tool.filters[2].match
        assert match and match(row, "approved")
        assert not match(row, "waiting")
        assert adapter_text(tool, "Folder") != "Folder"
        assert "Folder.png" in _effects(review)[1]
        assert "Full-size" not in _effects(review)[1]
        page = ToolRunPage(lambda: None)
        qtbot.addWidget(page)
        page.open_tool(tool, last_audit=None)
        panel = page.picture_panel
        assert isinstance(panel, FolderArtworkPanel)
        if language == "pseudo":
            # 0.9.9: the texts of the new page all come from the catalog.
            assert panel.use.text() != words.FOLDER_ART_USE_IT.text
            assert panel.now.accessibleName() != words.FOLDER_ART_TILE_NOW.text
            assert panel.sheet.view.accessibleName() != words.FOLDER_ART_SHEET.text


def test_a_clear_upgrade_does_not_depend_on_the_words(monkeypatch: pytest.MonkeyPatch) -> None:
    clear = replace(_approved(), decision="waiting")
    other = replace(clear, counts=(), folder=Path("Other"))
    monkeypatch.setattr(FolderReview, "reason", property(lambda _review: "Identical caption"))
    with using_catalog(load_catalog("de")):
        assert clear.lane == "clear" and other.lane == "waiting"


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_cover_hints_name_search_and_the_copyable_file_list(language: str) -> None:
    with using_catalog(load_catalog(language)):
        assert "Ctrl+K" in words.COVER_LIBRARY_HELP() or "Strg+K" in words.COVER_LIBRARY_HELP()
        assert words.CHANGE_FILE_LIST() in words.FOLDER_ART_RECOVER_ONE_TIP()


def test_folder_previews_keep_image_destinations_and_plex_actions_exact() -> None:
    folders = (Path("Recovery folder"),)
    image = folders[0] / "Cover.jpg"
    data = {
        "folder_count": 1,
        "confirmation_id": "id",
        "members": [{"name": image.name, "folder": str(image.parent), "path": str(image)}],
        "removal_destinations": {str(image): "windows_recycle_bin"},
    }
    plex = {
        "upload_count": 1,
        "refresh_count": 0,
        "confirmation_id": "id",
        "albums": [
            {
                "album": "Plex poster",
                "album_artist": "Unknown artist",
                "action": "upload_embedded_cover",
                "status": "upload_embedded_cover",
            }
        ],
    }
    with using_catalog(load_catalog("es")):
        before = _quarantine_preview(data, folders, ())
        assert before.context.paths == (image,) and before.context.confirmation == "id"
        assert before.spec and before.spec.kind == "remove"
        row = before.spec.rows[0]
        assert row.before == str(image) and row.track == image.name
        assert row.after != "Windows Recycle Bin"
        incomplete = {**data, "removal_destinations": {str(image): "managed_recovery"}}
        assert _quarantine_preview(incomplete, folders, ()).spec is None
        posters = _plex_preview(plex, folders, ())
        assert posters.context.folders == folders and posters.spec
        assert posters.spec.rows[0].track == "Plex poster"
        assert posters.spec.rows[0].after != "Upload its embedded cover"
        assert "Unknown artist · Plex poster" in posters.lines[0]


def test_the_empty_drawer_offers_nothing_in_a_draft(qtbot: QtBot) -> None:
    with using_catalog(load_catalog("fr")):
        page = ToolRunPage(lambda: None)
        qtbot.addWidget(page)
        page.open_tool(FolderArtworkTool(), last_audit=None)
        panel = page.picture_panel
        assert isinstance(panel, FolderArtworkPanel)
        for control in (panel.use, panel.keep, panel.skip, panel.others, panel.all_albums):
            assert not control.isVisibleTo(panel)
