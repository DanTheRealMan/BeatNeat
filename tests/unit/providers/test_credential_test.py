"""Offline credential verification using fake keyring references and HTTP."""

import json
import logging
from dataclasses import replace
from ssl import SSLCertVerificationError
from threading import Event
from urllib.parse import parse_qs, urlsplit

import pytest

from beatneat.application import credential_test
from beatneat.application.credential_test import test_stored_credential as verify
from beatneat.application.media_server_settings import MediaServerConnection, NavidromeConnection
from beatneat.config import UserSettings
from beatneat.providers.credentials import CredentialResolutionError
from beatneat.providers.http import (
    HttpRequest,
    HttpResponse,
    ProviderDeadlineError,
    ProviderHttpError,
)


@pytest.fixture(autouse=True)
def isolated_cooldown(monkeypatch):
    monkeypatch.setattr(credential_test, "_RETRY_AT", {})
    monkeypatch.setattr(credential_test, "_shared_rate_limiter", lambda *_: _NoWait())


class _NoWait:
    def acquire(self, *, is_cancelled):
        assert not is_cancelled()


class FakeCredentials:
    def __init__(self, secret="synthetic-credential"):
        self.secret = secret
        self.references = []

    def resolve(self, reference):
        self.references.append(reference)
        return self.secret


class FakeTransport:
    def __init__(self, status=200, payload=None, headers=None):
        self.status = status
        self.payload = {"username": "listener"} if payload is None else payload
        self.headers = headers or {}
        self.requests: list[HttpRequest] = []

    def send(self, request):
        self.requests.append(request)
        return HttpResponse(self.status, self.headers, json.dumps(self.payload).encode())


_NAVIDROME_ADDRESS = "https://navidrome.example.test/music"
_NAVIDROME_TEST_KEY = "nds_" + "0" * 22
_NAVIDROME_STEPS = (
    "/music/rest/getOpenSubsonicExtensions",
    "/music/rest/tokenInfo",
    "/music/rest/getUser",
    "/music/rest/getScanStatus",
)


def _navidrome_settings(*, enabled=True, url=_NAVIDROME_ADDRESS, username="music-admin"):
    return UserSettings(
        media_server_navidrome=NavidromeConnection(enabled=enabled, url=url, username=username)
    )


def _navidrome_reply(**fields):
    return {
        "subsonic-response": {
            "status": "ok",
            "type": "navidrome",
            "version": "1.16.1",
            "serverVersion": "0.65.0",
            **fields,
        }
    }


class FakeNavidrome(FakeTransport):
    def __init__(self, **overrides):
        super().__init__()
        self.replies = {
            _NAVIDROME_STEPS[0]: _navidrome_reply(
                openSubsonicExtensions=[
                    {"name": "apiKeyAuthentication", "versions": [1]},
                    {"name": "formPost", "versions": [1]},
                ]
            ),
            _NAVIDROME_STEPS[1]: _navidrome_reply(tokenInfo={"username": "music-admin"}),
            _NAVIDROME_STEPS[2]: _navidrome_reply(
                user={"username": "music-admin", "adminRole": True}
            ),
            _NAVIDROME_STEPS[3]: _navidrome_reply(
                scanStatus={"scanning": False, "scanType": "quick-selective"}
            ),
            **overrides,
        }

    def send(self, request):
        self.requests.append(request)
        parsed = urlsplit(request.url)
        assert parsed.scheme == "https" and parsed.hostname == "navidrome.example.test"
        reply = self.replies[parsed.path]
        if isinstance(reply, HttpResponse):
            return reply
        return HttpResponse(200, {}, json.dumps(reply).encode())


