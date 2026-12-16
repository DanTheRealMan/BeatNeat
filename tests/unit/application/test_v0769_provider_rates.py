"""v0.7.69: per-provider request rates and the MusicBrainz fixed-id cache retention.

Until 0.7.69 ``provider_requests_per_second`` (1.0) also capped Deezer and Apple iTunes (2/s)
and AcoustID (3/s), the lower of the two. 41% of the provider cache had expired under
``cache_ttl_days`` 30, although a recording or release group looked up by its MBID rarely
changes.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from tests.unit.application.test_research_provider_budget import (
    _NOW,
    FakeMusicBrainz,
    _id,
    fixture_world,
)

from beatneat.application.cache_maintenance import CacheMaintenanceService
from beatneat.application.provider_runtime import (
    TransactionalProviderCache,
    create_artwork_discovery_service,
    create_deep_research_service,
    create_identification_service,
    musicbrainz_fixed_id_cache_days,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import ProviderCacheEntryModel
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.providers.musicbrainz import FIXED_ID_CACHE_KEY_PREFIXES, MusicBrainzGateway


def _settings(**values: object) -> UserSettings:
    return UserSettings(
        online_lookup_enabled=True,
        acoustid_enabled=True,
        musicbrainz_enabled=True,
        acoustid_credential_ref="keyring:mp3-cleaner/acoustid",
        **values,  # type: ignore[arg-type]
    )


def test_each_provider_has_its_own_rate_up_to_its_limit(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    settings = _settings(provider_requests_per_second=0.5)

    identification = create_identification_service(session_factory, settings)
    research = create_deep_research_service(session_factory, settings)
    artwork = create_artwork_discovery_service(session_factory, settings)

    # The global rate no longer caps MusicBrainz, Deezer, Apple iTunes or AcoustID...
    assert identification._acoustid._http_client.requests_per_second == 3.0
    assert identification._musicbrainz._http_client.requests_per_second == 1.0
    assert research._musicbrainz._http_client.requests_per_second == 1.0
    assert research._original_album_web is not None
    rates = {
        type(provider).__name__: provider._http_client.requests_per_second
        for provider in research._original_album_web.providers
    }
    assert rates == {
        "WikidataGateway": 0.5,  # ...but still the providers without a rate of their own
        # 0.8.36 (part RC): Apple documents about 20 searches a minute: 0.3 a second.
        "ItunesOriginalAlbumGateway": 0.3,
        "DeezerOriginalAlbumGateway": 2.0,
    }
    catalogs = {type(item).__name__: item for item in artwork._catalog_gateways}
    assert catalogs["ItunesArtworkGateway"]._http_client.requests_per_second == 0.3
    assert catalogs["DeezerArtworkGateway"]._http_client.requests_per_second == 2.0
    assert artwork._gateway._http_client.requests_per_second == 0.5  # Cover Art Archive

    slower = _settings(
        musicbrainz_requests_per_second=0.5,
        deezer_requests_per_second=0.3,
        itunes_requests_per_second=1.5,
        acoustid_requests_per_second=1.0,
    )
    identification = create_identification_service(session_factory, slower)
    research = create_deep_research_service(session_factory, slower)
    assert identification._acoustid._http_client.requests_per_second == 1.0
    assert identification._musicbrainz._http_client.requests_per_second == 0.5
    assert research._original_album_web is not None
    assert [
        provider._http_client.requests_per_second
        for provider in research._original_album_web.providers
    ] == [1.0, 1.5, 0.3]
    # One shared MusicBrainz quota for every gateway of the process at the same rate.
    assert (
        identification._musicbrainz._http_client._rate_limiter
        is research._musicbrainz._http_client._rate_limiter
    )


@pytest.mark.parametrize(
    ("field", "low", "high"),
    [
        ("provider_requests_per_second", 0.05, 3.1),
        ("musicbrainz_requests_per_second", 0.05, 1.1),
        ("deezer_requests_per_second", 0.0, 2.1),
        ("itunes_requests_per_second", 0.0, 2.1),
        ("acoustid_requests_per_second", 0.0, 3.1),
        ("musicbrainz_fixed_id_cache_days", 0, 3651),
    ],
)
def test_the_rates_and_the_retention_are_validated(field: str, low: float, high: float) -> None:
    for value in (low, high):
        with pytest.raises(ValueError):
            UserSettings(**{field: value})  # type: ignore[arg-type]


def test_the_defaults() -> None:
    defaults = UserSettings()
    assert (
        defaults.provider_requests_per_second,
        defaults.musicbrainz_requests_per_second,
        defaults.deezer_requests_per_second,
        defaults.itunes_requests_per_second,
        defaults.acoustid_requests_per_second,
        defaults.musicbrainz_fixed_id_cache_days,
    ) == (1.0, 1.0, 2.0, 0.3, 3.0, 180)
    assert musicbrainz_fixed_id_cache_days(defaults) == 180
    assert musicbrainz_fixed_id_cache_days(UserSettings(cache_ttl_days=None)) is None


def _expiries(session_factory: object) -> dict[str, timedelta | None]:
    with session_factory() as session:  # type: ignore[operator]
        rows = session.scalars(select(ProviderCacheEntryModel)).all()
        return {
            row.cache_key: (
                None
                if row.expires_at is None
                else row.expires_at.replace(tzinfo=_NOW.tzinfo) - _NOW
            )
            for row in rows
        }


def _gateway(tmp_path: Path, name: str, **options: object) -> tuple[MusicBrainzGateway, object]:
    factory = create_session_factory(create_database(tmp_path / f"{name}.sqlite3"))
    gateway = MusicBrainzGateway(
        http_client=FakeMusicBrainz(fixture_world()),  # type: ignore[arg-type]
        cache=TransactionalProviderCache(factory),
        now=lambda: _NOW,
        cache_days=30,
        **options,  # type: ignore[arg-type]
    )
    return gateway, factory


def test_lookups_by_a_fixed_id_are_cached_longer_than_searches(tmp_path: Path) -> None:
    gateway, factory = _gateway(tmp_path, "long", fixed_id_cache_days=180)
    group = _id("g-neon")

    gateway.release_group_editions(group)
    gateway.search_single_release_group_ids(
        artist="The Harbor Lights", title="Harbor Lights Theme", any_side=True
    )

    expiries = _expiries(factory)
    fixed = {
        key: value for key, value in expiries.items() if key.startswith(FIXED_ID_CACHE_KEY_PREFIXES)
    }
    searches = {key: value for key, value in expiries.items() if key not in fixed}
    assert fixed and searches
    assert set(fixed.values()) == {timedelta(days=180)}
    assert set(searches.values()) == {timedelta(days=30)}

    same, same_factory = _gateway(tmp_path, "same")
    same.release_group_editions(group)
    assert set(_expiries(same_factory).values()) == {timedelta(days=30)}
    never, never_factory = _gateway(tmp_path, "never", fixed_id_cache_days=None)
    never.release_group_editions(group)
    assert set(_expiries(never_factory).values()) == {None}
    with pytest.raises(ValueError, match="fixed-id"):
        _gateway(tmp_path, "bad", fixed_id_cache_days=0)


def test_a_cache_prune_keeps_fixed_id_lookups_for_their_own_retention(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "prune.sqlite3"))
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    rows = {
        ("musicbrainz", "recording:normalized-v7:a", 60): True,  # fixed id, within 180 days
        ("musicbrainz", "release-group-editions:v2:b", 179): True,
        ("musicbrainz", "recording:normalized-v7:c", 200): False,  # beyond 180 days
        ("musicbrainz", "recording-search:normalized-v4:d", 60): False,  # a search
        ("deezer", "recording:e", 60): False,  # another provider
        ("musicbrainz", "artist-single-release-groups:v1:f", 60): False,  # grows
        ("musicbrainz", "recording:normalized-v7:g", 10): True,  # recent
    }
    with factory() as session:
        repository = ProviderCacheRepository(session)
        for (provider, key, age), _kept in rows.items():
            repository.upsert(
                provider=provider,
                key=key,
                payload={"key": key},
                retrieved_at=_NOW - timedelta(days=age),
            )
        session.commit()

    result = CacheMaintenanceService(factory, cache_dir).prune(
        30, now=_NOW, fixed_id_retention_days=180
    )

    with factory() as session:
        remaining = {row.cache_key for row in session.scalars(select(ProviderCacheEntryModel))}
    assert remaining == {key for (_provider, key, _age), kept in rows.items() if kept}
    assert result.record_count == len(rows) - len(remaining)
    # Without the retention (or with one not longer than the cutoff) everything older goes.
    CacheMaintenanceService(factory, cache_dir).prune(30, now=_NOW, fixed_id_retention_days=20)
    with factory() as session:
        assert {row.cache_key for row in session.scalars(select(ProviderCacheEntryModel))} == {
            "recording:normalized-v7:g"
        }


def test_the_cache_prune_operation_binds_the_fixed_id_retention(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        preview = service.invoke("maintenance.cache.preview_prune", {"retention_days": 30})
        assert preview["preview"]["musicbrainz_fixed_id_retention_days"] == 180
        service.update_settings({"musicbrainz_fixed_id_cache_days": 365})
        changed = service.invoke("maintenance.cache.preview_prune", {"retention_days": 30})
        assert changed["preview_id"] != preview["preview_id"]
        with pytest.raises(ValueError, match="does not match"):
            service.invoke(
                "maintenance.cache.prune",
                {"retention_days": 30, "confirmation_id": preview["preview_id"]},
            )
        result = service.invoke(
            "maintenance.cache.prune",
            {"retention_days": 30, "confirmation_id": changed["preview_id"]},
        )
        assert result["record_count"] == 0
    finally:
        service.close()
