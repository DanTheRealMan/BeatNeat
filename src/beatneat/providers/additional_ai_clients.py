"""Raw HTTP clients for the additional AI evidence providers."""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Callable, Iterator, Mapping
from typing import Any
from urllib.parse import quote

from beatneat.domain.ai_evidence import (
    COVER_INSTRUCTIONS,
    COVER_QUESTION,
    COVER_SCHEMA,
    REPORT_SCHEMA,
    AiUsage,
    cost_microusd,
)
from beatneat.domain.ai_models import CLOUD_BASES, GEMINI_BASE, LM_STUDIO_BASE
from beatneat.domain.assistant import (
    AssistantError,
    ProviderReply,
    TokenUsage,
    ToolCall,
    endpoint_problem,
    local_endpoint_problem,
    provider_label,
)
from beatneat.domain.gemini_grounding import GroundedResult
from beatneat.providers.ai_evidence_clients import (
    COVER_DEADLINE_SECONDS,
    COVER_MAX_TOKENS,
    IMAGE_MEDIA_TYPES,
    REPORT_DEADLINE_SECONDS,
    REPORT_MAX_TOKENS,
    AnswerStop,
    EvidenceAnswer,
)
from beatneat.providers.assistant_clients import (
    MAXIMUM_RESPONSE_BYTES,
    REQUEST_DEADLINE_SECONDS,
    ProviderRequest,
    _arguments_from_json,
    _int,
    _local_model_origin,
    _post,
    _server_sent_events,
)
from beatneat.providers.http import HttpTransport
from beatneat.providers.outgoing import NOT_CONNECTED, Connect


def _objects(value: object) -> Iterator[dict[str, Any]]:
    if isinstance(value, list):
        yield from (item for item in value if isinstance(item, dict))


def _document(payload: bytes) -> dict[str, Any]:
    try:
        value = json.loads(payload)
    except (ValueError, UnicodeDecodeError):
        value = None
    if not isinstance(value, dict):
        raise AssistantError("invalid_response", "The AI provider sent an unreadable answer.")
    return value


def _data_uri(image: bytes, media_type: str) -> str:
    if media_type not in IMAGE_MEDIA_TYPES:
        raise AssistantError("invalid_response", "This picture's type cannot be sent.")
    return f"data:{media_type};base64,{base64.b64encode(image).decode('ascii')}"


def _usage(value: object, input_name: str, output_name: str, *, searches: int = 0) -> AiUsage:
    if not isinstance(value, dict):
        return AiUsage(reported=False, web_searches=searches)
    details = value.get(f"{input_name}_details") or {}
    total = _int(value.get(input_name))
    cached = min(total, _int(details.get("cached_tokens"))) if isinstance(details, dict) else 0
    return AiUsage(
        input_tokens=total - cached,
        output_tokens=_int(value.get(output_name)),
        cache_read_input_tokens=cached,
        web_searches=searches,
        reported=input_name in value and output_name in value,
    )