def test_navidrome_uses_only_the_saved_player_key_and_checks_scan_access(caplog):
    caplog.set_level(logging.DEBUG)
    store, transport = FakeCredentials(_NAVIDROME_TEST_KEY), FakeNavidrome()

    result = verify(_navidrome_settings(), "navidrome", resolver=store, transport=transport)

    assert result.status == "ok"
    assert "administrator" in result.message and "idle" in result.message
    assert any("/media-navidrome-api-key-" in reference for reference in store.references)
    assert len(store.references) == 1
    assert tuple(urlsplit(request.url).path for request in transport.requests) == _NAVIDROME_STEPS
    deadlines = [request.deadline_seconds for request in transport.requests]
    assert all(limit is not None and 0 < limit <= 9 for limit in deadlines)
    assert deadlines == sorted(deadlines, reverse=True)
    discovery, *authenticated = transport.requests
    assert discovery.method == "GET" and discovery.body is None
    for request in authenticated:
        assert request.method == "POST"
        assert not urlsplit(request.url).query
        params = parse_qs(request.body.decode())
        assert params["apiKey"] == [_NAVIDROME_TEST_KEY]
        assert {"u", "p", "s", "t"}.isdisjoint(params)
        assert _NAVIDROME_TEST_KEY not in repr(request)
    assert _NAVIDROME_TEST_KEY not in result.model_dump_json()
    assert _NAVIDROME_TEST_KEY not in caplog.text


@pytest.mark.parametrize(
    "settings, secret, status, wording, resolved",
    [
        (_navidrome_settings(enabled=False), _NAVIDROME_TEST_KEY, "network_disabled", "off", False),
        (
            _navidrome_settings(url=""),
            _NAVIDROME_TEST_KEY,
            "invalid_configuration",
            "address",
            False,
        ),
        (
            _navidrome_settings(username=""),
            _NAVIDROME_TEST_KEY,
            "invalid_configuration",
            "username",
            False,
        ),
        (_navidrome_settings(), None, "missing_credential", "Players & API keys", True),
        (
            _navidrome_settings(),
            "password-placeholder",
            "invalid_configuration",
            "player key",
            True,
        ),
    ],
)
def test_navidrome_refuses_invalid_setup_before_sending(
    settings, secret, status, wording, resolved
):
    store, transport = FakeCredentials(secret), FakeNavidrome()

    result = verify(settings, "navidrome", resolver=store, transport=transport)

    assert result.status == status and wording in result.message
    assert bool(store.references) == resolved
    assert not transport.requests


@pytest.mark.parametrize(
    "refused_step, reply, status, wording",
    [
        (0, _navidrome_reply(openSubsonicExtensions=[]), "invalid_configuration", "0.65.0"),
        (
            1,
            _navidrome_reply(tokenInfo={"username": _NAVIDROME_TEST_KEY}),
            "rejected",
            "different account",
        ),
        (
            1,
            _navidrome_reply(status="failed", error={"code": 44, "message": _NAVIDROME_TEST_KEY}),
            "rejected",
            "revoked",
        ),
        (
            2,
            _navidrome_reply(user={"username": "music-admin", "adminRole": False}),
            "forbidden",
            "administrator",
        ),
        (
            2,
            _navidrome_reply(status="failed", error={"code": 50, "message": _NAVIDROME_TEST_KEY}),
            "forbidden",
            "administrator",
        ),
        (3, _navidrome_reply(scanStatus={}), "unexpected_response", "unexpected response"),
        (
            0,
            HttpResponse(302, {}, b"", final_url="https://wrong.example.test/"),
            "unexpected_response",
            "redirected",
        ),
    ],
)
def test_navidrome_reports_a_safe_refusal_and_stops(refused_step, reply, status, wording, caplog):
    caplog.set_level(logging.DEBUG)
    store = FakeCredentials(_NAVIDROME_TEST_KEY)
    transport = FakeNavidrome(**{_NAVIDROME_STEPS[refused_step]: reply})

    result = verify(_navidrome_settings(), "navidrome", resolver=store, transport=transport)

    assert result.status == status and wording in result.message
    assert (
        tuple(urlsplit(request.url).path for request in transport.requests)
        == _NAVIDROME_STEPS[: refused_step + 1]
    )
    assert _NAVIDROME_TEST_KEY not in result.model_dump_json()
    assert _NAVIDROME_TEST_KEY not in caplog.text


@pytest.mark.parametrize(
    "scan_status, wording",
    [
        ({"scanning": True}, "A scan is running"),
        ({"scanning": False, "error": _NAVIDROME_TEST_KEY}, "The last scan failed"),
    ],
)
def test_navidrome_reports_scan_state_without_returning_provider_text(scan_status, wording):
    store = FakeCredentials(_NAVIDROME_TEST_KEY)
    transport = FakeNavidrome(**{_NAVIDROME_STEPS[3]: _navidrome_reply(scanStatus=scan_status)})

    result = verify(_navidrome_settings(), "navidrome", resolver=store, transport=transport)

    assert result.status == "ok" and wording in result.message
    assert _NAVIDROME_TEST_KEY not in result.model_dump_json()


