"""Folder artwork keeps decisions, destinations and verification scoped to recorded facts."""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QLabel, QPushButton
from pytestqt.qtbot import QtBot

from beatneat.messages import load_catalog, using_catalog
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
    assert english.cells == ("Approved", "300 \u00d7 300 px → 1,800 \u00d7 1,800 px", "Approved")
    with using_catalog(load_catalog(language)):
        tool = FolderArtworkTool()
        row = review_row(review)
        assert row.cells[0] == row.key == "Approved" and row.payload is review
        assert row.cells[2] != row.key and row.why != english.why
        assert row.selectable and not row.needs_choice
        match = tool.filters[2].match
        assert match and match(replace(row, cells=english.cells), "approved")
        assert not match(row, "waiting")
        assert adapter_text(tool, "Folder") != "Folder"
        assert "Folder.png" in _effects(review)[1]
        assert "Full-size" not in _effects(review)[1]
        page = ToolRunPage(lambda: None)
        qtbot.addWidget(page)
        page.open_tool(tool, last_audit=None)
        panel = page.picture_panel
        assert isinstance(panel, FolderArtworkPanel)
        assert panel.use.text() != "Use this cover"
        assert panel.findChild(QLabel, "folderArtNowPicture").accessibleName() != "Now cover"
        assert (
            panel.findChild(QPushButton, "folderArtViewProposed").text()
            != "View proposed full size"
        )


def test_approve_similar_preserves_the_underlying_reason_if_labels_coincide(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chosen = _approved()
    same = replace(chosen, decision="waiting", folder=Path("Same"))
    other = replace(same, folder=Path("Other"), preferred_pixels=200)
    assert chosen.reason == same.reason != other.reason
    monkeypatch.setattr(FolderReview, "reason", property(lambda _review: "Identical caption"))
    panel = SimpleNamespace(
        _review=chosen,
        page=SimpleNamespace(rows=[review_row(same), review_row(other)]),
    )
    with using_catalog(load_catalog("de")):
        assert FolderArtworkPanel._similar(panel) == (same,)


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
        assert row.before == "Recovery folder" and row.track == image.name
        assert row.after != "Windows Recycle Bin"
        posters = _plex_preview(plex, folders, ())
        assert posters.context.folders == folders and posters.spec
        assert posters.spec.rows[0].track == "Plex poster"
        assert posters.spec.rows[0].after != "Upload its embedded cover"
        assert "Unknown artist · Plex poster" in posters.lines[0]


def test_initial_picture_choices_are_hidden_in_a_draft(qtbot: QtBot) -> None:
    with using_catalog(load_catalog("fr")):
        page = ToolRunPage(lambda: None)
        qtbot.addWidget(page)
        page.open_tool(FolderArtworkTool(), last_audit=None)
        panel = page.picture_panel
        assert isinstance(panel, FolderArtworkPanel)
        assert panel.all_covers.isHidden()
        assert panel.strip.isHidden()
        assert panel.strip_title.isHidden()
