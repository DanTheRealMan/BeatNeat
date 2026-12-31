"""0.9.10: off means that nothing is sent: what a second look at the switches found.

Made-up songs and recording transports only: nothing reaches the network.
"""

from __future__ import annotations

import io
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from urllib.error import HTTPError

import pytest
from sqlalchemy import event, func, insert, select, update
from tests.unit.application.test_jriver_library import _library as jriver_library
from tests.unit.application.test_kodi_library import _setup as kodi_library
from tests.unit.application.test_v0910_deezer_away import SETTINGS, Network, network
from tests.unit.application.test_v0910_privacy_switches import ONLINE_OFF, save

from beatneat.application import lookup_consent
from beatneat.application.lookup_consent import (
    UNREADABLE,
    SettingsUnreadableError,
    lookups_off,
    pause_reason,
    saved_consent,
)
from beatneat.config import UserSettings
from beatneat.db.models import (
    AppSettingModel,
    InventoryRecordModel,
    ProviderLookupJobModel,
    ScanRootModel,
)
from beatneat.db.repositories import normalize_path
from beatneat.db.settings_repository import USER_SETTINGS_KEY
from beatneat.domain.outgoing_text import is_private
from beatneat.providers.artwork_policy import COVER_ART_ARCHIVE_IMAGE_POLICY
from beatneat.providers.http import (
    HttpRequest,
    HttpResponse,
    JsonHttpClient,
    ProviderCircuitBreaker,
    ProviderHttpError,
    RateLimiter,
    UrllibTransport,
)
from beatneat.providers.outgoing import NotSentError, open_transport

__all__ = ["network"]

REAL_SEND = UrllibTransport.send
COVER = HttpRequest("GET", "https://coverartarchive.org/release/123/front", {}, None, 2.0)


def spoil(network: Network) -> None:
    """The saved settings can't be read any more."""

    with network.factory.begin() as session:
        session.execute(
            update(AppSettingModel)
            .where(AppSettingModel.key == USER_SETTINGS_KEY)
            .values(value="{broken")
        )


# ---- the settings and their key come from one reading --------------------------------------------


def test_an_off_saved_between_two_readings_is_never_taken_for_on(network: Network) -> None:
    save(network, ONLINE_OFF)
    engine = network.factory.kw["bind"]
    changed: list[bool] = []

    def on_meanwhile(_c: Any, _cursor: Any, sql: str, *_rest: Any) -> None:
        if not changed and sql.startswith("SELECT app_settings.value"):
            changed.append(True)
            save(network, SETTINGS)

    consent = saved_consent(network.factory, SETTINGS)
    event.listen(engine, "after_cursor_execute", on_meanwhile)
    try:
        assert consent().online_lookup_enabled is False  # as it was when it was read
    finally:
        event.remove(engine, "after_cursor_execute", on_meanwhile)
    assert changed
    assert consent().online_lookup_enabled is True
    save(network, ONLINE_OFF)
    assert consent().online_lookup_enabled is False
    assert lookups_off(network.factory, SETTINGS)(fresh=True) is not None


# ---- redirects -----------------------------------------------------------------------------------


@pytest.mark.parametrize(("off_after", "hosts"), [(1, 1), (2, 2), (9, 3)])
def test_every_hop_of_a_redirect_asks_the_switch_again(
    network: Network, monkeypatch: pytest.MonkeyPatch, off_after: int, hosts: int
) -> None:
    monkeypatch.setattr(UrllibTransport, "send", REAL_SEND)  # its opener is replaced below
    save(network, SETTINGS)
    asked: list[str] = []
    hops = [
        "https://archive.org/download/mbid-123/front.jpg",
        "https://ia800100.us.archive.org/12/items/mbid-123/front.jpg",
    ]

    def answer(request: Any, timeout: float) -> Any:
        asked.append(request.host)
        if len(asked) == off_after:
            save(network, ONLINE_OFF)
        if len(asked) <= len(hops):
            target = {"Location": hops[len(asked) - 1]}
            raise HTTPError(request.full_url, 302, "Found", cast(Any, target), io.BytesIO())
        raise HTTPError(request.full_url, 404, "Not found", cast(Any, {}), io.BytesIO())

    transport = open_transport(
        "coverartarchive",
        saved_consent(network.factory, SETTINGS),
        redirect_policy=COVER_ART_ARCHIVE_IMAGE_POLICY,
        address_resolver=lambda _host: ("8.8.8.8",),
    )
    cast(Any, transport)._inner._opener = SimpleNamespace(open=answer)
    if hosts == 3:
        assert transport.send(COVER).status == 404
    else:
        with pytest.raises(NotSentError):
            transport.send(COVER)
    assert len(asked) == hosts


