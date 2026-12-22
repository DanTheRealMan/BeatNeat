from __future__ import annotations

from ipaddress import ip_address
from ssl import SSLCertVerificationError
from unittest.mock import Mock
from urllib.error import URLError

import pytest

from beatneat.providers.http import (
    MAXIMUM_PROVIDER_URL_LENGTH,
    HttpRequest,
    HttpResponse,
    ProviderHttpError,
    UrllibTransport,
)
from beatneat.providers.media_server_http import (
    MediaServerRequester,
    MediaServerRequestError,
    media_server_credential_reference,
    navidrome_password_reference,
)
from beatneat.providers.server_endpoint import parse_server_endpoint


class FakeTransport:
    def __init__(self, response: HttpResponse | Exception | None = None):
        self.response = response if response is not None else HttpResponse(204, {}, b"")
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (" http://localhost:8096/emby/ ", "http://localhost:8096/emby"),
        ("http://10.12.11.4:8096/jellyfin", "http://10.12.11.4:8096/jellyfin"),
        ("https://MEDIA.EXAMPLE:443/service", "https://media.example/service"),
        ("http://[::1]:4533", "http://[::1]:4533"),
        ("https://media.example:8443", "https://media.example:8443"),
    ],
)
def test_explicit_media_server_url_is_normalized(url: str, expected: str) -> None:
    endpoint = parse_server_endpoint(url, service="Media server", allow_base_path=True)
    assert endpoint.base_url == expected


@pytest.mark.parametrize(
    "url",
    [
        "http://8.8.8.8",
        "http://0.0.0.0",
        "http://169.254.169.254",
        "https://media.example:0",
        "https://media.example:99999",
        "https://name:@media.example",
        "https://@media.example",
        "https://media.example/emby?key=value",
        "https://media.example/#",
        "https://media.example/a/../b",
        "https://media.example/%2f",
        "https://media.example/a//b",
        "https://media.example\\emby",
        "https://media.example/with space",
        "ftp://media.example",
    ],
)
def test_bad_server_url_is_refused_before_any_request(url: str) -> None:
    with pytest.raises(ValueError):
        parse_server_endpoint(url, service="Media server", allow_base_path=True)


def test_shared_address_rule_requires_all_answers_private_for_plain_http() -> None:
    origin = parse_server_endpoint(
        "http://media.test:8096/jellyfin", service="Media server", allow_base_path=True
    )
    private = ip_address("192.168.25.2")
    loopback = ip_address("::1")
    public = ip_address("8.8.8.8")
    assert origin.permits_addresses((private, loopback))
    assert not origin.permits_addresses((private, public))
    assert not origin.permits_addresses(())
    with pytest.raises(ValueError, match="must not include a path"):
        parse_server_endpoint(origin.base_url, service="Plex")


def test_credential_reference_changes_when_server_authority_changes() -> None:
    def ref(url: str) -> str:
        return media_server_credential_reference("jellyfin", url)

    assert ref("https://Media.Example:443/jellyfin/") == ref("https://media.example/jellyfin")
    urls = [
        "https://media.example/emby",
        "https://another.example/jellyfin",
        "https://media.example:8443/jellyfin",
        "http://media.example/jellyfin",
    ]
    for url in urls:
        assert ref(url) != ref("https://media.example/jellyfin")
    assert ref("https://media.example/jellyfin") != media_server_credential_reference(
        "emby", "https://media.example/jellyfin"
    )


def test_relative_path_and_form_body_keep_credential_out_of_url() -> None:
    transport = FakeTransport()
    client = MediaServerRequester("https://media.example/music/", transport=transport)
    client.send(
        "POST",
        "/rest/startScan",
        query={"f": "json"},
        form=[("t", "fixture-proof"), ("target", "2:One"), ("target", "2:Two")],
    )
    (sent,) = transport.requests
    assert sent.url == "https://media.example/music/rest/startScan?f=json"
    assert sent.body == b"t=fixture-proof&target=2%3AOne&target=2%3ATwo"
    assert sent.headers["Content-Type"] == "application/x-www-form-urlencoded"
    assert sent.deadline_seconds is not None
    assert sent.maximum_response_bytes is not None


@pytest.mark.parametrize("path", ["//elsewhere/x", "/..", "/rest/../x", "/rest%2Fx", "/x?q=x"])
def test_request_refuses_path_unsafe_for_the_configured_origin(path: str) -> None:
    transport = FakeTransport()
    client = MediaServerRequester("https://media.example/library", transport=transport)
    with pytest.raises(MediaServerRequestError):
        client.send("GET", path)
    assert transport.requests == []


