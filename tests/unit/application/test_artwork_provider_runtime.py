"""Production provider runtime composition tests."""

from datetime import UTC, datetime
from pathlib import Path

from beatneat.application.provider_runtime import create_artwork_discovery_service
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import _provider_artist_alias_key
from beatneat.db.models import ProviderArtistAliasModel


def test_artwork_runtime_uses_disjoint_provider_image_policies(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))

    service = create_artwork_discovery_service(
        session_factory, UserSettings(online_lookup_enabled=True)
    )

    clients = service._provider_image_clients  # type: ignore[attr-defined]
    caa_policy = clients["coverartarchive"]._url_policy  # type: ignore[attr-defined]
    apple_policy = clients["itunes"]._url_policy  # type: ignore[attr-defined]
    deezer_policy = clients["deezer"]._url_policy  # type: ignore[attr-defined]
    discogs_policy = clients["discogs"]._url_policy  # type: ignore[attr-defined]
    caa_url = "https://archive.org/download/mbid-release/front.jpg"
    apple_url = "https://is1-ssl.mzstatic.com/image/thumb/Music/front.jpg"
    discogs_url = "https://i.discogs.com/signed/rs:fit/h:600/cover.jpeg"
    deezer_url = (
        "https://cdn-images.dzcdn.net/images/cover/"
        "ff589211b2b7a102d6f6f18f159dcd05/1000x1000-000000-80-0-0.jpg"
    )

    assert caa_policy.permits(caa_url)
    assert not caa_policy.permits(apple_url)
    assert apple_policy.permits(apple_url)
    assert not apple_policy.permits(caa_url)
    assert not caa_policy.permits("https://coverartarchive.org/image/foreign.jpg")
    assert not caa_policy.permits("https://archive.org/release/cross-product.jpg")
    assert not caa_policy.permits("https://edge.coverartarchive.org/anything.jpg")
    assert not apple_policy.permits("https://is1-ssl.mzstatic.com/release/foreign.jpg")
    assert discogs_policy.permits(discogs_url)
    assert not discogs_policy.permits(apple_url)
    assert not apple_policy.permits(discogs_url)
    assert not discogs_policy.permits("https://www.discogs.com/release/3481608")
    assert deezer_policy.permits(deezer_url)
    assert not deezer_policy.permits(apple_url)
    assert not apple_policy.permits(deezer_url)
    assert {gateway.provider_name for gateway in service._catalog_gateways} >= {  # type: ignore[attr-defined]
        "Apple iTunes",
        "Deezer album",
    }


def test_artwork_runtime_wires_optional_sources_only_when_enabled(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    service = create_artwork_discovery_service(
        session_factory,
        UserSettings(
            online_lookup_enabled=True,
            fanarttv_enabled=True,
            fanarttv_credential_ref="keyring:mp3-cleaner/fanarttv",
            theaudiodb_enabled=True,
            theaudiodb_credential_ref="keyring:mp3-cleaner/theaudiodb",
            lastfm_enabled=True,
            lastfm_credential_ref="keyring:mp3-cleaner/lastfm",
            brave_image_search_enabled=True,
            brave_search_credential_ref="keyring:mp3-cleaner/brave",
        ),
    )

    assert {gateway.provider_name for gateway in service._catalog_gateways} >= {  # type: ignore[attr-defined]
        "TheAudioDB album",
        "Last.fm album",
    }
    assert {gateway.provider_name for gateway in service._fallback_catalog_gateways} == {  # type: ignore[attr-defined]
        "Brave image search (manual review)"
    }
    assert {gateway.provider_name for gateway in service._release_group_cover_gateways} >= {  # type: ignore[attr-defined]
        "Cover Art Archive album",
        "Fanart.tv album",
    }
    assert set(service._provider_image_clients) >= {  # type: ignore[attr-defined]
        "local",
        "fanarttv",
        "theaudiodb",
        "lastfm",
        "brave",
    }


def test_artwork_runtime_treats_a_musicbrainz_alias_as_the_same_act(tmp_path: Path) -> None:
    """0.7.24: a catalog album credited to the act's MusicBrainz alias is not another act's."""

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory.begin() as session:
        for alias in ("Hikaru Utada", "宇多田ヒカル"):
            session.add(
                ProviderArtistAliasModel(
                    provider="musicbrainz",
                    provider_artist_id="artist-utada",
                    normalized_alias=_provider_artist_alias_key(alias),
                    alias=alias,
                    retrieved_at=datetime(2026, 9, 30, tzinfo=UTC),
                )
            )

    service = create_artwork_discovery_service(
        session_factory, UserSettings(online_lookup_enabled=True)
    )
    aliases_match = service._artist_aliases_match  # type: ignore[attr-defined]

    assert aliases_match("宇多田ヒカル", "Hikaru Utada")
    assert aliases_match("Hikaru Utada", "宇多田ヒカル")
    assert not aliases_match("Acappella", "Gabrielle")
