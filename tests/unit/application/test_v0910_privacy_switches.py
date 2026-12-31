"""0.9.10: a switch turned off holds at once, and no path or e-mail address leaves in a song fact.

The production clients over a synthetic network: nothing leaves this computer.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote_plus

import pytest
from sqlalchemy import select
from tests.unit.application.test_v0837ai_ai_evidence_runs import FakeClient, _track
from tests.unit.application.test_v0910_deezer_away import OFF, SETTINGS, Network, network
from tests.unit.automation.test_v0836lm_multi_value_genre_repair import _copy, library
from tests.unit.providers.test_credential_test import (
    _EVERY_REFERENCE,
    FakeCredentials,
    FakeTransport,
    verify,
)

from beatneat.application import assistant_setup, recognition_runtime
from beatneat.application import provider_runtime as runtime
from beatneat.application.ai_evidence_runs import ResearchReportRun
from beatneat.application.assistant_setup import Consent
from beatneat.application.exact_edition import DISCOGS_SOURCE_NAME, EXACT_SOURCE_EDITION
from beatneat.config import UserSettings
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import (
    CandidateEvidenceModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
)
from beatneat.db.repositories import InventoryRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.providers.http import (
    HttpRequest,
    HttpResponse,
    ProviderHttpError,
    UrllibTransport,
)
from beatneat.providers.outgoing import SERVICES

__all__ = ["library", "network"]
ONLINE_OFF = SETTINGS.model_copy(update={"online_lookup_enabled": False})
KEYED = SETTINGS.model_copy(
    update={
        f"{name}_enabled": True
        for name in ("brave_image_search", "lastfm", "theaudiodb", "discogs_search")
    }
    | {
        f"{name}_credential_ref": f"keyring:beatneat/{name}"
        for name in ("brave_search", "lastfm", "theaudiodb", "discogs")
    }
)


def save(network: Network, settings: UserSettings) -> None:
    with network.factory.begin() as session:
        UserSettingsRepository(session).save(settings)


def urls(network: Network, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What is asked, decoded, as the services read it."""

    sent: list[str] = []

    def send(_self: UrllibTransport, request: HttpRequest) -> HttpResponse:
        body = (request.body or b"").decode("utf-8", "replace")
        sent.append(unquote_plus(request.url) + " " + unquote_plus(body))
        return network.send(request)

    monkeypatch.setattr(UrllibTransport, "send", send)
    return sent


def switch_off_after(
    network: Network, monkeypatch: pytest.MonkeyPatch, settings: UserSettings, requests: int
) -> list[str]:
    """Save ``settings`` while the ``requests``-th request is under way; the hosts asked."""

    sent: list[str] = []

    def send(_self: UrllibTransport, request: HttpRequest) -> HttpResponse:
        sent.append(request.url)
        if len(sent) == requests:
            save(network, settings)
        return network.send(request)

    monkeypatch.setattr(UrllibTransport, "send", send)
    return sent


# ---- a switch turned off holds at once -----------------------------------------------------------


@pytest.mark.parametrize(
    ("off", "silent"),
    [(OFF, ("deezer", "dzcdn")), (ONLINE_OFF, ("",))],
    ids=["ask_deezer", "online_lookups"],
)
def test_a_switch_turned_off_holds_for_a_search_built_before(
    network: Network, off: UserSettings, silent: tuple[str, ...]
) -> None:
    save(network, SETTINGS)
    service = runtime.create_artwork_discovery_service(network.factory, SETTINGS, now=network.clock)
    save(network, off)
    try:
        service.discover(
            None, artist="Marla Voss", album="Low Tide", title="Harbor", context_id="candidate-1"
        )
    except ValueError as error:
        assert "disabled in Settings" in str(error)
    assert not [host for host in network.asked if any(name in host for name in silent)]
    assert bool(network.asked) is (off is OFF)