def test_credentials_cannot_be_put_in_query_or_injected_into_headers() -> None:
    transport = FakeTransport()
    client = MediaServerRequester("https://media.example", transport=transport)
    with pytest.raises(MediaServerRequestError):
        client.send("GET", "/Library", query={"api_key": "fixture-credential"})
    with pytest.raises(MediaServerRequestError):
        client.send("GET", "/Library", headers={"X-Api-Key": "fixture-credential\r\nHost: other"})
    assert transport.requests == []


@pytest.mark.parametrize(
    "response",
    [
        HttpResponse(302, {"location": "https://other.example"}, b"fixture-credential"),
        HttpResponse(204, {}, b"", "https://media.example:8443/Items"),
        ProviderHttpError("fixture-credential", status=None, retryable=True),
    ],
)
def test_redirects_and_transport_errors_are_sanitized(response: HttpResponse | Exception) -> None:
    transport = FakeTransport(response)
    client = MediaServerRequester("https://media.example", transport=transport)
    with pytest.raises(MediaServerRequestError) as error:
        client.send("GET", "/Items", headers={"X-Api-Key": "fixture-credential"})
    assert "fixture-credential" not in str(error.value)
    assert len(transport.requests) == 1


@pytest.mark.parametrize("query", [{"x-api-key": "fixture"}, {"f": "fixture"}, {"auth": "fixture"}])
def test_only_explicit_protocol_query_parameters_are_allowed(query: dict[str, str]) -> None:
    transport = FakeTransport()
    client = MediaServerRequester("https://media.example", transport=transport)
    with pytest.raises(MediaServerRequestError):
        client.send("GET", "/Library", query=query)
    assert transport.requests == []


def test_plain_http_resolving_to_one_public_address_never_connects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = "http://media.test:8096/emby"
    endpoint = parse_server_endpoint(url, service="Media server", allow_base_path=True)
    transport = UrllibTransport(
        mirror=endpoint,
        address_resolver=lambda _host: ("10.20.30.40", "8.8.8.8"),
    )
    routed: list[object] = []

    def refuse_wire_request(*args: object, **kwargs: object) -> None:
        routed.append((args, kwargs))
        pytest.fail("The pinned transport must refuse a public answer before opening a connection.")

    monkeypatch.setattr(transport._opener, "open", refuse_wire_request)
    client = MediaServerRequester(url, transport=transport)
    with pytest.raises(MediaServerRequestError, match="failed"):
        client.send("POST", "/Library/Media/Updated", headers={"X-Emby-Token": "fixture"})
    assert routed == []


# 0.8.64 (bus 0124): a longer URL and line breaks are asked for per call, and the transport
# allows the longer URL to the configured server only.
JRIVER_NAMES = frozenset({"Field", "Value"})


def test_a_url_past_the_limit_in_force_is_refused_before_anything_is_sent() -> None:
    transport = FakeTransport()
    client = MediaServerRequester(
        "https://media.example", transport=transport, query_names=JRIVER_NAMES
    )
    value = "x" * MAXIMUM_PROVIDER_URL_LENGTH
    with pytest.raises(MediaServerRequestError) as error:
        client.send("GET", "/MCWS/v1/File/SetInfo", query=[("Value", value)])
    assert error.value.reason == "too_long" and transport.requests == []
    with pytest.raises(MediaServerRequestError) as error:
        client.send(
            "GET", "/MCWS/v1/File/SetInfo", query=[("Value", value * 9)], maximum_url_length=16_384
        )
    assert error.value.reason == "too_long" and transport.requests == []
    client.send("GET", "/MCWS/v1/File/SetInfo", query=[("Value", value)], maximum_url_length=16_384)
    (sent,) = transport.requests
    assert sent.maximum_url_length == 16_384 and len(sent.url) > MAXIMUM_PROVIDER_URL_LENGTH


def test_only_a_value_the_call_names_may_hold_line_breaks() -> None:
    transport = FakeTransport()
    client = MediaServerRequester(
        "https://media.example", transport=transport, query_names=JRIVER_NAMES
    )
    lines = frozenset({"Value"})
    refused = [
        ([("Value", "a\nb")], frozenset()),
        ([("Field", "a\nb")], lines),
        ([("Value", "a\tb")], lines),
        ([("Value", "a\x00b")], lines),
        ([("Value", "a\x07b")], lines),
        ([("Value", "a\x1bb")], lines),
    ]
    for query, multi_line in refused:
        with pytest.raises(MediaServerRequestError):
            client.send("GET", "/MCWS/v1/File/SetInfo", query=query, multi_line=multi_line)
    assert transport.requests == []
    client.send(
        "GET", "/MCWS/v1/File/SetInfo", query=[("Value", "one\r\ntwo\nthree")], multi_line=lines
    )
    (sent,) = transport.requests
    assert sent.url.endswith("?Value=one%0D%0Atwo%0Athree")


