"""0.9.10: Ask Deezer, and quiet searches when Deezer stays away.

The production clients over a synthetic network: nothing leaves this computer.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from beatneat.application import discovery_completeness
from beatneat.application import provider_runtime as runtime
from beatneat.application.representative_artwork import RepresentativeQuery
from beatneat.application.representative_runtime import build_representative_artwork_service
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V09100_PROFILE_FIELDS,
    V0911_PROFILE_FIELDS,
    V0913_PROFILE_FIELDS,
    SettingsProfileError,
    SettingsProfileService,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.providers.http import (
    HttpRequest,
    HttpResponse,
    ProviderHttpError,
    RateLimiter,
    UrllibTransport,
)
from beatneat.providers.presence import ASK_EVERY, AWAY_TRIES, ProviderAwayError

START = datetime(2027, 1, 4, 9, 0, tzinfo=UTC)
DEEZER = "api.deezer.com"
COVER = (
    "https://cdn-images.dzcdn.net/images/cover/"
    "ff589211b2b7a102d6f6f18f159dcd05/1000x1000-000000-80-0-0.jpg"
)
ALBUM = {
    "data": [
        {
            "id": 7,
            "title": "Low Tide",
            "cover_xl": COVER,
            "record_type": "album",
            "artist": {"id": 3, "name": "Marla Voss"},
        }
    ],
    "total": 1,
}
QUOTA = (200, {"error": {"type": "Exception", "message": "Quota limit exceeded", "code": 4}})
GONE = (410, {})
CUT_OFF = ProviderHttpError(
    "Provider transport failed.", status=None, retryable=True, failure_kind="network"
)
KINDS = ["410", "403", "404", "quota", "cut_off"]
# What every other provider answers: nothing found.
EMPTY = {
    "itunes.apple.com": {"resultCount": 0, "results": []},
    "musicbrainz.org": {
        "count": 0,
        "offset": 0,
        "recordings": [],
        "releases": [],
        "release-groups": [],
        "artists": [],
    },
    "www.wikidata.org": {"search": [], "query": {"search": []}, "entities": {}},
    "commons.wikimedia.org": {"batchcomplete": True},
}


@dataclass
class Network:
    """What is asked, and how Deezer answers."""

    factory: SessionFactory
    now: datetime = START
    deezer: tuple[int, object] | Exception = GONE
    asked: Counter[str] = field(default_factory=Counter)

    def clock(self) -> datetime:
        return self.now

    def send(self, request: HttpRequest) -> HttpResponse:
        host = urlsplit(request.url).hostname or ""
        self.asked[host] += 1
        status, body = 200, EMPTY.get(host)
        if host.endswith(("deezer.com", "dzcdn.net")):
            if isinstance(self.deezer, Exception):
                raise self.deezer
            status, body = self.deezer  # type: ignore[assignment]
        elif body is None:
            status, body = 404, {}
        return HttpResponse(
            status=status, headers={}, body=json.dumps(body).encode(), final_url=request.url
        )

    def stay_away(self, settings: UserSettings) -> None:
        """Deezer refuses 20 requests over three days. The day's try is used."""

        client = runtime.deezer_http_client(self.factory, settings, now=self.clock)
        answer, self.deezer = self.deezer, GONE
        first = self.now
        for number in range(AWAY_TRIES):
            self.now = first + timedelta(days=2) * number / (AWAY_TRIES - 1)
            with pytest.raises(ProviderHttpError):
                client.request_json(
                    HttpRequest("GET", f"https://{DEEZER}/search?q={number}", {}, None, 1)
                )
        self.deezer = answer
        self.asked.clear()

    def covers(self, settings: UserSettings, album: str = "Low Tide") -> dict[str, Any]:
        service = runtime.create_artwork_discovery_service(self.factory, settings, now=self.clock)
        found = service.discover(
            None,
            artist="Marla Voss",
            album=album,
            title="Harbor",
            context_id="candidate-1",
            load_previews=False,
        )
        return {
            "states": {item.source: item.state for item in found.source_outcomes},
            "summaries": {item.source: item.summary for item in found.source_outcomes},
            "candidates": [item.image.provider_key for item in found.candidates],
            **discovery_completeness.of_outcomes(
                found.source_outcomes, runtime.shared_provider_circuit_status()
            ),
        }

    def pictures(self, settings: UserSettings) -> dict[str, Any]:
        service = build_representative_artwork_service(self.factory, settings, now=self.clock)
        found = service.discover(
            RepresentativeQuery(title="Harbor", artist="Marla Voss", album="Low Tide"),
            kinds=("artist_album", "artist_photo"),
        )
        return {
            "states": {item.source: item.state for item in found.source_outcomes},
            **discovery_completeness.of_outcomes(
                found.source_outcomes, runtime.shared_provider_circuit_status()
            ),
        }

    def research(self, settings: UserSettings, song: Path) -> tuple[str, int]:
        """The outcome's summary and how many lookups wait for another try."""

        with self.factory() as session:
            record = InventoryRepository(session).upsert_discovered_file(
                path=song, size_bytes=100, modified_time_ns=1, status="ok"
            )
            IdentificationWorkRepository(session).attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="synthetic-fingerprint",
                duration_seconds=180,
                generated_at=self.now,
            )
            session.commit()
        service = runtime.create_deep_research_service(self.factory, settings, now=self.clock)
        summary = service.identify(song).summary
        with self.factory() as session:
            waiting = IdentificationWorkRepository(session).list_provider_retries(
                now=self.now + timedelta(days=1)
            )
        return summary, len(waiting)


