"""0.8.37 part AI: the AI evidence clients against fake transports and recorded streams only.

No request reaches a provider: every answer below is a recorded stream shape (the Messages API's
server-sent events with a web search, Ollama's newline-delimited JSON)."""

from __future__ import annotations

import base64
import json
from typing import Any

import pytest

from beatneat.domain.ai_evidence import COVER_SCHEMA, REPORT_SCHEMA
from beatneat.domain.assistant import AssistantError
from beatneat.providers.ai_evidence_clients import (
    FALLBACK_MODELS,
    MAX_CONTINUATIONS,
    WEB_SEARCH_BASIC,
    WEB_SEARCH_DYNAMIC,
    ClaudeEvidenceClient,
    OllamaEvidenceClient,
    final_text,
    rebuild_stream,
    searched_addresses,
)
from beatneat.providers.assistant_clients import ANTHROPIC_VERSION, CLAUDE_MESSAGES_URL
from beatneat.providers.http import HttpRequest, HttpResponse

FAKE_KEY = "sk-test-not-a-real-key-0123456789abcdef"
REPORT_JSON = json.dumps(
    {
        "summary": "Found the show.",
        "candidates": [
            {
                "artist": "Grateful Dead",
                "title": "Dark Star",
                "album": "Sunshine Daydream",
                "date": "1972-08-27",
                "confidence": 0.8,
                "sources": ["https://example.org/show"],
            }
        ],
        "not_found": False,
    }
)


class FakeTransport:
    """Records each request and answers with the next scripted response."""

    def __init__(self, *responses: HttpResponse | BaseException) -> None:
        self.responses = list(responses)
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response

    def body(self, index: int = -1) -> dict[str, Any]:
        payload = self.requests[index].body
        assert payload is not None
        document = json.loads(payload)
        assert isinstance(document, dict)
        return document


def _ok(body: bytes) -> HttpResponse:
    return HttpResponse(status=200, headers={}, body=body)


def sse(*events: dict[str, Any]) -> bytes:
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


def research_stream(*, stop: str = "end_turn", searches: int = 1, text: str = REPORT_JSON) -> bytes:
    """A recorded web-search answer: a search, its results, then the cited JSON text."""

    return sse(
        {
            "type": "message_start",
            "message": {
                "model": "claude-opus-5-5",
                "usage": {"input_tokens": 1_200, "output_tokens": 1},
            },
        },
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": "Let me search. {not json"},
        },
        {
            "type": "content_block_start",
            "index": 1,
            "content_block": {"type": "server_tool_use", "id": "srvtoolu_1", "name": "web_search"},
        },
        {
            "type": "content_block_delta",
            "index": 1,
            "delta": {"type": "input_json_delta", "partial_json": '{"query": "Dark '},
        },
        {
            "type": "content_block_delta",
            "index": 1,
            "delta": {"type": "input_json_delta", "partial_json": 'Star 1972-08-27"}'},
        },
        {
            "type": "content_block_start",
            "index": 2,
            "content_block": {
                "type": "web_search_tool_result",
                "tool_use_id": "srvtoolu_1",
                "content": [
                    {
                        "type": "web_search_result",
                        "url": "https://example.org/show",
                        "title": "The show",
                        "encrypted_content": "opaque",
                        "page_age": "2020",
                    }
                ],
            },
        },
        {"type": "content_block_start", "index": 3, "content_block": {"type": "text", "text": ""}},
        {
            "type": "content_block_delta",
            "index": 3,
            "delta": {"type": "text_delta", "text": text},
        },
        {
            "type": "content_block_delta",
            "index": 3,
            "delta": {
                "type": "citations_delta",
                "citation": {
                    "type": "web_search_result_location",
                    "url": "https://cited.example.org/page",
                    "title": "Cited",
                    "cited_text": "Dark Star",
                    "encrypted_index": "x",
                },
            },
        },
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop},
            "usage": {"output_tokens": 900, "server_tool_use": {"web_search_requests": searches}},
        },
        {"type": "message_stop"},
    )


