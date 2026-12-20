"""Draft labels for the explorer's relationship views, with the same queries and table IDs."""

from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot

from beatneat.messages import display_number, load_catalog, using_catalog
from beatneat.ui.genre_relations import panels
from beatneat.ui.genre_relations.explorer import FiguresLoader, register_relation_views
from beatneat.ui.genre_relations.host import RelationsPage
from beatneat.ui.genre_relations.models import RelationSelection


@pytest.mark.parametrize(
    ("language", "title", "table", "find", "help_word"),
    [
        ("en", "Genre network", "Table", "Find a subgenre", "circle"),
        ("de", "Genre-Netzwerk", "Tabelle", "Subgenre suchen", "Kreis"),
        ("fr", "Réseau de genres", "Tableau", "Chercher un sous-genre", "cercle"),
        ("es", "Red de géneros", "Tabla", "Buscar un subgénero", "círculo"),
    ],
)
def test_local_controls_and_explorer_specs_keep_the_same_identity(
    qtbot: QtBot, language: str, title: str, table: str, find: str, help_word: str
) -> None:
    specs: list[Any] = []
    with using_catalog(load_catalog(language)):
        ids = register_relation_views(
            SimpleNamespace(register_view=specs.append),
            SimpleNamespace,
            None,
            loader=FiguresLoader(),
        )
        assert ids == ["sankey", "wheel", "tree", "network"]
        assert specs[-1].title == title
        assert [key for key, _ in specs[-1].why_not] == ["measure", "level", "played"]
        if language != "en":
            assert all("doesn't" not in text for spec in specs for _, text in spec.why_not)
            assert all("your" not in spec.description for spec in specs)
        page = RelationsPage()
        qtbot.addWidget(page)
        page.show_view("network")
        panel = page.current_panel()
        assert isinstance(panel, panels.NetworkPanel)
        assert panel.view.accessibleName() == panel.title_label.text() == title
        assert panel.find_edit.placeholderText() == find
        assert panel.table_button.text() == table
        assert title in panel.table_button.accessibleName()
        assert help_word in panel.help_label.text()
        if language != "en":
            assert "whole network" not in panel.fit_button.toolTip()
            assert "Find a subgenre" not in panel.find_edit.accessibleName()
        choice = RelationSelection(
            "network", "node|Tree", "subgenre", "Tree", 3204, ("Tree",), approximate=True
        )
        page._selected(choice)
        assert page.selection() is choice and page.selection_label.text() == "Tree"
        assert display_number(3204) in page.show_button.text()
        if language == "en":
            assert page.show_button.text() == "Show up to 3,204 tracks"
        else:
            assert "tracks" not in page.show_button.text()
        page.close()


@pytest.mark.parametrize(
    ("language", "family"), [("de", "Familie"), ("fr", "Famille"), ("es", "Familia")]
)
def test_translated_headers_keep_stored_columns_data_and_numeric_sorting(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, language: str, family: str
) -> None:
    remembered: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        panels,
        "remember_table_layout",
        lambda *args, **kwargs: remembered.append(tuple(kwargs.get("column_ids", ()))),
    )
    with using_catalog(load_catalog(language)):
        table = panels.RelationTable(list_id="genre-relations-tree")
        qtbot.addWidget(table)
        headers = ["Family", "Subgenre", "Artist", "Tracks"]
        table.set_rows(
            headers,
            [["Tree", "Tracks", "Albums", 3204], ["Rock", "Folk", "Family", 9]],
            ["sub|Tracks", "sub|Folk"],
            chips={"Tree": 1},
        )
        assert table.horizontalHeaderItem(0).text() == family
        assert remembered == [tuple(headers)]
        table.sortItems(3, Qt.SortOrder.DescendingOrder)
        assert table.key_of_row(0) == "sub|Tracks" and not table.item(0, 0).icon().isNull()
        assert [table.item(0, i).text() for i in range(4)] == [
            "Tree",
            "Tracks",
            "Albums",
            display_number(3204),
        ]