class _StoredPassword(FakeCredentials):
    """The entry 0.8.65 wrote, and no player key."""

    def resolve(self, reference):
        super().resolve(reference)
        return None if "api-key" in reference else self.secret


def test_a_password_of_an_earlier_release_still_connects():
    store, transport = _StoredPassword("synthetic-password"), FakeNavidrome()
    result = verify(_navidrome_settings(), "navidrome", resolver=store, transport=transport)
    assert result.status == "ok" and "player key" in result.message
    assert _NAVIDROME_STEPS[1] not in [urlsplit(item.url).path for item in transport.requests]
    assert all(b"synthetic-password" not in (item.body or b"") for item in transport.requests)

    refused = FakeNavidrome(
        **{_NAVIDROME_STEPS[2]: _navidrome_reply(status="failed", error={"code": 40})}
    )
    result = verify(
        _navidrome_settings(),
        "navidrome",
        resolver=_StoredPassword("synthetic-password"),
        transport=refused,
    )
    assert result.status == "rejected" and "Store a player key" in result.message


def test_navidrome_rate_limit_suppresses_repeated_connection_checks():
    store = FakeCredentials(_NAVIDROME_TEST_KEY)
    transport = FakeNavidrome(**{_NAVIDROME_STEPS[0]: HttpResponse(429, {}, b"")})

    for _ in range(2):
        result = verify(_navidrome_settings(), "navidrome", resolver=store, transport=transport)
        assert result.status == "rate_limited"

    assert len(transport.requests) == 1


def test_cancelling_navidrome_discovery_prevents_sending_the_key():
    cancel = Event()

    class CancelledDiscovery(FakeNavidrome):
        def send(self, request):
            reply = super().send(request)
            cancel.set()
            assert request.is_cancelled is not None and request.is_cancelled()
            return reply

    store, transport = FakeCredentials(_NAVIDROME_TEST_KEY), CancelledDiscovery()
    outcome = verify(
        _navidrome_settings(),
        "navidrome",
        resolver=store,
        transport=transport,
        is_cancelled=cancel.is_set,
    )
    assert outcome.status == "cancelled"
    assert [urlsplit(request.url).path for request in transport.requests] == [_NAVIDROME_STEPS[0]]


@pytest.mark.parametrize(
    "exception, status, wording",
    [
        (SSLCertVerificationError(_NAVIDROME_TEST_KEY), "unreachable", "certificate"),
        (ConnectionRefusedError(_NAVIDROME_TEST_KEY), "unreachable", "Could not reach"),
        (TimeoutError(_NAVIDROME_TEST_KEY), "timeout", "took too long"),
    ],
)
def test_navidrome_network_failure_has_fixed_diagnostics(exception, status, wording, caplog):
    caplog.set_level(logging.DEBUG)

    class UnavailableNavidrome(FakeNavidrome):
        def send(self, request):
            self.requests.append(request)
            raise exception

    store, transport = FakeCredentials(_NAVIDROME_TEST_KEY), UnavailableNavidrome()
    outcome = verify(_navidrome_settings(), "navidrome", resolver=store, transport=transport)

    assert outcome.status == status and wording in outcome.message
    assert len(transport.requests) == 1
    assert transport.requests[0].body is None
    assert _NAVIDROME_TEST_KEY not in outcome.model_dump_json()
    assert _NAVIDROME_TEST_KEY not in caplog.text


def test_network_privacy_precedes_resolution():
    store, transport = FakeCredentials(), FakeTransport()
    result = verify(
        UserSettings(discogs_credential_ref="keyring:test/discogs"),
        "discogs",
        resolver=store,
        transport=transport,
    )
    assert result.status == "network_disabled"
    assert not store.references and not transport.requests