def test_a_research_request_carries_the_web_search_tool_and_never_a_thinking_budget() -> None:
    transport = FakeTransport(_ok(research_stream()))
    client = ClaudeEvidenceClient(api_key=FAKE_KEY, model="claude-opus-5-5", transport=transport)
    answer = client.research("system", "dossier", max_searches=3)
    request = transport.requests[0]
    assert request.url == CLAUDE_MESSAGES_URL
    assert request.headers["x-api-key"] == FAKE_KEY
    assert request.headers["anthropic-version"] == ANTHROPIC_VERSION == "2026-10-21"
    assert request.headers["anthropic-beta"] == "server-side-fallback-2026-07-01"
    body = transport.body()
    assert body["tools"] == [{"type": WEB_SEARCH_DYNAMIC, "name": "web_search", "max_uses": 3}]
    assert body["output_config"] == {"effort": "medium"}
    assert body["fallbacks"] == "default" and body["stream"] is True
    assert "thinking" not in body and "temperature" not in body
    assert body["messages"] == [{"role": "user", "content": [{"type": "text", "text": "dossier"}]}]
    assert answer.text == REPORT_JSON
    assert answer.searched_urls == ("https://example.org/show", "https://cited.example.org/page")
    assert answer.searches == ("Dark Star 1972-08-27",)
    assert answer.usage.input_tokens == 1_200 and answer.usage.output_tokens == 900
    assert answer.usage.web_searches == 1 and answer.stop == "end"


def test_haiku_gets_the_basic_search_and_no_fallback() -> None:
    transport = FakeTransport(_ok(research_stream()))
    client = ClaudeEvidenceClient(api_key=FAKE_KEY, model="claude-haiku-5-5", transport=transport)
    client.research("system", "dossier", max_searches=5)
    assert transport.body()["tools"][0]["type"] == WEB_SEARCH_BASIC
    assert "fallbacks" not in transport.body()
    assert "anthropic-beta" not in transport.requests[0].headers
    assert "claude-haiku-5-5" not in FALLBACK_MODELS


def test_a_paused_turn_is_continued_with_the_paused_answer_unchanged() -> None:
    transport = FakeTransport(
        _ok(research_stream(stop="pause_turn", text="")), _ok(research_stream(searches=2))
    )
    client = ClaudeEvidenceClient(api_key=FAKE_KEY, model="claude-sonnet-5-5", transport=transport)
    answer = client.research("system", "dossier", max_searches=4)
    second = transport.body(1)
    assert second["messages"][0]["role"] == "user"
    paused = second["messages"][1]
    assert paused["role"] == "assistant"
    kinds = [block["type"] for block in paused["content"]]
    assert kinds == ["text", "server_tool_use", "web_search_tool_result", "text"]
    # The search result goes back with its encrypted content, the query as whole JSON.
    assert paused["content"][2]["content"][0]["encrypted_content"] == "opaque"
    assert paused["content"][1]["input"] == {"query": "Dark Star 1972-08-27"}
    assert answer.usage.web_searches == 3 and answer.usage.input_tokens == 2_400
    assert answer.stop == "end"


def test_continuations_are_bounded() -> None:
    paused = [_ok(research_stream(stop="pause_turn")) for _ in range(MAX_CONTINUATIONS + 1)]
    transport = FakeTransport(*paused)
    client = ClaudeEvidenceClient(api_key=FAKE_KEY, model="claude-opus-5-5", transport=transport)
    answer = client.research("system", "dossier", max_searches=2)
    assert len(transport.requests) == MAX_CONTINUATIONS + 1
    assert answer.stop == "paused"


def test_an_error_event_and_an_early_end_are_sentences_without_the_key() -> None:
    error = sse(
        {"type": "message_start", "message": {"usage": {}}},
        {"type": "error", "error": {"type": "api_error", "message": f"bad key {FAKE_KEY}"}},
    )
    client = ClaudeEvidenceClient(
        api_key=FAKE_KEY, model="claude-opus-5-5", transport=FakeTransport(_ok(error))
    )
    with pytest.raises(AssistantError) as raised:
        client.research("s", "u", max_searches=1)
    assert raised.value.kind == "provider" and FAKE_KEY not in raised.value.message
    early = sse({"type": "message_start", "message": {"usage": {}}})
    with pytest.raises(AssistantError, match="ended before"):
        rebuild_stream(early, model="m", secret=None)
    with pytest.raises(AssistantError) as refused:
        ClaudeEvidenceClient(
            api_key=FAKE_KEY,
            model="claude-opus-5-5",
            transport=FakeTransport(HttpResponse(status=401, headers={}, body=b"{}")),
        ).research("s", "u", max_searches=1)
    assert refused.value.kind == "key_refused"
    with pytest.raises(AssistantError, match="No Claude API key"):
        ClaudeEvidenceClient(api_key="  ", model="claude-opus-5-5")


