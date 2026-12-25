"""A recorded source can be presented in another language without changing the evidence."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.ui import test_v08xw_review_why_panel as fixtures

from beatneat.domain.identification import CandidateProposal, EvidenceItem
from beatneat.messages import load_catalog, using_catalog


@pytest.mark.parametrize(
    ("language", "edition", "kind", "source", "versions"),
    [
        ("en", "US · Official", "fingerprint", "Existing tags", "Versions: "),
        ("de", "US · Offiziell", "Fingerabdruck", "Vorhandene Tags", "Versionen: "),
        ("fr", "US · Officielle", "Empreinte acoustique", "Tags existants", "Versions\u00a0: "),
        ("es", "US · Oficial", "Huella acústica", "Etiquetas existentes", "Versiones: "),
    ],
)
def test_drawer_labels_only(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    language: str,
    edition: str,
    kind: str,
    source: str,
    versions: str,
) -> None:
    original = fixtures._proposal
    supplied = "Official · Fingerprint {n} <&>"

    def with_evidence(sample: fixtures.Sample) -> CandidateProposal:
        return replace(
            original(sample),
            edition="US · Official",
            evidence=(
                EvidenceItem("AcoustID", "fingerprint", True, 1, supplied, None, fixtures.WHEN),
                EvidenceItem(
                    "Existing tags",
                    "metadata_similarity",
                    False,
                    0.1,
                    supplied,
                    None,
                    fixtures.WHEN,
                ),
                EvidenceItem("External", "new_kind", True, 0.5, supplied, None, fixtures.WHEN),
            ),
        )

    monkeypatch.setattr(fixtures, "_proposal", with_evidence)
    with using_catalog(load_catalog(language)):
        window = fixtures._window(qtbot, fixtures._library(tmp_path))
        fixtures._select(window, "Afterglow")
        page = window.review_page
        assert page.edition_value.text() == edition
        assert window.review_selection.candidates[0].edition == "US · Official"
        assert window.review_workspace.evidence_versions.text().startswith(versions)
        model = page.evidence_model
        assert model.item(0, 1).text() == "AcoustID"
        assert model.item(0, 2).text() == kind
        assert model.item(1, 1).text() == source
        assert model.item(2, 1).text() == "External"
        assert model.item(2, 2).text() == "new kind"
        assert all(model.item(row, 4).text() == supplied for row in range(3))
