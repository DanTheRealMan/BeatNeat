"""The AI evidence clients: a research report and a cover reading (0.8.37 part AI).

Built on the Assistant's provider layer (``providers/assistant_clients``): the same bounded
transport (proxies ignored, addresses resolved and pinned, redirects refused, responses bounded),
the same error sentences (``AssistantError``), the same key handling (a key is sent only to its
provider and never appears in an error, a log or a returned value) and the same endpoint rule for
Ollama (``http://`` on this computer only, ``https://`` anywhere). No provider SDK is used.

* :class:`ClaudeEvidenceClient`: the Anthropic Messages API (``anthropic-version``
  ``2026-10-21``). A **research report** carries Anthropic's server-side web search tool
  (``web_search_20260209`` on Claude Opus 5.5 and Sonnet 5.5, with dynamic filtering; the basic
  ``web_search_20250305`` on Claude Haiku 5.5), with ``max_uses`` set to the per-track search cap,
  adaptive thinking (the models' default, left on; never a thinking budget) and
  ``output_config.effort`` ``medium``. The answer is streamed (server-sent events), every content
  block is rebuilt whole (the search results with their ``encrypted_content``, the citations), and
  a ``pause_turn`` is continued by sending the paused answer back unchanged, at most
  :data:`MAX_CONTINUATIONS` times. Every address the searches returned and every cited address is
  collected, so the report keeps only sources the search really returned. A **cover reading**
  sends the picture as a base64 image block with structured outputs (``output_config.format``, a
  JSON Schema) at effort ``low``. Opus 5.5 and Sonnet 5.5 requests opt into Anthropic's
  server-side refusal fallback (``fallbacks: "default"``), as the Assistant's do.
* :class:`OllamaEvidenceClient`: Ollama's ``POST <endpoint>/api/chat`` (newline-delimited JSON),
  with ``format`` set to the answer's JSON Schema; a cover reading sends the picture in the
  message's ``images``. A local model has no web access.

Nothing retries: a failure is one ``AssistantError``, so no request spends money silently.
"""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal, Protocol

from beatneat.domain.ai_evidence import (
    COVER_INSTRUCTIONS,
    COVER_QUESTION,
    COVER_SCHEMA,
    REPORT_SCHEMA,
    AiUsage,
)
from beatneat.domain.assistant import DEFAULT_OLLAMA_URL, AssistantError
from beatneat.providers.assistant_clients import (
    ANTHROPIC_VERSION,
    CLAUDE_MESSAGES_URL,
    FALLBACK_BETA,
    MAXIMUM_RESPONSE_BYTES,
    _clean_provider_text,
    _endpoint_origin,
    _error_document_message,
    _int,
    _post,
    _server_sent_events,
)
from beatneat.providers.http import HttpTransport
from beatneat.providers.outgoing import NOT_CONNECTED, Connect

# Models with Anthropic's server-side refusal fallback (Claude Haiku 5.5 has none).
FALLBACK_MODELS: Final = frozenset({"claude-sonnet-5-5", "claude-opus-5-5"})
# The web search tool with dynamic filtering (Opus 5.5, Sonnet 5.5); the basic one otherwise.
WEB_SEARCH_DYNAMIC: Final = "web_search_20260209"
WEB_SEARCH_BASIC: Final = "web_search_20250305"
_DYNAMIC_FILTERING_MODELS: Final = frozenset({"claude-opus-5-5", "claude-sonnet-5-5"})
REPORT_MAX_TOKENS: Final = 16_000
COVER_MAX_TOKENS: Final = 8_000
REPORT_EFFORT: Final = "medium"
COVER_EFFORT: Final = "low"
MAX_CONTINUATIONS: Final = 3
# A research report's searches may take minutes; a cover reading is one short answer.
REPORT_DEADLINE_SECONDS: Final = 420.0
COVER_DEADLINE_SECONDS: Final = 240.0
OLLAMA_REPORT_TOKENS: Final = 8_192
OLLAMA_COVER_TOKENS: Final = 4_096
# A run keeps its local model loaded between tracks (a large model can take minutes to load).
OLLAMA_KEEP_ALIVE: Final = "30m"
IMAGE_MEDIA_TYPES: Final = frozenset({"image/jpeg", "image/png", "image/gif", "image/webp"})

