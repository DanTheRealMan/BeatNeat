"""The Assistant's three model clients behind one small interface.

``AssistantProvider.send(request)`` sends the conversation and the tools to a model and returns
one ``ProviderReply``. Three clients implement it, each a thin HTTP client over the project's
bounded transport (``providers/outgoing``: proxies ignored, addresses resolved and
pinned, redirects refused, responses bounded); no provider SDK is used:

* ``ClaudeProvider``: the Anthropic Messages API (``POST https://api.anthropic.com/v1/messages``,
  ``anthropic-version: 2026-10-21``, the key in ``x-api-key``). Public HTTPS only. Adaptive
  thinking is the models' default and is left on; ``output_config.effort`` is ``medium``; the
  response is streamed (server-sent events) so a long answer never meets the transport's
  per-read timeout, and every content block (thinking blocks with their signatures included)
  is returned in ``native`` to be sent back unchanged. Sonnet and Opus requests opt into
  Anthropic's server-side refusal fallback (``fallbacks: "default"``, beta
  ``server-side-fallback-2026-07-01``); Haiku has none. The request carries top-level
  ``cache_control`` so the repeated system prompt, tools and history are cached between the
  rounds of one question.
* ``OpenAICompatibleProvider``: ``POST <endpoint>/chat/completions`` with streamed chunks
  (``stream_options.include_usage``) and the key, when one is stored, as ``Authorization:
  Bearer``.
* ``OllamaProvider``: Ollama's ``POST <endpoint>/api/chat`` (newline-delimited JSON).

The two configurable endpoints are one ``LocalMirrorOrigin`` each: ``https://`` anywhere (a
server on the local network included) or ``http://`` on this computer only.

Nothing retries: a failure is one ``AssistantError`` with a plain sentence, so no request spends
tokens silently. Every request has a 60-second limit without data and a 180-second limit in all,
and stops at once when cancelled. Keys never appear in an error, a log or a returned value.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Protocol

from beatneat.domain.ai_evidence import AiUsage, cost_microusd
from beatneat.domain.ai_models import GEMINI_BASE, OPENAI_BASE
from beatneat.domain.assistant import (
    DEFAULT_OLLAMA_URL,
    AssistantError,
    ChatMessage,
    ProviderReply,
    StopReason,
    TokenUsage,
    ToolCall,
    ToolSpec,
    local_endpoint_problem,
    provider_label,
)
from beatneat.providers.http import (
    HttpRequest,
    HttpResponse,
    HttpTransport,
    LocalMirrorOrigin,
    ProviderHttpError,
    ProviderResponseError,
)
from beatneat.providers.outgoing import NOT_CONNECTED, Connect

CLAUDE_MESSAGES_URL: Final = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION: Final = "2026-10-21"
FALLBACK_BETA: Final = "server-side-fallback-2026-07-01"
# Models with Anthropic's server-side refusal fallback (Claude Haiku 5.5 has none).
_FALLBACK_MODELS: Final = frozenset({"claude-sonnet-5-5", "claude-opus-5-5"})
CLAUDE_MAX_TOKENS: Final = 16_000
CLAUDE_EFFORT: Final = "medium"
OLLAMA_MAX_TOKENS: Final = 8_192
# Seconds without a byte (the transport's per-read limit, at most 60), and in all.
READ_TIMEOUT_SECONDS: Final = 60.0
REQUEST_DEADLINE_SECONDS: Final = 180.0
MAXIMUM_RESPONSE_BYTES: Final = 8_000_000
_USER_AGENT: Final = "BeatNeat-Assistant"
_PROVIDER_MESSAGE_LIMIT: Final = 200
# Long runs of key-like characters (an API key, a token) in a provider's error text.
_KEY_LIKE: Final = re.compile(r"[A-Za-z0-9_\-]{24,}")
# Gemini and Grok answer a wrong key with HTTP 400 and one of these (0.8.67).
_WRONG_KEY: Final = re.compile(rb"API_KEY_INVALID|API key not valid|Incorrect API key")


@dataclass(frozen=True, slots=True)
class ProviderRequest:
    """What one model call sends: the system prompt, the conversation and the tools."""

    system: str
    messages: tuple[ChatMessage, ...]
    tools: tuple[ToolSpec, ...]


class AssistantProvider(Protocol):
    """One configured model; ``send`` returns its answer or raises ``AssistantError``."""

    provider_id: str
    model: str

    def send(
        self, request: ProviderRequest, *, is_cancelled: Callable[[], bool] | None = None
    ) -> ProviderReply: ...


# ---- shared HTTP ------------------------------------------------------------------------------


def _deadline(
    is_cancelled: Callable[[], bool] | None, seconds: float, clock: Callable[[], float]
) -> tuple[Callable[[], bool], Callable[[], bool]]:
    """A cancellation check that also fires after ``seconds``, and whether the time ran out."""

    ends_at = clock() + seconds

    def expired() -> bool:
        return clock() >= ends_at

    def cancelled() -> bool:
        return expired() or (is_cancelled is not None and is_cancelled())

    return cancelled, expired


def _clean_provider_text(text: object, secret: str | None) -> str:
    """A provider's short error text without the key or anything key-like, bounded."""

    if not isinstance(text, str):
        return ""
    clean = text if not secret else text.replace(secret, "[key]")
    clean = _KEY_LIKE.sub("[redacted]", clean)
    clean = " ".join(clean.split())
    if len(clean) > _PROVIDER_MESSAGE_LIMIT:
        clean = clean[: _PROVIDER_MESSAGE_LIMIT - 1] + "…"
    return clean


