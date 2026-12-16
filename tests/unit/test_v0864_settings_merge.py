"""0.8.64: settings saves apply only what changed, onto the document committed now.

``merge_settings`` takes the fields a window changed from the copy it last read or saved and
applies them to the committed document; ``UserSettingsRepository.save_changes`` does it inside
the save's own write transaction, and the automation server's ``settings.update`` reads the
document it changes inside its write transaction too, so two saves at once cannot drop each
other's setting. Synthetic temporary databases only.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import settings_profile
from beatneat.application.named_settings_profiles import NamedSettingsProfiles
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db import settings_repository
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import (
    UserSettingsRepository,
    apply_changed_process_settings,
    merge_settings,
)

BASE = UserSettings()


def test_only_the_fields_the_window_changed_are_applied_to_the_committed_document() -> None:
    committed = BASE.model_copy(update={"scan_batch_size": 777, "theme": "midnight"})
    edited = BASE.model_copy(update={"theme": "light", "scan_hidden_folders": True})

    merge = merge_settings(BASE, edited, committed)

    assert merge.settings == BASE.model_copy(
        update={"scan_batch_size": 777, "theme": "light", "scan_hidden_folders": True}
    )
    assert merge.changed == ("scan_hidden_folders", "theme")
    # Saved elsewhere since the base and changed here too: the window's value wins.
    assert merge.replaced == ("theme",)
    # Saved elsewhere and not changed here: kept.
    assert merge.kept == ("scan_batch_size",)


def test_the_same_value_saved_on_both_sides_is_no_conflict() -> None:
    both = BASE.model_copy(update={"theme": "light"})

    merge = merge_settings(BASE, both, both)

    assert merge.settings == both
    assert merge.changed == ("theme",)
    assert merge.replaced == ()
    assert merge.kept == ()


def test_save_changes_keeps_a_setting_committed_since_the_base(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory.begin() as session:
        UserSettingsRepository(session).save(BASE.model_copy(update={"scan_batch_size": 777}))

    with factory.begin() as session:
        merge = UserSettingsRepository(session).save_changes(
            BASE, BASE.model_copy(update={"theme": "light"})
        )

    assert merge.kept == ("scan_batch_size",)
    with factory() as session:
        saved = UserSettingsRepository(session).read()
    assert saved.scan_batch_size == 777
    assert saved.theme == "light"


def test_save_changes_without_a_base_saves_every_field_that_differs(tmp_path: Path) -> None:
    """A window given settings it did not read from the database (``base=None``) owns them all:
    its first save writes every field that differs from the committed document."""

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory.begin() as session:
        UserSettingsRepository(session).save(BASE.model_copy(update={"scan_batch_size": 777}))
    edited = BASE.model_copy(update={"theme": "light"})

    with factory.begin() as session:
        merge = UserSettingsRepository(session).save_changes(None, edited)

    assert merge.settings == edited
    assert merge.changed == ("scan_batch_size", "theme")


def test_read_does_not_apply_process_settings_and_load_still_does(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    applied: list[UserSettings] = []
    monkeypatch.setattr(settings_repository, "_apply_process_settings", applied.append)

    with factory() as session:
        read = UserSettingsRepository(session).read()
        assert applied == []
        loaded = UserSettingsRepository(session).load()

    assert read == loaded
    assert applied == [loaded]


def test_process_settings_are_applied_again_only_when_one_of_them_changed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    applied: list[UserSettings] = []
    monkeypatch.setattr(settings_repository, "_apply_process_settings", applied.append)

    apply_changed_process_settings(BASE, BASE.model_copy(update={"theme": "light"}))
    assert applied == []
    compressed_off = BASE.model_copy(update={"database_compression": "off"})
    apply_changed_process_settings(BASE, compressed_off)
    workers = BASE.model_copy(update={"worker_processes": 4})
    apply_changed_process_settings(BASE, workers)

    assert applied == [compressed_off, workers]


def test_two_settings_updates_at_once_keep_both_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The browser and an agent save different settings at the same moment. Each reads the
    committed document inside its write transaction, so the second waits for the first and
    applies its change onto it (before 0.8.64 the read came before the write lock: the first
    save could put back the setting the second had just saved)."""

    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    service = AutomationService(
        paths=AppPaths(tmp_path, tmp_path / "cache", tmp_path / "logs", database),
        engine=engine,
        session_factory=create_session_factory(engine),
    )
    original = UserSettingsRepository.load
    reads = 0
    second_error: list[BaseException] = []

    def second_update() -> None:
        try:
            service.update_settings({"scan_batch_size": 777})
        except BaseException as error:  # reported by the main thread
            second_error.append(error)

    second = threading.Thread(target=second_update)

    def load_then_let_the_second_update_run(repository: UserSettingsRepository) -> UserSettings:
        nonlocal reads
        reads += 1
        settings = original(repository)
        if reads == 1:
            # The first update has read the document; the second runs now (it waits for the
            # first's write lock, if the first holds it, at most this long).
            second.start()
            second.join(timeout=1.0)
        return settings

    monkeypatch.setattr(UserSettingsRepository, "load", load_then_let_the_second_update_run)
    service.update_settings({"theme": "light"})
    second.join(timeout=30)

    assert not second.is_alive()
    assert second_error == []
    with create_session_factory(engine)() as session:
        saved = UserSettingsRepository(session).read()
    assert saved.theme == "light"
    assert saved.scan_batch_size == 777
    engine.dispose()