@pytest.fixture
def network(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Network]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    opened = Network(create_session_factory(engine))
    monkeypatch.setattr(UrllibTransport, "send", lambda _self, request: opened.send(request))
    monkeypatch.setattr(RateLimiter, "acquire", lambda _self, **_options: None)
    monkeypatch.setattr(runtime, "_utc_now", opened.clock)
    monkeypatch.setattr(runtime, "_SHARED_CIRCUIT_BREAKERS", {})
    monkeypatch.setattr(runtime, "_DEEZER_PRESENCE", {})
    monkeypatch.setattr(runtime, "_DEEZER_ASKED", True)
    yield opened
    engine.dispose()


SETTINGS = UserSettings(online_lookup_enabled=True, musicbrainz_enabled=True)
OFF = SETTINGS.model_copy(update={"deezer_enabled": False})


def test_no_connection_needs_recent_evidence_from_another_service(network: Network) -> None:
    presence = runtime._deezer_presence(network.factory)

    def offline() -> dict[str, object]:
        raise CUT_OFF

    runtime._shared_circuit_breaker("Deezer", network.factory).record_success()
    for day in range(8):
        network.now = START + timedelta(days=day)
        for _ in range(4):
            with pytest.raises(ProviderHttpError):
                presence.ask(offline, now=network.clock)
    assert presence._read() is None
    runtime._shared_circuit_breaker("MusicBrainz", network.factory).record_success()
    with pytest.raises(ProviderHttpError):
        presence.ask(offline, now=network.clock)
    assert presence._read().tries == 1


# ---- a short outage: as before -------------------------------------------------------------------


@pytest.mark.parametrize("answer", [GONE, (403, {}), (404, {}), QUOTA, CUT_OFF], ids=KINDS)
def test_a_short_outage_leaves_a_cover_search_incomplete(network: Network, answer: Any) -> None:
    network.deezer = answer
    for number in range(3):
        found = network.covers(SETTINGS, album=f"Low Tide {number}")
        assert found["states"]["Deezer album"] == "failed"
        assert found["status"] == "incomplete"
        assert [item["source"] for item in found["sources_not_searched"]] == ["Deezer album"]


def test_a_short_outage_keeps_a_song_for_another_try(network: Network, tmp_path: Path) -> None:
    network.deezer = CUT_OFF
    summary, waiting = network.research(SETTINGS, tmp_path / "Marla Voss - Harbor.mp3")
    assert "incomplete because a provider is temporarily unavailable" in summary
    assert waiting > 0


# ---- away ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("answer", [GONE, QUOTA, CUT_OFF], ids=["410", "quota", "cut_off"])
def test_a_cover_search_is_complete_without_deezer_once_it_stays_away(
    network: Network, answer: Any
) -> None:
    network.stay_away(SETTINGS)
    network.deezer = answer
    for number in range(4):
        found = network.covers(SETTINGS, album=f"Low Tide {number}")
        assert found["states"]["Deezer album"] == "away"
        assert "hasn't answered since 2027-01-04" in found["summaries"]["Deezer album"]
        assert (found["status"], found["sources_not_searched"]) == ("complete", [])
    assert network.asked[DEEZER] == 0

    # The next day has one try. It fails, and no search is the worse for it.
    network.now += ASK_EVERY
    for number in range(4, 8):
        assert network.covers(SETTINGS, album=f"Low Tide {number}")["status"] == "complete"
    assert network.asked[DEEZER] == 1


def test_artist_pictures_are_complete_without_deezer_once_it_stays_away(network: Network) -> None:
    short = network.pictures(SETTINGS)
    assert "Deezer artist" in {item["source"] for item in short["sources_not_searched"]}
    network.stay_away(SETTINGS)
    found = network.pictures(SETTINGS)
    assert found["states"]["Deezer artist"] == "away"
    assert "Deezer artist" not in {item["source"] for item in found["sources_not_searched"]}
    assert network.asked[DEEZER] == 0


@pytest.mark.parametrize("answer", [GONE, CUT_OFF], ids=["410", "cut_off"])
def test_deep_research_finishes_a_song_once_deezer_stays_away(
    network: Network, tmp_path: Path, answer: Any
) -> None:
    network.stay_away(SETTINGS)
    network.deezer = answer
    for number in range(3):
        song = tmp_path / f"Marla Voss - Harbor {number}.mp3"
        summary, waiting = network.research(SETTINGS, song)
        assert "incomplete" not in summary and waiting == 0
        network.now += ASK_EVERY
    assert network.asked[DEEZER] <= 2