def _error_text(body: bytes) -> object:
    """The ``message`` of a JSON error document (Anthropic, OpenAI and Ollama shapes)."""

    try:
        document = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return ""
    if not isinstance(document, dict):
        return ""
    error = document.get("error")
    if isinstance(error, dict):
        return error.get("message", "")
    if isinstance(error, str):
        return error
    return document.get("message", "")


def _status_error(name: str, status: int, body: bytes, secret: str | None) -> AssistantError:
    detail = _clean_provider_text(_error_text(body), secret)
    said = f" It said: {detail}" if detail else ""
    if status in {401, 403} or (status == 400 and _WRONG_KEY.search(body)):
        return AssistantError(
            "key_refused",
            f"{name} refused the key (HTTP {status}). Store a valid key with Store key… and "
            "try again.",
        )
    if status == 404:
        return AssistantError(
            "model",
            f"{name} did not find the model or the address (HTTP 404). Check the model and the "
            f"endpoint in Settings.{said}",
        )
    if status == 413:
        return AssistantError("too_long", "This chat is too long to send. Start a new chat.")
    if status == 429:
        return AssistantError(
            "rate_limited",
            f"{name} says too many requests were sent (HTTP 429). Wait a moment, then send again.",
        )
    if status in {500, 502, 503, 504, 529}:
        return AssistantError(
            "busy",
            f"{name} is busy or unavailable (HTTP {status}). Nothing was retried; send again "
            "in a moment.",
        )
    return AssistantError("provider", f"{name} could not answer (HTTP {status}).{said}")


