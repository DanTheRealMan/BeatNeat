"""0.8.37 part AC2: Review's percentage under
``research_confidence_routing = calibrated`` is the evidence confidence, and the Why area says it in
plain words."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from tests.ui.test_v0833a_responsive_review import _item

from beatneat.application.evidence_confidence import FIELDS, EvidenceConfidence
from beatneat.application.why_builder import WhyCandidate, build_why, why_text
from beatneat.automation.serialization import jsonable
from beatneat.config import UserSettings
from beatneat.ui.review_items import REVIEW_ROW_SETTINGS
from beatneat.ui.review_queue_index import (
    CELL_TEXTS,
    CELL_TONE,
    build_review_queue_index,
    redrawn_for,
)

_CONFIDENCE_COLUMN = 4


def _rows(folder: Path) -> list:
    rows = []
    for index in range(6):
        item = replace(_item(folder, index), confidence_score=0.97)
        rows.append(replace(item, evidence_confidence=0.61 if index % 2 else None))
    return rows


def test_review_shows_the_evidence_confidence_under_calibrated_routing(tmp_path: Path) -> None:
    items = _rows(tmp_path / "lib")
    roots = (tmp_path / "lib",)
    score = build_review_queue_index(items, settings=UserSettings(), roots=roots)
    assert {cells[CELL_TEXTS][_CONFIDENCE_COLUMN] for cells in score.cells} == {"97%"}

    calibrated_settings = UserSettings(research_confidence_routing="calibrated")
    calibrated = build_review_queue_index(items, settings=calibrated_settings, roots=roots)
    texts = [cells[CELL_TEXTS][_CONFIDENCE_COLUMN] for cells in calibrated.cells]
    # The evidence confidence when stored, else the score calibrated on decisions (0.97: 88 %).
    assert texts == ["88%", "61%", "88%", "61%", "88%", "61%"]
    assert calibrated.cells[1][CELL_TONE] == "attention"
    assert "research_confidence_routing" in REVIEW_ROW_SETTINGS

    # A save of the setting redraws every row as a fresh build would.
    redrawn = redrawn_for(score, settings=calibrated_settings, roots=roots)
    assert [cells[CELL_TEXTS] for cells in redrawn.cells] == [
        cells[CELL_TEXTS] for cells in calibrated.cells
    ]
    assert redrawn.draws_with(calibrated_settings, roots)
    assert not redrawn.draws_with(UserSettings(), roots)


def test_review_queue_applies_a_new_cutoff_to_cached_evidence_and_legacy_rows(
    tmp_path: Path,
) -> None:
    def stored(value: float, kinds: tuple[str, ...]) -> str:
        return EvidenceConfidence(
            values={name: value for name in FIELDS},
            supports={name: kinds for name in FIELDS},
            contradicts={name: () for name in FIELDS},
            model="fixture",
        ).json()

    rows = _rows(tmp_path)
    rows[0] = replace(
        rows[0], evidence_confidence=0.94, evidence_confidence_json=stored(0.98, ("fingerprint",))
    )
    rows[1] = replace(
        rows[1],
        evidence_confidence=0.92,
        evidence_confidence_json=stored(0.92, ("fingerprint", "catalog")),
    )
    assert "evidence_confidence_json" not in jsonable(rows[0])
    settings = UserSettings(research_confidence_routing="calibrated")
    roots = (tmp_path,)
    initial = build_review_queue_index(rows, settings=settings, roots=roots)
    assert [row[CELL_TEXTS][_CONFIDENCE_COLUMN] for row in initial.cells[:3]] == [
        "94%",
        "92%",
        "88%",
    ]

    lower = settings.model_copy(update={"research_confidence_threshold_percent": 85})
    assert not initial.draws_with(lower, roots)
    redrawn = redrawn_for(initial, settings=lower, roots=roots)
    assert redrawn.items is initial.items
    assert [row[CELL_TEXTS][_CONFIDENCE_COLUMN] for row in redrawn.cells[:3]] == [
        "84%",
        "92%",
        "84%",
    ]

    higher = settings.model_copy(update={"research_confidence_threshold_percent": 99})
    above_default = redrawn_for(initial, settings=higher, roots=roots)
    assert [row[CELL_TEXTS][_CONFIDENCE_COLUMN] for row in above_default.cells[:3]] == [
        "98%",
        "92%",
        "88%",
    ]


def test_the_why_copy_text_carries_the_evidence_confidence() -> None:
    document = build_why(
        WhyCandidate(
            provider="musicbrainz-deep-research",
            query_summary="Deep Research used filename and MusicBrainz indexed search.",
            title="Plush",
            artist="Stone Temple Pilots",
            album="Core",
            confidence=0.97,
        )
    )
    shown = replace(
        document,
        confidence=(
            "Song 99 %: the file's audio fingerprint and MusicBrainz support it; confident.",
        ),
    )
    text = why_text(shown, "technical")
    assert "Evidence confidence:\n- Song 99 %" in text