@pytest.mark.parametrize(
    "http_status, expected",
    [
        (200, "ok"),
        (302, "unexpected_response"),
        (401, "rejected"),
        (403, "forbidden"),
        (429, "rate_limited"),
        (504, "timeout"),
    ],
)
def test_one_request_and_no_untrusted_details(http_status, expected):
    store = FakeCredentials()
    transport = FakeTransport(http_status, {"username": store.secret, "error_detail": store.secret})
    result = verify(
        UserSettings(online_lookup_enabled=True, discogs_credential_ref="keyring:test/discogs"),
        "discogs",
        resolver=store,
        transport=transport,
    )
    assert result.status == expected
    assert len(transport.requests) == 1
    assert transport.requests[0].url == "https://api.discogs.com/oauth/identity"
    assert store.secret not in result.model_dump_json()
    assert store.secret not in repr(transport.requests[0])


def test_audd_checks_balance_once_without_recognition():
    transport = FakeTransport(payload={"balance": 0})
    store = FakeCredentials("agt_synthetic_credential_do_not_use")
    result = verify(
        UserSettings(online_lookup_enabled=True), "audd", resolver=store, transport=transport
    )
    assert result.status == "ok"
    assert len(transport.requests) == 1
    request = transport.requests[0]
    assert request.method == "GET"
    assert request.url == "https://dashboard-api.audd.io/agent/balance"
    assert request.headers["Authorization"] == f"Bearer {store.secret}"
    assert request.body is None


@pytest.mark.parametrize(
    "provider, host, response, expected",
    [
        ("acoustid", "api.acoustid.org", {"status": "ok", "submissions": []}, "ok"),
        ("acoustid_user", "api.acoustid.org", {"status": "ok", "key": {"state": "approved"}}, "ok"),
        (
            "acoustid_user",
            "api.acoustid.org",
            {"status": "ok", "key": {"state": "expired"}},
            "expired",
        ),
        (
            "acoustid_user",
            "api.acoustid.org",
            {"status": "ok", "key": {"state": "pending"}},
            "pending",
        ),
        ("discogs", "api.discogs.com", {"username": "listener"}, "ok"),
        ("fanarttv", "webservice.fanart.tv", {"name": "Public Artist"}, "ok"),
        ("theaudiodb", "www.theaudiodb.com", {"artists": [{}]}, "ok"),
        ("lastfm", "ws.audioscrobbler.com", {"tags": {}}, "ok"),
        ("brave", "api.search.brave.com", {"type": "images", "results": []}, "ok"),
        ("github", "api.github.com", {"login": "listener"}, "ok"),
        ("plex", "plex.example.test", {"MediaContainer": {}}, "ok"),
        ("jellyfin", "jellyfin.example.test", {"Version": "1.2.3", "Id": "server"}, "ok"),
        ("emby", "emby.example.test", {"Version": "1.2.3", "Id": "server"}, "ok"),
        ("lidarr", "lidarr.example.test", {"version": "1.2.3"}, "ok"),
        ("claude", "api.anthropic.com", {"data": []}, "ok"),
        ("openai_compatible", "compatible.example.test", {"data": []}, "reachable"),
        ("openai", "api.openai.com", {"data": []}, "ok"),
        ("xai", "api.x.ai", {"data": []}, "ok"),
        ("gemini", "generativelanguage.googleapis.com", {"models": []}, "ok"),
    ],
)
def test_each_provider_selects_the_expected_destination(provider, host, response, expected, caplog):
    caplog.set_level(logging.DEBUG)
    settings = UserSettings(
        online_lookup_enabled=True,
        acoustid_credential_ref="keyring:test/acoustid",
        discogs_credential_ref="keyring:test/discogs",
        fanarttv_credential_ref="keyring:test/fanarttv",
        theaudiodb_credential_ref="keyring:test/theaudiodb",
        lastfm_credential_ref="keyring:test/lastfm",
        brave_search_credential_ref="keyring:test/brave",
        github_credential_ref="keyring:test/github",
        plex_credential_ref="keyring:test/plex",
        plex_server_url="https://plex.example.test",
        media_server_jellyfin=MediaServerConnection(
            enabled=True, url="https://jellyfin.example.test/server"
        ),
        media_server_emby=MediaServerConnection(enabled=True, url="https://emby.example.test"),
        media_server_lidarr=MediaServerConnection(enabled=True, url="https://lidarr.example.test"),
        assistant_endpoint_url="https://compatible.example.test/v1",
    )
    store, transport = FakeCredentials(), FakeTransport(payload=response)
    result = verify(settings, provider, resolver=store, transport=transport)
    assert result.status == expected
    assert len(transport.requests) == 1
    request = transport.requests[0]
    parsed = urlsplit(request.url)
    assert parsed.scheme == "https" and parsed.hostname == host
    assert request.timeout <= 4
    assert store.secret not in repr(request)
    assert store.secret not in result.model_dump_json()
    assert store.secret not in caplog.text
    assert request.method == "GET" and request.body is None