def _post(
    transport: HttpTransport,
    *,
    name: str,
    url: str,
    headers: Mapping[str, str],
    body: Mapping[str, Any],
    secret: str | None,
    is_cancelled: Callable[[], bool] | None,
    clock: Callable[[], float],
    deadline_seconds: float = REQUEST_DEADLINE_SECONDS,
) -> bytes:
    """POST ``body`` as JSON and return the whole (streamed) response body, or raise.

    ``deadline_seconds`` bounds the whole request (0.8.37 part AI: a research report's web
    searches may take longer than a chat answer)."""

    payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    cancelled, expired = _deadline(is_cancelled, deadline_seconds, clock)
    try:
        request = HttpRequest(
            method="POST",
            url=url,
            headers={
                "content-type": "application/json",
                "user-agent": _USER_AGENT,
                **headers,
            },
            body=payload,
            timeout=READ_TIMEOUT_SECONDS,
            maximum_response_bytes=MAXIMUM_RESPONSE_BYTES,
            is_cancelled=cancelled,
            deadline_seconds=deadline_seconds,
        )
    except ValueError as error:
        raise AssistantError(
            "too_long", "This chat is too long to send. Start a new chat."
        ) from error
    try:
        response: HttpResponse = transport.send(request)
    except ProviderHttpError as error:
        if error.failure_kind == "cancelled":
            if expired():
                raise AssistantError(
                    "timeout",
                    f"{name} did not finish within {int(deadline_seconds)} seconds. "
                    "Nothing was retried; ask a shorter question or send again.",
                ) from error
            raise AssistantError("cancelled", "Stopped. Nothing more was sent.") from error
        if error.failure_kind == "not_sent":
            raise AssistantError("switched_off", str(error)) from error
        if error.failure_kind == "policy":
            raise AssistantError(
                "endpoint",
                f"{name}'s address is not allowed: plain http:// only for this computer, and an "
                "address must not redirect.",
            ) from error
        raise AssistantError(
            "network",
            f"{name} could not be reached (a network error or no answer within "
            f"{int(READ_TIMEOUT_SECONDS)} seconds). Nothing was retried.",
        ) from error
    except ProviderResponseError as error:
        raise AssistantError(
            "invalid_response", f"{name} sent an answer that was too large to read."
        ) from error
    except ValueError as error:
        raise AssistantError("endpoint", f"{name}'s address is not valid: {error}") from error
    if response.status != 200:
        raise _status_error(name, response.status, response.body, secret)
    return response.body


def _server_sent_events(body: bytes) -> list[tuple[str, dict[str, Any]]]:
    """``(event, data)`` pairs of a server-sent-events body; ``[DONE]`` and junk are skipped."""

    events: list[tuple[str, dict[str, Any]]] = []
    event = ""
    data_lines: list[str] = []

    def flush() -> None:
        nonlocal event, data_lines
        if data_lines:
            text = "\n".join(data_lines)
            if text.strip() != "[DONE]":
                try:
                    document = json.loads(text)
                except ValueError:
                    document = None
                if isinstance(document, dict):
                    events.append((event, document))
        event = ""
        data_lines = []

    for raw in body.decode("utf-8", errors="replace").splitlines():
        line = raw.rstrip("\r")
        if not line:
            flush()
        elif line.startswith(":"):
            continue
        elif line.startswith("event:"):
            event = line.removeprefix("event:").strip()
        elif line.startswith("data:"):
            data_lines.append(line.removeprefix("data:").removeprefix(" "))
    flush()
    return events


def _arguments_from_json(text: str) -> dict[str, Any]:
    if not text.strip():
        return {}
    try:
        value = json.loads(text)
    except ValueError:
        return {"_invalid_arguments": text[:200]}
    return value if isinstance(value, dict) else {"_invalid_arguments": text[:200]}


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _merged(wire: list[dict[str, Any]], message: dict[str, Any]) -> None:
    """Append ``message``, merging it into the previous one of the same role (Claude)."""

    if wire and wire[-1]["role"] == message["role"]:
        wire[-1]["content"] = [*wire[-1]["content"], *message["content"]]
    else:
        wire.append(message)


# ---- Claude ------------------------------------------------------------------------------------


