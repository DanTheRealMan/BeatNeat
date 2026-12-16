"""Production provider runtime and transaction-bound cache tests."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from beatneat.application.provider_runtime import (
    TransactionalProviderCache,
    _PersistentProviderCooldown,
    acoustid_lookup_ready,
    create_artwork_discovery_service,
    create_cover_art_archive_gateway,
    create_deep_research_service,
    create_identification_service,
)
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository, ProviderCacheRepository
from beatneat.providers.credentials import ACOUSTID_USER_KEY_REFERENCE, SecureCredentialResolver
from beatneat.providers.http import UrllibTransport


def test_transactional_provider_cache_commits_each_upsert(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    cache = TransactionalProviderCache(session_factory)
    now = datetime(2026, 7, 25, tzinfo=UTC)

    stored = cache.upsert(
        provider="synthetic",
        key="recording:1",
        payload={"id": "recording-1"},
        retrieved_at=now,
        expires_at=now + timedelta(days=1),
    )

    assert stored.payload == {"id": "recording-1"}
    with session_factory() as session:
        visible = ProviderCacheRepository(session).get(
            provider="synthetic", key="recording:1", now=now
        )
    assert visible is not None
    assert visible.payload == {"id": "recording-1"}


def test_provider_cooldown_persists_across_runtime_instances(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    first = _PersistentProviderCooldown(session_factory, "Synthetic Catalog")
    second = _PersistentProviderCooldown(session_factory, "Synthetic Catalog")

    first.record_open(60)
    assert second.load_cooldown_seconds() > 50
    second.record_closed()
    assert first.load_cooldown_seconds() == 0


def test_production_service_terminalizes_missing_credential_without_network(
    tmp_path: Path, monkeypatch: object
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    now = datetime(2026, 7, 25, tzinfo=UTC)
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=song, size_bytes=100, modified_time_ns=1, status="ok"
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="synthetic-fingerprint",
            duration_seconds=180,
            generated_at=now,
        )
        session.commit()
    monkeypatch.setattr(SecureCredentialResolver, "resolve", lambda _self, _reference: None)
    settings = UserSettings(
        online_lookup_enabled=True,
        acoustid_enabled=True,
        musicbrainz_enabled=True,
        acoustid_credential_ref="keyring:mp3-cleaner/acoustid",
    )

    outcome = create_identification_service(session_factory, settings, now=lambda: now).identify(
        song
    )

    assert outcome.disposition == "blocked"
    assert "credential" in outcome.summary.lower()
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(song)
    assert record is not None
    assert record.identification_state.value == "blocked"


@pytest.mark.parametrize("built_in", [False, True])
def test_missing_personal_key_pauses_the_lookup_and_leaves_the_fingerprint_due(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, built_in: bool, packaged_acoustid: Path
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    now = datetime(2026, 11, 25, tzinfo=UTC)
    with factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=song, size_bytes=100, modified_time_ns=1, status="ok"
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="synthetic-fingerprint",
            duration_seconds=180,
            generated_at=now,
        )
        session.commit()

    keys = {"keyring:mp3-cleaner/acoustid": "fake-application-key"}
    if built_in:
        keys.clear()
        packaged_acoustid.write_bytes(b"A1b2C3d4E5")
    monkeypatch.setattr(SecureCredentialResolver, "resolve", lambda _self, ref: keys.get(ref))

    def fail_if_called(*_args: object) -> None:
        pytest.fail("A missing user key must prevent the network request.")

    monkeypatch.setattr(UrllibTransport, "send", fail_if_called)
    settings = UserSettings(
        online_lookup_enabled=True,
        acoustid_enabled=True,
        musicbrainz_enabled=True,
        acoustid_credential_ref=None if built_in else "keyring:mp3-cleaner/acoustid",
    )
    service = create_identification_service(factory, settings, now=lambda: now)
    outcome = service.identify(song)

    assert outcome.disposition == "blocked"
    assert "https://acoustid.org/api-key" in outcome.summary
    with factory() as session:
        assert IdentificationWorkRepository(session).fingerprint_lookup_owed(inventory.id, now=now)
    ready = acoustid_lookup_ready(factory, settings)
    assert ready is not None and not ready()
    keys[ACOUSTID_USER_KEY_REFERENCE] = "fake-personal-key"
    assert ready()
    if built_in:
        packaged_acoustid.write_bytes(b"invalid")
        assert not ready()
        assert acoustid_lookup_ready(factory, settings) is None
        with pytest.raises(ValueError, match="application API key"):
            create_identification_service(factory, settings)


def test_production_provider_rates_respect_provider_specific_caps(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    settings = UserSettings(
        online_lookup_enabled=True,
        acoustid_enabled=True,
        musicbrainz_enabled=True,
        acoustid_credential_ref="keyring:mp3-cleaner/acoustid",
    ).model_copy(update={"provider_requests_per_second": 10.0})

    service = create_identification_service(session_factory, settings)

    assert service._acoustid._http_client.requests_per_second == 3.0
    assert service._musicbrainz._http_client.requests_per_second == 1.0
    cover_art = create_cover_art_archive_gateway(session_factory, settings)
    assert cover_art._http_client.requests_per_second == 1.0
    deep_research = create_deep_research_service(session_factory, settings)
    assert deep_research._musicbrainz._http_client.requests_per_second == 1.0
    assert (
        service._musicbrainz._http_client._rate_limiter
        is deep_research._musicbrainz._http_client._rate_limiter
    )
    assert deep_research._original_album_web is not None
    assert [
        provider._http_client.requests_per_second
        for provider in deep_research._original_album_web.providers
    ] == [1.0, 0.3, 2.0]  # 0.8.36: Apple documents about 20 searches a minute
    assert [type(provider).__name__ for provider in deep_research._original_album_web.providers][
        2
    ] == "DeezerOriginalAlbumGateway"
    assert service._featured_artist_policy == "primary_only"
    assert service._featured_artist_join_style == "feat."
    assert deep_research._featured_artist_policy == "primary_only"
    assert deep_research._featured_artist_join_style == "feat."


def test_artwork_preview_cdns_use_their_independent_bounded_rate(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    settings = UserSettings(
        online_lookup_enabled=True,
        provider_requests_per_second=0.5,
    )

    service = create_artwork_discovery_service(session_factory, settings)

    assert {
        client._rate_limiter.requests_per_second
        for key, client in service._provider_image_clients.items()
        if hasattr(client, "_rate_limiter") and key != "wikimedia"
    } == {2.0}
    # 0.7.86: Wikimedia Commons images share one stricter limiter (one request a second, the
    # Commons search's rate); the generated text cover makes no request.
    clients = service._provider_image_clients
    assert clients["wikimedia"]._rate_limiter.requests_per_second == 1.0
    assert not hasattr(clients["generated"], "_rate_limiter")


def test_cover_art_runtime_requires_explicit_online_lookup_setting(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))

    with pytest.raises(ValueError, match="disabled"):
        create_cover_art_archive_gateway(session_factory, UserSettings())


def test_cover_art_metadata_redirect_policy_rejects_host_path_cross_pairs(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    settings = UserSettings(online_lookup_enabled=True)

    gateway = create_cover_art_archive_gateway(session_factory, settings)
    policy = gateway._http_client._transport._redirect_policy

    assert policy is not None
    assert policy.permits("https://coverartarchive.org/release/example")
    assert policy.permits("https://archive.org/download/mbid-example/front.jpg")
    assert not policy.permits("https://coverartarchive.org/download/mbid-example/front.jpg")
    assert not policy.permits("https://archive.org/release/example")


def test_discogs_catalog_joins_deep_research_only_with_a_resolved_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    tokens = {"keyring:mp3-cleaner/discogs": "token"}
    monkeypatch.setattr(
        SecureCredentialResolver, "resolve", lambda _self, reference: tokens.get(reference)
    )

    def catalogs(**settings: object) -> list[str]:
        service = create_deep_research_service(
            session_factory, UserSettings(online_lookup_enabled=True, **settings)
        )
        assert service._original_album_web is not None
        # Since 0.7.17 Discogs is asked after the other catalogs, only when it can add proof.
        return [
            type(provider).__name__
            for provider in (*service._original_album_web.providers, service._discogs_catalog)
            if provider is not None
        ]

    enabled = {"discogs_search_enabled": True}
    reference = {"discogs_credential_ref": "keyring:mp3-cleaner/discogs"}
    assert catalogs(**enabled, **reference)[-1] == "DiscogsOriginalAlbumGateway"
    service = create_deep_research_service(
        session_factory, UserSettings(online_lookup_enabled=True, **enabled, **reference)
    )
    assert service._original_album_web is not None
    assert "DiscogsOriginalAlbumGateway" not in [
        type(provider).__name__ for provider in service._original_album_web.providers
    ]
    assert "DiscogsOriginalAlbumGateway" not in catalogs(**reference)
    assert "DiscogsOriginalAlbumGateway" not in catalogs(**enabled)
    assert "DiscogsOriginalAlbumGateway" not in catalogs(
        **enabled, discogs_credential_ref="keyring:mp3-cleaner/missing"
    )


@pytest.mark.parametrize(
    "permission", ["online_lookup_enabled", "acoustid_enabled", "musicbrainz_enabled"]
)
def test_installed_application_never_gives_consent(tmp_path, packaged_acoustid, permission):
    packaged_acoustid.write_bytes(b"A1b2C3d4E5")
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    settings = UserSettings(
        online_lookup_enabled=True, acoustid_enabled=True, musicbrainz_enabled=True
    ).model_copy(update={permission: False})
    assert acoustid_lookup_ready(factory, settings) is None
    with pytest.raises(ValueError, match=r"enabled|disabled"):
        create_identification_service(factory, settings)