# ---- what must stay on this computer -------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "/data/Orchid/Secrets",
        "/volume1/Orchid",
        "/Music/Orchid/Unreleased",
        "//orchidnas/private",
        r"\Private\Orchid",
        "from /volume2/Orchid/Demos",
        "A:/Orchid/One",
        "D:/",
        '"Orchid Kay"@example.invalid',
        "orchid@[192.0.2.1]",
        "orchid@[IPv6:2001:db8::1]",
        "orchid@192.0.2.1",
    ],
)
def test_more_paths_and_addresses_stay(text: str) -> None:
    assert is_private(text)
    assert is_private(f"{text} ")


@pytest.mark.parametrize(
    "title",
    [
        "A:/ Side B",
        "AC/DC",
        "10:15 Saturday Night",
        "Live @ the Harbor",
        "Love / Hate",
        "1/2/3/4",
        "Heaven///Hell",
        "24//7",
        "/ Intro",
        "/\\/\\ /\\ Y /\\",
        "\\m/ Metal \\m/",
        "Drum & Bass /Data/ Mix",
        "https://dream.example",
        "Data/Volume 1/Home",
        '"Heroes" @ Berlin',
        "¯\\_(ツ)_/¯",
    ],
)
def test_real_titles_still_go_out(title: str) -> None:
    assert not is_private(title)


# ---- the names a server is asked for -------------------------------------------------------------


@pytest.fixture
def server_name() -> SimpleNamespace:
    return SimpleNamespace(url="http://127.0.0.1:9")


def fill(engine: Any, music: Path) -> None:
    """Two songs of the library, after more than 200 files that aren't in it."""

    def row(path: Path, status: str = "ok") -> dict[str, Any]:
        return {
            "path": str(path),
            "normalized_path": normalize_path(path),
            "filename": path.name,
            "size_bytes": 10,
            "modified_time_ns": 1,
            "status": status,
            "discovered_at": datetime.now(UTC),
            "artwork_count": 0,
        }

    rows = [row(music.parent / "Old" / f"Outside {n}.mp3") for n in range(205)]
    rows += [row(music / "Gone.mp3", "unavailable"), row(music / ".Hidden.mp3")]
    rows += [row(music / "One.mp3"), row(music / "Two.mp3")]
    with engine.begin() as connection:
        connection.execute(insert(InventoryRecordModel), rows)
        connection.execute(
            insert(ScanRootModel).values(
                path=str(music),
                normalized_path=normalize_path(music),
                recursive=True,
                available=True,
            )
        )


CHANGES = {
    "nothing": ({}, 2),
    "switched_off": ({"enabled": False}, 1),
    "another_address": ({"url": "http://127.0.0.1:10"}, 1),
}