class ClaudeProvider:
    """Claude through the Anthropic Messages API."""

    provider_id = "claude"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        transport: HttpTransport | None = None,
        connect: Connect = NOT_CONNECTED,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not api_key.strip():
            raise AssistantError("no_key", "No Claude API key is stored. Use Store key… first.")
        self.model = model
        self._key = api_key.strip()
        self._transport = transport or connect(maximum_body_bytes=MAXIMUM_RESPONSE_BYTES)
        self._clock = clock

    def wire_messages(self, messages: Sequence[ChatMessage]) -> list[dict[str, Any]]:
        wire: list[dict[str, Any]] = []
        for message in messages:
            if message.role == "user":
                _merged(wire, {"role": "user", "content": [{"type": "text", "text": message.text}]})
            elif message.role == "tool":
                _merged(
                    wire,
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": result.call_id,
                                "content": result.content,
                                **({"is_error": True} if result.is_error else {}),
                            }
                            for result in message.tool_results
                        ],
                    },
                )
            elif message.native_provider == self.provider_id and isinstance(message.native, list):
                # Exactly as received: thinking blocks and their signatures, fallback blocks.
                _merged(wire, {"role": "assistant", "content": list(message.native)})
            else:
                content: list[dict[str, Any]] = []
                if message.text:
                    content.append({"type": "text", "text": message.text})
                content.extend(
                    {
                        "type": "tool_use",
                        "id": call.call_id,
                        "name": call.name,
                        "input": call.arguments,
                    }
                    for call in message.tool_calls
                )
                _merged(wire, {"role": "assistant", "content": content})
        return wire

    def request_body(self, request: ProviderRequest) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.model,
            "max_tokens": CLAUDE_MAX_TOKENS,
            "stream": True,
            "system": [{"type": "text", "text": request.system}],
            "messages": self.wire_messages(request.messages),
            "tools": [
                {
                    "name": tool.name,
                    "description": tool.description,
                    "input_schema": tool.parameters,
                }
                for tool in request.tools
            ],
            "output_config": {"effort": CLAUDE_EFFORT},
            # The system prompt, the tools and the history repeat on every round: cache them.
            "cache_control": {"type": "ephemeral"},
        }
        if self.model in _FALLBACK_MODELS:
            body["fallbacks"] = "default"
        return body

    def send(
        self, request: ProviderRequest, *, is_cancelled: Callable[[], bool] | None = None
    ) -> ProviderReply:
        headers = {
            "x-api-key": self._key,
            "anthropic-version": ANTHROPIC_VERSION,
            "accept": "text/event-stream",
        }
        if self.model in _FALLBACK_MODELS:
            headers["anthropic-beta"] = FALLBACK_BETA
        body = _post(
            self._transport,
            name="Claude",
            url=CLAUDE_MESSAGES_URL,
            headers=headers,
            body=self.request_body(request),
            secret=self._key,
            is_cancelled=is_cancelled,
            clock=self._clock,
        )
        return self._reply(body)

    def _reply(self, body: bytes) -> ProviderReply:
        blocks: dict[int, dict[str, Any]] = {}
        partial_json: dict[int, list[str]] = {}
        usage: dict[str, int] = {}
        stop_reason = ""
        model = self.model
        finished = False
        for event, data in _server_sent_events(body):
            kind = data.get("type", event)
            if kind == "message_start":
                message = data.get("message")
                if isinstance(message, dict):
                    model = str(message.get("model") or model)
                    self._record_usage(usage, message.get("usage"))
            elif kind == "content_block_start":
                index = _int(data.get("index"))
                block = data.get("content_block")
                if isinstance(block, dict):
                    blocks[index] = dict(block)
                    if block.get("type") == "tool_use":
                        partial_json[index] = []
            elif kind == "content_block_delta":
                self._apply_delta(blocks, partial_json, data)
            elif kind == "message_delta":
                delta = data.get("delta")
                if isinstance(delta, dict) and delta.get("stop_reason"):
                    stop_reason = str(delta["stop_reason"])
                self._record_usage(usage, data.get("usage"))
            elif kind == "message_stop":
                finished = True
            elif kind == "error":
                error = data.get("error")
                error_type = error.get("type") if isinstance(error, dict) else ""
                if error_type == "overloaded_error":
                    raise AssistantError(
                        "busy", "Claude is overloaded. Nothing was retried; send again in a moment."
                    )
                if error_type == "rate_limit_error":
                    raise AssistantError(
                        "rate_limited", "Claude says too many requests were sent. Wait a moment."
                    )
                detail = _clean_provider_text(
                    error.get("message") if isinstance(error, dict) else "", self._key
                )
                raise AssistantError(
                    "provider", f"Claude stopped with an error.{' ' + detail if detail else ''}"
                )
        if not finished:
            raise AssistantError(
                "invalid_response", "Claude's answer ended before it was complete."
            )
        native: list[dict[str, Any]] = []
        calls: list[ToolCall] = []
        texts: list[str] = []
        for index in sorted(blocks):
            block = blocks[index]
            if block.get("type") == "tool_use":
                arguments = _arguments_from_json("".join(partial_json.get(index, [])))
                if not arguments and isinstance(block.get("input"), dict):
                    arguments = dict(block["input"])
                block["input"] = arguments
                calls.append(
                    ToolCall(
                        str(block.get("id", f"call_{index}")), str(block.get("name")), arguments
                    )
                )
            elif block.get("type") == "text":
                texts.append(str(block.get("text", "")))
            native.append(block)
        stop: StopReason = (
            "tool_use"
            if stop_reason == "tool_use" and calls
            else "max_tokens"
            if stop_reason in {"max_tokens", "model_context_window_exceeded"}
            else "refusal"
            if stop_reason == "refusal"
            else "end"
        )
        return ProviderReply(
            text="".join(texts).strip(),
            tool_calls=tuple(calls) if stop == "tool_use" else (),
            stop=stop,
            usage=TokenUsage(
                input_tokens=usage.get("input_tokens", 0)
                + usage.get("cache_creation_input_tokens", 0)
                + usage.get("cache_read_input_tokens", 0),
                output_tokens=usage.get("output_tokens", 0),
                cost_microusd=cost_microusd(
                    self.provider_id,
                    model,
                    AiUsage(
                        input_tokens=usage.get("input_tokens", 0),
                        output_tokens=usage.get("output_tokens", 0),
                        cache_creation_input_tokens=usage.get("cache_creation_input_tokens", 0),
                        cache_read_input_tokens=usage.get("cache_read_input_tokens", 0),
                    ),
                ),
            ),
            native=native,
            model=model,
        )

    @staticmethod
    def _record_usage(usage: dict[str, int], values: object) -> None:
        if not isinstance(values, dict):
            return
        for key in (
            "input_tokens",
            "output_tokens",
            "cache_creation_input_tokens",
            "cache_read_input_tokens",
        ):
            if key in values:
                usage[key] = _int(values[key])

    @staticmethod
    def _apply_delta(
        blocks: dict[int, dict[str, Any]],
        partial_json: dict[int, list[str]],
        data: Mapping[str, Any],
    ) -> None:
        index = _int(data.get("index"))
        delta = data.get("delta")
        block = blocks.get(index)
        if block is None or not isinstance(delta, dict):
            return
        kind = delta.get("type")
        if kind == "text_delta":
            block["text"] = str(block.get("text", "")) + str(delta.get("text", ""))
        elif kind == "input_json_delta":
            partial_json.setdefault(index, []).append(str(delta.get("partial_json", "")))
        elif kind == "thinking_delta":
            block["thinking"] = str(block.get("thinking", "")) + str(delta.get("thinking", ""))
        elif kind == "signature_delta":
            block["signature"] = str(delta.get("signature", ""))