def test_a_settings_import_keeps_a_change_saved_at_the_same_moment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """settings.import.apply reads the settings it applies the profile to inside its write
    transaction too: a change an agent saves meanwhile is applied after it, not undone by it."""

    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    service = AutomationService(
        paths=AppPaths(tmp_path, tmp_path / "cache", tmp_path / "logs", database),
        engine=engine,
        session_factory=create_session_factory(engine),
    )
    service.update_settings({"theme": "light"})
    profile = tmp_path / "profile.json"
    service.export_settings_profile(profile)
    service.update_settings({"theme": "midnight"})
    preview = service.preview_settings_import(profile)
    original = UserSettingsRepository.load
    reads = 0
    second_error: list[BaseException] = []

    def second_update() -> None:
        try:
            service.update_settings({"scan_batch_size": 777})
        except BaseException as error:  # reported by the main thread
            second_error.append(error)

    second = threading.Thread(target=second_update)

    def load_then_let_the_second_update_run(repository: UserSettingsRepository) -> UserSettings:
        nonlocal reads
        reads += 1
        settings = original(repository)
        if reads == 1:
            second.start()
            second.join(timeout=1.0)
        return settings

    monkeypatch.setattr(UserSettingsRepository, "load", load_then_let_the_second_update_run)
    service.apply_settings_import(profile, confirmation_id=str(preview["confirmation_id"]))
    second.join(timeout=30)

    assert not second.is_alive()
    assert second_error == []
    with create_session_factory(engine)() as session:
        saved = UserSettingsRepository(session).read()
    assert saved.theme == "light"
    assert saved.scan_batch_size == 777
    engine.dispose()


def test_loading_a_named_profile_keeps_a_change_saved_while_it_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T1019: settings.profile.named.load reads the settings it changes inside its write
    transaction, so a machine-local setting another client saves meanwhile is kept."""

    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    factory = create_session_factory(engine)
    profiles = NamedSettingsProfiles(factory)
    profiles.save("Light", UserSettings(theme="light"))
    confirmation = profiles.preview_load("Light").confirmation_id
    real_preview = NamedSettingsProfiles._preview
    previewed = threading.Event()
    release = threading.Event()

    def preview(*args: Any, **kwargs: Any) -> Any:  # _preview is a staticmethod
        found = real_preview(*args, **kwargs)
        if threading.current_thread().name == "profile-load":
            previewed.set()
            release.wait(30)
        return found

    monkeypatch.setattr(NamedSettingsProfiles, "_preview", staticmethod(preview))
    errors: list[BaseException] = []

    def load() -> None:
        try:
            profiles.load("Light", confirmation)
        except BaseException as error:  # reported by the main thread
            errors.append(error)

    def other_client() -> None:
        try:
            with factory.begin() as session:
                repository = UserSettingsRepository(session)
                repository.lock_for_update()
                current = repository.read()
                repository.save(current.model_copy(update={"fingerprint_executable": "fp-x"}))
        except BaseException as error:  # reported by the main thread
            errors.append(error)

    loader = threading.Thread(target=load, name="profile-load")
    other = threading.Thread(target=other_client)
    loader.start()
    try:
        assert previewed.wait(30), errors
        other.start()
        other.join(timeout=1.0)  # it waits for the load's write lock, if the load holds it
    finally:
        release.set()
        loader.join(30)
        if other.is_alive() or other.ident is not None:
            other.join(30)

    assert errors == []
    with factory() as session:
        saved = UserSettingsRepository(session).read()
    engine.dispose()
    assert saved.theme == "light"
    assert saved.fingerprint_executable == "fp-x"


def test_a_settings_import_reads_its_profile_file_before_taking_the_write_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T1019: the profile file (perhaps on a slow share) is read and parsed before the import's
    write transaction, so no other writer waits for the file."""

    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    service = AutomationService(
        paths=AppPaths(tmp_path, tmp_path / "cache", tmp_path / "logs", database),
        engine=engine,
        session_factory=create_session_factory(engine),
    )
    service.update_settings({"theme": "light"})
    profile = tmp_path / "profile.json"
    service.export_settings_profile(profile)
    service.update_settings({"theme": "midnight"})
    preview = service.preview_settings_import(profile)
    original = settings_profile._unique_object
    locked_while_parsing: list[bool] = []

    def parse_and_check_the_lock(pairs: list[tuple[str, object]]) -> dict[str, object]:
        probe = sqlite3.connect(database, timeout=0)
        try:
            probe.execute("BEGIN IMMEDIATE")
            probe.rollback()
            locked_while_parsing.append(False)
        except sqlite3.OperationalError:
            locked_while_parsing.append(True)
        finally:
            probe.close()
        return original(pairs)

    monkeypatch.setattr(settings_profile, "_unique_object", parse_and_check_the_lock)
    service.apply_settings_import(profile, confirmation_id=str(preview["confirmation_id"]))

    assert locked_while_parsing and not any(locked_while_parsing)
    with create_session_factory(engine)() as session:
        assert UserSettingsRepository(session).read().theme == "light"
    engine.dispose()
