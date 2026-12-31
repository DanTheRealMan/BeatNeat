"""The Plex playlists page keeps names and IDs and speaks the language it was opened in."""

from __future__ import annotations

import pytest
from pytestqt.qtbot import QtBot
from tests.ui.plex_playlist_page import PlaylistService, playlist_page, settle, song

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog


def _unread(qtbot: QtBot) -> PlexPlaylistsDialog:
    view = PlexPlaylistsDialog(lambda: pytest.fail("Unexpected playlist request"))
    view._first_read.stop()
    qtbot.addWidget(view)
    return view


@pytest.mark.parametrize(
    ("language", "caption"),
    [
        ("en", "Reading Plex playlists…"),
        ("de", "Plex-Wiedergabelisten werden gelesen…"),
        ("fr", "Chargement des listes de lecture Plex…"),
        ("es", "Leyendo las listas de reproducción de Plex…"),
    ],
)
def test_the_page_says_that_it_reads_until_the_lists_are_there(
    qtbot: QtBot, language: str, caption: str
) -> None:
    with using_catalog(load_catalog(language)):
        view = _unread(qtbot)
        assert view.summary.headline_label.text() == caption
        view._fill_lists({"recipes": [], "targets": [], "changes": []})
        assert view.summary.headline_label.text() != caption
        assert view.outcome.isHidden()


def test_a_notice_shown_before_the_first_read_stays(qtbot: QtBot) -> None:
    view = _unread(qtbot)
    view.show_notice("Another selection was too large.")
    view._fill_lists(
        {"recipes": [], "targets": [], "changes": [], "plex_targets_unavailable": True}
    )
    assert view.outcome.message_label.text() == "Another selection was too large."


def test_the_page_preserves_titles_and_ids_in_german(qtbot: QtBot) -> None:
    with using_catalog(load_catalog("de")):
        view = _unread(qtbot)
        view._fill_lists(
            {"recipes": [], "targets": [], "changes": [], "plex_targets_unavailable": True}
        )
        assert "Plex-Wiedergabelisten nicht lesen" in view.outcome.message_label.text()
        order = view.order.order
        assert (order.itemText(0), order.itemData(0)) == ("Wie aufgelistet", "as_listed")
        assert view.order.direction.itemData(1) is True
        service = PlaylistService(after=[song(9, title="Moved", artist="Kept")])
        page, _ = playlist_page(qtbot, service)
        page.recipe.setCurrentIndex(0)
        settle(qtbot, page)
        model = page.comparison.table.model()
        texts = {
            model.index(row, column).data()
            for row in range(model.rowCount())
            for column in range(model.columnCount())
        }
        assert {"Moved", "Kept", "Hinzugefügt"} <= texts


def test_recipe_worker_uses_the_open_page_language(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace

    service = SimpleNamespace(derived_writes_allowed=lambda: False)
    with using_catalog(load_catalog("fr")):
        view = PlexPlaylistsDialog(lambda: service)
        qtbot.addWidget(view)
        view._first_read.stop()
        with ThreadPoolExecutor(max_workers=1) as worker:

            def run(_phase: str, work: object) -> None:
                assert callable(work)
                worker.submit(work, None).result()

            monkeypatch.setattr(view._runner, "start", run)
            with pytest.raises(ValueError, match="Rouvrez les listes de lecture Plex"):
                view._invoke("save", "plex.playlists.recipes.save", {})
