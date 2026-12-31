"""0.9.10: every way out of BeatNeat knows its switch (``providers/outgoing``).

A new service fails here until it is in ``SERVICES`` with the switch that turns it off, or with
the reason why it has none.
"""

from __future__ import annotations

import ast
from pathlib import Path
from urllib.parse import urlencode

import pytest

import beatneat
from beatneat.config import UserSettings
from beatneat.providers.http import (
    HttpRequest,
    HttpResponse,
    JsonHttpClient,
    ProviderHttpError,
    RateLimiter,
    RetryPolicy,
    UrllibTransport,
)
from beatneat.providers.outgoing import (
    LOOKUPS_OFF,
    NOT_CONNECTED,
    SERVICES,
    NotSentError,
    Service,
    open_transport,
)

SOURCE = Path(beatneat.__file__).parent

# What opens a connection. A module that names one of them builds its own way out.
OPENERS = {
    "HTTPConnection",
    "HTTPSConnection",
    "OpenerDirector",
    "QNetworkAccessManager",
    "QTcpSocket",
    "QWebSocket",
    "UrllibTransport",
    "build_opener",
    "create_connection",
    "urlopen",
    "urlretrieve",
}
# The factory, what it is made of, and what it does not cover, each with why.
OUTSIDE = {
    "providers/http.py": "The transport itself.",
    "providers/outgoing.py": "The one factory.",
    "installer/mood_models.py": "The installer, before there are settings: a pinned download.",
    "installer/program_archive.py": "The installer, before there are settings: a pinned download.",
    "installer/sources.py": "The installer, before there are settings: a pinned download.",
    "application/plex_integration.py": "The person's own Plex server, behind its own settings.",
    "automation/desktop_server.py": "BeatNeat's own server on this computer.",
    "loopback_http.py": "BeatNeat's own server on this computer.",
    "providers/tls_pin.py": "The certificate of the person's own server, before it is trusted.",
}


def test_every_connection_goes_through_the_one_factory() -> None:
    builders: dict[str, set[str]] = {}
    for path in SOURCE.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if not any(name in text for name in OPENERS):
            continue
        used = {
            node.id if isinstance(node, ast.Name) else node.attr
            for node in ast.walk(ast.parse(text))
            if isinstance(node, ast.Name | ast.Attribute)
        } & OPENERS
        if used:
            builders[path.relative_to(SOURCE).as_posix()] = used
    unknown = {name: used for name, used in builders.items() if name not in OUTSIDE}
    assert not unknown, "Open these through providers.outgoing.open_transport."
    assert not set(OUTSIDE) - set(builders), "These no longer open a connection."


def _named_services() -> set[str]:
    """Every service name a module opens a transport for."""

    names: set[str] = set()
    for path in SOURCE.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if not any(f'"{name}"' in text for name in SERVICES):
            continue
        names |= {
            node.value
            for node in ast.walk(ast.parse(text))
            if isinstance(node, ast.Constant) and node.value in SERVICES
        }
    return names


def test_every_service_has_a_switch_or_says_why_not() -> None:
    assert _named_services() == set(SERVICES)
    for name, service in SERVICES.items():
        assert service.switched or service.because, name
    with pytest.raises(ValueError, match="neither its switch"):
        Service("Example", lookup=False)
    with pytest.raises(ValueError, match="SERVICES"):
        open_transport("example", UserSettings)


