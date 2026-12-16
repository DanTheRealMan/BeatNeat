"""0.7.78 (part B): an optional self-hosted MusicBrainz mirror, and only that origin is exempt."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

import pytest
from pydantic import ValidationError

from beatneat.application import provider_runtime
from beatneat.config import UserSettings
from beatneat.providers.http import (
    HttpRequest,
    JsonHttpClient,
    LocalMirrorOrigin,
    ProviderHttpError,
    RateLimiter,
    UrllibTransport,
    _validate_provider_url,
)
from beatneat.providers.musicbrainz import MusicBrainzGateway, musicbrainz_web_service_base

RECORDING = "0f42ab5c-1111-4222-8333-444455556666"


class _MemoryCache:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], object] = {}

    def get(self, *, provider: str, key: str, now: datetime | None = None) -> None:
        return None

    def upsert(self, *, provider: str, key: str, payload, retrieved_at=None, expires_at=None):  # type: ignore[no-untyped-def]
        from beatneat.db.repositories import ProviderCacheRecord

        record = ProviderCacheRecord(
            provider=provider,
            key=key,
            payload=dict(payload),
            retrieved_at=retrieved_at or datetime.now(UTC),
            expires_at=expires_at,
        )
        self.rows[(provider, key)] = record
        return record


@pytest.mark.parametrize(
    ("url", "scheme", "host", "port"),
    [
        ("http://localhost:5000", "http", "localhost", 5000),
        ("http://127.0.0.1:5000/", "http", "127.0.0.1", 5000),
        ("http://[::1]:5000", "http", "::1", 5000),
        ("https://mb.home.arpa", "https", "mb.home.arpa", 443),
        ("https://192.0.2.20:8443/ws/2", "https", "192.0.2.20", 8443),
    ],
)
def test_a_mirror_origin_is_https_or_plain_http_on_this_computer(
    url: str, scheme: str, host: str, port: int
) -> None:
    origin = LocalMirrorOrigin.from_url(url)
    assert (origin.scheme, origin.host, origin.port) == (scheme, host, port)


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("http://192.0.2.20:5000", "only for this computer"),
        ("http://mb.home.arpa", "only for this computer"),
        ("ftp://localhost", "starts with https://"),
        ("https://user:secret@mb.home.arpa", "credentials"),
        ("https://mb.home.arpa/?q=1", "query"),
        ("https://musicbrainz.org", "public service"),
        ("https://beta.musicbrainz.org", "public service"),
        ("http://local host", "without spaces"),
    ],
)
def test_a_mirror_origin_refuses_anything_else(url: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        LocalMirrorOrigin.from_url(url)


def test_the_setting_is_validated_and_normalized_and_empty_means_musicbrainz_org() -> None:
    assert UserSettings(musicbrainz_mirror_url="  ").musicbrainz_mirror_url is None
    assert (
        UserSettings(musicbrainz_mirror_url="http://localhost:5000/").musicbrainz_mirror_url
        == "http://localhost:5000"
    )
    with pytest.raises(ValidationError, match="only for this computer"):
        UserSettings(musicbrainz_mirror_url="http://192.0.2.10:5000")
    with pytest.raises(ValidationError):
        UserSettings(musicbrainz_mirror_requests_per_second=60)
    assert UserSettings().musicbrainz_mirror_requests_per_second == 10.0
    assert musicbrainz_web_service_base(None) == "https://musicbrainz.org/ws/2"
    assert musicbrainz_web_service_base("http://localhost:5000") == "http://localhost:5000/ws/2"
    assert musicbrainz_web_service_base("http://localhost:5000/ws/2/") == (
        "http://localhost:5000/ws/2"
    )


def test_only_the_configured_origin_is_exempt_from_the_public_https_policy() -> None:
    mirror = LocalMirrorOrigin.from_url("http://localhost:5000")
    _validate_provider_url("http://localhost:5000/ws/2/recording/x", mirror=mirror)
    for url in (
        "http://localhost:5001/ws/2/recording/x",
        "http://127.0.0.1:5000/ws/2/recording/x",
        "http://example.org/ws/2/recording/x",
    ):
        with pytest.raises(ValueError, match="HTTPS"):
            _validate_provider_url(url, mirror=mirror)
    with pytest.raises(ValueError, match="HTTPS"):
        _validate_provider_url("http://localhost:5000/ws/2/recording/x")


def test_a_plain_http_mirror_must_resolve_to_loopback_and_others_stay_public() -> None:
    def request(url: str) -> HttpRequest:
        return HttpRequest(method="GET", url=url, headers={}, body=None, timeout=5)

    loopback_mirror = LocalMirrorOrigin.from_url("http://localhost:5000")
    rebound = UrllibTransport(mirror=loopback_mirror, address_resolver=lambda _host: ("192.0.2.9",))
    with pytest.raises(ProviderHttpError, match="plain HTTP needs this computer") as error:
        rebound.send(request("http://localhost:5000/ws/2/recording/x"))
    assert error.value.failure_kind == "policy"

    lan_mirror = LocalMirrorOrigin.from_url("https://mb.home.arpa")
    lan = UrllibTransport(mirror=lan_mirror, address_resolver=lambda _host: ("192.0.2.9",))
    pinned = lan._require_public_destination("https://mb.home.arpa/ws/2/recording/x", None)
    assert pinned == ("192.0.2.9",)
    with pytest.raises(ProviderHttpError, match="public network"):
        lan._require_public_destination("https://other.home.arpa/ws/2/recording/x", None)
    with pytest.raises(ValueError, match="no redirects"):
        UrllibTransport(mirror=lan_mirror, redirect_policy=object())  # type: ignore[arg-type]


def test_only_a_mirror_may_exceed_musicbrainz_org_s_one_request_per_second() -> None:
    fast = JsonHttpClient(
        transport=UrllibTransport(), rate_limiter=RateLimiter(requests_per_second=10)
    )
    with pytest.raises(ValueError, match="one request per second"):
        MusicBrainzGateway(http_client=fast, cache=_MemoryCache(), now=lambda: datetime.now(UTC))
    MusicBrainzGateway(
        http_client=fast,
        cache=_MemoryCache(),
        now=lambda: datetime.now(UTC),
        base_url="http://localhost:5000/ws/2",
    )


def test_the_runtime_routes_every_musicbrainz_client_to_the_mirror_with_its_own_quota() -> None:
    public = provider_runtime.musicbrainz_web_service(UserSettings())
    assert (public.base_url, public.requests_per_second, public.mirror, public.name) == (
        "https://musicbrainz.org/ws/2",
        1.0,
        None,
        "MusicBrainz",
    )
    settings = UserSettings(
        musicbrainz_mirror_url="http://localhost:5000", musicbrainz_mirror_requests_per_second=20
    )
    mirror = provider_runtime.musicbrainz_web_service(settings)
    assert mirror.base_url == "http://localhost:5000/ws/2"
    assert mirror.requests_per_second == 20
    assert mirror.mirror == LocalMirrorOrigin("http", "localhost", 5000)
    assert mirror.name == "MusicBrainz mirror"


class _MirrorHandler(BaseHTTPRequestHandler):
    paths: ClassVar[list[str]] = []

    def do_GET(self) -> None:
        type(self).paths.append(self.path)
        body = json.dumps(
            {
                "id": RECORDING,
                "title": "Song",
                "length": 180000,
                "artist-credit": [{"name": "Act", "artist": {"id": RECORDING, "name": "Act"}}],
                "releases": [],
                "genres": [],
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        return None


@pytest.fixture
def mirror_server() -> Iterator[int]:
    _MirrorHandler.paths = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MirrorHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield int(server.server_address[1])
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.allow_loopback
def test_a_recording_lookup_reaches_a_plain_http_mirror_on_this_computer(
    mirror_server: int,
) -> None:
    base = f"http://127.0.0.1:{mirror_server}"
    origin = LocalMirrorOrigin.from_url(base)
    gateway = MusicBrainzGateway(
        http_client=JsonHttpClient(
            transport=UrllibTransport(mirror=origin),
            rate_limiter=RateLimiter(requests_per_second=10),
            mirror=origin,
        ),
        cache=_MemoryCache(),
        now=lambda: datetime.now(UTC),
        base_url=musicbrainz_web_service_base(base),
    )

    recording = gateway.recording(RECORDING)

    assert recording.title == "Song"
    assert _MirrorHandler.paths[0].startswith(f"/ws/2/recording/{RECORDING}?inc=")
