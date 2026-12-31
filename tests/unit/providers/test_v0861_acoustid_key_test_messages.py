"""0.8.61: the Test beside each AcoustID key says which key AcoustID refused and why.

The key Test (T0966) read every AcoustID refusal as "The service rejected the key." The AcoustID
key rows (acoustid-keys) name the two keys as acoustid.org does and catch a swapped key. The
Test now passes AcoustID's error code through: error 4 (invalid API key) names the usual mix-up,
error 6 (invalid user API key) points to the API key page, and identical stored keys say so.
No key text ever appears in a message. Synthetic keys and a fake transport only.
"""

from __future__ import annotations

import json

import pytest

from beatneat.application import credential_test
from beatneat.application.credential_test import test_stored_credential as verify
from beatneat.config import UserSettings
from beatneat.providers.acoustid_keys import (
    ACOUSTID_MIX_UP_HINT,
    ACOUSTID_SAME_KEYS_MESSAGE,
    ACOUSTID_USER_KEY_URL,
    acoustid_rejection_problem,
)
from beatneat.providers.credential_probe import acoustid_refusal_code
from beatneat.providers.credentials import ACOUSTID_USER_KEY_REFERENCE
from beatneat.providers.http import HttpRequest, HttpResponse

APPLICATION_REFERENCE = "keyring:test/acoustid"


class _NoWait:
    def acquire(self, *, is_cancelled):
        assert not is_cancelled()


@pytest.fixture(autouse=True)
def isolated_cooldown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(credential_test, "_RETRY_AT", {})
    monkeypatch.setattr(credential_test, "_shared_rate_limiter", lambda *_: _NoWait())


class Keys:
    """A credential store holding the two AcoustID keys."""

    def __init__(self, application: str, user: str) -> None:
        self.values = {APPLICATION_REFERENCE: application, ACOUSTID_USER_KEY_REFERENCE: user}

    def resolve(self, reference: str) -> str | None:
        return self.values.get(reference)


class Answer:
    def __init__(self, payload: dict[str, object]) -> None:
        self.payload = payload
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        return HttpResponse(200, {}, json.dumps(self.payload).encode())


def _settings() -> UserSettings:
    return UserSettings(
        online_lookup_enabled=True,
        acoustid_enabled=True,
        acoustid_credential_ref=APPLICATION_REFERENCE,
    )


def _refused(code: int) -> dict[str, object]:
    return {"status": "error", "error": {"code": code, "message": "synthetic"}}


def test_a_refused_application_key_names_the_usual_mix_up() -> None:
    keys = Keys("app-key-synthetic-1", "user-key-synthetic-2")
    result = verify(_settings(), "acoustid", resolver=keys, transport=Answer(_refused(4)))
    assert result.status == "rejected"
    assert result.message == acoustid_rejection_problem(4)
    assert ACOUSTID_MIX_UP_HINT in result.message and "error 4" in result.message
    assert not any(key in result.message for key in keys.values.values())


def test_the_same_key_in_both_rows_is_named_as_the_swap() -> None:
    # The user API key, copied from the API key page, in the application row.
    keys = Keys("user-key-synthetic-2", "user-key-synthetic-2")
    result = verify(_settings(), "acoustid", resolver=keys, transport=Answer(_refused(4)))
    assert result.status == "rejected"
    assert ACOUSTID_SAME_KEYS_MESSAGE in result.message
    assert ACOUSTID_MIX_UP_HINT not in result.message
    assert "user-key-synthetic-2" not in result.message


def test_a_refused_user_key_points_to_the_api_key_page() -> None:
    keys = Keys("app-key-synthetic-1", "user-key-synthetic-2")
    result = verify(_settings(), "acoustid_user", resolver=keys, transport=Answer(_refused(6)))
    assert result.status == "rejected"
    assert result.message == acoustid_rejection_problem(6)
    assert ACOUSTID_USER_KEY_URL in result.message and "error 6" in result.message
    same = Keys("user-key-synthetic-2", "user-key-synthetic-2")
    swapped = verify(_settings(), "acoustid_user", resolver=same, transport=Answer(_refused(6)))
    assert ACOUSTID_SAME_KEYS_MESSAGE in swapped.message


def test_a_revoked_user_key_without_a_code_reads_as_error_6() -> None:
    keys = Keys("app-key-synthetic-1", "user-key-synthetic-2")
    answer = Answer({"status": "ok", "key": {"state": "revoked"}})
    result = verify(_settings(), "acoustid_user", resolver=keys, transport=answer)
    assert result.status == "rejected"
    assert result.message == acoustid_rejection_problem(6)


def test_the_code_is_read_only_from_an_acoustid_key_refusal() -> None:
    def answer(payload: object, status: int = 200) -> HttpResponse:
        return HttpResponse(status, {}, json.dumps(payload).encode())

    assert acoustid_refusal_code("acoustid", answer(_refused(4))) == 4
    assert acoustid_refusal_code("acoustid_user", answer(_refused(6))) == 6
    # A quota or service error is not a key refusal; nor is another provider's answer.
    assert acoustid_refusal_code("acoustid", answer(_refused(14))) is None
    assert acoustid_refusal_code("discogs", answer(_refused(4))) is None
    assert acoustid_refusal_code("acoustid", answer(_refused(4), 500)) is None
    assert acoustid_refusal_code("acoustid", HttpResponse(200, {}, b"not json")) is None
