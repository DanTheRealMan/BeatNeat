"""0.8.37 part AI: Review's Why area shows a track's stored AI answers as evidence rows.

The research report and the cover reading are judged against the candidate shown ("agrees",
"disagrees" or "informs"), never duplicated when research already added them to the candidate's
own evidence, and read on the selection's worker from the database only."""

from __future__ import annotations

import io
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from PIL import Image
from tests.unit.application.test_v0837ai_ai_evidence_runs import (
    NOW,
    FakeClient,
    _factory,
    _library,
    _settings,
    _track,
)

from beatneat.application.ai_evidence import (
    COVER_SOURCE,
    REPORT_SOURCE,
    TrackAiEvidence,
    evidence_for_path,
    why_sources,
)
from beatneat.application.ai_evidence_runs import CoverReadingRun, ResearchReportRun
from beatneat.application.why_builder import WhyCandidate, build_why
from beatneat.audio.id3_reader import EmbeddedArtworkPreview
from beatneat.domain.ai_evidence import CoverReading, ParsedReport, ReportCandidate
from beatneat.domain.why import WhySource, forbidden_display_tokens
from beatneat.ui.review_records import CurrentCoverRead
from beatneat.ui.review_selection_reads import read_ai_evidence
from beatneat.ui.review_why_panel import ReviewWhyPanel, WhyShown

CANDIDATE = {"title": "Dark Star", "artist": "Grateful Dead", "album": "Europe '72"}


def _document() -> Any:
    return build_why(
        WhyCandidate(
            provider="musicbrainz-deep-research",
            query_summary="Deep Research used canonical recording data.",
            title="Dark Star",
            artist="Grateful Dead",
            album="Europe '72",
        )
    )


def _evidence() -> TrackAiEvidence:
    return TrackAiEvidence(
        report=ParsedReport(
            summary="The 1972-08-27 show.",
            candidates=(
                ReportCandidate(
                    artist="Grateful Dead",
                    title="Dark Star",
                    album="Sunshine Daydream",
                    date="1972-08-27",
                    confidence=0.8,
                    sources=("https://example.org/show",),
                ),
            ),
        ),
        reading=CoverReading(album_title="Europe '72", artist="Grateful Dead", confidence=0.9),
    )


def test_the_why_area_lists_the_ai_answers_with_their_verdicts(qtbot: Any) -> None:
    panel = ReviewWhyPanel()
    qtbot.addWidget(panel)
    document = _document()
    sources = why_sources(_evidence(), CANDIDATE)
    panel.show_why(WhyShown(document=document, extra_sources=sources))
    names = [row.accessibleName() for row in panel.evidence_row_widgets]
    assert any(REPORT_SOURCE in name for name in names)
    assert any(COVER_SOURCE in name for name in names)
    report, cover = sources
    assert report.verdict == "disagrees" and "differs in album" in report.detail
    assert cover.verdict == "agrees" and "Europe '72" in cover.detail
    assert "disagree" in panel.evidence_section.summary.text()
    # Plain words only: no rule code, bare version or internal identifier.
    for source in sources:
        assert forbidden_display_tokens(f"{source.name} {source.detail}") == []
    # A source research already added to the candidate's evidence is not shown twice.
    duplicate = WhySource(id="x", name=REPORT_SOURCE, detail="from research", verdict="agrees")
    doubled = replace(document, sources=(*document.sources, duplicate))
    panel.show_why(WhyShown(document=doubled, extra_sources=sources))
    names = [row.accessibleName() for row in panel.evidence_row_widgets]
    assert sum(REPORT_SOURCE in name for name in names) == 1


def _png(color: tuple[int, int, int]) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (400, 400), color).save(buffer, format="PNG")
    return buffer.getvalue()


def test_the_selection_read_finds_a_tracks_answers_by_path_and_picture(tmp_path: Path) -> None:
    factory = _library(tmp_path)
    path = _track(factory, "07 Track", score=0.52)
    assert evidence_for_path(factory, str(path)).empty  # nothing stored yet
    client = FakeClient()
    ResearchReportRun(factory, _settings(), client_factory=_factory(client), now=lambda: NOW).run()
    picture = _png((10, 120, 10))
    CoverReadingRun(
        factory,
        _settings(),
        client_factory=_factory(client),
        picture_reader=lambda _path: (picture, "image/png"),
    ).run()

    artwork = EmbeddedArtworkPreview(data=picture, mime_type="image/png", description="")
    found = read_ai_evidence(factory, str(path), CurrentCoverRead(artwork=artwork))
    assert found is not None and found.report is not None and found.reading is not None
    assert json.loads(json.dumps(found.reading.as_dict()))["album_title"] == "Veneta"
    # Without the picture only the report; another file finds nothing.
    without = read_ai_evidence(factory, str(path), CurrentCoverRead())
    assert without is not None and without.reading is None
    assert read_ai_evidence(factory, str(tmp_path / "other.mp3"), CurrentCoverRead()) is None
