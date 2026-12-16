"""The one fixed question that tries the Assistant before anything is saved."""

from __future__ import annotations

import json

import pytest

from beatneat.application.assistant_trial import (
    QUESTION,
    AssistantChoice,
    Trial,
    choice_updates,
    try_assistant,
)
from beatneat.config import UserSettings
from beatneat.domain.assistant import AssistantError, AssistantErrorKind, ProviderReply
from beatneat.providers.assistant_clients import _status_error

KEY = "sk-synthetic-0123456789"


class _Provider:
    provider_id = "any"
    model = "any"

    def __init__(self, error: AssistantError | None = None) -> None:
        self.error = error
        self.requests: list[object] = []

    def send(self, request: object, *, is_cancelled: object = None) -> ProviderReply:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return ProviderReply("ready")


def _try(choice: AssistantChoice, provider: _Provider) -> tuple[Trial, UserSettings, str | None]:
    seen: list[tuple[UserSettings, str | None]] = []

    def build(settings: UserSettings, key: str | None) -> _Provider:
        seen.append((settings, key))
        return provider

    trial = try_assistant(
        UserSettings(assistant_endpoint_url="http://127.0.0.1:9999", assistant_model="old"),
        choice,
        stored_key=lambda name: f"stored-{name}",
        build=build,
    )
    return trial, *seen[0]


def test_the_question_holds_nothing_about_the_library() -> None:
    provider = _Provider()
    trial, settings, key = _try(AssistantChoice("claude", key=f" {KEY} "), provider)
    assert trial == Trial("works")
    assert provider.requests == [QUESTION]
    assert [message.text for message in QUESTION.messages] == ["Are you ready?"]
    assert [tool.name for tool in QUESTION.tools] == ["connection_test"]
    assert key == KEY
    # Another service's model and address don't follow along.
    assert settings.assistant_provider == "claude"
    assert (settings.assistant_model, settings.assistant_endpoint_url) == ("", "")


def test_a_stored_key_is_used_when_none_was_typed() -> None:
    _trial, _settings, key = _try(AssistantChoice("openai"), _Provider())
    assert key == "stored-openai"


@pytest.mark.parametrize(
    ("kind", "state"),
    [
        ("key_refused", "refused"),
        ("network", "no_answer"),
        ("timeout", "no_answer"),
        ("cancelled", "stopped"),
        ("provider", "problem"),
        ("rate_limited", "problem"),
        ("model", "problem"),
    ],
)
def test_each_failure_gets_its_own_answer(kind: AssistantErrorKind, state: str) -> None:
    trial, _settings, _key = _try(
        AssistantChoice("openai", key=KEY), _Provider(AssistantError(kind, "What happened."))
    )
    assert trial.state == state
    if state == "problem":
        assert "What happened." not in trial.message and "try again" in trial.message
    else:
        assert trial.message == ""


def test_the_choice_hides_its_key_and_turns_the_assistant_on() -> None:
    choice = AssistantChoice("ollama", "qwen3:8b", key=KEY)
    assert KEY not in repr(choice)
    updates = choice_updates(choice)
    assert KEY not in json.dumps(updates)
    saved = UserSettings.model_validate(updates)
    assert saved.assistant_enabled
    assert (saved.assistant_provider, saved.assistant_model) == ("ollama", "qwen3:8b")


@pytest.mark.parametrize(
    "message",
    ["API key not valid. Please pass a valid API key.", "Incorrect API key provided: xa***."],
)
def test_gemini_and_grok_refuse_a_wrong_key_with_400(message: str) -> None:
    body = json.dumps([{"error": {"code": 400, "message": message}}]).encode()
    assert _status_error("Gemini", 400, body, KEY).kind == "key_refused"
    assert _status_error("Gemini", 400, b'{"error": "too long"}', KEY).kind == "provider"