def test_cancellation_and_redirect_do_not_display_late_reply():
    cancel = Event()

    class CancelledTransport(FakeTransport):
        def send(self, request):
            response = super().send(request)
            cancel.set()
            assert request.is_cancelled()
            return response

    class RedirectedTransport(FakeTransport):
        def send(self, request):
            response = super().send(request)
            return replace(response, final_url="https://other.example.test/identity")

    settings = UserSettings(online_lookup_enabled=True, discogs_credential_ref="keyring:test/key")
    store = FakeCredentials()
    transport = CancelledTransport()
    assert (
        verify(
            settings, "discogs", resolver=store, transport=transport, is_cancelled=cancel.is_set
        ).status
        == "cancelled"
    )
    assert len(transport.requests) == 1
    recheck = RedirectedTransport()
    assert (
        verify(settings, "discogs", resolver=store, transport=recheck).status
        == "unexpected_response"
    )
    assert len(recheck.requests) == 1


def test_throttle_refuses_an_immediate_second_attempt():
    settings = UserSettings(online_lookup_enabled=True, discogs_credential_ref="keyring:test/key")
    store = FakeCredentials()
    transport = FakeTransport(429, headers={"Retry-After": "120"})
    assert verify(settings, "discogs", resolver=store, transport=transport).status == "rate_limited"
    assert verify(settings, "discogs", resolver=store, transport=transport).status == "rate_limited"
    assert len(transport.requests) == 1


def test_missing_credentials_and_invalid_endpoint_never_send():
    settings = UserSettings(online_lookup_enabled=True, discogs_credential_ref=None)
    store, transport = FakeCredentials(), FakeTransport()
    assert (
        verify(settings, "discogs", resolver=store, transport=transport).status
        == "missing_credential"
    )
    assert (
        verify(settings, "openai_compatible", resolver=store, transport=transport).status
        == "invalid_configuration"
    )
    assert not store.references and not transport.requests


def test_provider_and_store_exceptions_never_render_the_secret(caplog):
    caplog.set_level(logging.DEBUG)
    settings = UserSettings(online_lookup_enabled=True, discogs_credential_ref="keyring:test/key")
    store = FakeCredentials()

    class FailedTransport(FakeTransport):
        def send(self, request):
            raise TimeoutError(store.secret)

    class FailedStore(FakeCredentials):
        def resolve(self, reference):
            raise CredentialResolutionError(store.secret)

    outcome = verify(settings, "discogs", resolver=store, transport=FailedTransport())
    assert outcome.status == "timeout" and store.secret not in outcome.model_dump_json()
    outcome = verify(settings, "discogs", resolver=FailedStore(), transport=FakeTransport())
    assert outcome.status == "store_unavailable" and store.secret not in outcome.model_dump_json()
    assert store.secret not in caplog.text


_ALL_REFERENCES = {
    "online_lookup_enabled": True,
    "acoustid_credential_ref": "keyring:test/acoustid",
    "discogs_credential_ref": "keyring:test/discogs",
    "fanarttv_credential_ref": "keyring:test/fanarttv",
    "lastfm_credential_ref": "keyring:test/lastfm",
}