def test_nothing_waits_for_deezers_pause_while_it_is_away_or_off(network: Network) -> None:
    network.deezer = CUT_OFF
    for number in range(3):
        network.covers(SETTINGS, album=f"Low Tide {number}")
    assert runtime.open_research_provider_breakers() == ["Deezer"]
    assert runtime.research_provider_cooldown_remaining() > 0

    runtime.configure_shared_providers(OFF)
    assert runtime.open_research_provider_breakers() == []
    runtime.configure_shared_providers(SETTINGS)
    assert runtime.open_research_provider_breakers() == ["Deezer"]


def test_everything_is_as_before_when_deezer_answers_again(network: Network) -> None:
    network.stay_away(SETTINGS)
    network.deezer = (200, ALBUM)
    assert network.covers(SETTINGS)["states"]["Deezer album"] == "away"
    network.now += ASK_EVERY
    found = network.covers(SETTINGS)
    assert found["states"]["Deezer album"] == "succeeded" and "deezer" in found["candidates"]
    assert runtime.deezer_silence(network.factory) is None
    assert network.covers(SETTINGS, album="Paper Moons")["states"]["Deezer album"] != "away"

    network.deezer = GONE
    assert network.covers(SETTINGS, album="Other Shores")["status"] == "incomplete"


def test_what_deezer_answered_before_still_counts_while_it_is_away(network: Network) -> None:
    network.deezer = (200, ALBUM)
    assert "deezer" in network.covers(SETTINGS)["candidates"]
    network.deezer = GONE
    network.stay_away(SETTINGS)
    found = network.covers(SETTINGS)
    assert found["states"]["Deezer album"] == "succeeded" and "deezer" in found["candidates"]
    assert network.asked[DEEZER] == 0


# ---- Ask Deezer off -----------------------------------------------------------------------------


def test_with_ask_deezer_off_nothing_is_sent_and_nothing_is_missing(
    network: Network, tmp_path: Path
) -> None:
    network.deezer = CUT_OFF
    found = network.covers(OFF)
    assert "Deezer album" not in found["states"]
    assert (found["status"], found["sources_not_searched"]) == ("complete", [])
    assert "Deezer artist" not in network.pictures(OFF)["states"]
    summary, waiting = network.research(OFF, tmp_path / "Marla Voss - Harbor.mp3")
    assert "incomplete" not in summary and waiting == 0

    for service in (
        runtime.create_artwork_discovery_service(network.factory, OFF)._provider_image_clients,  # type: ignore[attr-defined]
        build_representative_artwork_service(network.factory, OFF)._image_clients,
    ):
        with pytest.raises(ProviderHttpError, match="Ask Deezer is off"):
            service["deezer"].fetch(COVER, maximum_bytes=1000)
    assert not [host for host in network.asked if "deezer" in host or "dzcdn" in host]


def test_ask_deezer_is_on_and_travels_with_a_profile() -> None:
    assert UserSettings().deezer_enabled is True
    assert "deezer_enabled" in V09100_PROFILE_FIELDS
    profiles = SettingsProfileService()
    document = profiles.portable_document(OFF)
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    preview = profiles.preview_document(document, SETTINGS)
    assert preview.settings == OFF
    assert [change.field for change in preview.changes] == ["deezer_enabled"]


@pytest.mark.parametrize("current", [SETTINGS, OFF], ids=["on", "off"])
def test_a_profile_from_099_keeps_the_local_choice(current: UserSettings) -> None:
    profiles = SettingsProfileService()
    document = profiles.portable_document(UserSettings(song_artists_id3v24=True))
    document["schema"] = "mp3-cleaner-settings-profile-v116"
    for name in V09100_PROFILE_FIELDS | V0911_PROFILE_FIELDS | V0913_PROFILE_FIELDS:
        del document["settings"][name]
    imported = profiles.preview_document(document, current).settings
    assert imported.deezer_enabled is current.deezer_enabled
    assert imported.song_artists_id3v24 is True
    document["settings"]["deezer_enabled"] = True
    with pytest.raises(SettingsProfileError):
        profiles.preview_document(document, current)


def test_the_error_names_the_day_and_is_not_retried(network: Network) -> None:
    network.stay_away(SETTINGS)
    client = runtime.deezer_http_client(network.factory, SETTINGS, now=network.clock)
    ask: Callable[[], object] = lambda: client.request_json(  # noqa: E731
        HttpRequest("GET", f"https://{DEEZER}/search?q=x", {}, None, 1)
    )
    with pytest.raises(ProviderAwayError, match="2027-01-04") as error:
        ask()
    assert error.value.retryable is False and error.value.silence.tries == AWAY_TRIES
