"""What the Assistant needs before it sends anything, its keys and its provider (no keyring, no
network: the credential functions are replaced and nothing is sent)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from beatneat.application import assistant_setup
from beatneat.application.assistant_setup import (
    ASSISTANT_KEY_REFERENCES,
    Consent,
    KeyringAssistantKeys,
    MemoryAssistantKeys,
    build_provider,
    key_problem,
    privacy_line,
    readiness,
)
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.ui_state_repository import (
    AssistantPrivacyConsent,
    AssistantPrivacyRepository,
)
from beatneat.domain.assistant import AssistantError
from beatneat.providers.assistant_clients import (
    ClaudeProvider,
    OllamaProvider,
    OpenAICompatibleProvider,
)


def _state(settings: UserSettings, **kwargs: Any) -> str:
    options: dict[str, Any] = {"safe_mode": False, "has_key": lambda _p: False, "consent": None}
    options.update(kwargs)
    return readiness(settings, **options).state


def test_the_setup_steps_come_in_order() -> None:
    assert _state(UserSettings(assistant_enabled=False)) == "off"
    assert _state(UserSettings(assistant_provider="claude"), safe_mode=True) == "safe_mode"
    assert _state(UserSettings()) == "no_provider"
    assert _state(UserSettings(assistant_provider="ollama")) == "no_model"
    assert (
        _state(UserSettings(assistant_provider="openai_compatible", assistant_model="m"))
        == "no_endpoint"
    )
    assert _state(UserSettings(assistant_provider="claude")) == "no_key"
    claude = UserSettings(assistant_provider="claude")
    assert _state(claude, has_key=lambda _p: True) == "confirm"
    assert _state(claude, has_key=lambda _p: True, consent=Consent("claude", "tags")) == "ready"
    # Another provider or privacy level asks again.
    assert _state(claude, has_key=lambda _p: True, consent=Consent("ollama", "tags")) == "confirm"
    paths = UserSettings(assistant_provider="claude", assistant_privacy="tags_and_paths")
    assert _state(paths, has_key=lambda _p: True, consent=Consent("claude", "tags")) == "confirm"
    # Ollama needs no key and no endpoint (its own address on this computer).
    ollama = UserSettings(assistant_provider="ollama", assistant_model="llama3.1")
    assert _state(ollama, consent=Consent("ollama", "tags")) == "ready"


def test_the_confirmation_says_who_receives_what() -> None:
    settings = UserSettings(assistant_provider="ollama", assistant_model="llama3.1")
    step = readiness(settings, safe_mode=False, has_key=lambda _p: False, consent=None)
    assert step.action == "confirm" and step.action_label == "Confirm and start"
    assert "http://127.0.0.1:11434" in step.body
    assert "folder paths hidden" in step.body
    assert "never writes files" in step.body
    assert privacy_line(settings) == "Sends titles, artists and albums; folder paths hidden"
    assert "file and folder names" in privacy_line(UserSettings(assistant_privacy="tags_and_paths"))


def test_full_folder_paths_require_new_consent_even_after_names_were_confirmed() -> None:
    settings = UserSettings(
        assistant_provider="ollama",
        assistant_model="llama3.1",
        assistant_privacy="tags_and_paths",
        assistant_send_full_folder_paths=True,
    )
    old = Consent("ollama", "tags_and_paths")
    step = readiness(settings, safe_mode=False, has_key=lambda _p: False, consent=old)
    assert step.state == "confirm"
    assert "full folder paths" in step.body
    assert "full folder paths" in privacy_line(settings)
    assert _state(settings, consent=Consent("ollama", "tags_and_full_paths")) == "ready"
    assert (
        _state(settings.model_copy(update={"assistant_privacy": "tags"}), consent=old) == "confirm"
    )


def test_the_provider_built_for_each_choice() -> None:
    assert isinstance(
        build_provider(UserSettings(assistant_provider="claude"), "sk-ant-test-00000000"),
        ClaudeProvider,
    )
    assert isinstance(
        build_provider(
            UserSettings(
                assistant_provider="openai_compatible",
                assistant_model="m",
                assistant_endpoint_url="https://example.test/v1",
            ),
            None,
        ),
        OpenAICompatibleProvider,
    )
    assert isinstance(
        build_provider(UserSettings(assistant_provider="ollama", assistant_model="m"), None),
        OllamaProvider,
    )
    with pytest.raises(AssistantError):
        build_provider(UserSettings(assistant_provider="claude"), None)
    with pytest.raises(AssistantError):
        build_provider(UserSettings(), None)


def test_keys_go_only_to_their_fixed_keyring_references(monkeypatch: pytest.MonkeyPatch) -> None:
    stored: dict[str, str] = {}
    monkeypatch.setattr(
        assistant_setup, "store_keyring_secret", lambda ref, secret: stored.update({ref: secret})
    )
    monkeypatch.setattr(
        assistant_setup, "delete_keyring_secret", lambda ref: stored.pop(ref, None) is not None
    )

    class Resolver:
        def resolve(self, reference: str) -> str | None:
            return stored.get(reference)

    keys = KeyringAssistantKeys()
    keys._resolver = Resolver()  # type: ignore[assignment]
    assert not keys.has_key("claude")
    keys.store("claude", "  sk-ant-test-1234567890  ")
    assert stored == {ASSISTANT_KEY_REFERENCES["claude"]: "sk-ant-test-1234567890"}
    assert keys.key("claude") == "sk-ant-test-1234567890"
    assert keys.has_key("claude")
    with pytest.raises(ValueError):
        keys.store("ollama", "sk-ant-test-1234567890")
    with pytest.raises(ValueError):
        keys.store("claude", "short")
    assert keys.remove("claude") is True
    assert stored == {}
    assert ASSISTANT_KEY_REFERENCES == {
        "claude": "keyring:mp3-cleaner/assistant-claude",
        "openai_compatible": "keyring:mp3-cleaner/assistant-openai-compatible",
        "openai": "keyring:mp3-cleaner/assistant-openai",
        "xai": "keyring:mp3-cleaner/assistant-xai",
        "gemini": "keyring:mp3-cleaner/assistant-gemini",
    }


def test_tests_never_reach_the_real_credential_store() -> None:
    assert isinstance(assistant_setup.key_store_factory(), MemoryAssistantKeys)


def test_key_rules_never_echo_the_key() -> None:
    assert key_problem("sk-ant-test-1234567890") is None
    for bad in ("short", "has space in it here", "line\nbreak-0000000"):
        problem = key_problem(bad)
        assert problem is not None and bad not in problem


def test_the_confirmed_privacy_choice_is_interface_state(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory() as session:
        repository = AssistantPrivacyRepository(session)
        assert repository.load() is None
        repository.save(AssistantPrivacyConsent("claude", "tags"))
        session.commit()
    with factory() as session:
        loaded = AssistantPrivacyRepository(session).load()
    assert loaded is not None and (loaded.provider, loaded.privacy) == ("claude", "tags")
    assert loaded.confirmed_at
    with pytest.raises(ValueError):
        AssistantPrivacyConsent("bad provider!", "tags")