@pytest.mark.parametrize(
    "provider, http_status, payload, expected",
    [
        # Each provider's own refusal documents, read as plain result kinds.
        ("acoustid", 200, {"status": "error", "error": {"code": 4}}, "rejected"),
        ("acoustid", 200, {"status": "error", "error": {"code": 14}}, "rate_limited"),
        ("acoustid", 200, {"status": "error", "error": {"code": 5}}, "unreachable"),
        ("acoustid_user", 200, {"status": "ok", "key": {"state": "revoked"}}, "rejected"),
        ("lastfm", 200, {"error": 10, "message": "synthetic"}, "rejected"),
        ("lastfm", 200, {"error": 4}, "forbidden"),
        ("lastfm", 200, {"error": 29}, "rate_limited"),
        ("fanarttv", 200, {"status": "error"}, "rejected"),
        ("audd", 401, {"type": "about:blank"}, "rejected"),
        ("discogs", 408, {}, "timeout"),
        ("discogs", 500, {}, "unreachable"),
        ("discogs", 200, {"unrelated": True}, "unexpected_response"),
    ],
)
def test_each_kind_of_result_has_a_plain_message(provider, http_status, payload, expected, caplog):
    caplog.set_level(logging.DEBUG)
    store = FakeCredentials("agt_synthetic_credential_do_not_use")
    transport = FakeTransport(http_status, payload)
    result = verify(UserSettings(**_ALL_REFERENCES), provider, resolver=store, transport=transport)
    assert result.status == expected
    assert len(transport.requests) == 1
    assert result.message and "_" not in result.message
    assert store.secret not in result.model_dump_json()
    assert store.secret not in caplog.text


@pytest.mark.parametrize(
    "failure, expected",
    [
        (ConnectionRefusedError("synthetic refusal"), "unreachable"),
        (ProviderHttpError("Provider request failed.", status=None, retryable=True), "unreachable"),
        (ProviderDeadlineError("No time left."), "timeout"),
        (
            ProviderHttpError(
                "Provider request exceeded its time limit.", status=None, retryable=True
            ),
            "unreachable",
        ),
    ],
)
def test_unreachable_services_and_timeouts_are_reported_plainly(failure, expected, caplog):
    caplog.set_level(logging.DEBUG)
    store = FakeCredentials()

    class FailingTransport(FakeTransport):
        def send(self, request):
            self.requests.append(request)
            raise failure

    transport = FailingTransport()
    result = verify(UserSettings(**_ALL_REFERENCES), "discogs", resolver=store, transport=transport)
    assert result.status == expected
    assert len(transport.requests) == 1
    assert store.secret not in result.model_dump_json() and store.secret not in caplog.text


def test_network_privacy_message_names_the_setting():
    result = verify(UserSettings(online_lookup_enabled=False), "audd", resolver=FakeCredentials())
    assert result.status == "network_disabled"
    assert "Network privacy" in result.message
    assert "Allow online identification requests" in result.message


def test_an_account_name_is_shown_only_when_it_is_safe():
    store = FakeCredentials()
    shown = verify(
        UserSettings(discogs_search_enabled=True, **_ALL_REFERENCES),
        "discogs",
        resolver=store,
        transport=FakeTransport(payload={"username": "listener"}),
    )
    assert shown.message == "OK: the key works (account listener)."
    hidden = verify(
        UserSettings(discogs_search_enabled=True, **_ALL_REFERENCES),
        "discogs",
        resolver=store,
        transport=FakeTransport(payload={"username": "synthetic-credential"}),
    )
    assert hidden.status == "ok" and hidden.message == "OK: the key works."


# Each key's test follows the network rule of the feature that uses the key.
_IDENTIFICATION_KEYS = (
    "acoustid",
    "acoustid_user",
    "discogs",
    "fanarttv",
    "theaudiodb",
    "lastfm",
    "brave",
    "audd",
)
_EVERY_REFERENCE = {
    "acoustid_credential_ref": "keyring:test/acoustid",
    "discogs_credential_ref": "keyring:test/discogs",
    "fanarttv_credential_ref": "keyring:test/fanarttv",
    "theaudiodb_credential_ref": "keyring:test/theaudiodb",
    "lastfm_credential_ref": "keyring:test/lastfm",
    "brave_search_credential_ref": "keyring:test/brave",
    "github_credential_ref": "keyring:test/github",
    "plex_credential_ref": "keyring:test/plex",
    "plex_server_url": "https://plex.example.test",
}


@pytest.mark.parametrize("provider", _IDENTIFICATION_KEYS)
def test_network_privacy_off_blocks_an_identification_service_key(provider):
    store, transport = FakeCredentials("agt_synthetic_credential_do_not_use"), FakeTransport()
    result = verify(
        UserSettings(online_lookup_enabled=False, **_EVERY_REFERENCE),
        provider,
        resolver=store,
        transport=transport,
    )
    assert result.status == "network_disabled"
    assert "Network privacy" in result.message and "nothing was sent" in result.message
    assert not store.references and not transport.requests


