"""The Assistant's three model clients, against fake transports only (no real request)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest

from beatneat.domain.assistant import (
    AssistantError,
    ChatMessage,
    ToolCall,
    ToolResult,
    ToolSpec,
    endpoint_problem,
    model_name_problem,
)
from beatneat.providers.assistant_clients import (
    ANTHROPIC_VERSION,
    CLAUDE_MESSAGES_URL,
    FALLBACK_BETA,
    REQUEST_DEADLINE_SECONDS,
    ClaudeProvider,
    OllamaProvider,
    OpenAICompatibleProvider,
    ProviderRequest,
)
from beatneat.providers.http import HttpRequest, HttpResponse, ProviderHttpError

FAKE_KEY = "sk-test-not-a-real-key-0123456789abcdef"
TOOL = ToolSpec("library_search", "Find tracks.", {"type": "object", "properties": {}})


class FakeTransport:
    """Records each request and answers with the next scripted response (or raises it)."""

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


def sse(*events: tuple[str, dict[str, Any]]) -> bytes:
    return "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events).encode(
        "utf-8"
    )


def claude_stream(*blocks: dict[str, Any], stop: str = "end_turn") -> bytes:
    """A Messages API stream: each block given whole is streamed as its deltas."""

    events: list[tuple[str, dict[str, Any]]] = [
        (
            "message_start",
            {
                "type": "message_start",
                "message": {
                    "model": "claude-sonnet-5-5",
                    "usage": {
                        "input_tokens": 100,
                        "cache_read_input_tokens": 40,
                        "cache_creation_input_tokens": 10,
                        "output_tokens": 1,
                    },
                },
            },
        ),
        ("ping", {"type": "ping"}),
    ]
    for index, block in enumerate(blocks):
        kind = block["type"]
        if kind == "text":
            events.append(
                (
                    "content_block_start",
                    {
                        "type": "content_block_start",
                        "index": index,
                        "content_block": {"type": "text", "text": ""},
                    },
                )
            )
            for piece in (block["text"][:5], block["text"][5:]):
                events.append(
                    (
                        "content_block_delta",
                        {
                            "type": "content_block_delta",
                            "index": index,
                            "delta": {"type": "text_delta", "text": piece},
                        },
                    )
                )
        elif kind == "thinking":
            events.append(
                (
                    "content_block_start",
                    {
                        "type": "content_block_start",
                        "index": index,
                        "content_block": {"type": "thinking", "thinking": "", "signature": ""},
                    },
                )
            )
            events.append(
                (
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": index,
                        "delta": {"type": "signature_delta", "signature": block["signature"]},
                    },
                )
            )
        elif kind == "tool_use":
            events.append(
                (
                    "content_block_start",
                    {
                        "type": "content_block_start",
                        "index": index,
                        "content_block": {
                            "type": "tool_use",
                            "id": block["id"],
                            "name": block["name"],
                            "input": {},
                        },
                    },
                )
            )
            text = json.dumps(block["input"])
            for piece in (text[:4], text[4:]):
                events.append(
                    (
                        "content_block_delta",
                        {
                            "type": "content_block_delta",
                            "index": index,
                            "delta": {"type": "input_json_delta", "partial_json": piece},
                        },
                    )
                )
        events.append(("content_block_stop", {"type": "content_block_stop", "index": index}))
    events.append(
        (
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": stop},
                "usage": {"output_tokens": 25},
            },
        )
    )
    events.append(("message_stop", {"type": "message_stop"}))
    return sse(*events)


def ok(body: bytes) -> HttpResponse:
    return HttpResponse(status=200, headers={}, body=body)


def request(*messages: ChatMessage) -> ProviderRequest:
    return ProviderRequest("You help.", messages or (ChatMessage("user", "Hi"),), (TOOL,))


# ---- Claude ------------------------------------------------------------------------------------


def test_claude_sends_the_messages_api_request_with_the_key_only_in_its_header() -> None:
    transport = FakeTransport(ok(claude_stream({"type": "text", "text": "Hello there"})))
    client = ClaudeProvider(api_key=FAKE_KEY, model="claude-sonnet-5-5", transport=transport)

    reply = client.send(request())

    sent = transport.requests[0]
    assert sent.url == CLAUDE_MESSAGES_URL
    assert sent.method == "POST"
    assert sent.headers["x-api-key"] == FAKE_KEY
    assert sent.headers["anthropic-version"] == ANTHROPIC_VERSION
    assert sent.headers["anthropic-beta"] == FALLBACK_BETA
    assert 0 < sent.timeout <= 60
    body = transport.body()
    assert FAKE_KEY not in json.dumps(body)
    assert body["model"] == "claude-sonnet-5-5"
    assert body["stream"] is True
    assert body["fallbacks"] == "default"
    assert body["output_config"] == {"effort": "medium"}
    assert body["cache_control"] == {"type": "ephemeral"}
    assert "thinking" not in body  # adaptive thinking is the models' default
    assert body["system"] == [{"type": "text", "text": "You help."}]
    assert body["tools"][0]["name"] == "library_search"
    assert body["tools"][0]["input_schema"] == TOOL.parameters
    assert reply.text == "Hello there"
    assert reply.stop == "end"
    # Input counts the cached and cache-creating tokens too.
    assert reply.usage.input_tokens == 150
    assert reply.usage.output_tokens == 25


def test_haiku_has_no_server_side_fallback() -> None:
    transport = FakeTransport(ok(claude_stream({"type": "text", "text": "Hello there"})))
    ClaudeProvider(api_key=FAKE_KEY, model="claude-haiku-5-5", transport=transport).send(request())

    assert "anthropic-beta" not in transport.requests[0].headers
    assert "fallbacks" not in transport.body()


def test_claude_tool_use_is_parsed_and_its_blocks_are_sent_back_unchanged() -> None:
    transport = FakeTransport(
        ok(
            claude_stream(
                {"type": "thinking", "signature": "sig-abc"},
                {"type": "text", "text": "Let me look."},
                {
                    "type": "tool_use",
                    "id": "toolu_1",
                    "name": "library_search",
                    "input": {"text": "beatles", "limit": 5},
                },
                stop="tool_use",
            )
        ),
        ok(claude_stream({"type": "text", "text": "Found 5."})),
    )
    client = ClaudeProvider(api_key=FAKE_KEY, model="claude-opus-5-5", transport=transport)

    first = client.send(request())

    assert first.stop == "tool_use"
    assert first.tool_calls == (
        ToolCall("toolu_1", "library_search", {"text": "beatles", "limit": 5}),
    )
    assert isinstance(first.native, list)
    assert first.native[0] == {"type": "thinking", "thinking": "", "signature": "sig-abc"}

    history = (
        ChatMessage("user", "Find the Beatles"),
        ChatMessage(
            "assistant",
            first.text,
            first.tool_calls,
            native=first.native,
            native_provider="claude",
        ),
        ChatMessage("tool", tool_results=(ToolResult("toolu_1", "library_search", '{"total":5}'),)),
        ChatMessage("user", "And now?"),
    )
    client.send(request(*history))

    wire = transport.body()["messages"]
    assert [message["role"] for message in wire] == ["user", "assistant", "user"]
    assert wire[1]["content"] == first.native
    # The tool result comes first in the merged user message, then the new words.
    assert wire[2]["content"][0] == {
        "type": "tool_result",
        "tool_use_id": "toolu_1",
        "content": '{"total":5}',
    }
    assert wire[2]["content"][1] == {"type": "text", "text": "And now?"}


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (400, "provider"),
        (401, "key_refused"),
        (403, "key_refused"),
        (404, "model"),
        (413, "too_long"),
        (429, "rate_limited"),
        (500, "busy"),
        (529, "busy"),
    ],
)
def test_claude_http_errors_become_plain_banners_without_the_key(status: int, kind: str) -> None:
    body = json.dumps(
        {"type": "error", "error": {"type": "x", "message": f"Bad key {FAKE_KEY} for request"}}
    ).encode()
    transport = FakeTransport(HttpResponse(status=status, headers={}, body=body))
    client = ClaudeProvider(api_key=FAKE_KEY, model="claude-sonnet-5-5", transport=transport)

    with pytest.raises(AssistantError) as caught:
        client.send(request())

    assert caught.value.kind == kind
    assert FAKE_KEY not in caught.value.message
    assert len(transport.requests) == 1  # never retried


def test_a_mid_stream_overload_and_a_truncated_stream_are_errors() -> None:
    overloaded = sse(
        ("message_start", {"type": "message_start", "message": {"usage": {}}}),
        ("error", {"type": "error", "error": {"type": "overloaded_error", "message": "x"}}),
    )
    transport = FakeTransport(ok(overloaded), ok(b"event: message_start\ndata: {}\n\n"))
    client = ClaudeProvider(api_key=FAKE_KEY, model="claude-sonnet-5-5", transport=transport)
    with pytest.raises(AssistantError) as busy:
        client.send(request())
    assert busy.value.kind == "busy"
    with pytest.raises(AssistantError) as truncated:
        client.send(request())
    assert truncated.value.kind == "invalid_response"


def test_refusal_and_length_stops_are_reported() -> None:
    transport = FakeTransport(
        ok(claude_stream({"type": "text", "text": "Partial answer"}, stop="max_tokens")),
        ok(claude_stream(stop="refusal")),
    )
    client = ClaudeProvider(api_key=FAKE_KEY, model="claude-sonnet-5-5", transport=transport)
    assert client.send(request()).stop == "max_tokens"
    assert client.send(request()).stop == "refusal"


def test_no_key_is_refused_before_any_request() -> None:
    with pytest.raises(AssistantError) as caught:
        ClaudeProvider(api_key="  ", model="claude-sonnet-5-5", transport=FakeTransport())
    assert caught.value.kind == "no_key"


def test_cancellation_and_the_deadline_stop_the_request() -> None:
    def cancelled_send(error_kind: str) -> Callable[[HttpRequest], HttpResponse]:
        def send(request: HttpRequest) -> HttpResponse:
            assert request.is_cancelled is not None
            raise ProviderHttpError("x", status=None, retryable=False, failure_kind="cancelled")

        return send

    transport = FakeTransport()
    transport.send = cancelled_send("cancelled")  # type: ignore[method-assign]
    client = ClaudeProvider(api_key=FAKE_KEY, model="claude-sonnet-5-5", transport=transport)
    with pytest.raises(AssistantError) as stopped:
        client.send(request(), is_cancelled=lambda: True)
    assert stopped.value.kind == "cancelled"

    now = [0.0]

    def slow(request: HttpRequest) -> HttpResponse:
        now[0] += REQUEST_DEADLINE_SECONDS + 1
        assert request.is_cancelled is not None and request.is_cancelled()
        raise ProviderHttpError("x", status=None, retryable=False, failure_kind="cancelled")

    timed = FakeTransport()
    timed.send = slow  # type: ignore[method-assign]
    late = ClaudeProvider(
        api_key=FAKE_KEY, model="claude-sonnet-5-5", transport=timed, clock=lambda: now[0]
    )
    with pytest.raises(AssistantError) as expired:
        late.send(request())
    assert expired.value.kind == "timeout"


def test_network_failures_are_not_retried() -> None:
    transport = FakeTransport(
        ProviderHttpError("x", status=None, retryable=True, failure_kind="network")
    )
    client = ClaudeProvider(api_key=FAKE_KEY, model="claude-sonnet-5-5", transport=transport)
    with pytest.raises(AssistantError) as caught:
        client.send(request())
    assert caught.value.kind == "network"
    assert len(transport.requests) == 1


def test_a_chat_too_large_to_send_is_refused_without_a_request() -> None:
    transport = FakeTransport()
    client = ClaudeProvider(api_key=FAKE_KEY, model="claude-sonnet-5-5", transport=transport)
    huge = ChatMessage("user", "x" * 1_100_000)
    with pytest.raises(AssistantError) as caught:
        client.send(request(huge))
    assert caught.value.kind == "too_long"
    assert transport.requests == []


# ---- OpenAI-compatible -------------------------------------------------------------------------


def openai_stream(*chunks: dict[str, Any]) -> bytes:
    return (
        "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
    ).encode()


def test_openai_compatible_streams_tool_calls_and_usage() -> None:
    body = openai_stream(
        {"model": "gpt-x", "choices": [{"delta": {"role": "assistant", "content": ""}}]},
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call_9",
                                "type": "function",
                                "function": {"name": "library_", "arguments": '{"te'},
                            }
                        ]
                    }
                }
            ]
        },
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {"index": 0, "function": {"name": "search", "arguments": 'xt":"a"}'}}
                        ]
                    },
                    "finish_reason": "tool_calls",
                }
            ]
        },
        {"choices": [], "usage": {"prompt_tokens": 70, "completion_tokens": 12}},
    )
    transport = FakeTransport(ok(body))
    client = OpenAICompatibleProvider(
        endpoint="https://example.test/v1/", model="gpt-x", api_key=FAKE_KEY, transport=transport
    )

    reply = client.send(request())

    sent = transport.requests[0]
    assert sent.url == "https://example.test/v1/chat/completions"
    assert sent.headers["authorization"] == f"Bearer {FAKE_KEY}"
    document = transport.body()
    assert document["stream_options"] == {"include_usage": True}
    assert document["messages"][0] == {"role": "system", "content": "You help."}
    assert document["tools"][0]["function"]["name"] == "library_search"
    assert reply.stop == "tool_use"
    assert reply.tool_calls == (ToolCall("call_9", "library_search", {"text": "a"}),)
    assert reply.usage.input_tokens == 70 and reply.usage.output_tokens == 12


def test_openai_compatible_without_a_key_sends_no_authorization_and_tool_results_as_tool_role() -> (
    None
):
    transport = FakeTransport(
        ok(openai_stream({"choices": [{"delta": {"content": "Done"}, "finish_reason": "stop"}]}))
    )
    client = OpenAICompatibleProvider(
        endpoint="http://localhost:1234/v1", model="local", transport=transport
    )
    history = (
        ChatMessage("user", "Q"),
        ChatMessage("assistant", "", (ToolCall("c1", "library_search", {}),)),
        ChatMessage("tool", tool_results=(ToolResult("c1", "library_search", "{}"),)),
    )
    reply = client.send(request(*history))

    assert "authorization" not in transport.requests[0].headers
    wire = transport.body()["messages"]
    assert wire[2]["tool_calls"][0]["function"] == {"name": "library_search", "arguments": "{}"}
    assert wire[3] == {"role": "tool", "tool_call_id": "c1", "content": "{}"}
    assert reply.text == "Done" and reply.stop == "end"
    assert reply.usage.reported is False


def test_openai_compatible_needs_an_endpoint_and_a_model() -> None:
    with pytest.raises(AssistantError):
        OpenAICompatibleProvider(endpoint="", model="m", transport=FakeTransport())
    with pytest.raises(AssistantError):
        OpenAICompatibleProvider(endpoint="https://example.test/v1", model=" ")
    with pytest.raises(AssistantError) as caught:
        OpenAICompatibleProvider(endpoint="http://192.0.2.10/v1", model="m")
    assert caught.value.kind == "endpoint"


# ---- Ollama ------------------------------------------------------------------------------------


def test_ollama_reads_newline_delimited_json_with_tool_calls() -> None:
    lines = [
        {
            "model": "llama3.1",
            "message": {"role": "assistant", "content": "Checking"},
            "done": False,
        },
        {
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"function": {"name": "library_albums", "arguments": {"covers": "missing"}}}
                ],
            },
            "done": False,
        },
        {"done": True, "done_reason": "stop", "prompt_eval_count": 33, "eval_count": 7},
    ]
    transport = FakeTransport(ok("\n".join(json.dumps(line) for line in lines).encode()))
    client = OllamaProvider(model="llama3.1", transport=transport)

    reply = client.send(request())

    assert transport.requests[0].url == "http://127.0.0.1:11434/api/chat"
    assert "authorization" not in transport.requests[0].headers
    assert transport.body()["options"]["num_predict"] > 0
    assert reply.tool_calls == (ToolCall("call_1", "library_albums", {"covers": "missing"}),)
    assert reply.stop == "tool_use"
    assert reply.usage.total == 40


def test_ollama_errors_and_missing_models() -> None:
    transport = FakeTransport(
        HttpResponse(status=404, headers={}, body=b'{"error":"model \\"x\\" not found"}'),
        ok(b'{"error":"boom"}\n'),
    )
    client = OllamaProvider(model="x", transport=transport)
    with pytest.raises(AssistantError) as missing:
        client.send(request())
    assert missing.value.kind == "model"
    assert "not found" in missing.value.message
    with pytest.raises(AssistantError) as failed:
        client.send(request())
    assert failed.value.kind == "provider"


# ---- the settings' rules ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "",
        "https://api.example.test/v1",
        "http://localhost:11434",
        "http://127.0.0.1:8080/v1",
        "http://[::1]:11434",
        "https://192.0.2.10/v1",
    ],
)
def test_allowed_endpoints(url: str) -> None:
    assert endpoint_problem(url) is None


@pytest.mark.parametrize(
    "url",
    [
        "http://192.0.2.10:11434",
        "ftp://example.test",
        "https://user:pass@example.test/v1",
        "https://example.test/v1?key=1",
        "https://example.test/v1#x",
        "https://api.anthropic.com/v1",
        "https://exa mple.test",
        "https://" + "a" * 400,
    ],
)
def test_refused_endpoints(url: str) -> None:
    assert endpoint_problem(url) is not None


def test_model_names() -> None:
    for name in ("", "llama3.1:8b", "gpt-4.1-mini", "openai/gpt-oss-20b", "qwen3@latest"):
        assert model_name_problem(name) is None
    for name in ("two words", "x" * 200, "bad;name"):
        assert model_name_problem(name) is not None
