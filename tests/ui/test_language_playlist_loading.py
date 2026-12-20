"""A late playlist response may retire its own loading notice only."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QLabel
from pytestqt.qtbot import QtBot

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog


@pytest.fixture
def dialog(qtbot: QtBot, request: pytest.FixtureRequest) -> PlexPlaylistsDialog:
    with using_catalog(load_catalog(request.param)):
        view = PlexPlaylistsDialog(lambda: pytest.fail("Unexpected playlist request"))
    view._initial_read.stop()
    qtbot.addWidget(view)
    return view


@pytest.mark.parametrize(
    ("dialog", "caption"),
    [
        ("en", "Reading Plex playlists…"),
        ("de", "Plex-Wiedergabelisten werden gelesen…"),
        ("fr", "Chargement des listes de lecture Plex…"),
        ("es", "Leyendo las listas de reproducción de Plex…"),
    ],
    indirect=["dialog"],
)
def test_list_completion_does_not_read_the_caption(
    dialog: PlexPlaylistsDialog, caption: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert dialog.status.text() == caption
    monkeypatch.setattr(dialog.status, "text", lambda: pytest.fail("Consulted the visible caption"))
    dialog._fill_lists({"recipes": [], "targets": [], "changes": []})
    assert QLabel.text(dialog.status) == ""


@pytest.mark.parametrize("dialog", ["en", "de"], indirect=True)
def test_late_refresh_preserves_an_identically_worded_update(dialog: PlexPlaylistsDialog) -> None:
    response = {"recipes": [], "targets": [], "changes": [], "plex_targets_unavailable": True}
    caption = dialog.status.text()
    dialog._fill_lists(response)
    assert dialog.status.text() == "Plex targets are unavailable. You can choose a playlist file."
    # The next operation's own words can look just like the first loading notice.
    dialog._failed("list", caption)
    dialog._fill_lists(response)
    assert dialog.status.text() == caption


@pytest.mark.parametrize("dialog", ["fr"], indirect=True)
def test_selection_status_before_first_result_takes_priority(dialog: PlexPlaylistsDialog) -> None:
    dialog.status.setText("New selection")
    dialog._fill_lists({"recipes": [], "targets": [], "changes": []})
    assert dialog.status.text() == "New selection"


def test_playlist_editor_preserves_titles_and_ids_in_german(qtbot: QtBot) -> None:
    with using_catalog(load_catalog("de")):
        view = PlexPlaylistsDialog(lambda: pytest.fail("Unexpected playlist request"))
        view._initial_read.stop()
        qtbot.addWidget(view)
        view._fill_lists(
            {"recipes": [], "targets": [], "changes": [], "plex_targets_unavailable": True}
        )
        assert view.windowTitle() == "Plex-Wiedergabelisten"
        assert view.status.text().startswith("Plex-Ziele")
        assert view.playlist_order.itemText(0) == "Wie aufgelistet"
        assert view.playlist_order.itemData(0) == "as_listed"
        assert view.order_direction.itemData(1) is True
        view._show_preview(
            {
                "status": "ready",
                "before": [],
                "after": [{"title": "Moved", "artist": "Kept", "rating_key": "3"}],
                "match_count": 1,
                "kept_count": 1,
            }
        )
        assert "1 Treffer" in view.change_summary.text()
        assert "Hinzugefügt" in view.change_summary.text()


def test_recipe_worker_uses_the_open_dialog_language(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace

    service = SimpleNamespace(derived_writes_allowed=lambda: False)
    with using_catalog(load_catalog("fr")):
        view = PlexPlaylistsDialog(lambda: service)
        qtbot.addWidget(view)
        view._initial_read.stop()
        with ThreadPoolExecutor(max_workers=1) as worker:

            def run(_phase: str, work: object) -> None:
                assert callable(work)
                worker.submit(work, None).result()

            monkeypatch.setattr(view._runner, "start", run)
            with pytest.raises(ValueError, match="Rouvrez les listes de lecture Plex"):
                view._invoke("preview", "plex.playlists.recipes.preview", {})