class _PastTheUrlCheck(Exception):
    """The address lookup that follows the URL check: the URL passed it."""


def _resolver(_host: str) -> tuple[str, ...]:
    raise _PastTheUrlCheck


def test_only_a_request_to_the_configured_server_may_carry_a_longer_url() -> None:
    endpoint = parse_server_endpoint("https://media.example:8443", service="Media server")
    mirror = UrllibTransport(mirror=endpoint, address_resolver=_resolver)
    public = UrllibTransport(address_resolver=_resolver)
    tail = "/MCWS/v1/File/SetInfo?Value=" + "x" * 5_000
    own = "https://media.example:8443" + tail

    def request(url: str, limit: int | None) -> HttpRequest:
        return HttpRequest("GET", url, {}, None, 5.0, maximum_url_length=limit)

    with pytest.raises(ValueError, match="length"):
        mirror.send(request(own, None))  # not asked for: the provider-wide limit
    with pytest.raises(_PastTheUrlCheck):
        mirror.send(request(own, 16_384))  # asked for, to the configured server
    for transport, url in (
        (mirror, "https://other.example:8443" + tail),
        (mirror, "https://media.example:9443" + tail),
        (public, "https://media.example" + tail),
    ):
        with pytest.raises(ValueError, match="length"):
            transport.send(request(url, 16_384))
    with pytest.raises(ValueError, match="positive"):
        request(own, 0)


def test_navidrome_player_key_entry_is_scoped_to_the_base_url() -> None:
    reference = media_server_credential_reference("navidrome", "https://MEDIA.test:443/nav/")
    assert reference.startswith("keyring:beatneat/media-navidrome-api-key-")
    assert reference == media_server_credential_reference("navidrome", "https://media.test/nav")
    assert reference != media_server_credential_reference("navidrome", "https://media.test")
    assert reference != media_server_credential_reference("navidrome", "http://media.test/nav")
    password = navidrome_password_reference("https://MEDIA.test:443/nav/")
    assert password == reference.replace("navidrome-api-key-", "navidrome-")
    with pytest.raises(ValueError, match="private network"):
        media_server_credential_reference("navidrome", "http://8.8.8.8:4533")


def test_an_address_refused_by_the_network_rule_has_its_own_reason() -> None:
    refused = ProviderHttpError("policy", status=None, retryable=False, failure_kind="policy")
    requester = MediaServerRequester("http://music.test", transport=FakeTransport(refused))
    with pytest.raises(MediaServerRequestError) as caught:
        requester.send("GET", "/rest/getOpenSubsonicExtensions")
    assert caught.value.reason == "address"


@pytest.mark.parametrize("expired", [True, False])
def test_media_server_reports_a_real_deadline_even_with_different_wording(
    monkeypatch: pytest.MonkeyPatch, expired: bool
) -> None:
    if expired:
        # Exercise the transport's deadline conversion without a clock wait or a connection.
        transport = UrllibTransport()
        cancelled = ProviderHttpError(
            "late", status=None, retryable=False, failure_kind="cancelled"
        )
        monkeypatch.setattr(transport, "_send", Mock(side_effect=cancelled))
        request = HttpRequest("GET", "https://music.test", {}, None, 2, deadline_seconds=1)
        clock = Mock()
        clock.monotonic.side_effect = [0, 2]
        monkeypatch.setattr("beatneat.providers.http.time", clock)
        with pytest.raises(ProviderHttpError) as caught:
            transport.send(request)
        error = caught.value
        assert error.failure_kind == "network" and not error.retryable
        error.args = ("No time left.",)
    else:
        error = ProviderHttpError(
            "Provider request exceeded its time limit.", status=None, retryable=False
        )

    requester = MediaServerRequester("https://music.test", transport=FakeTransport(error))
    with pytest.raises(MediaServerRequestError) as failure:
        requester.send("GET", "/rest/getOpenSubsonicExtensions")
    assert failure.value.reason == ("slow" if expired else "unreachable")


def test_media_server_tls_failure_has_a_safe_reason() -> None:
    error = ProviderHttpError("transport failure", status=None, retryable=True)
    error.__cause__ = URLError(SSLCertVerificationError("synthetic peer diagnostic"))
    transport = FakeTransport(error)
    requester = MediaServerRequester("https://navidrome.test", transport=transport)
    with pytest.raises(MediaServerRequestError) as caught:
        requester.send("GET", "/rest/getOpenSubsonicExtensions")
    assert caught.value.reason == "tls"
    assert "synthetic" not in str(caught.value)
    assert caught.value.__suppress_context__