def test_a_switch_turned_off_ends_a_search_under_way(
    network: Network, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    save(network, SETTINGS)
    sent = switch_off_after(network, monkeypatch, ONLINE_OFF, 2)
    song = tmp_path / "Marla Voss - Harbor.mp3"
    summary, waiting = network.research(SETTINGS, song)
    assert len(sent) == 2
    assert "Online lookups are off" in summary and waiting == 0
    with network.factory() as session:
        record = InventoryRepository(session).get_by_path(song)
    assert record is not None and record.identification_state.value == "blocked"
    assert "Online lookups are off" in str(record.unresolved_reason)

    # Nothing is written for the songs after it, and nothing is asked.
    summary, _waiting = network.research(SETTINGS, tmp_path / "Marla Voss - Ember.mp3")
    assert "Online lookups are off" in summary and len(sent) == 2
    with network.factory() as session:
        record = InventoryRepository(session).get_by_path(tmp_path / "Marla Voss - Ember.mp3")
    assert record is not None and record.identification_state.value == "not_started"

    # Turned on again, both songs are looked up.
    save(network, SETTINGS)
    summary, _waiting = network.research(SETTINGS, song)
    assert "Online lookups are off" not in summary and len(sent) > 2


def test_a_batch_says_how_many_songs_were_not_looked_up(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = library
    service.update_settings(
        {
            "online_lookup_enabled": True,
            "musicbrainz_enabled": True,
            "acoustid_enabled": True,
            "acoustid_credential_ref": "keyring:beatneat/acoustid",
        }
    )
    songs = [_copy(service, seeded, f"Batch {number}", ["Rock"]) for number in range(3)]
    with service.session_factory.begin() as session:
        for song in songs:
            record = InventoryRepository(session).get_by_path(song)
            assert record is not None
            IdentificationWorkRepository(session).attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload=f"synthetic-{record.id}",
                duration_seconds=180,
                generated_at=datetime.now(UTC),
            )
    asked: list[str] = []

    def send(_self: UrllibTransport, request: HttpRequest) -> HttpResponse:
        asked.append(request.url)
        return HttpResponse(404, {}, b"{}", request.url)

    monkeypatch.setattr(UrllibTransport, "send", send)
    batch = service._library_processing_service(service._settings())
    service.update_settings({"online_lookup_enabled": False})
    result = batch.process(songs, _Never())
    assert not asked
    assert result.lookups_off and result.deep_researched == 0
    assert result.failed_tracks == 0


class _Never:
    def is_cancelled(self) -> bool:
        return False


def test_safe_mode_stays_off_whatever_is_saved(network: Network) -> None:
    # Safe Mode turns the lookups off for its window alone; the saved settings keep them on.
    save(network, SETTINGS)
    with pytest.raises(ValueError, match="disabled in Settings"):
        runtime.create_artwork_discovery_service(network.factory, ONLINE_OFF, now=network.clock)
    client = runtime.musicbrainz_http_client(ONLINE_OFF, network.factory)
    with pytest.raises(ProviderHttpError, match="disabled in Settings"):
        client.request_json(HttpRequest("GET", "https://musicbrainz.org/ws/2/x", {}, None, 5.0))
    assert not network.asked


def test_recognition_follows_the_saved_settings_as_long_as_the_window_is_open(
    network: Network, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    asked: list[Any] = []
    monkeypatch.setattr(
        recognition_runtime, "AudDPrepaidClient", lambda *, consent: asked.append(consent)
    )
    recognition_runtime.desktop_recognition_pilot(
        network.factory, cache_dir=tmp_path, writer_allowed=lambda: True
    )
    audd = SERVICES["audd"]
    assert audd.off(asked[0]()) is not None  # nothing is saved yet
    on = SETTINGS.model_copy(update={"commercial_recognition": "on"})
    for settings, allowed in ((on, True), (SETTINGS, False), (on, True), (ONLINE_OFF, False)):
        save(network, settings)
        assert (audd.off(asked[0]()) is None) is allowed


def test_the_saved_settings_are_read_again_only_when_they_change(
    network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    save(network, SETTINGS)
    reads: list[int] = []
    read = UserSettingsRepository.read
    monkeypatch.setattr(
        UserSettingsRepository, "read", lambda self: (reads.append(1), read(self))[1]
    )
    for number in range(4):
        network.covers(SETTINGS, album=f"Low Tide {number}")
    assert sum(network.asked.values()) > 8 and len(reads) <= 1


def test_the_genre_review_asks_the_general_switch_before_the_key(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = library
    track = _copy(service, seeded, "Style Review", ["Rock"], version=4)
    _exact_discogs_edition(service, track)
    touched: list[str] = []

    def resolve(_self: object, reference: str) -> str:
        touched.append(reference)
        return "SyntheticToken"

    def send(_self: UrllibTransport, request: HttpRequest) -> HttpResponse:
        touched.append(request.url)
        return HttpResponse(404, {}, b"{}", request.url)

    monkeypatch.setattr(UrllibTransport, "send", send)
    monkeypatch.setattr(runtime.SecureCredentialResolver, "resolve", resolve)
    switches = {
        "discogs_credential_ref": "keyring:beatneat/discogs",
        "discogs_search_enabled": True,
        "genre_discogs_styles": True,
    }
    service.update_settings(switches | {"online_lookup_enabled": False})
    with pytest.raises(ValueError, match=r"[Oo]nline"):
        service.invoke("library.genres.styles.review", {"path": str(track)})
    assert not touched
    service.update_settings({"online_lookup_enabled": True})
    service.invoke("library.genres.styles.review", {"path": str(track)})
    assert any("releases/12345" in item for item in touched)


def _exact_discogs_edition(service: Any, track: Path) -> None:
    now = datetime.now(UTC)
    with service.session_factory.begin() as session:
        record = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(track))
        )
        record.duration_seconds = 120.0
        session.add(
            IdentificationCandidateModel(
                id="exact-edition",
                inventory_record_id=record.id,
                provider="MusicBrainz",
                title=record.title,
                artist=record.artist,
                confidence_score=0.95,
                rank=1,
                status="applied",
                query_summary="Synthetic exact edition evidence",
                retrieved_at=now,
            )
        )
        session.flush()
        session.add(
            CandidateEvidenceModel(
                candidate_id="exact-edition",
                source=DISCOGS_SOURCE_NAME,
                kind=EXACT_SOURCE_EDITION,
                supports=True,
                weight=0.0,
                summary="Synthetic exact edition",
                source_url="https://www.discogs.com/release/12345",
                retrieved_at=now,
            )
        )


# ---- no path, no e-mail address ------------------------------------------------------------------

PRIVATE = [
    r"C:\Users\Orchid\Home\Spring.flac",
    r"\\orchidnas\Music\Spring",
    "/home/orchid/Music/Spring.flac",
    "orchid.kay@example.invalid",
]


@pytest.mark.parametrize("private", PRIVATE)
@pytest.mark.parametrize("field", ["artist", "album", "title"])
def test_a_cover_search_sends_no_path_and_no_address(
    network: Network, monkeypatch: pytest.MonkeyPatch, private: str, field: str
) -> None:
    monkeypatch.setattr(
        runtime.SecureCredentialResolver, "resolve", lambda _self, _reference: "synthetic-key"
    )
    sent = urls(network, monkeypatch)
    service = runtime.create_artwork_discovery_service(network.factory, KEYED, now=network.clock)
    facts = {"artist": "Marla Voss", "album": "Low Tide", "title": "Harbor"} | {field: private}
    service.discover(None, context_id="candidate-1", load_previews=False, **facts)
    assert not [line for line in sent if "orchid" in line.casefold()]
    assert sent or field != "title"


@pytest.mark.parametrize("private", PRIVATE)
@pytest.mark.parametrize("field", ["artist", "album", "title", "album_artist"])
def test_research_sends_no_path_and_no_address(
    network: Network, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, private: str, field: str
) -> None:
    sent = urls(network, monkeypatch)
    song = tmp_path / "Marla Voss - Harbor.mp3"
    tags = {"artist": "Marla Voss", "album": "Low Tide", "title": "Harbor"} | {field: private}
    _tagged(network, song, **tags)
    network.research(SETTINGS, song)
    assert sent
    assert not [line for line in sent if "orchid" in line.casefold()]


@pytest.mark.parametrize("private", PRIVATE)
def test_a_song_with_a_path_in_its_tag_does_not_hold_up_the_songs_after_it(
    network: Network, monkeypatch: pytest.MonkeyPatch, private: str
) -> None:
    # Not found, rather than a refusal at the last gate: a refusal would end the whole batch.
    sent = urls(network, monkeypatch)
    lyrics = runtime.create_lrclib_gateway(network.factory, SETTINGS)
    found = lyrics.lyrics_for_tags(
        title=private, artist="Marla Voss", album="Low Tide", duration_seconds=200.0
    )
    assert found is None
    artists = runtime.create_musicbrainz_artist_profile_gateway(network.factory, SETTINGS)
    assert artists is not None and artists.search_artists(private) == ()
    assert not sent


@pytest.mark.parametrize(
    "name",
    ["OrchidPrivateMemo.wav", "orchid.kay@example.invalid - Dusk.mp3", "Orchid call 0412.m4a"],
)
def test_a_bare_file_name_is_not_sent_as_a_title(
    network: Network, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str
) -> None:
    sent = urls(network, monkeypatch)
    network.research(SETTINGS, tmp_path / name)
    assert not sent


def test_a_file_name_that_names_artist_and_title_is_looked_up(
    network: Network, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sent = urls(network, monkeypatch)
    network.research(SETTINGS, tmp_path / "Marla Voss - Harbor.mp3")
    assert any("Harbor" in line and "Marla Voss" in line for line in sent)


@pytest.mark.parametrize(
    ("artist", "title"),
    [("AC/DC", "Thunderstruck"), ("Sum 41", "10:15 Saturday Night"), ("M83", "A/B/C")],
)
def test_real_titles_with_a_slash_or_a_colon_still_go_out(
    network: Network, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, artist: str, title: str
) -> None:
    sent = urls(network, monkeypatch)
    song = tmp_path / "track.mp3"
    _tagged(network, song, artist=artist, title=title, album="Low Tide")
    network.research(SETTINGS, song)
    network.covers(SETTINGS, album=title)
    plain = [line.replace("\\", "") for line in sent]
    assert any(artist in line and title in line for line in plain)
    assert [line for line in plain if "itunes.apple.com" in line and title in line]


def _tagged(network: Network, path: Path, **tags: str) -> None:
    with network.factory.begin() as session:
        inventory = InventoryRepository(session)
        inventory.upsert_discovered_file(path=path, size_bytes=100, modified_time_ns=1, status="ok")
        inventory.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title=tags.get("title"),
            artist=tags.get("artist"),
            album=tags.get("album"),
            album_artist=tags.get("album_artist"),
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date=None,
            genre=None,
            artwork_count=0,
            duration_seconds=180.0,
            bitrate=192_000,
            sample_rate=44_100,
            channels=2,
        )


@pytest.mark.parametrize("private", PRIVATE)
def test_an_ai_report_sends_no_path_and_no_address(network: Network, private: str) -> None:
    song = _track(network.factory, "Synthetic", title=private, artist=private, score=0.2)
    client = FakeClient()
    settings = UserSettings(ai_research_report_provider="claude")
    run = ResearchReportRun(network.factory, settings, client_factory=lambda _feature: client)
    run.run(paths=[str(song)])
    assert client.sent and "orchid" not in json.dumps(client.sent).casefold()


# ---- the assistant's address ---------------------------------------------------------------------


def _compatible(url: str) -> UserSettings:
    return UserSettings(
        assistant_provider="openai_compatible",
        assistant_model="Example",
        assistant_endpoint_url=url,
    )


@pytest.mark.parametrize(
    ("url", "ready"),
    [
        ("https://one.invalid/v1", True),
        ("https://ONE.invalid:443/v2", True),
        ("https://two.invalid/v1", False),
        ("https://one.invalid:8443/v1", False),
        ("http://127.0.0.1/v1", False),
    ],
)
def test_the_assistant_asks_again_for_another_address(
    network: Network, url: str, ready: bool
) -> None:
    from beatneat.ui.assistant_controller import DatabaseConsentStore

    store = DatabaseConsentStore(network.factory)
    save(network, _compatible("https://one.invalid/v1"))
    store.save(assistant_setup.consent_for(_compatible("https://one.invalid/v1")))
    save(network, _compatible(url))
    state = _readiness(_compatible(url), DatabaseConsentStore(network.factory).load())
    assert state == ("ready" if ready else "confirm")


def test_who_said_yes_before_is_not_asked_again_until_the_address_changes(
    network: Network,
) -> None:
    from beatneat.ui.assistant_controller import DatabaseConsentStore

    one, two = _compatible("https://one.invalid/v1"), _compatible("https://two.invalid/v1")
    save(network, one)
    store = DatabaseConsentStore(network.factory)
    store.save(Consent("openai_compatible", "tags"))  # as 0.9.9 kept it: without an address
    assert _readiness(one, store.load()) == "ready"
    save(network, one.model_copy(update={"assistant_model": "Another"}))
    assert _readiness(one, store.load()) == "ready"
    save(network, two)
    assert _readiness(two, store.load()) == "confirm"
    save(network, one)
    assert _readiness(one, store.load()) == "ready"


def _readiness(settings: UserSettings, consent: Consent | None) -> str:
    return assistant_setup.readiness(
        settings, safe_mode=False, has_key=lambda _provider: True, consent=consent
    ).state


# ---- Test beside a switch ------------------------------------------------------------------------


@pytest.mark.parametrize("provider", ["discogs", "fanarttv", "theaudiodb", "lastfm", "brave"])
def test_a_key_test_says_that_its_source_is_off(provider: Any) -> None:
    ask: Callable[[bool, bool], Any] = lambda online, own: verify(  # noqa: E731
        UserSettings(
            online_lookup_enabled=online,
            discogs_search_enabled=own,
            fanarttv_enabled=own,
            theaudiodb_enabled=own,
            lastfm_enabled=own,
            brave_image_search_enabled=own,
            **_EVERY_REFERENCE,
        ),
        provider,
        resolver=FakeCredentials("agt_synthetic_credential_do_not_use"),
        transport=transport,
    )
    transport = FakeTransport(401, {"message": "no"})
    assert "off" in ask(True, False).message and transport.requests
    transport = FakeTransport(401, {"message": "no"})
    assert " off" not in ask(True, True).message and transport.requests
    transport = FakeTransport(401, {"message": "no"})
    result = ask(False, True)
    assert result.status == "network_disabled" and not transport.requests
