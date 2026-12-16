"""AcoustID provider gateway behavior without network or real credentials."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs
from uuid import UUID

import pytest
from sqlalchemy import func, select

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import ProviderCacheEntryModel
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.providers.acoustid import AcoustIdGateway, ProviderBlockedError
from beatneat.providers.credentials import ACOUSTID_USER_KEY_REFERENCE, CredentialResolutionError
from beatneat.providers.http import (
    HttpRequest,
    HttpResponse,
    JsonHttpClient,
    ProviderResponseError,
    RateLimiter,
)

_ACOUSTID_ID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
_RECORDING_ID = "12345678-1234-4234-9234-123456789abc"


class FrozenClock:
    def monotonic(self) -> float:
        return 10.0

    def sleep(self, seconds: float) -> None:
        raise AssertionError(f"unexpected sleep: {seconds}")


class FakeTransport:
    def __init__(self, response: HttpResponse) -> None:
        self.response = response
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        if 200 <= self.response.status < 300 and self.response.final_url is None:
            return replace(self.response, final_url=request.url)
        return self.response


class FakeCredentials:
    def __init__(self, value: str | None, *, user_key: str | None = "fake-personal-key") -> None:
        self.value = value
        self.user_key = user_key

    def resolve(self, reference: str) -> str | None:
        if reference == ACOUSTID_USER_KEY_REFERENCE:
            return self.user_key
        assert reference == "keyring:mp3-cleaner/acoustid"
        return self.value


@pytest.mark.parametrize("built_in", [False, True])
def test_acoustid_lookup_uses_post_and_cache_without_exposing_key(
    tmp_path: Path, packaged_acoustid: Path, built_in: bool
) -> None:
    packaged_acoustid.write_bytes(b"A1b2C3d4E5")
    expected_client = "A1b2C3d4E5" if built_in else "fake-client-key"
    now = datetime(2026, 7, 25, tzinfo=UTC)
    transport = FakeTransport(
        HttpResponse(
            status=200,
            headers={},
            body=(
                f'{{"status":"ok","results":[{{"id":"{_ACOUSTID_ID}",'
                f'"score":0.93,"recordings":[{{"id":"{_RECORDING_ID}"}}]}}]}}'
            ).encode(),
        )
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = AcoustIdGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            credentials=FakeCredentials("fake-client-key"),
            credential_reference=None if built_in else "keyring:mp3-cleaner/acoustid",
            now=lambda: now,
        )

        def is_cancelled() -> bool:
            return False

        first = gateway.lookup(
            fingerprint="AQAA-fingerprint",
            duration_seconds=181.2,
            is_cancelled=is_cancelled,
        )
        second = gateway.lookup(fingerprint="AQAA-fingerprint", duration_seconds=181.2)
        session.commit()
        persisted_cache_key = session.scalar(select(ProviderCacheEntryModel.cache_key))

    assert first.matches[0].recording_ids == (_RECORDING_ID,)
    assert first.matches[0].score == pytest.approx(0.93)
    assert not first.from_cache
    assert second.from_cache
    assert len(transport.requests) == 1
    request = transport.requests[0]
    assert request.method == "POST"
    assert request.is_cancelled is is_cancelled
    assert expected_client not in request.url + repr(request) + repr(first) + repr(second)
    assert "fake-personal-key" not in request.url
    assert request.body is not None
    form = parse_qs(request.body.decode("ascii"))
    assert form["client"] == [expected_client]
    assert form["user"] == ["fake-personal-key"]
    assert form["duration"] == ["181"]
    assert form["fingerprint"] == ["AQAA-fingerprint"]
    assert form["meta"] == ["recordings"]
    assert persisted_cache_key is not None and expected_client not in persisted_cache_key
    assert persisted_cache_key.startswith("fingerprint:recordings-only-v1:")


def test_acoustid_cache_allowlists_normalized_fields_when_provider_echoes_credential(
    tmp_path: Path,
) -> None:
    synthetic_credential = "synthetic-client-credential"
    now = datetime(2026, 7, 25, tzinfo=UTC)
    transport = FakeTransport(
        HttpResponse(
            status=200,
            headers={},
            body=(
                f'{{"status":"ok","echo":"{synthetic_credential}","results":['
                f'{{"id":"{_ACOUSTID_ID}","score":0.93,'
                f'"echo":"{synthetic_credential}",'
                f'"recordings":[{{"id":"{_RECORDING_ID}"}}]}}]}}'
            ).encode(),
        )
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = AcoustIdGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            credentials=FakeCredentials(synthetic_credential),
            credential_reference="keyring:mp3-cleaner/acoustid",
            now=lambda: now,
        )
        lookup = gateway.lookup(fingerprint="AQAA-fingerprint", duration_seconds=181.2)
        cached_payload = session.scalar(select(ProviderCacheEntryModel.payload))

    assert lookup.matches[0].recording_ids == (_RECORDING_ID,)
    assert cached_payload is not None
    assert synthetic_credential not in json.dumps(cached_payload)
    normalized_payload = json.loads(cached_payload)
    assert set(normalized_payload) == {"status", "results"}
    assert set(normalized_payload["results"][0]) == {"id", "score", "recordings"}


def test_acoustid_lookup_is_blocked_before_network_when_credential_missing(tmp_path: Path) -> None:
    transport = FakeTransport(HttpResponse(status=200, headers={}, body=b'{"status":"ok"}'))
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = AcoustIdGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            credentials=FakeCredentials(None),
            credential_reference="keyring:mp3-cleaner/acoustid",
            now=lambda: datetime(2026, 7, 25, tzinfo=UTC),
        )
        with pytest.raises(ProviderBlockedError, match="credential"):
            gateway.lookup(fingerprint="fingerprint", duration_seconds=10)

    assert transport.requests == []


@pytest.mark.parametrize("user_key", [None, "   ", "x" * 257])
def test_acoustid_pauses_uncached_lookups_without_usable_personal_key(
    tmp_path: Path, user_key: str | None
) -> None:
    transport = FakeTransport(
        HttpResponse(status=200, headers={}, body=b'{"status":"ok","results":[]}')
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    credentials = FakeCredentials("fake-client-key")
    with factory() as session:
        gateway = AcoustIdGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            credentials=credentials,
            credential_reference="keyring:mp3-cleaner/acoustid",
            now=lambda: datetime(2026, 11, 25, tzinfo=UTC),
        )
        gateway.lookup(fingerprint="cached-fingerprint", duration_seconds=10)
        credentials.user_key = user_key
        assert gateway.lookup(fingerprint="cached-fingerprint", duration_seconds=10).from_cache
        with pytest.raises(ProviderBlockedError, match=r"https://acoustid\.org/api-key"):
            gateway.lookup(fingerprint="new-fingerprint", duration_seconds=10)

    assert len(transport.requests) == 1


def test_acoustid_rejects_malformed_success_without_caching_it(tmp_path: Path) -> None:
    transport = FakeTransport(HttpResponse(status=200, headers={}, body=b'{"status":"ok"}'))
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = AcoustIdGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            credentials=FakeCredentials("synthetic-client-key"),
            credential_reference="keyring:mp3-cleaner/acoustid",
            now=lambda: datetime(2026, 7, 25, tzinfo=UTC),
        )

        with pytest.raises(ProviderResponseError, match="results"):
            gateway.lookup(fingerprint="fingerprint", duration_seconds=10)

        assert session.scalar(select(func.count()).select_from(ProviderCacheEntryModel)) == 0


def test_acoustid_rejects_oversized_result_collection_without_caching(tmp_path: Path) -> None:
    results = [
        {"id": str(UUID(int=index + 1)), "score": 0.9, "recordings": []} for index in range(257)
    ]
    body = json.dumps({"status": "ok", "results": results}).encode()
    transport = FakeTransport(HttpResponse(status=200, headers={}, body=body))
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = AcoustIdGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            credentials=FakeCredentials("synthetic-client-key"),
            credential_reference="keyring:mp3-cleaner/acoustid",
            now=lambda: datetime(2026, 7, 25, tzinfo=UTC),
        )

        with pytest.raises(ProviderResponseError, match="too many results"):
            gateway.lookup(fingerprint="fingerprint", duration_seconds=10)

        assert session.scalar(select(func.count()).select_from(ProviderCacheEntryModel)) == 0


def test_acoustid_rejects_oversized_recording_collection_without_caching(
    tmp_path: Path,
) -> None:
    recordings = [{"id": str(UUID(int=index + 1))} for index in range(257)]
    body = json.dumps(
        {
            "status": "ok",
            "results": [{"id": _ACOUSTID_ID, "score": 0.9, "recordings": recordings}],
        }
    ).encode()
    transport = FakeTransport(HttpResponse(status=200, headers={}, body=body))
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = AcoustIdGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            credentials=FakeCredentials("synthetic-client-key"),
            credential_reference="keyring:mp3-cleaner/acoustid",
            now=lambda: datetime(2026, 7, 25, tzinfo=UTC),
        )

        with pytest.raises(ProviderResponseError, match="too many recordings"):
            gateway.lookup(fingerprint="fingerprint", duration_seconds=10)

        assert session.scalar(select(func.count()).select_from(ProviderCacheEntryModel)) == 0


@pytest.mark.parametrize("collection", ("results", "recordings"))
def test_acoustid_accepts_collection_cardinality_boundary(
    tmp_path: Path,
    collection: str,
) -> None:
    if collection == "results":
        results = [
            {"id": str(UUID(int=index + 1)), "score": 0.9, "recordings": []} for index in range(256)
        ]
    else:
        results = [
            {
                "id": _ACOUSTID_ID,
                "score": 0.9,
                "recordings": [{"id": str(UUID(int=index + 1))} for index in range(256)],
            }
        ]
    body = json.dumps({"status": "ok", "results": results}).encode()
    transport = FakeTransport(HttpResponse(status=200, headers={}, body=body))
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = AcoustIdGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            credentials=FakeCredentials("synthetic-client-key"),
            credential_reference="keyring:mp3-cleaner/acoustid",
            now=lambda: datetime(2026, 7, 25, tzinfo=UTC),
        )

        first = gateway.lookup(fingerprint="fingerprint", duration_seconds=10)
        second = gateway.lookup(fingerprint="fingerprint", duration_seconds=10)

        assert len(first.matches) == len(results)
        assert len(first.matches[0].recording_ids) == len(results[0]["recordings"])
        assert not first.from_cache
        assert second.from_cache
        assert len(transport.requests) == 1
        assert session.scalar(select(func.count()).select_from(ProviderCacheEntryModel)) == 1


def test_acoustid_rejects_non_uuid_identifiers_before_caching(tmp_path: Path) -> None:
    synthetic_credential = "synthetic-client-credential"
    body = (
        '{"status":"ok","results":[{"id":"' + synthetic_credential + '","score":0.9,"recordings":['
        '{"id":"12345678-1234-4234-9234-123456789abc"}]}]}'
    ).encode()
    transport = FakeTransport(HttpResponse(status=200, headers={}, body=body))
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = AcoustIdGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            credentials=FakeCredentials(synthetic_credential),
            credential_reference="keyring:mp3-cleaner/acoustid",
            now=lambda: datetime(2026, 7, 25, tzinfo=UTC),
        )

        with pytest.raises(ProviderResponseError, match="UUID"):
            gateway.lookup(fingerprint="fingerprint", duration_seconds=10)

        assert session.scalar(select(func.count()).select_from(ProviderCacheEntryModel)) == 0


def test_acoustid_rejects_boolean_duration_before_credentials_or_network(tmp_path: Path) -> None:
    transport = FakeTransport(HttpResponse(status=200, headers={}, body=b"{}"))
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = AcoustIdGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            credentials=FakeCredentials("synthetic-client-key"),
            credential_reference="keyring:mp3-cleaner/acoustid",
            now=lambda: datetime(2026, 7, 25, tzinfo=UTC),
        )
        with pytest.raises(ValueError, match="positive finite"):
            gateway.lookup(fingerprint="fingerprint", duration_seconds=True)

    assert transport.requests == []


def test_acoustid_rejects_oversized_numeric_score_without_caching(tmp_path: Path) -> None:
    body = (
        f'{{"status":"ok","results":[{{"id":"{_ACOUSTID_ID}","score":'.encode()
        + b"9" * 4000
        + b"}]}"
    )
    transport = FakeTransport(HttpResponse(status=200, headers={}, body=body))
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = AcoustIdGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            credentials=FakeCredentials("synthetic-client-key"),
            credential_reference="keyring:mp3-cleaner/acoustid",
            now=lambda: datetime(2026, 7, 25, tzinfo=UTC),
        )
        with pytest.raises(ProviderResponseError, match="score"):
            gateway.lookup(fingerprint="fingerprint", duration_seconds=10)
        assert session.scalar(select(func.count()).select_from(ProviderCacheEntryModel)) == 0


def test_acoustid_blocks_when_credential_store_is_unavailable(tmp_path: Path) -> None:
    class FailingCredentials:
        def resolve(self, reference: str) -> str | None:
            raise CredentialResolutionError("Credential store is unavailable.")

    transport = FakeTransport(HttpResponse(status=200, headers={}, body=b'{"status":"ok"}'))
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = AcoustIdGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            credentials=FailingCredentials(),
            credential_reference="keyring:mp3-cleaner/acoustid",
            now=lambda: datetime(2026, 7, 25, tzinfo=UTC),
        )

        with pytest.raises(ProviderBlockedError, match="credential store"):
            gateway.lookup(fingerprint="fingerprint", duration_seconds=10)

    assert transport.requests == []


def test_acoustid_blocks_oversized_credential_before_request_construction(tmp_path: Path) -> None:
    transport = FakeTransport(HttpResponse(status=200, headers={}, body=b'{"status":"ok"}'))
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = AcoustIdGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            credentials=FakeCredentials("x" * 257),
            credential_reference="keyring:mp3-cleaner/acoustid",
            now=lambda: datetime(2026, 7, 25, tzinfo=UTC),
        )

        with pytest.raises(ProviderBlockedError, match="invalid"):
            gateway.lookup(fingerprint="fingerprint", duration_seconds=10)

    assert transport.requests == []


@pytest.mark.parametrize(
    "result_json",
    (
        f'{{"id":"{"a" * 129}","score":0.9,"recordings":[]}}',
        f'{{"id":"aid-1","score":0.9,"recordings":[{{"id":"{"r" * 129}"}}]}}',
    ),
)
def test_acoustid_rejects_oversized_provider_identifiers_without_caching(
    tmp_path: Path, result_json: str
) -> None:
    body = f'{{"status":"ok","results":[{result_json}]}}'.encode()
    transport = FakeTransport(HttpResponse(status=200, headers={}, body=body))
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = AcoustIdGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            credentials=FakeCredentials("synthetic-client-key"),
            credential_reference="keyring:mp3-cleaner/acoustid",
            now=lambda: datetime(2026, 7, 25, tzinfo=UTC),
        )
        with pytest.raises(ProviderResponseError, match="identity"):
            gateway.lookup(fingerprint="fingerprint", duration_seconds=181)
        assert session.scalar(select(func.count()).select_from(ProviderCacheEntryModel)) == 0