# What turns each service off by itself. A new service adds its line here.
OWN_SWITCH: dict[str, dict[str, object]] = {
    "musicbrainz": {"musicbrainz_enabled": False},
    "acoustid": {"acoustid_enabled": False},
    "acoustid_contribution": {"acoustid_contributions_enabled": False},
    "itunes": {},
    "deezer": {"deezer_enabled": False},
    "discogs": {},
    "discogs_search": {"discogs_search_enabled": False},
    "discogs_styles": {"genre_discogs_styles": False},
    "coverartarchive": {},
    "wikidata": {},
    "wikidata_releases": {"wikidata_release_corroboration_enabled": False},
    "wikimedia": {},
    "fanarttv": {"fanarttv_enabled": False},
    "theaudiodb": {"theaudiodb_enabled": False},
    "lastfm": {"lastfm_enabled": False},
    "lastfm_tags": {"genre_lastfm_tags": False},
    "brave": {"brave_image_search_enabled": False},
    "lrclib": {},
    "internet_archive": {"research_live_music_archive": "off"},
    "audd": {"commercial_recognition": "off"},
    "assistant": {"assistant_enabled": False},
    "ai_report": {"ai_research_report_provider": "off"},
    "ai_cover": {"ai_cover_reading_provider": "off"},
}
ALL_ON = UserSettings().model_copy(
    update={
        "online_lookup_enabled": True,
        "musicbrainz_enabled": True,
        "acoustid_enabled": True,
        "acoustid_contributions_enabled": True,
        "deezer_enabled": True,
        "discogs_search_enabled": True,
        "genre_discogs_styles": True,
        "wikidata_release_corroboration_enabled": True,
        "fanarttv_enabled": True,
        "theaudiodb_enabled": True,
        "lastfm_enabled": True,
        "genre_lastfm_tags": True,
        "brave_image_search_enabled": True,
        "research_live_music_archive": "on",
        "commercial_recognition": "on",
        "assistant_enabled": True,
        "ai_research_report_provider": "claude",
        "ai_cover_reading_provider": "claude",
    }
)


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    asked: list[str] = []

    def send(_self: UrllibTransport, request: HttpRequest) -> HttpResponse:
        asked.append(request.url)
        return HttpResponse(200, {}, b"{}", request.url)

    monkeypatch.setattr(UrllibTransport, "send", send)
    return asked


def ask(term: str) -> HttpRequest:
    query = urlencode({"term": term})
    return HttpRequest("GET", f"https://music.invalid/search?{query}", {}, None, 5.0)


REQUEST = ask("Harbor")


def test_the_list_of_switches_is_complete() -> None:
    assert set(OWN_SWITCH) == {name for name, service in SERVICES.items() if service.switched}


@pytest.mark.parametrize("name", OWN_SWITCH)
def test_a_service_that_is_off_gets_nothing(name: str, sent: list[str]) -> None:
    saved = [ALL_ON]
    transport = open_transport(name, lambda: saved[0])
    transport.send(REQUEST)
    assert len(sent) == 1
    offs = [OWN_SWITCH[name]] if OWN_SWITCH[name] else []
    if SERVICES[name].lookup:
        offs.append({"online_lookup_enabled": False})
    assert offs
    for off in offs:
        saved[0] = ALL_ON.model_copy(update=off)
        with pytest.raises(NotSentError, match="in Settings"):
            transport.send(REQUEST)
    with pytest.raises(NotSentError, match="no settings"):
        open_transport(name, None).send(REQUEST)
    assert len(sent) == 1


def test_a_client_without_a_way_out_sends_nothing(sent: list[str]) -> None:
    with pytest.raises(NotSentError):
        NOT_CONNECTED().send(REQUEST)
    assert not sent


def test_the_switch_is_asked_again_before_every_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    saved = [ALL_ON]
    asked: list[str] = []

    def send(_self: UrllibTransport, request: HttpRequest) -> HttpResponse:
        asked.append(request.url)
        saved[0] = ALL_ON.model_copy(update={"online_lookup_enabled": False})
        return HttpResponse(503, {}, b"", request.url)

    monkeypatch.setattr(UrllibTransport, "send", send)
    client = JsonHttpClient(
        transport=open_transport("itunes", lambda: saved[0]),
        rate_limiter=RateLimiter(requests_per_second=1000),
        retry_policy=RetryPolicy(max_attempts=4, base_delay_seconds=0.001),
    )
    with pytest.raises(ProviderHttpError, match=LOOKUPS_OFF) as failed:
        client.request_json(REQUEST)
    assert len(asked) == 1
    assert (failed.value.failure_kind, failed.value.retryable) == ("not_sent", False)


@pytest.mark.parametrize(
    "private",
    [
        r"C:\Users\Orchid\Spring.flac",
        "C:/Users/Orchid/Spring.flac",
        r"\\nas\Music\Spring",
        "/home/orchid/Music/Spring.flac",
        "~/Music/Spring.flac",
        "orchid.kay@example.invalid",
    ],
)
def test_no_lookup_carries_a_path_or_an_address(private: str, sent: list[str]) -> None:
    transport = open_transport("itunes", lambda: ALL_ON)
    with pytest.raises(NotSentError, match="path"):
        transport.send(ask(f"Harbor {private}"))
    assert not sent
    for real in ("AC/DC", "10:15 Saturday Night", "Live @ the Harbor", "A/B/C", "50/50"):
        transport.send(ask(real))
    assert len(sent) == 5
