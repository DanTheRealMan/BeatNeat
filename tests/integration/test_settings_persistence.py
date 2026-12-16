"""Validated, durable user-settings behavior."""

from pathlib import Path

import pytest

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import AppSettingModel
from beatneat.db.settings_repository import (
    PlexVerificationRepository,
    UserSettingsRepository,
    plex_configuration_digest,
)


def test_user_settings_round_trip_all_operational_sections(tmp_path: Path) -> None:
    """Library, providers, naming, artwork, safety, and UI choices survive restart."""
    database_path = tmp_path / "inventory.sqlite3"
    session_factory = create_session_factory(create_database(database_path))
    expected = UserSettings(
        default_recursive=False,
        scan_batch_size=250,
        duration_display="minutes_seconds",
        fingerprint_executable=r"C:\Tools\fpcalc.exe",
        automatic_fingerprinting=True,
        full_auto_processing_enabled=True,
        confirm_full_auto_processing=False,
        acoustid_enabled=True,
        acoustid_credential_ref="keyring:mp3-cleaner/acoustid",
        musicbrainz_enabled=True,
        online_lookup_enabled=True,
        provider_requests_per_second=1.0,
        cache_ttl_days=45,
        original_album_policy="earliest_album",
        featured_artist_join_style="ft.",
        path_update_mode="keep_current",
        naming_template="{album_artist}/{album}/{disc_track} - {title}.mp3",
        include_disc_when_single=False,
        artwork_max_dimension=3000,
        embed_artwork=True,
        confirm_artwork_replacement=True,
        apply_changes_immediately=True,
        backup_directory=str(tmp_path / "Backups"),
        backup_retention_days=90,
        recovery_limit_mode="disk_space",
        recovery_max_file_count=25_000,
        recovery_max_bytes=250 * 1024**3,
        recovery_min_free_percent=7,
        theme="midnight",
        font_size="large",
        reduced_motion=True,
        diagnostics_enabled=True,
    )
    with session_factory() as session:
        UserSettingsRepository(session).save(expected)
        session.commit()

    with session_factory() as session:
        actual = UserSettingsRepository(session).load()

    assert actual == expected


def test_user_settings_default_to_private_offline_identification() -> None:
    """Online provider queries require an explicit user choice."""
    settings = UserSettings()

    assert not settings.online_lookup_enabled
    assert not settings.acoustid_enabled
    assert settings.fingerprint_executable == "fpcalc"
    assert settings.path_update_mode == "standardized"
    assert settings.naming_template == "{album_artist}/{album}/{disc_track} - {title}.mp3"
    assert settings.include_disc_when_single
    assert settings.duration_display == "seconds"
    assert settings.font_size == "medium"
    assert not settings.confirm_artwork_replacement
    assert not settings.apply_changes_immediately
    assert not settings.full_auto_processing_enabled
    assert settings.confirm_full_auto_processing
    assert settings.recovery_limit_mode == "both"
    assert settings.recovery_max_file_count == 3_000
    assert settings.recovery_max_bytes == 5 * 1024**3
    assert settings.recovery_min_free_percent == 5


def test_user_settings_reject_plaintext_provider_credentials() -> None:
    """Settings never accept an API key value in the persisted document."""
    with pytest.raises(ValueError, match="keyring"):
        UserSettings(acoustid_credential_ref="plaintext-secret")


def test_user_settings_validate_worker_safe_numeric_limits() -> None:
    with pytest.raises(ValueError):
        UserSettings(scan_batch_size=0)
    with pytest.raises(ValueError):
        UserSettings(provider_requests_per_second=0.0)
    with pytest.raises(ValueError):
        UserSettings(provider_requests_per_second=3.1)


def test_plex_live_verification_digest_survives_restart_without_configuration_values(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    signature = (
        "http://192.0.2.10:32400",
        "keyring:mp3-cleaner/plex",
        "1",
        r"M:\Music",
        "/share/Music",
    )
    digest = plex_configuration_digest(signature)

    with session_factory.begin() as session:
        PlexVerificationRepository(session).save_digest(digest)

    with session_factory() as session:
        assert PlexVerificationRepository(session).load_digest() == digest
        model = session.get(AppSettingModel, "plex-verification-v1")

    assert model is not None
    assert "192.0.2.10" not in model.value
    assert r"M:\Music" not in model.value


def test_plex_live_verification_digest_can_be_invalidated(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    digest = "a" * 64
    with session_factory.begin() as session:
        repository = PlexVerificationRepository(session)
        repository.save_digest(digest)
        repository.clear()

    with session_factory() as session:
        assert PlexVerificationRepository(session).load_digest() is None