# ---- OpenAI-compatible ------------------------------------------------------------------------


def _endpoint_origin(endpoint: str, name: str) -> LocalMirrorOrigin:
    try:
        return LocalMirrorOrigin.from_url(endpoint)
    except ValueError as error:
        raise AssistantError("endpoint", f"{name}'s endpoint is not valid: {error}") from error


def _function_messages(
    messages: Sequence[ChatMessage], *, provider_id: str, ollama: bool
) -> list[dict[str, Any]]:
    """OpenAI's chat format (Ollama's differs in the tool calls' arguments and results)."""

    wire: list[dict[str, Any]] = []
    for message in messages:
        if message.role == "user":
            wire.append({"role": "user", "content": message.text})
        elif message.role == "tool":
            for result in message.tool_results:
                if ollama:
                    wire.append(
                        {"role": "tool", "content": result.content, "tool_name": result.name}
                    )
                else:
                    wire.append(
                        {"role": "tool", "tool_call_id": result.call_id, "content": result.content}
                    )
        elif message.native_provider == provider_id and isinstance(message.native, dict):
            wire.append(dict(message.native))
        else:
            wire.append(_assistant_message(message.text, message.tool_calls, ollama=ollama))
    return wire


def _assistant_message(text: str, calls: Sequence[ToolCall], *, ollama: bool) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": text if text or ollama else None}
    if calls:
        message["tool_calls"] = [
            {"function": {"name": call.name, "arguments": call.arguments}}
            if ollama
            else {
                "id": call.call_id,
                "type": "function",
                "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
            }
            for call in calls
        ]
    return message


