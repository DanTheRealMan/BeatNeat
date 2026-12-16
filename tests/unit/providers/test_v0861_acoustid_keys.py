"""0.8.61: the AcoustID keys in AcoustID's own names, and the swap between them caught.

Example: the key on acoustid.org's API key page is the *user* API key.
Copied into the application key's row, it made AcoustID refuse every lookup with error 4
("invalid API key") while the user key read "set". Now a refused application key is compared
with the user key in memory (hashes, constant time): the same key in both rows says so, error 4
names the usual mix-up and error 6 points to the user API key.

Everything is synthetic: an in-memory keyring (never Windows Credential Manager), a fake HTTP
transport and made-up key values that no message, record or log may contain.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError

from beatneat.application.provider_runtime import TransactionalProviderCache
from beatneat.automation.service import capability_effects
from beatneat.db.engine import create_database, create_session_factory
from beatneat.providers import acoustid, acoustid_keys
from beatneat.providers.acoustid import (
    ACOUSTID_APPLICATION_KEY_SETTINGS,
    ACOUSTID_MIX_UP_HINT,
    ACOUSTID_SAME_KEYS_MESSAGE,
    ACOUSTID_USER_KEY_SETTINGS,
    ACOUSTID_USER_KEY_URL,
    AcoustIdGateway,
    ProviderBlockedError,
    ProviderCredentialRejectedError,
    acoustid_error_reason,
    acoustid_key_matches_stored,
    acoustid_key_test_problem,
    acoustid_keys_match,
    acoustid_rejection_next_step,
    acoustid_rejection_problem,
    acoustid_rejection_title,
    acoustid_stored_keys_match,
    acoustid_user_key_status,
)
from beatneat.providers.acoustid_contribution import AcoustIdContributionGateway
from beatneat.providers.credential_health import CREDENTIALS
from beatneat.providers.credentials import (
    ACOUSTID_USER_KEY_REFERENCE,
    CredentialResolutionError,
    SecureCredentialResolver,
)
from beatneat.providers.http import HttpRequest, HttpResponse, JsonHttpClient, RateLimiter
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD

_NOW = datetime(2026, 11, 27, 9, 1, tzinfo=UTC)
_APPLICATION_REFERENCE = "keyring:mp3-cleaner/acoustid"
# Made-up keys: none may appear in any message, record or log.
_SAME = "synthetic-same-key-0001"
_APPLICATION = "synthetic-application-key-0002"
_USER = "synthetic-user-key-0003"
_KEYS = (_SAME, _APPLICATION, _USER)
_ERROR_4 = b'{"status":"error","error":{"code":4,"message":"invalid API key"}}'
_ERROR_6 = b'{"status":"error","error":{"code":6,"message":"invalid user API key"}}'


class _MemoryKeyring(KeyringBackend):
    priority = 1  # type: ignore[assignment]

    def __init__(self) -> None:
        super().__init__()
        self.entries: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.entries.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.entries[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        if self.entries.pop((service, username), None) is None:
            raise PasswordDeleteError("missing")


@pytest.fixture
def memory_keyring(monkeypatch: pytest.MonkeyPatch) -> Iterator[_MemoryKeyring]:
    previous = keyring.get_keyring()
    store = _MemoryKeyring()
    keyring.set_keyring(store)
    # tests/conftest.py makes the provider's resolver answer "no key"; these tests read the
    # in-memory store instead.
    monkeypatch.setattr(acoustid, "SecureCredentialResolver", SecureCredentialResolver)
    try:
        yield store
    finally:
        keyring.set_keyring(previous)


def _store(store: _MemoryKeyring, application: str | None, user: str | None) -> None:
    if application is not None:
        store.entries[("mp3-cleaner", "acoustid")] = application
    if user is not None:
        store.entries[("mp3-cleaner", "acoustid-user")] = user


class _Clock:
    def __init__(self) -> None:
        self.now = 10.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class _Transport:
    def __init__(self, status: int, body: bytes) -> None:
        self.response = HttpResponse(status=status, headers={}, body=body)
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        return self.response


def _gateway(tmp_path: Path, transport: _Transport) -> tuple[AcoustIdGateway, Any]:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    clock = _Clock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1000, clock=clock),
        clock=clock,
        error_reason=acoustid_error_reason,
    )
    cache = TransactionalProviderCache(factory)
    gateway = AcoustIdGateway(
        http_client=client,
        cache=cache,
        credentials=SecureCredentialResolver(),
        credential_reference=_APPLICATION_REFERENCE,
        now=lambda: _NOW,
    )
    return gateway, cache


def _no_key_text(*texts: str) -> None:
    for text in texts:
        for key in _KEYS:
            assert key not in text, "a key leaked into a message, record or log"


# ---- the comparison --------------------------------------------------------------------------


def test_keys_match_only_when_they_are_the_same_key() -> None:
    assert acoustid_keys_match(_SAME, _SAME)
    assert acoustid_keys_match(f"  {_SAME}\n", _SAME)  # as stored: trimmed
    assert not acoustid_keys_match(_APPLICATION, _USER)
    assert not acoustid_keys_match(None, _USER)
    assert not acoustid_keys_match("", "")
    assert not acoustid_keys_match("   ", "   ")
    assert not acoustid_keys_match("x" * 300, "x" * 300)  # oversized keys are never keys


def test_the_comparison_hashes_in_constant_time(monkeypatch: pytest.MonkeyPatch) -> None:
    compared: list[tuple[int, int]] = []
    real = acoustid_keys.hmac.compare_digest

    def spy(left: bytes, right: bytes) -> bool:
        compared.append((len(left), len(right)))
        return real(left, right)

    monkeypatch.setattr(acoustid_keys.hmac, "compare_digest", spy)
    assert acoustid_keys_match(_SAME, _SAME)
    assert not acoustid_keys_match("short", "a much longer key")
    # Digests of the same size, never the keys themselves.
    assert compared == [(32, 32), (32, 32)]


def test_a_fake_keyring_with_identical_keys_is_a_swap(memory_keyring: _MemoryKeyring) -> None:
    resolver = SecureCredentialResolver()
    _store(memory_keyring, _SAME, _SAME)
    assert acoustid_stored_keys_match(resolver, _APPLICATION_REFERENCE)
    assert acoustid_key_matches_stored(_SAME, ACOUSTID_USER_KEY_REFERENCE)
    assert acoustid_key_matches_stored(_SAME, _APPLICATION_REFERENCE)
    _store(memory_keyring, _APPLICATION, _USER)
    assert not acoustid_stored_keys_match(resolver, _APPLICATION_REFERENCE)
    assert not acoustid_key_matches_stored(_APPLICATION, ACOUSTID_USER_KEY_REFERENCE)
    assert not acoustid_stored_keys_match(resolver, None)
    assert not acoustid_key_matches_stored(_USER, "not a reference")


def test_an_unreadable_store_is_not_a_swap() -> None:
    class Unavailable:
        def resolve(self, _reference: str) -> str | None:
            raise CredentialResolutionError("Credential store is unavailable.")

    assert not acoustid_stored_keys_match(Unavailable(), _APPLICATION_REFERENCE)


# ---- error 4 and error 6 in a lookup ------------------------------------------------------------


def test_identical_keys_rejected_with_error_4_give_the_swap_message(
    tmp_path: Path, memory_keyring: _MemoryKeyring, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    _store(memory_keyring, _SAME, _SAME)
    transport = _Transport(400, _ERROR_4)
    gateway, cache = _gateway(tmp_path, transport)

    with pytest.raises(ProviderCredentialRejectedError) as refused:
        gateway.lookup(fingerprint="AQAA", duration_seconds=156)
    message = str(refused.value)
    assert ACOUSTID_SAME_KEYS_MESSAGE in message
    assert "invalid API key, AcoustID error 4" in message
    assert ACOUSTID_APPLICATION_KEY_SETTINGS in message
    # Paused: the next file asks nothing and says the same.
    with pytest.raises(ProviderCredentialRejectedError) as paused:
        gateway.lookup(fingerprint="AQAB", duration_seconds=157)
    assert len(transport.requests) == 1
    assert ACOUSTID_SAME_KEYS_MESSAGE in str(paused.value)

    snapshot = CREDENTIALS.snapshot(cache=cache)
    (item,) = snapshot["rejected"]
    assert item["same_keys"] is True and item["provider_code"] == 4
    assert ACOUSTID_SAME_KEYS_MESSAGE in snapshot["attention"][0]
    assert snapshot["next_steps"] == [acoustid_rejection_next_step(4)]
    record = cache.get(provider="provider-credential", key="rejected-v1:acoustid")
    assert record is not None and record.payload["same_keys"] is True
    # Another process reads the stored record alone and still names the swap.
    CREDENTIALS.reset()
    stored = CREDENTIALS.snapshot(cache=cache)
    assert stored["rejected"][0]["same_keys"] is True
    assert ACOUSTID_SAME_KEYS_MESSAGE in stored["attention"][0]

    _no_key_text(
        message,
        repr(refused.value),
        str(paused.value),
        json.dumps(snapshot),
        json.dumps(stored),
        json.dumps(record.payload),
        caplog.text,
    )


def test_error_4_with_different_keys_names_the_usual_mix_up(
    tmp_path: Path, memory_keyring: _MemoryKeyring, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    _store(memory_keyring, _APPLICATION, _USER)
    gateway, cache = _gateway(tmp_path, _Transport(400, _ERROR_4))

    with pytest.raises(ProviderCredentialRejectedError) as refused:
        gateway.lookup(fingerprint="AQAA", duration_seconds=156)
    message = str(refused.value)
    assert message.startswith("AcoustID rejected the application API key (invalid API key")
    assert ACOUSTID_MIX_UP_HINT in message
    assert ACOUSTID_SAME_KEYS_MESSAGE not in message
    assert "https://acoustid.org/new-application" in message
    snapshot = CREDENTIALS.snapshot(cache=cache)
    assert snapshot["rejected"][0]["same_keys"] is False
    assert snapshot["rejected"][0]["setting"] == ACOUSTID_APPLICATION_KEY_SETTINGS
    record = cache.get(provider="provider-credential", key="rejected-v1:acoustid")
    assert record is not None and "same_keys" not in record.payload
    _no_key_text(message, json.dumps(snapshot), json.dumps(record.payload), caplog.text)


def test_error_6_points_to_the_user_api_key(
    tmp_path: Path, memory_keyring: _MemoryKeyring, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    _store(memory_keyring, _APPLICATION, _USER)
    gateway, cache = _gateway(tmp_path, _Transport(400, _ERROR_6))

    with pytest.raises(ProviderCredentialRejectedError) as refused:
        gateway.lookup(fingerprint="AQAA", duration_seconds=156)
    message = str(refused.value)
    assert message.startswith(
        "AcoustID rejected your user API key (invalid user API key, AcoustID error 6)."
    )
    assert ACOUSTID_USER_KEY_URL in message and ACOUSTID_USER_KEY_SETTINGS in message
    assert ACOUSTID_MIX_UP_HINT not in message
    snapshot = CREDENTIALS.snapshot(cache=cache)
    assert snapshot["rejected"][0]["setting"] == ACOUSTID_USER_KEY_SETTINGS
    assert snapshot["next_steps"] == [acoustid_rejection_next_step(6)]
    assert "API key page" in snapshot["next_steps"][0]
    _no_key_text(message, json.dumps(snapshot), caplog.text)


def test_the_messages_name_each_key_and_its_page() -> None:
    four = acoustid_rejection_problem(4)
    assert "most common mix-up" in four and "Register your own application" in four
    assert ACOUSTID_SAME_KEYS_MESSAGE in acoustid_rejection_problem(4, same_keys=True)
    assert "most common mix-up" not in acoustid_rejection_problem(4, same_keys=True)
    six = acoustid_rejection_problem(6)
    assert "user API key" in six and ACOUSTID_USER_KEY_URL in six
    assert "unknown application" in acoustid_rejection_problem(17)
    assert "HTTP 401" in acoustid_rejection_problem(None, http_status=401)
    assert acoustid_rejection_title(4) == "AcoustID rejected the application API key"
    assert acoustid_rejection_title(6) == "AcoustID rejected your user API key"
    # The key Test reuses them: a refusal without a code is the tested row's own error.
    assert acoustid_key_test_problem("application", None) == acoustid_rejection_problem(4)
    assert acoustid_key_test_problem("user", None) == acoustid_rejection_problem(6)
    assert ACOUSTID_SAME_KEYS_MESSAGE in acoustid_key_test_problem("application", 4, same_keys=True)


def test_the_user_key_status_uses_the_new_name(memory_keyring: _MemoryKeyring) -> None:
    missing = acoustid_user_key_status(now=_NOW)
    assert missing["message"].startswith("AcoustID user API key: missing.")
    assert ACOUSTID_USER_KEY_URL in missing["message"]
    assert "Connect account…" in missing["message"] and "Enter a key…" in missing["message"]
    assert "Change…" not in missing["message"]
    _store(memory_keyring, None, _USER)
    present = acoustid_user_key_status(now=_NOW)
    assert present["state"] == "set"
    assert present["message"].startswith("AcoustID user API key: set.")
    _no_key_text(json.dumps(missing), json.dumps(present))


# ---- contributions ---------------------------------------------------------------------------


def test_a_contribution_with_the_same_key_in_both_rows_is_not_sent(
    memory_keyring: _MemoryKeyring,
) -> None:
    _store(memory_keyring, _SAME, _SAME)
    transport = _Transport(200, b'{"status":"ok","submissions":[]}')
    clock = _Clock()
    http = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1000, clock=clock),
        clock=clock,
    )
    gateway = AcoustIdContributionGateway(http, SecureCredentialResolver())
    with pytest.raises(ProviderBlockedError) as refused:
        gateway.credentials(_APPLICATION_REFERENCE)
    assert str(refused.value) == ACOUSTID_SAME_KEYS_MESSAGE
    assert transport.requests == []
    _store(memory_keyring, _APPLICATION, _USER)
    assert gateway.credentials(_APPLICATION_REFERENCE).client == _APPLICATION


# ---- guards ----------------------------------------------------------------------------------

_PARENTHESIZED_NAME = re.compile(r"\((?:[a-z0-9]+_)+[a-z0-9]+\)")
_NAME = re.compile(r"\b[a-z][a-z_0-9]*(?:\.[a-z][a-z_0-9]*)*\b")


@pytest.mark.parametrize(
    "field",
    (
        "acoustid_enabled",
        "acoustid_credential_ref",
        "acoustid_contributions_enabled",
        "acoustid_requests_per_second",
        "home_acoustid_warning_days",
    ),
)
def test_the_acoustid_informationals_use_plain_names(field: str) -> None:
    """Like the plain-names guard: no setting key or operation id in the prose."""

    identifiers = {name for name in SETTINGS_BY_FIELD if "_" in name} | capability_effects().keys()
    details = SETTINGS_BY_FIELD[field].details
    assert details is not None
    for text in details.texts():
        assert not identifiers.intersection(_NAME.findall(text)), text
        assert not _PARENTHESIZED_NAME.search(text), text
        assert "personal key" not in text and "client key" not in text, text


def test_the_setting_is_labelled_as_on_acoustid_org() -> None:
    reference = SETTINGS_BY_FIELD["acoustid_credential_ref"]
    assert reference.label == "AcoustID application API key"
    assert reference.governs == (
        "Built in means no registration. For your own key, register at acoustid.org."
    )
    assert (reference.placement.group, reference.placement.section) == (
        "identification",
        "sources",
    )
