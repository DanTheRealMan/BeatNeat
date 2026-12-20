"""The guide's real provider selection, with a recording transport only."""

from __future__ import annotations

import json
from urllib.parse import urlsplit

import pytest

from beatneat.application.assistant_trial import AssistantChoice, try_assistant
from beatneat.config import UserSettings
from beatneat.providers import additional_ai_clients, assistant_clients
from beatneat.providers.http import HttpRequest, HttpResponse
from beatneat.providers.local_ai import find_local_ai

_SAMPLE = "private-sample-12345"


@pytest.mark.parametrize(
    ("provider", "host"),
    [
        ("claude", "api.anthropic.com"),
        ("openai", "api.openai.com"),
        ("xai", "api.x.ai"),
        ("gemini", "generativelanguage.googleapis.com"),
        ("ollama", "127.0.0.1"),
        ("lm_studio", "localhost"),
    ],
)
def test_only_the_chosen_service_gets_its_own_key(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, provider: str, host: str
) -> None:
    requests: list[HttpRequest] = []
    local = provider in {"ollama", "lm_studio"}

    class FakeTransport:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def send(self, request: HttpRequest) -> HttpResponse:
            requests.append(request)
            echo = "local" if local else _SAMPLE
            return HttpResponse(400, {}, json.dumps({"message": f"Error with {echo}"}).encode())

    for module in (assistant_clients, additional_ai_clients):
        monkeypatch.setattr(module, "UrllibTransport", FakeTransport)
    settings = UserSettings(assistant_endpoint_url="http://127.0.0.1:9999")
    choice = AssistantChoice(provider, "sample-model" if local else "", "" if local else _SAMPLE)

    def stored(name: str) -> str | None:
        assert name == provider
        return None

    result = try_assistant(settings, choice, stored_key=stored)
    assert len(requests) == 1
    request = requests[0]
    assert urlsplit(request.url).hostname == host
    assert request.body and b"Are you ready?" in request.body
    assert (_SAMPLE in str(request.headers)) is not local
    for text in (
        request.url,
        repr(request),
        repr(request.body),
        repr(choice),
        repr(result),
        caplog.text,
    ):
        assert _SAMPLE not in text


def test_ollama_remote_information_from_model_details_is_respected() -> None:
    class FakeTransport:
        def send(self, request: HttpRequest) -> HttpResponse:
            if request.url.endswith("/api/v1/models"):
                return HttpResponse(200, {}, b'{"models":[]}')
            if request.url.endswith("/api/tags"):
                answer = {"models": [{"name": "alias"}]}
            else:
                assert request.url.endswith("/api/show")
                answer = {"capabilities": ["tools"], "remote_model": "remote"}
            return HttpResponse(200, {}, json.dumps(answer).encode())

    programs = find_local_ai(transport=lambda _: FakeTransport(), installed=lambda _: False)
    ollama = next(p for p in programs if p.provider == "ollama")
    assert not ollama.models