def _function_tools(tools: Sequence[ToolSpec]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
            },
        }
        for tool in tools
    ]


def _local_model_origin(endpoint: str) -> LocalMirrorOrigin:
    problem = local_endpoint_problem(endpoint)
    if problem is not None:
        raise AssistantError("endpoint", problem)
    return _endpoint_origin(endpoint, "LM Studio")


class OpenAICompatibleProvider:
    """Any endpoint that speaks OpenAI's chat completions (a cloud service or a local server)."""

    provider_id = "openai_compatible"

    def __init__(
        self,
        *,
        endpoint: str,
        model: str,
        api_key: str | None = None,
        transport: HttpTransport | None = None,
        connect: Connect = NOT_CONNECTED,
        clock: Callable[[], float] = time.monotonic,
        provider: str = "openai_compatible",
    ) -> None:
        if provider in {"openai", "gemini"}:
            endpoint = OPENAI_BASE if provider == "openai" else f"{GEMINI_BASE}/openai"
        base = endpoint.strip().rstrip("/")
        if not base:
            raise AssistantError(
                "not_configured",
                "Enter the endpoint's address in Settings > AI providers > Assistant first.",
            )
        if not model.strip():
            raise AssistantError("not_configured", "Enter the model's name in Settings first.")
        self.provider_id = provider
        self._name = "The endpoint" if provider == "openai_compatible" else provider_label(provider)
        origin = (
            _local_model_origin(base)
            if provider == "lm_studio"
            else _endpoint_origin(base, self._name)
            if provider == "openai_compatible"
            else None
        )
        self.model = model.strip()
        self._url = f"{base}/chat/completions"
        self._key = (api_key.strip() or None) if api_key and provider != "lm_studio" else None
        self._transport = transport or connect(
            maximum_body_bytes=MAXIMUM_RESPONSE_BYTES, mirror=origin
        )
        self._clock = clock

    def request_body(self, request: ProviderRequest) -> dict[str, Any]:
        body = {
            "model": self.model,
            "stream": True,
            "stream_options": {"include_usage": True},
            "messages": [
                {"role": "system", "content": request.system},
                *_function_messages(request.messages, provider_id=self.provider_id, ollama=False),
            ],
            "tools": _function_tools(request.tools),
        }
        if self.provider_id == "openai":
            body.update(store=False, max_completion_tokens=16_000)
        if self.provider_id == "gemini":
            body["max_tokens"] = 16_000
        if self.provider_id == "lm_studio":
            body["max_tokens"] = 8_192
        return body

    def send(
        self, request: ProviderRequest, *, is_cancelled: Callable[[], bool] | None = None
    ) -> ProviderReply:
        headers = {"accept": "text/event-stream"}
        if self._key is not None:
            headers["authorization"] = f"Bearer {self._key}"
        body = _post(
            self._transport,
            name=self._name,
            url=self._url,
            headers=headers,
            body=self.request_body(request),
            secret=self._key,
            is_cancelled=is_cancelled,
            clock=self._clock,
        )
        return self._reply(body)

    def _reply(self, body: bytes) -> ProviderReply:
        texts: list[str] = []
        calls: dict[int, dict[str, Any]] = {}
        finish = ""
        refused = False
        usage: TokenUsage | None = None
        model = self.model
        chunks = 0
        for _event, data in _server_sent_events(body):
            if "error" in data:
                detail = _clean_provider_text(_error_document_message(data), self._key)
                raise AssistantError(
                    "provider",
                    f"The endpoint stopped with an error.{' ' + detail if detail else ''}",
                )
            chunks += 1
            model = str(data.get("model") or model)
            reported = data.get("usage")
            if isinstance(reported, dict):
                input_tokens = _int(reported.get("prompt_tokens"))
                output_tokens = _int(reported.get("completion_tokens"))
                details = reported.get("prompt_tokens_details")
                cached = (
                    min(input_tokens, _int(details.get("cached_tokens")))
                    if isinstance(details, dict)
                    else 0
                )
                usage = TokenUsage(
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    cost_microusd=cost_microusd(
                        self.provider_id,
                        model,
                        AiUsage(
                            input_tokens=input_tokens - cached,
                            output_tokens=output_tokens,
                            cache_read_input_tokens=cached,
                        ),
                    ),
                )
            choices = data.get("choices")
            if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                continue
            choice = choices[0]
            if choice.get("finish_reason"):
                finish = str(choice["finish_reason"])
            delta = choice.get("delta")
            if not isinstance(delta, dict):
                continue
            if isinstance(delta.get("content"), str):
                texts.append(delta["content"])
            refused = refused or bool(delta.get("refusal"))
            for item in delta.get("tool_calls") or ():
                if not isinstance(item, dict):
                    continue
                slot = calls.setdefault(_int(item.get("index")), {"id": "", "name": "", "args": ""})
                if item.get("id"):
                    slot["id"] = str(item["id"])
                if isinstance(item.get("extra_content"), dict):
                    slot["extra_content"] = item["extra_content"]
                function = item.get("function")
                if isinstance(function, dict):
                    if function.get("name"):
                        slot["name"] += str(function["name"])
                    if function.get("arguments"):
                        slot["args"] += str(function["arguments"])
        if not chunks:
            raise AssistantError("invalid_response", "The endpoint sent no answer.")
        tool_calls = tuple(
            ToolCall(
                slot["id"] or f"call_{index}",
                slot["name"],
                _arguments_from_json(slot["args"]),
            )
            for index, slot in sorted(calls.items())
            if slot["name"]
        )
        text = "".join(texts).strip()
        stop: StopReason = (
            "refusal"
            if refused
            else "tool_use"
            if tool_calls and finish in {"tool_calls", "function_call", "stop", ""}
            else "max_tokens"
            if finish == "length"
            else "refusal"
            if finish == "content_filter"
            else "end"
        )
        native = _assistant_message(text, tool_calls, ollama=False)
        for item, slot in zip(
            native.get("tool_calls", ()),
            (slot for _, slot in sorted(calls.items()) if slot["name"]),
            strict=True,
        ):
            if "extra_content" in slot:
                item["extra_content"] = slot["extra_content"]
        return ProviderReply(
            text=text,
            tool_calls=tool_calls if stop == "tool_use" else (),
            stop=stop,
            usage=usage if usage is not None else TokenUsage(reported=False),
            native=native,
            model=model,
        )