@pytest.mark.parametrize(
    "provider, payload",
    [("plex", {"MediaContainer": {}}), ("github", {"login": "listener"})],
)
def test_plex_and_github_follow_their_own_settings_not_network_privacy(provider, payload):
    # Test & Discover and Check for updates run with Network privacy off; so do their tests.
    store, transport = FakeCredentials(), FakeTransport(payload=payload)
    result = verify(
        UserSettings(online_lookup_enabled=False, **_EVERY_REFERENCE),
        provider,
        resolver=store,
        transport=transport,
    )
    assert result.status == "ok"
    assert len(transport.requests) == 1


@pytest.mark.parametrize(
    "assistant_on, evidence, expected",
    [
        (True, "off", "ok"),
        (False, "claude", "ok"),
        (False, "off", "network_disabled"),
    ],
)
def test_an_ai_key_follows_the_assistant_not_network_privacy(assistant_on, evidence, expected):
    store, transport = FakeCredentials(), FakeTransport(payload={"data": []})
    result = verify(
        UserSettings(
            online_lookup_enabled=False,
            assistant_enabled=assistant_on,
            ai_research_report_provider=evidence,
        ),
        "claude",
        resolver=store,
        transport=transport,
    )
    assert result.status == expected
    if expected == "ok":
        assert len(transport.requests) == 1
    else:
        assert "Offer the Assistant" in result.message
        assert not store.references and not transport.requests


@pytest.mark.parametrize("online", [False, True])
def test_a_media_server_key_follows_its_enabled_switch_not_network_privacy(online):
    def settings(enabled):
        return UserSettings(
            online_lookup_enabled=online,
            media_server_jellyfin=MediaServerConnection(
                enabled=enabled, url="https://jellyfin.example.test"
            ),
        )

    store, transport = FakeCredentials(), FakeTransport(payload={"Version": "1", "Id": "server"})
    off = verify(settings(False), "jellyfin", resolver=store, transport=transport)
    assert off.status == "network_disabled" and "Jellyfin is off" in off.message
    assert not store.references and not transport.requests
    on = verify(settings(True), "jellyfin", resolver=store, transport=transport)
    assert on.status == "ok" and len(transport.requests) == 1


@pytest.mark.parametrize("provider", ["acoustid", "acoustid_user"])
@pytest.mark.parametrize("override", [False, True])
def test_both_acoustid_probes_select_the_right_application(
    packaged_acoustid, provider, override, caplog
):
    packaged_acoustid.write_bytes(b"A1b2C3d4E5")
    settings = UserSettings(
        online_lookup_enabled=True,
        acoustid_credential_ref="keyring:test/application" if override else None,
    )
    store = FakeCredentials()
    reply = {"status": "ok", "key": {"state": "approved"}, "submissions": []}
    transport = FakeTransport(payload=reply)
    result = verify(settings, provider, resolver=store, transport=transport)
    assert result.status == "ok"
    (request,) = transport.requests
    assert request.headers["Acoustid-App-Key"] == (store.secret if override else "A1b2C3d4E5")
    if provider == "acoustid_user":
        assert request.headers["Acoustid-User-Key"] == store.secret
    else:
        assert "Acoustid-User-Key" not in request.headers
    assert len(store.references) == int(override) + int(provider == "acoustid_user")
    assert "A1b2C3d4E5" not in repr(request) + result.model_dump_json() + caplog.text


@pytest.mark.parametrize("provider", ["acoustid", "acoustid_user"])
def test_acoustid_probes_do_not_disclose_the_user_key_as_the_application(
    packaged_acoustid, provider
):
    packaged_acoustid.write_bytes(b"A1b2C3d4E5")
    settings = UserSettings(
        online_lookup_enabled=True, acoustid_credential_ref="keyring:beatneat/acoustid-user"
    )
    store, transport = FakeCredentials(), FakeTransport()
    result = verify(settings, provider, resolver=store, transport=transport)
    assert result.status == "invalid_configuration"
    assert not store.references and not transport.requests
