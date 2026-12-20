"""Finish the guide with test doubles for both durable stores."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from sqlalchemy.exc import SQLAlchemyError

from beatneat.application.assistant_setup import Consent, MemoryAssistantKeys
from beatneat.application.assistant_trial import AssistantChoice, try_assistant
from beatneat.config import UserSettings
from beatneat.domain.assistant import AssistantError
from beatneat.ui.assistant_controller import DatabaseConsentStore
from beatneat.ui.first_run import FirstRunPlan, apply_first_run_plan

_SAMPLE = "test-sample-private"


def _plan() -> FirstRunPlan:
    return FirstRunPlan(
        folders=(),
        recursive=True,
        fingerprint_executable="fpcalc",
        online_lookup_enabled=False,
        acoustid_enabled=False,
        musicbrainz_enabled=False,
        plex_enabled=False,
        plex_server_url="",
        assistant=AssistantChoice("openai", key=_SAMPLE),
    )


@pytest.mark.parametrize("failure", ["none", "key", "rollback", "consent", "session"])
def test_earlier_changes_are_restored_or_explained(failure: str) -> None:
    events = []

    class Store(MemoryAssistantKeys):
        def store(self, provider: str, secret: str) -> None:
            events.append("store")
            if failure in {"key", "rollback"}:
                raise RuntimeError(secret)
            super().store(provider, secret)

    def confirm(consent: Consent) -> bool:
        assert consent.provider == "openai"
        events.append("confirm")
        if failure == "consent":
            raise RuntimeError(_SAMPLE)
        return failure != "session"

    def persist(settings: UserSettings) -> bool:
        events.append(settings.assistant_provider)
        return not (failure == "rollback" and settings.assistant_provider == "none")

    result = apply_first_run_plan(
        _plan(),
        settings=UserSettings(assistant_enabled=False),
        persist=persist,
        add_root=lambda *_a: pytest.fail(),
        store_secret=lambda *_a: pytest.fail(),
        assistant_keys=Store(),
        confirm_assistant=confirm,
    )
    assert _SAMPLE not in repr(result)
    assert result.complete == (failure == "none")
    if failure in {"key", "rollback"}:
        assert events == ["openai", "store", "none"]
        assert result.settings.assistant_enabled == (failure == "rollback")
        assert ("kept" if failure == "rollback" else "restored") in result.problems[0]
    else:
        assert events == ["openai", "store", "confirm"]
        if failure != "none":
            assert "settings" in result.problems[0] and "key" in result.problems[0]
            assert ("session" in result.problems[0]) == (failure == "session")


def test_a_session_only_confirmation_is_reported_to_the_guide() -> None:
    def unavailable() -> Any:
        raise SQLAlchemyError(_SAMPLE)

    store = DatabaseConsentStore(unavailable)
    consent = Consent("claude", "tags")
    assert store.save(consent) is False
    assert store.load() == consent


def test_a_stored_value_in_a_provider_error_is_never_displayed() -> None:
    def fail(_settings: UserSettings, key: str) -> Any:
        raise AssistantError("provider", f"Unexpected failure with {key}")

    result = try_assistant(
        UserSettings(), AssistantChoice("claude"), stored_key=lambda _: _SAMPLE, build=fail
    )
    assert result.state == "problem" and _SAMPLE not in result.message


def test_key_replacement_checks_write_access_even_if_settings_already_match() -> None:
    keys = MemoryAssistantKeys()
    keys.store("openai", "old-value")
    settings = UserSettings(
        assistant_enabled=True, assistant_provider="openai", musicbrainz_enabled=False
    )
    result = apply_first_run_plan(
        _plan(),
        settings=settings,
        persist=lambda _settings: False,
        add_root=lambda *_a: pytest.fail(),
        store_secret=lambda *_a: pytest.fail(),
        assistant_keys=keys,
        confirm_assistant=lambda _: pytest.fail("Unexpected confirmation"),
    )
    assert not result.complete
    assert keys.keys == {"openai": "old-value"}


def test_refusing_the_key_keeps_the_other_settings() -> None:
    class Refused(MemoryAssistantKeys):
        def store(self, provider: str, secret: str) -> None:
            raise ValueError(secret)

    result = apply_first_run_plan(
        replace(_plan(), fingerprint_executable="other-program"),
        settings=UserSettings(assistant_enabled=False),
        persist=lambda _: True,
        add_root=lambda *_a: pytest.fail(),
        store_secret=lambda *_a: pytest.fail(),
        assistant_keys=Refused(),
        confirm_assistant=lambda _: pytest.fail(),
    )
    assert not result.complete and not result.settings.assistant_enabled
    assert result.settings.fingerprint_executable == "other-program"
    assert "fingerprint_executable" in result.changed
    assert "assistant_enabled" not in result.changed
    assert _SAMPLE not in repr(result)
