"""Evidence confidence in the recorded Why document, including how it sounds."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v08xw_review_why_panel import _library

from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.review_why_panel import ReviewWhyPanel, WhyShown


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
def test_confidence_follows_the_viewer_and_copy_keeps_english(
    tmp_path: Path, qtbot: Any, language: str
) -> None:
    factory = _library(tmp_path)
    with factory() as session:
        repo = IdentificationReviewRepository(session)
        ids = [
            row.top_candidate_id
            for row in repo.list_queue(limit=10, offset=0)
            if row.top_candidate_id
        ]
        documents = repo.why_documents(ids)
    document = next(d for d in documents.values() if d.confidence and d.origin == "recorded")
    original = document.to_json()
    with using_catalog(load_catalog(language)):
        panel = ReviewWhyPanel()
        qtbot.addWidget(panel)
        panel.set_expanded(True)
        panel.show_why(WhyShown(document, technical=""))
        assert len(panel.confidence_labels) == 3
        for label, sentence in zip(panel.confidence_labels, document.confidence, strict=True):
            assert (label.text() == sentence) is (language == "en")
            assert label.text() in label.accessibleName()
            assert sentence in panel.text_for_copy()
            # French has a no-break space before the percent sign.
            shown = label.text().replace("\N{NO-BREAK SPACE}", " ")
            assert sentence.split(" %")[0].split()[-1] + " %" in shown
        assert document.to_json() == original
        for other in (
            document.with_origin("mapped"),
            replace(document, confidence=("Unfamiliar claim.",)),
        ):
            panel.show_why(WhyShown(other, technical=""))
            assert tuple(label.text() for label in panel.confidence_labels) == other.confidence