class ResponsesEvidenceClient:
    """OpenAI and xAI Responses for hosted research and vision."""

    def __init__(
        self,
        provider: str,
        model: str,
        api_key: str,
        *,
        transport: HttpTransport | None = None,
        connect: Connect = NOT_CONNECTED,
    ) -> None:
        self.provider_id = provider
        self.model = model
        self.web_search = provider in {"openai", "xai"}
        self.url = f"{CLOUD_BASES[provider]}/responses"
        self._key = api_key
        self._transport = transport or connect(maximum_body_bytes=MAXIMUM_RESPONSE_BYTES)

    def _send(
        self, body: Mapping[str, Any], *, deadline: float, is_cancelled: Callable[[], bool] | None
    ) -> dict[str, Any]:
        payload = _post(
            self._transport,
            name=provider_label(self.provider_id),
            url=self.url,
            headers={"authorization": f"Bearer {self._key}", "accept": "text/event-stream"},
            body={"model": self.model, "store": False, "stream": True, **body},
            secret=self._key,
            is_cancelled=is_cancelled,
            clock=time.monotonic,
            deadline_seconds=deadline,
        )
        for event, data in reversed(_server_sent_events(payload)):
            kind = data.get("type", event)
            response = data.get("response")
            if kind in {"response.completed", "response.incomplete"} and isinstance(response, dict):
                return response
            if kind in {"error", "response.failed"}:
                raise AssistantError("provider", "The AI provider stopped with an error.")
        # Some compatible servers return a plain document even when asked to stream.
        return _document(payload)

    def _answer(self, response: dict[str, Any], *, search_requested: bool) -> EvidenceAnswer:
        status = response.get("status")
        if status not in {"completed", "incomplete"} or response.get("error"):
            raise AssistantError("provider", "The AI provider did not complete the request.")
        output = list(_objects(response.get("output")))
        searches = (
            sum(
                item.get("type") == "web_search_call" and item.get("status") == "completed"
                for item in output
            )
            if search_requested
            else 0
        )
        usage = response.get("usage")
        billed_cost: int | None = None
        if self.provider_id == "xai" and isinstance(usage, dict):
            ticks = usage.get("cost_in_usd_ticks")
            if type(ticks) is int and 0 <= ticks < 2**63:
                # xAI's unit is 1/10 billion USD. Round up to the ledger's micro-dollar.
                billed_cost = -(-ticks // 10_000)
            tool_usage = usage.get("server_side_tool_usage_details")
            if search_requested and isinstance(tool_usage, dict):
                reported = tool_usage.get("web_search_calls")
                if type(reported) is int and reported >= 0:
                    searches = reported
        texts: list[str] = []
        citations: dict[str, None] = {}
        stop: AnswerStop = "end" if status == "completed" else "max_tokens"
        for item in output:
            if item.get("type") != "message":
                continue
            for part in _objects(item.get("content")):
                if part.get("type") == "refusal":
                    stop = "refusal"
                if part.get("type") != "output_text":
                    continue
                text = part.get("text")
                if isinstance(text, str):
                    texts.append(text)
                if searches:
                    for annotation in _objects(part.get("annotations")):
                        url = annotation.get("url")
                        if annotation.get("type") == "url_citation" and isinstance(url, str):
                            citations[url] = None
        return EvidenceAnswer(
            text="\n".join(texts),
            usage=_usage(usage, "input_tokens", "output_tokens", searches=searches),
            model=str(response.get("model") or self.model),
            stop=stop,
            searched_urls=tuple(citations),
            billed_cost_microusd=billed_cost,
        )

    def research(
        self,
        system: str,
        user: str,
        *,
        max_searches: int,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> EvidenceAnswer:
        if not self.web_search:
            raise AssistantError(
                "not_configured", "This provider is unavailable for research reports."
            )
        response = self._send(
            {
                "input": [
                    {"role": "developer", "content": system},
                    {"role": "user", "content": user},
                ],
                "tools": [{"type": "web_search"}],
                "max_tool_calls": max_searches,
                "max_output_tokens": REPORT_MAX_TOKENS,
                **({"parallel_tool_calls": False} if self.provider_id == "xai" else {}),
            },
            deadline=REPORT_DEADLINE_SECONDS,
            is_cancelled=is_cancelled,
        )
        return self._answer(response, search_requested=True)

    def read_cover(
        self, image: bytes, media_type: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> EvidenceAnswer:
        response = self._send(
            {
                "input": [
                    {"role": "system", "content": COVER_INSTRUCTIONS},
                    {
                        "role": "user",
                        "content": [
                            {"type": "input_image", "image_url": _data_uri(image, media_type)},
                            {"type": "input_text", "text": COVER_QUESTION},
                        ],
                    },
                ],
                "max_output_tokens": COVER_MAX_TOKENS,
                "text": {
                    "format": {
                        "type": "json_schema",
                        "name": "cover",
                        "strict": True,
                        "schema": COVER_SCHEMA,
                    }
                },
            },
            deadline=COVER_DEADLINE_SECONDS,
            is_cancelled=is_cancelled,
        )
        return self._answer(response, search_requested=False)


class GrokAssistantProvider(ResponsesEvidenceClient):
    """Grok's function calling keeps encrypted reasoning in memory between rounds."""

    def __init__(
        self,
        model: str,
        api_key: str,
        *,
        transport: HttpTransport | None = None,
        connect: Connect = NOT_CONNECTED,
    ) -> None:
        super().__init__("xai", model, api_key, transport=transport, connect=connect)

    def send(
        self, request: ProviderRequest, *, is_cancelled: Callable[[], bool] | None = None
    ) -> ProviderReply:
        items: list[dict[str, Any]] = [{"role": "system", "content": request.system}]
        for message in request.messages:
            if message.role == "tool":
                items.extend(
                    {
                        "type": "function_call_output",
                        "call_id": result.call_id,
                        "output": result.content,
                    }
                    for result in message.tool_results
                )
            elif message.native_provider == self.provider_id and isinstance(message.native, list):
                items.extend(message.native)
            else:
                items.append({"role": message.role, "content": message.text})
        response = self._send(
            {
                "input": items,
                "tools": [
                    {
                        "type": "function",
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": tool.parameters,
                        "strict": False,
                    }
                    for tool in request.tools
                ],
                "max_output_tokens": 16_000,
            },
            deadline=REQUEST_DEADLINE_SECONDS,
            is_cancelled=is_cancelled,
        )
        answer = self._answer(response, search_requested=False)
        output = list(_objects(response.get("output")))
        calls = tuple(
            ToolCall(item["call_id"], item["name"], _arguments_from_json(item["arguments"]))
            for item in output
            if item.get("type") == "function_call"
            and all(isinstance(item.get(key), str) for key in ("call_id", "name", "arguments"))
        )
        return ProviderReply(
            text=answer.text,
            stop="tool_use"
            if calls and answer.stop == "end"
            else "max_tokens"
            if answer.stop == "max_tokens"
            else "refusal"
            if answer.stop == "refusal"
            else "end",
            tool_calls=calls if answer.stop == "end" else (),
            usage=TokenUsage(
                input_tokens=answer.usage.all_input_tokens,
                output_tokens=answer.usage.output_tokens,
                reported=answer.usage.reported,
                cost_microusd=cost_microusd(self.provider_id, answer.model, answer.usage),
            ),
            native=output,
            model=answer.model,
        )


class GeminiCoverClient:
    """Gemini's native GenerateContent endpoint for a structured cover reading."""

    provider_id = "gemini"
    web_search = False

    def __init__(
        self,
        model: str,
        api_key: str,
        *,
        transport: HttpTransport | None = None,
        connect: Connect = NOT_CONNECTED,
    ) -> None:
        self.model = model
        self._key = api_key
        self._transport = transport or connect(maximum_body_bytes=MAXIMUM_RESPONSE_BYTES)

    def research(
        self,
        system: str,
        user: str,
        *,
        max_searches: int,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> EvidenceAnswer:
        raise AssistantError("not_configured", "Gemini is unavailable for research reports.")

    def _generate(
        self,
        body: dict[str, Any],
        *,
        deadline: float,
        is_cancelled: Callable[[], bool] | None,
    ) -> dict[str, Any]:
        return _document(
            _post(
                self._transport,
                name="Gemini",
                url=f"{GEMINI_BASE}/models/{quote(self.model, safe='')}:generateContent",
                headers={"x-goog-api-key": self._key},
                body=body,
                secret=self._key,
                is_cancelled=is_cancelled,
                clock=time.monotonic,
                deadline_seconds=deadline,
            )
        )

    def read_cover(
        self, image: bytes, media_type: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> EvidenceAnswer:
        if media_type not in IMAGE_MEDIA_TYPES - {"image/gif"}:
            raise AssistantError(
                "invalid_response", "This picture's type cannot be sent to Gemini."
            )
        response = self._generate(
            {
                "systemInstruction": {"parts": [{"text": COVER_INSTRUCTIONS}]},
                "contents": [
                    {
                        "role": "user",
                        "parts": [
                            {
                                "inlineData": {
                                    "mimeType": media_type,
                                    "data": base64.b64encode(image).decode("ascii"),
                                }
                            },
                            {"text": COVER_QUESTION},
                        ],
                    }
                ],
                "generationConfig": {
                    "maxOutputTokens": COVER_MAX_TOKENS,
                    "responseMimeType": "application/json",
                    "responseJsonSchema": COVER_SCHEMA,
                },
            },
            deadline=COVER_DEADLINE_SECONDS,
            is_cancelled=is_cancelled,
        )
        candidate = next(_objects(response.get("candidates")), {})
        reason = candidate.get("finishReason")
        if not reason and not response.get("promptFeedback"):
            raise AssistantError("invalid_response", "Gemini did not complete the request.")
        stop: AnswerStop = (
            "end" if reason == "STOP" else "max_tokens" if reason == "MAX_TOKENS" else "refusal"
        )
        return EvidenceAnswer(
            text=_gemini_text(candidate),
            usage=_gemini_usage(response),
            model=str(response.get("modelVersion") or self.model),
            stop=stop,
        )


def _gemini_text(candidate: dict[str, Any]) -> str:
    content = candidate.get("content")
    parts = _objects(content.get("parts")) if isinstance(content, dict) else ()
    return "".join(
        part["text"]
        for part in parts
        if isinstance(part.get("text"), str) and not part.get("thought")
    )


def _gemini_usage(response: dict[str, Any], *, searches: int = 0) -> AiUsage:
    usage = response.get("usageMetadata")
    counters = usage if isinstance(usage, dict) else {}
    return AiUsage(
        input_tokens=_int(counters.get("promptTokenCount")),
        output_tokens=_int(counters.get("candidatesTokenCount"))
        + _int(counters.get("thoughtsTokenCount")),
        web_searches=searches,
        reported="promptTokenCount" in counters,
    )


class GeminiGroundingClient(GeminiCoverClient):
    """Google Search results for display in one Review session."""

    def search_report(
        self, prompt: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> tuple[GroundedResult | None, AiUsage]:
        response = self._generate(
            {
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "tools": [{"googleSearch": {}}],
                "generationConfig": {"maxOutputTokens": REPORT_MAX_TOKENS},
            },
            deadline=REPORT_DEADLINE_SECONDS,
            is_cancelled=is_cancelled,
        )
        candidate = next(_objects(response.get("candidates")), {})
        raw_grounding = candidate.get("groundingMetadata")
        grounding = raw_grounding if isinstance(raw_grounding, dict) else {}
        queries = grounding.get("webSearchQueries")
        searches = (
            sum(isinstance(query, str) and bool(query.strip()) for query in queries)
            if isinstance(queries, list)
            else 0
        )
        usage = _gemini_usage(response, searches=searches)
        entry = grounding.get("searchEntryPoint")
        suggestions = entry.get("renderedContent") if isinstance(entry, dict) else None
        answer = _gemini_text(candidate)
        if candidate.get("finishReason") != "STOP" or not answer.strip():
            return None, usage
        if not isinstance(suggestions, str) or not suggestions.strip():
            return None, usage
        sources: list[tuple[str, str]] = []
        for chunk in _objects(grounding.get("groundingChunks")):
            web = chunk.get("web")
            if isinstance(web, dict) and isinstance(web.get("uri"), str):
                url = web["uri"]
                if url.startswith("https://"):
                    title = web.get("title")
                    sources.append((title if isinstance(title, str) else "", url))
        if not sources:
            return None, usage
        return GroundedResult(answer, tuple(sources), suggestions), usage


class OpenAICompatibleEvidenceClient:
    """Chat Completions for custom and local endpoints, with no hosted search."""

    provider_id = "openai_compatible"
    web_search = False

    def __init__(
        self,
        model: str,
        endpoint: str,
        *,
        api_key: str | None = None,
        transport: HttpTransport | None = None,
        connect: Connect = NOT_CONNECTED,
    ) -> None:
        self.model = model
        base = endpoint.strip().rstrip("/")
        if not base:
            raise AssistantError("not_configured", "Enter the custom endpoint's address.")
        if problem := endpoint_problem(base):
            raise AssistantError("endpoint", problem)
        origin = (
            _local_model_origin(base)
            if self.provider_id == "lm_studio" or local_endpoint_problem(base) is None
            else None
        )
        self._url = f"{base}/chat/completions"
        self._api_key = api_key
        self._name = (
            "LM Studio" if self.provider_id == "lm_studio" else provider_label(self.provider_id)
        )
        self._transport = transport or connect(
            maximum_body_bytes=MAXIMUM_RESPONSE_BYTES, mirror=origin
        )

    def _send(
        self,
        system: str,
        content: str | list[dict[str, Any]],
        schema: dict[str, Any],
        *,
        deadline: float,
        max_tokens: int,
        is_cancelled: Callable[[], bool] | None,
    ) -> EvidenceAnswer:
        payload = _post(
            self._transport,
            name=self._name,
            url=self._url,
            headers={"authorization": f"Bearer {self._api_key}"} if self._api_key else {},
            body={
                "model": self.model,
                "max_tokens": max_tokens,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": content},
                ],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": "answer", "strict": True, "schema": schema},
                },
            },
            secret=self._api_key,
            is_cancelled=is_cancelled,
            clock=time.monotonic,
            deadline_seconds=deadline,
        )
        response = _document(payload)
        choice = next(_objects(response.get("choices")), {})
        message = choice.get("message")
        if not isinstance(message, dict):
            raise AssistantError("invalid_response", f"{self._name} did not return an answer.")
        reason = choice.get("finish_reason")
        stop: AnswerStop = (
            "refusal"
            if reason == "content_filter" or message.get("refusal")
            else "max_tokens"
            if reason == "length"
            else "end"
        )
        return EvidenceAnswer(
            text=str(message.get("content") or ""),
            usage=_usage(response.get("usage"), "prompt_tokens", "completion_tokens"),
            model=str(response.get("model") or self.model),
            stop=stop,
        )

    def research(
        self,
        system: str,
        user: str,
        *,
        max_searches: int,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> EvidenceAnswer:
        return self._send(
            system,
            user,
            REPORT_SCHEMA,
            deadline=REPORT_DEADLINE_SECONDS,
            max_tokens=REPORT_MAX_TOKENS,
            is_cancelled=is_cancelled,
        )

    def read_cover(
        self, image: bytes, media_type: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> EvidenceAnswer:
        content: list[dict[str, Any]] = [
            {"type": "text", "text": COVER_QUESTION},
            {"type": "image_url", "image_url": {"url": _data_uri(image, media_type)}},
        ]
        return self._send(
            COVER_INSTRUCTIONS,
            content,
            COVER_SCHEMA,
            deadline=COVER_DEADLINE_SECONDS,
            max_tokens=COVER_MAX_TOKENS,
            is_cancelled=is_cancelled,
        )


class LMStudioEvidenceClient(OpenAICompatibleEvidenceClient):
    """LM Studio accepts a loopback address and needs no key."""

    provider_id = "lm_studio"

    def __init__(
        self,
        model: str,
        endpoint: str,
        *,
        transport: HttpTransport | None = None,
        connect: Connect = NOT_CONNECTED,
    ) -> None:
        super().__init__(
            model, endpoint.strip() or LM_STUDIO_BASE, transport=transport, connect=connect
        )
