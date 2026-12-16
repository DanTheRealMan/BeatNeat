"""Provider selection and wire contracts, using only simulated responses."""

from __future__ import annotations

import json

import pytest

from beatneat.application.ai_evidence import configuration_problem, report_settings
from beatneat.application.assistant_setup import build_provider
from beatneat.config import UserSettings
from beatneat.domain.ai_evidence import AiUsage, cost_microusd, parse_report
from beatneat.domain.assistant import AssistantError
from beatneat.providers.http import HttpRequest, HttpResponse


class Transport:
    def __init__(self, document: dict, *, status: int = 200) -> None:
        self.document = document
        self.status = status
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        return HttpResponse(self.status, {}, json.dumps(self.document).encode())


@pytest.mark.parametrize("provider", ["openai", "xai", "gemini", "lm_studio"])
def test_assistant_provider_selection(provider: str) -> None:
    settings = UserSettings.model_validate({"assistant_provider": provider})
    client = build_provider(settings, "test-key" if provider != "lm_studio" else None)
    assert client.provider_id == provider
    assert client.model


def test_openai_cost_and_unpriced_model() -> None:
    model = "gpt-5.4-mini"
    assert cost_microusd("openai", model, AiUsage(input_tokens=1000, web_searches=1)) == 10_750
    settings = UserSettings.model_validate(
        {"ai_research_report_provider": "openai", "ai_research_report_model": "made-up-model"}
    )
    assert "price" in (configuration_problem(report_settings(settings)) or "")


def test_gemini_settings_explain_the_one_time_grounded_result() -> None:
    from beatneat.ui.setting_details.ai_evidence import DETAILS

    details = DETAILS["ai_research_report_provider"]
    assert "live session" in details.interactions
    assert UserSettings().ai_research_report_provider == "off"
    assert (
        UserSettings(ai_research_report_provider="gemini").ai_research_report_provider == "gemini"
    )
    assert UserSettings(ai_cover_reading_provider="gemini").ai_cover_reading_provider == "gemini"


def test_lm_studio_refuses_remote_endpoint() -> None:
    settings = UserSettings.model_validate(
        {"assistant_provider": "lm_studio", "assistant_endpoint_url": "https://example.org/v1"}
    )
    with pytest.raises(AssistantError, match="this computer"):
        build_provider(settings, None)


def test_custom_evidence_reuses_bounded_chat_completions_without_hosted_search() -> None:
    from beatneat.providers.additional_ai_clients import OpenAICompatibleEvidenceClient

    transport = Transport(
        {
            "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20},
        }
    )
    client = OpenAICompatibleEvidenceClient("model", "https://example.test/v1", transport=transport)
    response = client.research("Instructions", "Tags", max_searches=5)
    assert response.usage.output_tokens == 20 and response.searched_urls == ()
    assert transport.requests[0].url == "https://example.test/v1/chat/completions"
    request = json.loads(transport.requests[0].body or b"")
    assert "tools" not in request
    assert request["response_format"]["type"] == "json_schema"
    client.read_cover(b"cover fixture", "image/jpeg")
    cover = json.loads(transport.requests[1].body or b"")
    image = cover["messages"][1]["content"][1]["image_url"]["url"]
    assert image.startswith("data:image/jpeg;base64,")
    with pytest.raises(AssistantError, match="this computer"):
        OpenAICompatibleEvidenceClient("model", "http://example.test/v1", transport=transport)


@pytest.mark.parametrize("searched", [False, True])
def test_responses_research_uses_only_provider_citations(searched: bool) -> None:
    from beatneat.providers.additional_ai_clients import ResponsesEvidenceClient

    url = "https://example.org/release"
    answer = json.dumps({"candidates": [{"artist": "Example", "title": "Song", "sources": [url]}]})
    output = [{"type": "web_search_call", "status": "completed"}] if searched else []
    output.append(
        {
            "type": "message",
            "content": [
                {
                    "type": "output_text",
                    "text": answer,
                    "annotations": [{"type": "url_citation", "url": url}],
                }
            ],
        }
    )
    transport = Transport({"status": "completed", "output": output, "usage": {"input_tokens": 10}})
    client = ResponsesEvidenceClient("openai", "gpt-5.4-mini", "test-key", transport=transport)
    reply = client.research("Instructions", "Tags", max_searches=3)
    request = transport.requests[0]
    assert request.url == "https://api.openai.com/v1/responses"
    assert json.loads(request.body or b"")["max_tool_calls"] == 3
    assert reply.searched_urls == ((url,) if searched else ())
    assert reply.usage.web_searches == int(searched)
    assert (
        bool(parse_report(reply.text, searched=reply.searched_urls).candidates[0].sources)
        == searched
    )


