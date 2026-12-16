"""AcoustID linking through fake HTTPS and credential stores."""

from __future__ import annotations

import json
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from threading import Event
from typing import TYPE_CHECKING

import pytest

from beatneat.application.acoustid_link import AcoustIdLinkSession
from beatneat.config import UserSettings
from beatneat.providers import acoustid_link
from beatneat.providers.acoustid import acoustid_error_reason
from beatneat.providers.acoustid_link import AcoustIdLinkGateway
from beatneat.providers.credentials import ACOUSTID_USER_KEY_REFERENCE, CredentialStorageError
from beatneat.providers.http import (
    HttpResponse,
    JsonHttpClient,
    ProviderHttpError,
    RateLimiter,
    RetryPolicy,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from beatneat.providers.http import HttpRequest

_APPLICATION_REFERENCE = "keyring:beatneat-test/acoustid-app"
_APPLICATION_KEY = "fake-acoustid-application"
_PENDING_KEY = "fake-acoustid-approved-user"
_ORIGINAL_USER_KEY = "fake-acoustid-original-user"
_CODE = "TEST-2345"
_APPROVAL_URL = f"https://acoustid.org/link?code={_CODE}"
_NOW = datetime(2030, 9, 10, 12, tzinfo=UTC)


@dataclass
class _Clock:
    elapsed: float = 0.0

    def now(self) -> datetime:
        return _NOW + timedelta(seconds=self.elapsed)

    def monotonic(self) -> float:
        return self.elapsed

    def sleep(self, seconds: float) -> None:
        self.elapsed += seconds


class _Credentials:
    application = _APPLICATION_KEY
    user = _ORIGINAL_USER_KEY
    writes: int = 0

    def resolve(self, reference: str) -> str | None:
        return {
            _APPLICATION_REFERENCE: self.application,
            ACOUSTID_USER_KEY_REFERENCE: self.user,
        }.get(reference)

    def store(self, reference: str, secret: str) -> None:
        assert reference == ACOUSTID_USER_KEY_REFERENCE
        self.writes += 1
        self.user = secret


class _Transport:
    def __init__(self) -> None:
        self.queue: deque[tuple[int, dict[str, object]]] = deque()
        self.requests: list[HttpRequest] = []
        self.entered = Event()
        self.release = Event()
        self.blocking = False
        self.final_url: str | None = None
        self.before_response: Callable[[], None] | None = None

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        if self.blocking:
            self.entered.set()
            assert self.release.wait(5)
        if self.before_response is not None:
            self.before_response()
        status, payload = self.queue.popleft()
        return HttpResponse(status, {}, json.dumps(payload).encode(), self.final_url or request.url)


@dataclass
class _Harness:
    session: AcoustIdLinkSession
    clock: _Clock
    transport: _Transport
    credentials: _Credentials
    settings: UserSettings

    def queue_start(
        self,
        *,
        expires: str | None = None,
        key: str = _PENDING_KEY,
        code: str = _CODE,
        url: str = _APPROVAL_URL,
    ) -> None:
        self.transport.queue.append(
            (
                200,
                {
                    "status": "ok",
                    "user": {
                        "apikey": key,
                        "link": {
                            "code": code,
                            "url": url,
                            "expires": expires or (_NOW + timedelta(minutes=1)).isoformat(),
                        },
                    },
                },
            )
        )

    def queue_state(self, state: str) -> None:
        self.transport.queue.append((200, {"status": "ok", "key": {"state": state}}))


@pytest.fixture
def harness() -> Iterator[_Harness]:
    clock = _Clock()
    transport = _Transport()
    credentials = _Credentials()
    gateway = AcoustIdLinkGateway(
        JsonHttpClient(
            transport=transport,
            rate_limiter=RateLimiter(requests_per_second=3, clock=clock),
            clock=clock,
            retry_policy=RetryPolicy(max_attempts=1),
            error_reason=acoustid_error_reason,
        )
    )
    session = AcoustIdLinkSession(
        gateway_factory=lambda _settings: gateway,
        credentials=credentials,
        store_secret=credentials.store,
        now=clock.now,
        monotonic=clock.monotonic,
    )
    try:
        yield _Harness(
            session,
            clock,
            transport,
            credentials,
            UserSettings(acoustid_credential_ref=_APPLICATION_REFERENCE),
        )
    finally:
        session.close()


def test_request_poll_and_store_only_after_approval(harness: _Harness) -> None:
    harness.queue_start()
    harness.queue_state("pending")
    harness.queue_state("approved")
    start = harness.session.start(harness.settings)
    assert start["status"] == "pending"
    assert start["url"] == _APPROVAL_URL
    assert start["code"] == _CODE
    assert start["seconds_left"] == 60
    assert start["poll_after"] >= 3
    assert harness.credentials.user == _ORIGINAL_USER_KEY
    assert harness.credentials.writes == 0
    link_id = start["link_id"]
    early = harness.session.poll(link_id, harness.settings)
    assert early["status"] == "pending"
    assert len(harness.transport.requests) == 1
    harness.clock.sleep(early["poll_after"])
    pending = harness.session.poll(link_id, harness.settings)
    assert pending["status"] == "pending"
    assert harness.credentials.writes == 0
    harness.clock.sleep(pending["poll_after"])
    answer = harness.session.poll(link_id, harness.settings)
    assert answer["status"] == "approved"
    assert harness.session.poll(link_id, harness.settings)["status"] == "approved"
    assert harness.credentials.user == _PENDING_KEY
    assert harness.credentials.writes == 1
    request, poll, _later_poll = harness.transport.requests
    assert request.method == poll.method == "POST"
    assert request.url == "https://api.acoustid.org/v2/user/request_link"
    assert poll.url == "https://api.acoustid.org/v2/user/link_status"
    assert request.headers["Acoustid-App-Key"] == _APPLICATION_KEY
    assert "Acoustid-User-Key" not in request.headers
    assert poll.headers["Acoustid-App-Key"] == _APPLICATION_KEY
    assert poll.headers["Acoustid-User-Key"] == _PENDING_KEY
    for result in (start, early, pending, answer):
        assert _PENDING_KEY not in repr(result)
        assert _APPLICATION_KEY not in repr(result)
    for sent in harness.transport.requests:
        assert _PENDING_KEY not in repr(sent)
        assert _APPLICATION_KEY not in repr(sent)
        assert not sent.body
        assert sent.deadline_seconds is not None
        assert sent.maximum_response_bytes == 4096


@pytest.mark.parametrize("state", ["declined", "revoked", "unknown", "expired"])
def test_terminal_provider_state_keeps_original_key(harness: _Harness, state: str) -> None:
    harness.queue_start()
    harness.queue_state(state)
    start = harness.session.start(harness.settings)
    harness.clock.sleep(start["poll_after"])
    answer = harness.session.poll(start["link_id"], harness.settings)
    assert answer["status"] == state
    assert _PENDING_KEY not in repr(answer)
    assert harness.credentials.writes == 0
    assert harness.credentials.user == _ORIGINAL_USER_KEY


@pytest.mark.parametrize(
    ("code", "url"),
    [
        (_CODE, f"https://attacker.invalid/link?code={_CODE}"),
        (_CODE, f"http://acoustid.org/link?code={_CODE}"),
        (_CODE, f"https://acoustid.org:443/link?code={_CODE}"),
        (_CODE, f"https://attacker.invalid@acoustid.org/link?code={_CODE}"),
        (_CODE, f"https://acoustid.org/link?code={_CODE}&key={_PENDING_KEY}"),
        (_CODE, _APPROVAL_URL + "#redirect"),
        ("test%0d", "https://acoustid.org/link?code=test%0d"),
        (_PENDING_KEY, f"https://acoustid.org/link?code={_PENDING_KEY}"),
        (_ORIGINAL_USER_KEY, f"https://acoustid.org/link?code={_ORIGINAL_USER_KEY}"),
    ],
)
def test_rejects_untrusted_urls_and_codes_without_echoing_them(
    harness: _Harness, code: str, url: str
) -> None:
    harness.queue_start(code=code, url=url)
    answer = harness.session.start(harness.settings)
    assert answer["status"] == "failed"
    assert "url" not in answer
    assert "code" not in answer
    assert _PENDING_KEY not in repr(answer)
    assert _ORIGINAL_USER_KEY not in repr(answer)
    assert "attacker.invalid" not in repr(answer)
    assert harness.credentials.writes == 0


@pytest.mark.parametrize(
    "key", ["", "bad\r\nheader", _APPLICATION_KEY, _ORIGINAL_USER_KEY, "x" * 257]
)
def test_rejects_unusable_pending_credentials(harness: _Harness, key: str) -> None:
    harness.queue_start(key=key)
    assert harness.session.start(harness.settings)["status"] == "failed"
    assert harness.credentials.writes == 0


def test_never_send_a_stored_personal_key_as_the_application_key(harness: _Harness) -> None:
    harness.credentials.application = f" {_ORIGINAL_USER_KEY} "
    harness.queue_start()
    result = harness.session.start(harness.settings)
    assert not harness.transport.requests
    assert result["status"] == "failed"
    assert _ORIGINAL_USER_KEY not in repr(result)
    assert harness.credentials.writes == 0


def test_expires_before_a_poll_and_allows_a_new_request(harness: _Harness) -> None:
    harness.queue_start()
    first = harness.session.start(harness.settings)
    harness.clock.sleep(60)
    assert harness.session.poll(first["link_id"], harness.settings)["status"] == "expired"
    assert len(harness.transport.requests) == 1
    harness.queue_start(expires=(_NOW + timedelta(minutes=2)).isoformat())
    second = harness.session.start(harness.settings)
    assert second["status"] == "pending"
    assert first["link_id"] != second["link_id"]
    assert harness.session.cancel(first["link_id"])["status"] in ("expired", "unknown")
    assert harness.session.poll(second["link_id"], harness.settings)["status"] == "pending"


@pytest.mark.parametrize("expiry", ["raw-private-reply", "2030-09-10T12:01:00", "2030-09-10"])
def test_rejects_malformed_or_timezone_free_expiry(harness: _Harness, expiry: str) -> None:
    harness.queue_start(expires=expiry)
    answer = harness.session.start(harness.settings)
    assert answer["status"] == "failed"
    assert "raw-private-reply" not in repr(answer)
    assert harness.credentials.writes == 0


def test_rate_limit_stays_pending_and_increases_the_delay(harness: _Harness) -> None:
    harness.queue_start()
    harness.transport.queue.append((429, {"error": {"message": _PENDING_KEY, "code": 14}}))
    harness.transport.queue.append(
        (
            200,
            {
                "status": "error",
                "error": {"message": _APPLICATION_KEY, "code": 14},
            },
        )
    )
    result = harness.session.start(harness.settings)
    for _ in range(2):
        prior = result["poll_after"]
        harness.clock.sleep(prior)
        result = harness.session.poll(result["link_id"], harness.settings)
        assert result["status"] == "pending"
        assert result["poll_after"] > prior
        assert _PENDING_KEY not in repr(result)
        assert _APPLICATION_KEY not in repr(result)
        calls = len(harness.transport.requests)
        assert harness.session.poll(result["link_id"], harness.settings)["status"] == "pending"
        assert len(harness.transport.requests) == calls
    assert len(harness.transport.requests) == 3


@pytest.mark.parametrize("failure", ["network", "timeout", "late", "deadline", 500, 503, 599])
def test_unreachable_poll_keeps_the_link_until_approval(
    harness: _Harness, failure: str | int, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness.queue_start()
    pending = harness.session.start(harness.settings)
    monkeypatch.setattr(acoustid_link, "monotonic", harness.clock.monotonic)

    def interrupt() -> None:
        if failure in ("late", "deadline"):
            harness.clock.sleep(12)
        if failure != "late":
            raise ProviderHttpError(
                _PENDING_KEY,
                status=None,
                retryable=failure == "network",
                failure_kind="cancelled" if failure == "deadline" else "network",
            )

    if isinstance(failure, int):
        harness.transport.queue.append((failure, {"message": _PENDING_KEY}))
    else:
        harness.transport.before_response = interrupt
        if failure == "late":
            harness.queue_state("approved")
    harness.clock.sleep(3)
    link_id = pending["link_id"]
    retry = harness.session.poll(link_id, harness.settings)
    assert retry["status"] == "pending"
    assert retry["message"] == (
        "AcoustID can't be reached right now. BeatNeat keeps trying until the link expires."
    )
    assert retry["poll_after"] == 6
    assert retry["expires_at"] == pending["expires_at"] and _PENDING_KEY not in repr(retry)
    assert harness.credentials.writes == 0
    harness.transport.before_response = None
    harness.queue_state("approved")
    harness.clock.sleep(6)
    assert harness.session.poll(link_id, harness.settings)["status"] == "approved"
    assert harness.credentials.writes == 1 and len(harness.transport.requests) == 3


def test_unreachable_backoff_resets_then_stops_at_the_original_expiry(harness: _Harness) -> None:
    harness.queue_start(expires=(_NOW + timedelta(seconds=180)).isoformat())
    result = harness.session.start(harness.settings)
    for wait in (6, 3, 6, 12, 24, 48, 60, 18):
        if wait == 3:
            harness.queue_state("pending")
        else:
            harness.transport.queue.append((502, {}))
        harness.clock.sleep(result["poll_after"])
        result = harness.session.poll(result["link_id"], harness.settings)
        assert result["status"] == "pending" and result["poll_after"] == wait
        assert ("Approve the link" in result["message"]) == (wait == 3)
    harness.clock.sleep(18)
    assert harness.session.poll(result["link_id"], harness.settings)["status"] == "expired"
    assert len(harness.transport.requests) == 9 and not harness.credentials.writes


@pytest.mark.parametrize("condition", ["cancel", "close", "expiry", "writer", "user", "app"])
def test_unreachable_does_not_override_session_guards(harness: _Harness, condition: str) -> None:
    harness.queue_start()
    link_id = harness.session.start(harness.settings)["link_id"]
    harness.clock.sleep(3)

    def change() -> None:
        if condition == "cancel":
            harness.session.cancel(link_id)
        elif condition == "close":
            harness.session.close()
        elif condition == "expiry":
            harness.clock.sleep(61)
        elif condition == "user":
            harness.credentials.user = "fake-manual-change"
        elif condition == "app":
            harness.credentials.application = "fake-application-change"

    harness.transport.before_response = change
    harness.transport.queue.append((503, {}))
    answer = harness.session.poll(
        link_id, harness.settings, allow_store=lambda: condition != "writer"
    )
    expected = {"cancel": "cancelled", "close": "cancelled", "expiry": "expired"}
    assert answer["status"] == expected.get(condition, "failed")
    assert not harness.credentials.writes


@pytest.mark.parametrize("failure", [400, 401, 403, 408, 422, "policy", "invalid", "wrong url"])
def test_unreachable_retry_never_includes_refusals_and_invalid_replies(
    harness: _Harness, failure: int | str
) -> None:
    harness.queue_start()
    link_id = harness.session.start(harness.settings)["link_id"]
    harness.clock.sleep(3)
    if failure == "policy":

        def refuse() -> None:
            raise ProviderHttpError("blocked", status=None, retryable=False, failure_kind="policy")

        harness.transport.before_response = refuse
    elif failure == "wrong url":
        harness.transport.final_url = "https://example.invalid/other"
        harness.queue_state("approved")
    else:
        harness.transport.queue.append((failure if isinstance(failure, int) else 200, {}))
    assert harness.session.poll(link_id, harness.settings)["status"] == "failed"
    harness.clock.sleep(12)
    assert harness.session.poll(link_id, harness.settings)["status"] == "failed"
    assert len(harness.transport.requests) == 2 and not harness.credentials.writes


def test_cancel_wins_while_a_provider_approval_is_in_flight(harness: _Harness) -> None:
    harness.queue_start()
    harness.queue_state("approved")
    start = harness.session.start(harness.settings)
    harness.clock.sleep(start["poll_after"])
    harness.transport.blocking = True
    link_id = start["link_id"]
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(harness.session.poll, link_id, harness.settings)
        try:
            assert harness.transport.entered.wait(5)
            assert harness.session.poll(link_id, harness.settings)["status"] == "pending"
            assert len(harness.transport.requests) == 2
            assert harness.session.cancel(link_id)["status"] == "cancelled"
            check = harness.transport.requests[-1].is_cancelled
            assert check is not None and check()
        finally:
            harness.transport.release.set()
        assert future.result(timeout=5)["status"] == "cancelled"
    assert harness.credentials.writes == 0


def test_close_cancels_inflight_link_creation(harness: _Harness) -> None:
    harness.queue_start()
    harness.transport.blocking = True
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(harness.session.start, harness.settings)
        try:
            assert harness.transport.entered.wait(5)
            harness.session.close()
            check = harness.transport.requests[-1].is_cancelled
            assert check is not None and check()
        finally:
            harness.transport.release.set()
        assert future.result(timeout=5)["status"] == "cancelled"
    assert harness.credentials.writes == 0


@pytest.mark.parametrize("change", ["gate", "user", "application"])
def test_changed_approval_prerequisite_preserves_existing_credential(
    harness: _Harness, change: str
) -> None:
    harness.queue_start()
    harness.queue_state("approved")
    start = harness.session.start(harness.settings)
    harness.clock.sleep(start["poll_after"])
    if change == "user":
        harness.credentials.user = "fake-personal-key-pasted-during-link"
    elif change == "application":
        harness.credentials.application = "fake-changed-application-key"
    result = harness.session.poll(
        start["link_id"], harness.settings, allow_store=lambda: change != "gate"
    )
    assert result["status"] == "failed"
    assert harness.credentials.writes == 0


def test_keyring_error_is_sanitized(harness: _Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_store(_reference: str, _secret: str) -> None:
        raise CredentialStorageError(_PENDING_KEY)

    monkeypatch.setattr(harness.session, "_store_secret", no_store)
    harness.queue_start()
    harness.queue_state("approved")
    start = harness.session.start(harness.settings)
    harness.clock.sleep(start["poll_after"])
    answer = harness.session.poll(start["link_id"], harness.settings)
    assert answer["status"] == "failed"
    assert _PENDING_KEY not in repr(answer)
    assert harness.credentials.user == _ORIGINAL_USER_KEY


def test_provider_approval_cannot_extend_expiry(harness: _Harness) -> None:
    harness.queue_start()
    original = harness.session.start(harness.settings)
    harness.clock.sleep(original["poll_after"])
    harness.transport.queue.append(
        (
            200,
            {
                "status": "ok",
                "key": {
                    "state": "pending",
                    "expires": (_NOW + timedelta(minutes=10)).isoformat(),
                },
            },
        )
    )
    result = harness.session.poll(original["link_id"], harness.settings)
    assert result["status"] == "pending"
    assert result["expires_at"] == original["expires_at"]
    harness.clock.sleep(60)
    assert harness.session.poll(original["link_id"], harness.settings)["status"] == "expired"


@pytest.mark.parametrize("state", ["pending", "approved"])
def test_earlier_provider_deadline_expires_link(harness: _Harness, state: str) -> None:
    harness.queue_start()
    original = harness.session.start(harness.settings)
    harness.clock.sleep(original["poll_after"])
    harness.transport.queue.append(
        (200, {"status": "ok", "key": {"state": state, "expires": harness.clock.now().isoformat()}})
    )
    result = harness.session.poll(original["link_id"], harness.settings)
    assert result["status"] == "expired"
    assert harness.credentials.writes == 0


def test_expiry_wins_while_approval_response_is_in_flight(harness: _Harness) -> None:
    harness.queue_start()
    harness.queue_state("approved")
    start = harness.session.start(harness.settings)
    harness.clock.sleep(start["poll_after"])
    harness.transport.blocking = True
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(harness.session.poll, start["link_id"], harness.settings)
        try:
            assert harness.transport.entered.wait(5)
            harness.clock.sleep(60)
        finally:
            harness.transport.release.set()
        assert future.result(timeout=5)["status"] == "expired"
    assert harness.credentials.writes == 0


def test_cancellation_during_final_writer_check_keeps_original_key(harness: _Harness) -> None:
    harness.queue_start()
    harness.queue_state("approved")
    start = harness.session.start(harness.settings)
    harness.clock.sleep(start["poll_after"])

    def allow_store() -> bool:
        assert harness.session.cancel(start["link_id"])["status"] == "cancelled"
        return True

    result = harness.session.poll(start["link_id"], harness.settings, allow_store=allow_store)
    assert result["status"] == "cancelled"
    assert harness.credentials.writes == 0


@pytest.mark.parametrize("field", ["application", "user"])
def test_another_key_saved_during_the_writer_check_takes_priority(
    harness: _Harness, field: str
) -> None:
    harness.queue_start()
    harness.queue_state("approved")
    start = harness.session.start(harness.settings)
    harness.clock.sleep(start["poll_after"])

    def allow_store() -> bool:
        setattr(harness.credentials, field, "synthetic-replacement")
        return True

    result = harness.session.poll(start["link_id"], harness.settings, allow_store=allow_store)
    assert result["status"] == "failed"
    assert harness.credentials.writes == 0


def test_second_start_does_not_disclose_or_replace_active_link(harness: _Harness) -> None:
    harness.queue_start()
    start = harness.session.start(harness.settings)
    refused = harness.session.start(harness.settings)
    assert refused["status"] == "failed"
    assert set(refused) == {"status", "message"}
    assert harness.session.poll(start["link_id"], harness.settings)["status"] == "pending"
    assert len(harness.transport.requests) == 1


def test_request_uses_local_cooldown_after_rate_limit(harness: _Harness) -> None:
    harness.transport.queue.append((429, {"status": "error", "error": {"code": 14}}))
    assert harness.session.start(harness.settings)["status"] == "failed"
    assert harness.session.start(harness.settings)["status"] == "failed"
    assert len(harness.transport.requests) == 1
    harness.clock.sleep(60)
    harness.queue_start(expires=(_NOW + timedelta(minutes=2)).isoformat())
    assert harness.session.start(harness.settings)["status"] == "pending"


@pytest.mark.parametrize("status", [200, 302])
def test_refuses_redirection_and_mismatched_final_uri(harness: _Harness, status: int) -> None:
    harness.queue_start()
    _, payload = harness.transport.queue.popleft()
    harness.transport.queue.append((status, payload))
    harness.transport.final_url = "https://attacker.invalid/response"
    result = harness.session.start(harness.settings)
    assert result["status"] == "failed"
    assert "attacker.invalid" not in repr(result)
    assert len(harness.transport.requests) == 1
    assert harness.credentials.writes == 0


def test_missing_application_key_never_calls_provider(harness: _Harness) -> None:
    result = harness.session.start(UserSettings())
    assert result["status"] == "failed"
    assert "application" in result["message"].lower()
    assert not harness.transport.requests


def test_refuses_a_reply_after_the_request_deadline(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(acoustid_link, "monotonic", harness.clock.monotonic)
    harness.transport.before_response = lambda: harness.clock.sleep(13)
    harness.queue_start()
    result = harness.session.start(harness.settings)
    assert result["status"] == "failed"
    assert harness.credentials.writes == 0


@pytest.mark.parametrize("changed", [False, True])
def test_connect_account_with_installed_application(harness, packaged_acoustid, changed):
    packaged_acoustid.write_bytes(b"A1b2C3d4E5")
    settings = harness.settings.model_copy(update={"acoustid_credential_ref": None})
    harness.queue_start()
    harness.queue_state("approved")
    start = harness.session.start(settings)
    assert start["status"] == "pending"
    harness.clock.sleep(start["poll_after"])
    if changed:
        packaged_acoustid.write_bytes(b"A1b2C3d4E6")
    answer = harness.session.poll(start["link_id"], settings)
    assert answer["status"] == ("failed" if changed else "approved")
    assert harness.credentials.writes == (0 if changed else 1)
    assert harness.credentials.user == (_ORIGINAL_USER_KEY if changed else _PENDING_KEY)
    assert len(harness.transport.requests) == (1 if changed else 2)
    assert "A1b2C3d4E5" not in repr((start, answer, harness.transport.requests))
    for request in harness.transport.requests:
        assert request.headers["Acoustid-App-Key"] == "A1b2C3d4E5"
