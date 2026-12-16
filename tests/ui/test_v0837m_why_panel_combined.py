"""0.8.37 merge (parts AC2 and AI): Review's Why area shows the evidence confidence and the
stored AI answers together.

Part AC2 put one plain sentence per field (the evidence confidence) first in the Evidence used
section; part AI added a track's stored AI answers as evidence rows (``WhyShown.extra_sources``).
Both edited the same call in ``ReviewWhyPanel.show_why``: the merged panel shows both, and the
section is visible with either alone.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from tests.ui.test_v0837ai_why_ai_evidence import CANDIDATE, _document, _evidence

from beatneat.application.ai_evidence import COVER_SOURCE, REPORT_SOURCE, why_sources
from beatneat.ui.review_why_panel import ReviewWhyPanel, WhyShown

_CONFIDENCE = (
    "Song 99 %: the file's audio fingerprint and MusicBrainz support it; confident.",
    "Album 80 %: MusicBrainz supports it; not confident: one kind of evidence is not enough.",
)


def _confidence_labels(panel: ReviewWhyPanel) -> list[str]:
    # The labels the panel shows now (cleared ones are deleted later, so not searched for).
    return [label.accessibleName() for label in panel.confidence_labels]


def test_the_why_area_shows_the_confidence_and_the_ai_answers(qtbot: Any) -> None:
    panel = ReviewWhyPanel()
    qtbot.addWidget(panel)
    document = replace(_document(), confidence=_CONFIDENCE)
    panel.show_why(WhyShown(document=document, extra_sources=why_sources(_evidence(), CANDIDATE)))
    names = [row.accessibleName() for row in panel.evidence_row_widgets]
    assert any(REPORT_SOURCE in name for name in names)
    assert any(COVER_SOURCE in name for name in names)
    labels = _confidence_labels(panel)
    assert [label.removeprefix("Evidence confidence: ") for label in labels] == list(_CONFIDENCE)
    assert not panel.evidence_section.isHidden()


def test_either_alone_shows_the_section(qtbot: Any) -> None:
    panel = ReviewWhyPanel()
    qtbot.addWidget(panel)
    bare = replace(_document(), sources=())
    panel.show_why(WhyShown(document=replace(bare, confidence=_CONFIDENCE)))
    assert len(_confidence_labels(panel)) == 2
    assert not panel.evidence_section.isHidden()
    panel.show_why(WhyShown(document=bare, extra_sources=why_sources(_evidence(), CANDIDATE)))
    assert _confidence_labels(panel) == []
    assert len(panel.evidence_row_widgets) == 2
    assert not panel.evidence_section.isHidden()
