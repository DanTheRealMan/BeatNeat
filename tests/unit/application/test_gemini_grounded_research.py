"""Google-grounded content stays out of evidence and run history."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import text
from tests.unit.application.test_gemini_result_page import SUGGESTIONS
from tests.unit.application.test_v0837ai_ai_evidence_runs import _library, _track
from tests.unit.providers.test_ai_provider_choices import Transport

from beatneat.application.ai_evidence import AiEvidenceUnavailable
from beatneat.application.ai_evidence_runs import ResearchReportRun
from beatneat.application.gemini_grounded_research import request_grounded_result
from beatneat.config import UserSettings
from beatneat.providers.additional_ai_clients import GeminiGroundingClient


def _client(*, suggestions: str = SUGGESTIONS) -> tuple[GeminiGroundingClient, Transport]:
    transport = Transport(
        {
            "candidates": [
                {
                    "content": {"parts": [{"text": "A grounded example answer"}]},
                    "finishReason": "STOP",
                    "groundingMetadata": {
                        "groundingChunks": [
                            {"web": {"title": "Catalogue", "uri": "https://example.org/recording"}}
                        ],
                        "webSearchQueries": ["example recording", "example release"],
                        "searchEntryPoint": {"renderedContent": suggestions},
                    },
                }
            ],
            "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 40},
        }
    )
    return GeminiGroundingClient(
        "gemini-3.5-flash-lite", "test-key", transport=transport
    ), transport


def test_gemini_is_off_by_default_and_the_automation_run_cannot_return_grounded_results(
    tmp_path: Path,
) -> None:
    factory = _library(tmp_path)
    path = _track(factory, "Song", score=0.4)
    gemini, transport = _client()
    assert UserSettings().ai_research_report_provider == "off"
    with pytest.raises(AiEvidenceUnavailable, match="Choose Gemini"):
        request_grounded_result(factory, UserSettings(), path, client=gemini)
    settings = UserSettings(ai_research_report_provider="gemini")
    with pytest.raises(AiEvidenceUnavailable, match="only in Review"):
        ResearchReportRun(factory, settings).run(paths=[str(path)])
    assert not transport.requests


@pytest.mark.parametrize("suggestions", [SUGGESTIONS, ""])
def test_gemini_records_only_spend_and_keeps_search_results_in_memory(
    tmp_path: Path, suggestions: str
) -> None:
    factory = _library(tmp_path)
    path = _track(factory, "Song", score=0.4)
    client, transport = _client(suggestions=suggestions)
    settings = UserSettings(ai_research_report_provider="gemini")
    with factory() as session:
        evidence_before = session.execute(text("SELECT count(*) FROM candidate_evidence")).scalar()
    result = request_grounded_result(factory, settings, path, client=client)
    if suggestions:
        assert result is not None and result.suggestions_html == suggestions
        assert result.sources == (("Catalogue", "https://example.org/recording"),)
    else:
        assert result is None
    assert len(transport.requests) == 1
    request = transport.requests[0]
    assert request.url.endswith("/models/gemini-3.5-flash-lite:generateContent")
    payload = json.loads(request.body or b"")
    assert payload["tools"] == [{"googleSearch": {}}]
    assert str(path) not in json.dumps(payload)
    with factory() as session:
        assert session.execute(text("SELECT count(*) FROM ai_research_reports")).scalar() == 0
        assert (
            session.execute(text("SELECT count(*) FROM candidate_evidence")).scalar()
            == evidence_before
        )
        assert session.execute(
            text(
                "SELECT provider, input_tokens, output_tokens, web_searches FROM ai_evidence_spend"
            )
        ).one() == ("gemini", 100, 40, 2)


def test_shared_ceiling_also_blocks_the_one_time_view(tmp_path):
    factory = _library(tmp_path)
    path = _track(factory, "Song", score=0.4)
    client, transport = _client()
    settings = UserSettings(
        ai_research_report_provider="gemini", ai_evidence_monthly_ceiling_usd=0.0
    )
    with pytest.raises(AiEvidenceUnavailable, match="combined"):
        request_grounded_result(factory, settings, path, client=client)
    assert not transport.requests
