"""Deezer references stay visible in reports without becoming evidence."""

import json
from pathlib import Path

import pytest
from tests.unit.application.test_v0837ai_ai_evidence_runs import (
    FakeClient,
    _factory,
    _library,
    _settings,
    _track,
)

from beatneat.application.ai_evidence import TrackAiEvidence, suggestions, why_sources
from beatneat.application.ai_evidence_runs import ResearchReportRun, reports_listing
from beatneat.domain.ai_evidence import MAX_SOURCES, parse_report, report_from_dict
from beatneat.providers.ai_evidence_clients import EvidenceAnswer

VALUES = {"artist": "Example Act", "title": "Song", "album": "Release"}


def _report(sources: list[str]) -> TrackAiEvidence:
    result = parse_report(
        json.dumps({"candidates": [{**VALUES, "sources": sources}]}), searched=sources
    )
    return TrackAiEvidence(report=report_from_dict(result.as_dict()))


@pytest.mark.parametrize(
    "url",
    [
        "https://deezer.com/album/42",
        "https://media.DEEZER.COM./42",
        "https://dzr.page.link/demo",
        "https://www%2edeezer.com/42",
    ],
)
def test_deezer_only_is_an_uncited_hint(url: str) -> None:
    evidence = _report([url])
    assert evidence.report is not None
    assert not evidence.report.candidates[0].cited
    assert suggestions(evidence) == []
    (explanation,) = why_sources(evidence, VALUES)
    assert explanation.verdict == "none"
    assert f"{url} · not used (Deezer)" in explanation.detail


def test_mixed_report_uses_only_the_eligible_citation() -> None:
    excluded = "https://www.deezer.com/track/42"
    eligible = "https://not-deezer.com/track/example"
    evidence = _report([excluded, eligible])
    assert evidence.report is not None and evidence.report.candidates[0].cited
    (suggestion,) = suggestions(evidence)
    assert suggestion.url == eligible
    assert excluded not in suggestion.summary
    (explanation,) = why_sources(evidence, VALUES)
    assert explanation.verdict == "agrees"
    assert f"{excluded} · not used (Deezer)" in explanation.detail


def test_excluded_citations_do_not_fill_the_usable_citation_limit() -> None:
    eligible = "https://example.org/track"
    evidence = _report([f"https://deezer.com/track/{n}" for n in range(MAX_SOURCES)] + [eligible])
    assert evidence.report is not None
    assert evidence.report.candidates[0].evidence_sources == (eligible,)


def test_shared_report_list_displays_why_the_citation_was_excluded(tmp_path: Path) -> None:
    url = "https://dzr.page.link/demo"

    class Client(FakeClient):
        def research(self, *_args: object, **_kwargs: object) -> EvidenceAnswer:
            return EvidenceAnswer(
                text=json.dumps({"candidates": [{**VALUES, "sources": [url]}]}),
                usage=self.usage,
                model=self.model,
                searched_urls=(url,),
            )

    factory = _library(tmp_path)
    path = _track(factory, "Song", score=0.4)
    settings = _settings()
    run = ResearchReportRun(factory, settings, client_factory=_factory(Client())).run(
        paths=[str(path)]
    )
    assert run["items"][0]["lead"]["cited"] is False
    report = reports_listing(factory, settings, [str(path)])["tracks"][0]["reports"][0]
    assert report["report"]["candidates"][0]["sources"] == [url]
    assert report["citation_exclusions"] == [{"url": url, "reason": "not used (Deezer)"}]