@pytest.fixture(params=["kodi", "jriver"])
def server(
    request: pytest.FixtureRequest, tmp_path: Path, server_name: Any
) -> Iterator[SimpleNamespace]:
    """Discovery at a stand-in server: ``asked`` names, ``change`` its saved connection."""

    asked: list[str] = []
    after: dict[str, Any] = {}
    if request.param == "kodi":
        built = kodi_library(tmp_path, [server_name])
        library: Any = built.library
        engine, music = built.engine, built.local
        connection = built.values["media_server_kodi"][0]
        view = library._follow_up.devices()[0]
    else:
        library, engine, music = jriver_library(tmp_path, server_name)
        connection = None
        view = library._follow_up.view()

    def not_on_yet() -> None:
        nonlocal view
        off = view.connection.model_copy(update={"enabled": False})
        view = replace(view, connection=off)
        if connection is not None:
            connection.update(enabled=False)
        else:
            library._follow_up.view = lambda: SimpleNamespace(connection=off)

    def note(name: str) -> None:
        asked.append(name)
        if after:
            if connection is not None:
                connection.update(after)
            else:
                changed = view.connection.model_copy(update=after)
                library._follow_up.view = lambda: SimpleNamespace(connection=changed)

    def songs_page(_start: int, _limit: int, criteria: dict[str, str]) -> tuple[list[Any], int]:
        note(criteria["value"])
        return [], 0

    def search(query: str) -> list[Any]:
        note(query)
        return []

    client = SimpleNamespace(songs_page=songs_page, search=search)
    fill(engine, music)
    yield SimpleNamespace(
        asked=asked,
        after=after,
        not_on_yet=not_on_yet,
        discover=lambda: library._discover(client, view),
    )
    engine.dispose()


@pytest.mark.parametrize("change", list(CHANGES))
def test_a_server_is_asked_for_library_songs_while_it_is_on(
    server: SimpleNamespace, change: str
) -> None:
    after, expected = CHANGES[change]
    server.after.update(after)
    assert server.discover() is None
    assert len(server.asked) == expected
    assert all("One" in name or "Two" in name for name in server.asked)


def test_a_server_that_is_not_on_yet_can_be_tested(server: SimpleNamespace) -> None:
    server.not_on_yet()
    assert server.discover() is None
    assert len(server.asked) == 2


# ---- settings that can't be read -----------------------------------------------------------------


def test_unreadable_settings_are_said_as_that(network: Network) -> None:
    save(network, SETTINGS)
    consent, off = saved_consent(network.factory, SETTINGS), lookups_off(network.factory, SETTINGS)
    assert off() is None
    spoil(network)
    with pytest.raises(SettingsUnreadableError, match=UNREADABLE) as refused:
        consent()
    assert off() == UNREADABLE  # the answer of a moment ago no longer counts
    assert pause_reason(refused.value) == "settings_unreadable"
    assert pause_reason(NotSentError("off")) == "lookups_off"
    save(network, SETTINGS)
    assert off() is None and consent().online_lookup_enabled


def test_unreadable_settings_say_nothing_about_the_service() -> None:
    breaker = ProviderCircuitBreaker("Synthetic")
    tries: list[int] = []

    class Unreadable:
        def send(self, _request: HttpRequest) -> HttpResponse:
            tries.append(1)
            raise SettingsUnreadableError

    client = JsonHttpClient(
        transport=Unreadable(),
        rate_limiter=RateLimiter(requests_per_second=1000.0),
        circuit_breaker=breaker,
    )
    for _ in range(3):
        with pytest.raises(ProviderHttpError):
            client.request_json(COVER)
    assert len(tries) == 3  # no request is tried again on its own
    assert breaker.snapshot()["retryable_failure_count"] == 0


@pytest.mark.parametrize("requests", [0, 2])
def test_research_with_unreadable_settings_blames_no_service_and_loses_nothing(
    network: Network, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, requests: int
) -> None:
    save(network, SETTINGS)
    real = lookup_consent.saved_settings

    def reading(*arguments: Any, **options: Any) -> UserSettings | None:
        if sum(network.asked.values()) >= requests:
            raise ValueError("unreadable")
        return real(*arguments, **options)

    monkeypatch.setattr(lookup_consent, "saved_settings", reading)
    song = tmp_path / "Marla Voss - Harbor.mp3"
    summary, _waiting = network.research(SETTINGS, song)
    assert summary.startswith(UNREADABLE)
    assert sum(network.asked.values()) == requests
    with network.factory() as session:
        waiting_jobs = session.scalar(
            select(func.count(ProviderLookupJobModel.id)).where(
                ProviderLookupJobModel.status == "failed_retryable"
            )
        )
    assert waiting_jobs == 0
    monkeypatch.setattr(lookup_consent, "saved_settings", real)
    network.research(SETTINGS, song)
    assert sum(network.asked.values()) > requests