def _error_document_message(document: Mapping[str, Any]) -> object:
    error = document.get("error")
    if isinstance(error, dict):
        return error.get("message", "")
    return error if isinstance(error, str) else ""


# ---- Ollama ------------------------------------------------------------------------------------


class OllamaProvider:
    """A local model through Ollama's chat API (no key)."""

    provider_id = "ollama"

    def __init__(
        self,
        *,
        model: str,
        endpoint: str = "",
        transport: HttpTransport | None = None,
        connect: Connect = NOT_CONNECTED,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        base = (endpoint.strip() or DEFAULT_OLLAMA_URL).rstrip("/")
        if not model.strip():
            raise AssistantError(
                "not_configured", "Enter the Ollama model's name (such as llama3.1) in Settings."
            )
        origin = _endpoint_origin(base, "Ollama")
        self.model = model.strip()
        self._url = f"{base}/api/chat"
        self._transport = transport or connect(
            maximum_body_bytes=MAXIMUM_RESPONSE_BYTES, mirror=origin
        )
        self._clock = clock

    def request_body(self, request: ProviderRequest) -> dict[str, Any]:
        return {
            "model": self.model,
            "stream": True,
            "messages": [
                {"role": "system", "content": request.system},
                *_function_messages(request.messages, provider_id=self.provider_id, ollama=True),
            ],
            "tools": _function_tools(request.tools),
            "options": {"num_predict": OLLAMA_MAX_TOKENS},
        }

    def send(
        self, request: ProviderRequest, *, is_cancelled: Callable[[], bool] | None = None
    ) -> ProviderReply:
        body = _post(
            self._transport,
            name="Ollama",
            url=self._url,
            headers={"accept": "application/x-ndjson"},
            body=self.request_body(request),
            secret=None,
            is_cancelled=is_cancelled,
            clock=self._clock,
        )
        return self._reply(body)

    def _reply(self, body: bytes) -> ProviderReply:
        texts: list[str] = []
        calls: list[ToolCall] = []
        done_reason = ""
        usage = TokenUsage(reported=False)
        finished = False
        model = self.model
        for line in body.decode("utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                data = json.loads(line)
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue
            if data.get("error"):
                detail = _clean_provider_text(_error_document_message(data), None)
                raise AssistantError(
                    "provider", f"Ollama stopped with an error.{' ' + detail if detail else ''}"
                )
            model = str(data.get("model") or model)
            message = data.get("message")
            if isinstance(message, dict):
                if isinstance(message.get("content"), str):
                    texts.append(message["content"])
                for item in message.get("tool_calls") or ():
                    function = item.get("function") if isinstance(item, dict) else None
                    if not isinstance(function, dict) or not function.get("name"):
                        continue
                    arguments = function.get("arguments")
                    if isinstance(arguments, str):
                        arguments = _arguments_from_json(arguments)
                    calls.append(
                        ToolCall(
                            f"call_{len(calls) + 1}",
                            str(function["name"]),
                            dict(arguments) if isinstance(arguments, dict) else {},
                        )
                    )
            if data.get("done"):
                finished = True
                done_reason = str(data.get("done_reason") or "")
                usage = TokenUsage(
                    input_tokens=_int(data.get("prompt_eval_count")),
                    output_tokens=_int(data.get("eval_count")),
                )
        if not finished:
            raise AssistantError(
                "invalid_response", "Ollama's answer ended before it was complete."
            )
        text = "".join(texts).strip()
        stop: StopReason = (
            "tool_use" if calls else "max_tokens" if done_reason == "length" else "end"
        )
        return ProviderReply(
            text=text,
            tool_calls=tuple(calls),
            stop=stop,
            usage=usage,
            native=_assistant_message(text, calls, ollama=True),
            model=model,
        )


__all__ = [
    "ANTHROPIC_VERSION",
    "CLAUDE_MESSAGES_URL",
    "FALLBACK_BETA",
    "AssistantProvider",
    "ClaudeProvider",
    "OllamaProvider",
    "OpenAICompatibleProvider",
    "ProviderRequest",
]