def test_grok_research_reads_reported_searches_and_billed_cost() -> None:
    from beatneat.providers.additional_ai_clients import ResponsesEvidenceClient

    url = "https://example.org/release"
    transport = Transport(
        {
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "content": [
                        {
                            "type": "output_text",
                            "text": "Answer",
                            "annotations": [{"type": "url_citation", "url": url}],
                        }
                    ],
                }
            ],
            "usage": {
                "input_tokens": 12,
                "output_tokens": 8,
                "cost_in_usd_ticks": 123_456_789,
                "server_side_tool_usage_details": {"web_search_calls": 2},
            },
        }
    )
    client = ResponsesEvidenceClient("xai", "grok-4.7", "test-key", transport=transport)
    answer = client.research("Instructions", "Tags", max_searches=3)
    wire = json.loads(transport.requests[0].body or b"")
    assert transport.requests[0].url == "https://api.x.ai/v1/responses"
    assert wire["tools"] == [{"type": "web_search"}]
    assert wire["max_tool_calls"] == 3 and wire["parallel_tool_calls"] is False
    assert wire["store"] is False
    assert answer.billed_cost_microusd == 12_346
    assert answer.usage.web_searches == 2
    assert answer.searched_urls == (url,)


@pytest.mark.parametrize("provider", ["openai", "xai", "gemini", "lm_studio"])
def test_cover_request_sends_only_the_image_and_instructions(provider: str) -> None:
    from beatneat.domain.ai_models import DEFAULT_MODELS
    from beatneat.providers.additional_ai_clients import (
        GeminiCoverClient,
        LMStudioEvidenceClient,
        ResponsesEvidenceClient,
    )

    model = DEFAULT_MODELS[provider]
    answer = '{"album_title":"Example"}'
    if provider == "gemini":
        response = {
            "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": answer}]}}],
            "usageMetadata": {
                "promptTokenCount": 10,
                "candidatesTokenCount": 3,
                "thoughtsTokenCount": 2,
            },
        }
        transport = Transport(response)
        client = GeminiCoverClient(model, "test-key", transport=transport)
    elif provider == "lm_studio":
        transport = Transport(
            {
                "choices": [{"finish_reason": "stop", "message": {"content": answer}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            }
        )
        client = LMStudioEvidenceClient(model, "", transport=transport)
    else:
        transport = Transport(
            {
                "status": "completed",
                "output": [
                    {"type": "message", "content": [{"type": "output_text", "text": answer}]}
                ],
                "usage": {"input_tokens": 10, "output_tokens": 5},
            }
        )
        client = ResponsesEvidenceClient(provider, model, "test-key", transport=transport)

    result = client.read_cover(b"synthetic", "image/jpeg")
    assert result.text == answer
    assert (result.usage.input_tokens, result.usage.output_tokens) == (10, 5)
    assert result.searched_urls == ()
    request = transport.requests[0]
    assert request.body and b"c3ludGhldGlj" in request.body and b"test-key" not in request.body
    if provider == "lm_studio":
        assert request.url == "http://localhost:1234/v1/chat/completions"
        assert "authorization" not in request.headers
    elif provider == "gemini":
        assert request.url.endswith(f"/models/{model}:generateContent")
        assert request.headers["x-goog-api-key"] == "test-key"
    else:
        assert request.headers["authorization"] == "Bearer test-key"
        assert json.loads(request.body)["store"] is False


def test_provider_errors_suppress_the_key_and_do_not_retry(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from beatneat.providers.additional_ai_clients import ResponsesEvidenceClient

    transport = Transport({"error": {"message": "invalid test-key"}}, status=400)
    client = ResponsesEvidenceClient("xai", "grok-4.7", "test-key", transport=transport)
    with pytest.raises(AssistantError) as caught:
        client.read_cover(b"synthetic", "image/jpeg")
    assert "test-key" not in str(caught.value) + caplog.text
    assert len(transport.requests) == 1


def test_responses_cover_refusal_retains_usage() -> None:
    from beatneat.providers.additional_ai_clients import ResponsesEvidenceClient

    transport = Transport(
        {
            "status": "completed",
            "output": [{"type": "message", "content": [{"type": "refusal", "refusal": "Refused"}]}],
            "usage": {"input_tokens": 10, "output_tokens": 2},
        }
    )
    client = ResponsesEvidenceClient("openai", "gpt-5.4-mini", "test-key", transport=transport)
    answer = client.read_cover(b"synthetic", "image/jpeg")
    assert answer.stop == "refusal"
    assert answer.usage == AiUsage(input_tokens=10, output_tokens=2)
