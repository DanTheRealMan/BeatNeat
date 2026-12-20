"""Draft Review labels keep the English queue keys, evidence and actions."""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel
from tests.ui.test_v08xw_review_why_panel import _library, _window

from beatneat.application.review_facets import FACETS, describe_facets
from beatneat.application.review_pace import BulkReviewPace
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.artwork_search_indicator import CoverSearchIndicator
from beatneat.ui.review_queue_model import REVIEW_HEADERS
from beatneat.ui.review_rail import ReviewDecidedProgress, ReviewFiltersRail
from beatneat.ui.table_widgets import PersistentTableBehavior


@pytest.mark.parametrize(
    ("language", "issues", "path", "saved"),
    [
        ("de", "Probleme", "Dateiname oder Ordner", "Gespeicherte Listen"),
        ("fr", "Problèmes", "Nom de fichier ou dossier", "Files enregistrées"),
        ("es", "Problemas", "Nombre de archivo o carpeta", "Colas guardadas"),
    ],
)
def test_rail_keeps_filter_identity(
    qtbot: Any, language: str, issues: str, path: str, saved: str
) -> None:
    with using_catalog(load_catalog(language)):
        rail = ReviewFiltersRail()
        qtbot.addWidget(rail)
        assert rail.headings["issue"].text() == issues.upper()
        assert rail.headings["queue"].accessibleName() == saved
        assert rail.entries["change:path"].name.text() == path
        assert rail.entries["change:producer"].name.text() == words.FIELD_PRODUCER()
        assert rail.entries["issue:damaged"].name.text() == words.LIBRARY_DAMAGE_BADGE()
        assert rail.list_buttons["decisions"].name.text() == words.HOME_DECISIONS()
        assert rail.save_button.text() != "+ Save these filters…"
        with qtbot.waitSignal(rail.facet_toggled) as signal:
            rail.entries["change:path"].click()
        assert signal.args == ["change:path", True]
        assert FACETS["change:path"].label == "File name or folder"
        assert dict(describe_facets({"change:path"})) == {"change:path": "File name or folder"}


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_queue_uses_localized_headers_with_stable_layout(
    qtbot: Any, tmp_path: Path, language: str
) -> None:
    with using_catalog(load_catalog(language)):
        window = _window(qtbot, _library(tmp_path))
        page = window.review_page
        model = page.review_model
        headings = tuple(model.headerData(i, Qt.Orientation.Horizontal) for i in range(10))
        assert headings == (
            words.LIBRARY_FILE(),
            words.FIELD_ARTIST(),
            words.FIELD_TITLE(),
            words.FIELD_ALBUM(),
            words.CONFIDENCE(),
            words.DETAIL_PROVIDER(),
            words.LIBRARY_STATE(),
            words.LIBRARY_INTEGRITY(),
            words.HOME_CHANGES(),
            words.DETAIL_HEADING(),
        )
        assert REVIEW_HEADERS[0] == "File"
        assert page.review_table.findChild(PersistentTableBehavior)._column_ids == REVIEW_HEADERS
        assert page.review_columns_button.text() == words.LIBRARY_COLUMNS()
        assert page.clear_review_filter_button.text() == words.LIBRARY_CLEAR_FILTERS()
        assert page.review_list_back_button.text() != "← Proposals"
        assert page.research_selected_review_action.text() == words.DETAIL_RESEARCH()
        assert page.filename_disagreement_research.text() == words.DETAIL_RESEARCH()
        assert window.review_queue_controller.confidence_word(1.0) == words.CONFIDENT()
        window.review_queue_controller.set_review_facets({"queue:look"})
        chip = page.review_filter_chip_row.chips["queue:look"]
        assert "Needs a look" not in chip.text()
        assert page.review_filters_rail.entries["queue:look"].name.text() in chip.text()


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_pace_and_cover_counter(qtbot: Any, language: str) -> None:
    with using_catalog(load_catalog(language)):
        clock = ReviewDecidedProgress()
        qtbot.addWidget(clock)
        clock.set_progress(0, 20, 60, BulkReviewPace(30, 2, 5))
        text = clock.time_label.text()
        assert "20 min" in text and "5 min" in text
        assert "about" not in text and "in bulk" not in text
        cover = QLabel()
        qtbot.addWidget(cover)
        indicator = CoverSearchIndicator(cover)
        indicator.start()
        assert indicator.text() != "Looking for covers…"
        indicator.set_elapsed(4)
        indicator.set_found(3)
        assert "4 s" in indicator.text() and "3" in indicator.text()
        assert "found" not in indicator.text()
        assert indicator.accessibleDescription() == indicator.text()
        indicator.stop()
