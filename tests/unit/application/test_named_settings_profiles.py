"""Named snapshots retain portable settings and compare machine-local values to defaults."""

from pathlib import Path

import pytest

from beatneat.application.named_settings_profiles import NamedSettingsProfiles
from beatneat.application.settings_profile import SettingsProfileError
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository


def test_named_profile_preserves_local_values_and_refuses_a_stale_load(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "profiles.sqlite3"))
    profiles = NamedSettingsProfiles(factory)
    snapshot = UserSettings(theme="light", default_library_location=r"M:\Example\First")
    profile = profiles.save("My library", snapshot)
    assert profiles.active() is None

    current = UserSettings(default_library_location=r"N:\Example\Second")
    with factory.begin() as session:
        UserSettingsRepository(session).save(current)
    preview = profiles.preview_load("my library")
    assert preview.profile == profile
    assert preview.settings.theme == "light"
    assert preview.settings.default_library_location == current.default_library_location
    assert profiles.active() is None

    updated = current.model_copy(update={"backup_retention_days": 45})
    with factory.begin() as session:
        UserSettingsRepository(session).save(updated)
    with pytest.raises(SettingsProfileError, match="Preview"):
        profiles.load("My library", preview.confirmation_id)
    assert profiles.active() is None

    fresh = profiles.preview_load("My library")
    profiles.load("My library", fresh.confirmation_id)
    assert profiles.active() == profile
    assert "default_library_location" in profiles.drift()
    with factory() as session:
        assert UserSettingsRepository(session).load() == fresh.settings


def test_named_profiles_reject_equivalent_names_and_controls(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "profiles.sqlite3"))
    profiles = NamedSettingsProfiles(factory)
    first = profiles.save("Sample settings")
    with pytest.raises(SettingsProfileError, match="already exists"):
        profiles.save("  SAMPLE settings  ")
    with pytest.raises(SettingsProfileError, match="name"):
        profiles.save("Invalid\nname")
    assert profiles.list() == (first,)


def test_a_new_baseline_invalidates_an_old_preview_even_with_equal_settings(tmp_path: Path) -> None:
    profiles = NamedSettingsProfiles(
        create_session_factory(create_database(tmp_path / "profiles.sqlite3"))
    )
    profiles.save("First")
    profiles.save("Second")
    old = profiles.preview_load("First")
    second = profiles.preview_load("Second")
    assert not old.changes and not second.changes
    profiles.load("Second", second.confirmation_id)
    with pytest.raises(SettingsProfileError, match="Preview"):
        profiles.load("First", old.confirmation_id)
    assert profiles.report().active.name == "Second"


def test_named_profile_preserves_the_saved_choice_but_cannot_enable_lastfm(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "profiles.sqlite3"))
    profiles = NamedSettingsProfiles(factory)
    profiles.save("Covers", UserSettings(lastfm_enabled=True, tag_names_allow_overwrite=True))
    preview = profiles.preview_load("Covers")
    assert "Last.fm covers were left off" in preview.warnings[0]
    loaded = profiles.load("Covers", preview.confirmation_id)
    assert loaded.warnings == preview.warnings
    with factory() as session:
        active = UserSettingsRepository(session).load()
    assert active.tag_names_allow_overwrite
    assert not active.lastfm_enabled
    assert "lastfm_enabled" in profiles.report().changed_from_profile
    assert "lastfm_enabled" in profiles.drift()
    already_on = active.model_copy(update={"lastfm_enabled": True})
    unchanged = profiles.preview_load("Covers", current=already_on)
    assert unchanged.settings.lastfm_enabled and not unchanged.warnings