def test_a_cover_reading_sends_the_picture_with_structured_outputs() -> None:
    reading = json.dumps({"album_title": "Europe '72", "artist": "Grateful Dead"})
    stream = sse(
        {"type": "message_start", "message": {"usage": {"input_tokens": 1_500}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": reading},
        },
        {
            "type": "message_delta",
            "delta": {"stop_reason": "end_turn"},
            "usage": {"output_tokens": 80},
        },
        {"type": "message_stop"},
    )
    transport = FakeTransport(_ok(stream))
    client = ClaudeEvidenceClient(api_key=FAKE_KEY, model="claude-opus-5-5", transport=transport)
    answer = client.read_cover(b"\xff\xd8jpeg", "image/jpeg")
    body = transport.body()
    image, question = body["messages"][0]["content"]
    assert image["type"] == "image" and image["source"]["media_type"] == "image/jpeg"
    assert base64.b64decode(image["source"]["data"]) == b"\xff\xd8jpeg"
    assert question["type"] == "text"
    assert body["output_config"] == {
        "effort": "low",
        "format": {"type": "json_schema", "schema": COVER_SCHEMA},
    }
    assert "tools" not in body and answer.text == reading and answer.usage.output_tokens == 80
    with pytest.raises(AssistantError, match="cannot be sent"):
        client.read_cover(b"x", "image/tiff")


def test_ollama_answers_with_its_schema_and_sends_pictures_in_images() -> None:
    lines = [
        {"model": "gemma4:26b", "message": {"role": "assistant", "content": '{"summary": '}},
        {"model": "gemma4:26b", "message": {"role": "assistant", "content": '"x"}'}},
        {"done": True, "done_reason": "stop", "prompt_eval_count": 300, "eval_count": 40},
    ]
    payload = "\n".join(json.dumps(line) for line in lines).encode()
    transport = FakeTransport(
        HttpResponse(status=200, headers={}, body=payload),
        HttpResponse(status=200, headers={}, body=payload),
    )
    client = OllamaEvidenceClient(model="gemma4:26b", transport=transport)
    answer = client.research("system", "dossier", max_searches=5)
    assert transport.requests[0].url == "http://127.0.0.1:11434/api/chat"
    body = transport.body(0)
    assert body["format"] == REPORT_SCHEMA and "tools" not in body
    assert body["keep_alive"] == "30m" and body["stream"] is True
    assert body["messages"] == [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "dossier"},
    ]
    assert answer.text == '{"summary": "x"}' and answer.usage.input_tokens == 300
    assert answer.searched_urls == () and client.web_search is False
    client.read_cover(b"png-bytes", "image/png")
    cover = transport.body(1)
    assert cover["format"] == COVER_SCHEMA
    assert base64.b64decode(cover["messages"][1]["images"][0]) == b"png-bytes"
    with pytest.raises(AssistantError, match="model's name"):
        OllamaEvidenceClient(model=" ")
    with pytest.raises(AssistantError):
        OllamaEvidenceClient(model="m", endpoint="http://192.0.2.10:11434")


def test_the_final_text_is_the_answer_after_the_last_search() -> None:
    blocks = [
        {"type": "text", "text": "I will search {"},
        {"type": "server_tool_use", "name": "web_search", "input": {"query": "q"}},
        {"type": "web_search_tool_result", "content": {"type": "error", "error_code": "x"}},
        {"type": "text", "text": "{}"},
    ]
    assert final_text(blocks) == "{}"
    assert searched_addresses(blocks) == ()
    assert final_text([{"type": "text", "text": "only"}]) == "only"