type AnswerStop = Literal["end", "max_tokens", "refusal", "paused"]


@dataclass(frozen=True, slots=True)
class EvidenceAnswer:
    """One model answer: its text, the addresses its searches returned, usage and model."""

    text: str
    usage: AiUsage
    model: str
    stop: AnswerStop = "end"
    searched_urls: tuple[str, ...] = ()
    searches: tuple[str, ...] = ()
    billed_cost_microusd: int | None = None


class EvidenceClient(Protocol):
    """A configured provider for the AI evidence (Claude, Ollama or a test's fake)."""

    provider_id: str
    model: str
    web_search: bool

    def research(
        self,
        system: str,
        user: str,
        *,
        max_searches: int,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> EvidenceAnswer: ...

    def read_cover(
        self,
        image: bytes,
        media_type: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> EvidenceAnswer: ...


def web_search_tool(model: str, max_searches: int) -> dict[str, Any]:
    """The web search tool for ``model``, limited to ``max_searches`` searches in the turn."""

    kind = WEB_SEARCH_DYNAMIC if model in _DYNAMIC_FILTERING_MODELS else WEB_SEARCH_BASIC
    return {"type": kind, "name": "web_search", "max_uses": max(1, int(max_searches))}


# ---- Claude ------------------------------------------------------------------------------------


@dataclass(slots=True)
class _Stream:
    """A Messages API stream rebuilt: whole content blocks, usage, stop reason and model."""

    blocks: list[dict[str, Any]]
    usage: dict[str, int]
    web_searches: int
    stop_reason: str
    model: str


def _record_usage(usage: dict[str, int], values: object) -> int | None:
    """Keep the latest token counts; return the web searches when the usage names them."""

    if not isinstance(values, Mapping):
        return None
    for key in (
        "input_tokens",
        "output_tokens",
        "cache_creation_input_tokens",
        "cache_read_input_tokens",
    ):
        if key in values:
            usage[key] = _int(values[key])
    server = values.get("server_tool_use")
    if isinstance(server, Mapping) and "web_search_requests" in server:
        return _int(server["web_search_requests"])
    return None


def rebuild_stream(body: bytes, *, model: str, secret: str | None) -> _Stream:
    """Every content block of a streamed answer, whole, in order (raises on an error event or
    an answer that ended early)."""

    blocks: dict[int, dict[str, Any]] = {}
    partial_json: dict[int, list[str]] = {}
    usage: dict[str, int] = {}
    searches = 0
    stop_reason = ""
    finished = False
    for event, data in _server_sent_events(body):
        kind = data.get("type", event)
        if kind == "message_start":
            message = data.get("message")
            if isinstance(message, Mapping):
                model = str(message.get("model") or model)
                found = _record_usage(usage, message.get("usage"))
                searches = found if found is not None else searches
        elif kind == "content_block_start":
            index = _int(data.get("index"))
            block = data.get("content_block")
            if isinstance(block, Mapping):
                blocks[index] = json.loads(json.dumps(block))
                if block.get("type") in {"tool_use", "server_tool_use"}:
                    partial_json[index] = []
        elif kind == "content_block_delta":
            _apply_delta(blocks, partial_json, data)
        elif kind == "message_delta":
            delta = data.get("delta")
            if isinstance(delta, Mapping) and delta.get("stop_reason"):
                stop_reason = str(delta["stop_reason"])
            found = _record_usage(usage, data.get("usage"))
            searches = found if found is not None else searches
        elif kind == "message_stop":
            finished = True
        elif kind == "error":
            error = data.get("error")
            error_type = error.get("type") if isinstance(error, Mapping) else ""
            if error_type == "overloaded_error":
                raise AssistantError(
                    "busy", "Claude is overloaded. Nothing was retried; run again later."
                )
            if error_type == "rate_limit_error":
                raise AssistantError(
                    "rate_limited", "Claude says too many requests were sent. Wait a moment."
                )
            detail = _clean_provider_text(
                error.get("message") if isinstance(error, Mapping) else "", secret
            )
            raise AssistantError(
                "provider", f"Claude stopped with an error.{' ' + detail if detail else ''}"
            )
    if not finished:
        raise AssistantError("invalid_response", "Claude's answer ended before it was complete.")
    ordered: list[dict[str, Any]] = []
    for index in sorted(blocks):
        block = blocks[index]
        if index in partial_json:
            text = "".join(partial_json[index])
            if text.strip():
                try:
                    value = json.loads(text)
                except ValueError:
                    value = None
                if isinstance(value, dict):
                    block["input"] = value
            block.setdefault("input", {})
        ordered.append(block)
    return _Stream(ordered, usage, searches, stop_reason, model)


def _apply_delta(
    blocks: dict[int, dict[str, Any]],
    partial_json: dict[int, list[str]],
    data: Mapping[str, Any],
) -> None:
    index = _int(data.get("index"))
    delta = data.get("delta")
    block = blocks.get(index)
    if block is None or not isinstance(delta, Mapping):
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
    elif kind == "citations_delta":
        citation = delta.get("citation")
        if isinstance(citation, Mapping):
            existing = block.get("citations")
            block["citations"] = [*(existing if isinstance(existing, list) else ()), citation]


def searched_addresses(blocks: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    """Every address a web search returned or a citation named, in order, once each."""

    found: list[str] = []
    for block in blocks:
        if block.get("type") == "web_search_tool_result":
            content = block.get("content")
            for item in content if isinstance(content, list) else ():
                if isinstance(item, Mapping) and isinstance(item.get("url"), str):
                    found.append(item["url"])
        citations = block.get("citations")
        for citation in citations if isinstance(citations, list) else ():
            if isinstance(citation, Mapping) and isinstance(citation.get("url"), str):
                found.append(citation["url"])
    return tuple(dict.fromkeys(found))


def search_queries(blocks: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    """The queries the web searches ran (for the report's record)."""

    queries: list[str] = []
    for block in blocks:
        if block.get("type") == "server_tool_use" and block.get("name") == "web_search":
            value = block.get("input")
            query = value.get("query") if isinstance(value, Mapping) else None
            if isinstance(query, str) and query.strip():
                queries.append(" ".join(query.split())[:200])
    return tuple(queries)


def final_text(blocks: Sequence[Mapping[str, Any]]) -> str:
    """The answer's words after its last search (all its words when it searched nothing)."""

    last_tool = -1
    for index, block in enumerate(blocks):
        if block.get("type") not in {"text", "thinking", "redacted_thinking"}:
            last_tool = index
    texts = [
        str(block.get("text", ""))
        for block in blocks[last_tool + 1 :]
        if block.get("type") == "text"
    ]
    text = "".join(texts).strip()
    if text:
        return text
    return "".join(
        str(block.get("text", "")) for block in blocks if block.get("type") == "text"
    ).strip()


def _stop(reason: str) -> AnswerStop:
    if reason in {"max_tokens", "model_context_window_exceeded"}:
        return "max_tokens"
    if reason == "refusal":
        return "refusal"
    if reason == "pause_turn":
        return "paused"
    return "end"


class ClaudeEvidenceClient:
    """Claude for the AI evidence, through the Anthropic Messages API."""

    provider_id = "claude"
    web_search = True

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
            raise AssistantError(
                "no_key",
                "No Claude API key is stored. Store it in "
                "Settings > AI providers > Assistant first.",
            )
        self.model = model
        self._key = api_key.strip()
        self._transport = transport or connect(maximum_body_bytes=MAXIMUM_RESPONSE_BYTES)
        self._clock = clock

    def _headers(self) -> dict[str, str]:
        headers = {
            "x-api-key": self._key,
            "anthropic-version": ANTHROPIC_VERSION,
            "accept": "text/event-stream",
        }
        if self.model in FALLBACK_MODELS:
            headers["anthropic-beta"] = FALLBACK_BETA
        return headers

    def _with_fallback(self, body: dict[str, Any]) -> dict[str, Any]:
        if self.model in FALLBACK_MODELS:
            body["fallbacks"] = "default"
        return body

    def research_body(
        self, system: str, user: str, *, max_searches: int, paused: Sequence[Any] = ()
    ) -> dict[str, Any]:
        messages: list[dict[str, Any]] = [
            {"role": "user", "content": [{"type": "text", "text": user}]}
        ]
        if paused:
            # A paused turn continues from the paused answer, sent back exactly as received.
            messages.append({"role": "assistant", "content": list(paused)})
        return self._with_fallback(
            {
                "model": self.model,
                "max_tokens": REPORT_MAX_TOKENS,
                "stream": True,
                "system": [{"type": "text", "text": system}],
                "messages": messages,
                "tools": [web_search_tool(self.model, max_searches)],
                "output_config": {"effort": REPORT_EFFORT},
            }
        )

    def cover_body(self, image: bytes, media_type: str) -> dict[str, Any]:
        if media_type not in IMAGE_MEDIA_TYPES:
            raise AssistantError("invalid_response", "This picture's type cannot be sent.")
        return self._with_fallback(
            {
                "model": self.model,
                "max_tokens": COVER_MAX_TOKENS,
                "stream": True,
                "system": [{"type": "text", "text": COVER_INSTRUCTIONS}],
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": media_type,
                                    "data": base64.standard_b64encode(image).decode("ascii"),
                                },
                            },
                            {"type": "text", "text": COVER_QUESTION},
                        ],
                    }
                ],
                "output_config": {
                    "effort": COVER_EFFORT,
                    "format": {"type": "json_schema", "schema": COVER_SCHEMA},
                },
            }
        )

    def _send(
        self, body: dict[str, Any], *, deadline: float, is_cancelled: Callable[[], bool] | None
    ) -> _Stream:
        payload = _post(
            self._transport,
            name="Claude",
            url=CLAUDE_MESSAGES_URL,
            headers=self._headers(),
            body=body,
            secret=self._key,
            is_cancelled=is_cancelled,
            clock=self._clock,
            deadline_seconds=deadline,
        )
        return rebuild_stream(payload, model=self.model, secret=self._key)

    def research(
        self,
        system: str,
        user: str,
        *,
        max_searches: int,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> EvidenceAnswer:
        usage = AiUsage()
        paused: list[dict[str, Any]] = []
        model = self.model
        stream: _Stream | None = None
        for _attempt in range(MAX_CONTINUATIONS + 1):
            body = self.research_body(system, user, max_searches=max_searches, paused=paused)
            stream = self._send(body, deadline=REPORT_DEADLINE_SECONDS, is_cancelled=is_cancelled)
            model = stream.model
            counted = sum(
                1
                for block in stream.blocks
                if block.get("type") == "server_tool_use" and block.get("name") == "web_search"
            )
            usage = usage.plus(
                AiUsage(
                    input_tokens=stream.usage.get("input_tokens", 0),
                    output_tokens=stream.usage.get("output_tokens", 0),
                    cache_creation_input_tokens=stream.usage.get("cache_creation_input_tokens", 0),
                    cache_read_input_tokens=stream.usage.get("cache_read_input_tokens", 0),
                    # The usage report counts the billed searches; the blocks are a floor when a
                    # stream names none (a failed search is not billed, so the report wins).
                    web_searches=stream.web_searches if stream.web_searches else counted,
                )
            )
            paused = [*paused, *stream.blocks]
            if stream.stop_reason != "pause_turn":
                break
            if is_cancelled is not None and is_cancelled():
                break
        if stream is None:  # the loop runs at least once
            raise AssistantError("invalid_response", "Claude sent no answer.")
        return EvidenceAnswer(
            text=final_text(paused),
            usage=usage,
            model=model,
            stop=_stop(stream.stop_reason),
            searched_urls=searched_addresses(paused),
            searches=search_queries(paused),
        )

    def read_cover(
        self,
        image: bytes,
        media_type: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> EvidenceAnswer:
        stream = self._send(
            self.cover_body(image, media_type),
            deadline=COVER_DEADLINE_SECONDS,
            is_cancelled=is_cancelled,
        )
        return EvidenceAnswer(
            text=final_text(stream.blocks),
            usage=AiUsage(
                input_tokens=stream.usage.get("input_tokens", 0),
                output_tokens=stream.usage.get("output_tokens", 0),
                cache_creation_input_tokens=stream.usage.get("cache_creation_input_tokens", 0),
                cache_read_input_tokens=stream.usage.get("cache_read_input_tokens", 0),
            ),
            model=stream.model,
            stop=_stop(stream.stop_reason),
        )


# ---- Ollama ------------------------------------------------------------------------------------


class OllamaEvidenceClient:
    """A model on this computer (or the local network) through Ollama's chat API (no key)."""

    provider_id = "ollama"
    web_search = False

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
                "not_configured",
                "Enter the Ollama model's name (such as gemma4:26b) in Settings first.",
            )
        origin = _endpoint_origin(base, "Ollama")
        self.model = model.strip()
        self._url = f"{base}/api/chat"
        self._transport = transport or connect(
            maximum_body_bytes=MAXIMUM_RESPONSE_BYTES, mirror=origin
        )
        self._clock = clock

    def research_body(self, system: str, user: str) -> dict[str, Any]:
        return {
            "model": self.model,
            "stream": True,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "format": REPORT_SCHEMA,
            "options": {"num_predict": OLLAMA_REPORT_TOKENS, "temperature": 0},
            "keep_alive": OLLAMA_KEEP_ALIVE,
        }

    def cover_body(self, image: bytes) -> dict[str, Any]:
        return {
            "model": self.model,
            "stream": True,
            "messages": [
                {"role": "system", "content": COVER_INSTRUCTIONS},
                {
                    "role": "user",
                    "content": COVER_QUESTION,
                    "images": [base64.standard_b64encode(image).decode("ascii")],
                },
            ],
            "format": COVER_SCHEMA,
            "options": {"num_predict": OLLAMA_COVER_TOKENS, "temperature": 0},
            "keep_alive": OLLAMA_KEEP_ALIVE,
        }

    def _send(
        self, body: dict[str, Any], *, deadline: float, is_cancelled: Callable[[], bool] | None
    ) -> EvidenceAnswer:
        payload = _post(
            self._transport,
            name="Ollama",
            url=self._url,
            headers={"accept": "application/x-ndjson"},
            body=body,
            secret=None,
            is_cancelled=is_cancelled,
            clock=self._clock,
            deadline_seconds=deadline,
        )
        return self._answer(payload)

    def _answer(self, payload: bytes) -> EvidenceAnswer:
        texts: list[str] = []
        usage = AiUsage(reported=False)
        finished = False
        reason = ""
        model = self.model
        for line in payload.decode("utf-8", errors="replace").splitlines():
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
            if isinstance(message, Mapping) and isinstance(message.get("content"), str):
                texts.append(message["content"])
            if data.get("done"):
                finished = True
                reason = str(data.get("done_reason") or "")
                usage = AiUsage(
                    input_tokens=_int(data.get("prompt_eval_count")),
                    output_tokens=_int(data.get("eval_count")),
                )
        if not finished:
            raise AssistantError(
                "invalid_response", "Ollama's answer ended before it was complete."
            )
        return EvidenceAnswer(
            text="".join(texts).strip(),
            usage=usage,
            model=model,
            stop="max_tokens" if reason == "length" else "end",
        )

    def research(
        self,
        system: str,
        user: str,
        *,
        max_searches: int,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> EvidenceAnswer:
        del max_searches  # a local model has no web access
        return self._send(
            self.research_body(system, user),
            deadline=REPORT_DEADLINE_SECONDS,
            is_cancelled=is_cancelled,
        )

    def read_cover(
        self,
        image: bytes,
        media_type: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> EvidenceAnswer:
        if media_type not in IMAGE_MEDIA_TYPES:
            raise AssistantError("invalid_response", "This picture's type cannot be sent.")
        return self._send(
            self.cover_body(image), deadline=COVER_DEADLINE_SECONDS, is_cancelled=is_cancelled
        )


__all__ = [
    "COVER_DEADLINE_SECONDS",
    "FALLBACK_MODELS",
    "MAX_CONTINUATIONS",
    "REPORT_DEADLINE_SECONDS",
    "WEB_SEARCH_BASIC",
    "WEB_SEARCH_DYNAMIC",
    "ClaudeEvidenceClient",
    "EvidenceAnswer",
    "EvidenceClient",
    "OllamaEvidenceClient",
    "final_text",
    "rebuild_stream",
    "search_queries",
    "searched_addresses",
    "web_search_tool",
]
