"""0.9.10: a setting changes only when a person changes it, for every client.

A confirmed import is worth nothing once the saved settings are different from the preview, an
import takes effect at once as settings.update does, a rescan of changed files follows the scan
settings, and whatever the settings accept can be exported. Synthetic databases only.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

from beatneat.application import scan_service
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.scan_service import ScanService
from beatneat.application.settings_profile import (
    _MAXIMUM_PROFILE_BYTES,
    _PORTABLE_FIELDS,
    SettingsProfileService,
)
from beatneat.application.stale_inventory import (
    recheck_unreachable_reads,
    refresh_stale_inventory,
)
from beatneat.automation.lanes import LanePolicy
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.scope import OperationScope


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    yield AutomationService(
        paths=AppPaths(tmp_path, tmp_path / "cache", tmp_path / "logs", tmp_path / "inventory"),
        engine=engine,
        session_factory=create_session_factory(engine),
    )
    engine.dispose()


def _saved(service: AutomationService) -> UserSettings:
    with service.session_factory() as session:
        return UserSettingsRepository(session).read()


# ---- a confirmation is bound to the settings it was given for -------------------------------


@pytest.mark.parametrize(
    "meanwhile",
    [
        {"full_auto_processing_enabled": False, "playlist_files_follow_changes": True},
        # A choice of this computer only, which no profile holds.
        {"duplicate_copies_location_priority": ["X:\\Audio", "*"]},
    ],
    ids=["in the profile", "this computer's"],
)
def test_an_import_is_refused_once_the_saved_settings_changed(
    service: AutomationService, tmp_path: Path, meanwhile: dict[str, object]
) -> None:
    service.update_settings({"full_auto_processing_enabled": True})
    profile = tmp_path / "profile.json"
    SettingsProfileService().export(
        _saved(service).model_copy(update={"default_recursive": False}), profile
    )
    preview = service.preview_settings_import(profile)
    assert [change["field"] for change in preview["preview"]["changes"]] == ["default_recursive"]
    service.update_settings(meanwhile)

    with pytest.raises(ValueError) as refused:
        service.apply_settings_import(profile, confirmation_id=preview["confirmation_id"])

    assert str(refused.value) == "The settings changed since this preview. Look at it again."
    saved = _saved(service)
    assert {name: getattr(saved, name) for name in meanwhile} == meanwhile
    assert saved.default_recursive is True
    # A new look shows what the import would undo, and its confirmation is good.
    again = service.preview_settings_import(profile)
    service.apply_settings_import(profile, confirmation_id=again["confirmation_id"])
    assert _saved(service).default_recursive is False


def test_an_import_of_a_file_that_changed_is_still_refused(
    service: AutomationService, tmp_path: Path
) -> None:
    profile = tmp_path / "profile.json"
    profiles = SettingsProfileService()
    profiles.export(UserSettings(default_recursive=False), profile)
    preview = service.preview_settings_import(profile)
    profiles.export(UserSettings(theme="light"), profile, replace_existing=True)

    with pytest.raises(ValueError, match="Look at it again"):
        service.apply_settings_import(profile, confirmation_id=preview["confirmation_id"])
    assert _saved(service) == UserSettings()


# ---- an import takes effect at once ----------------------------------------------------------


class _Woken:
    def __init__(self) -> None:
        self.count = 0

    def wake(self) -> None:
        self.count += 1


def _import(service: AutomationService, settings: UserSettings, folder: Path, way: str) -> None:
    if way == "file":
        profile = folder / "profile.json"
        SettingsProfileService().export(settings, profile)
        preview = service.preview_settings_import(profile)
        service.apply_settings_import(profile, confirmation_id=preview["confirmation_id"])
        return
    from beatneat.application.named_settings_profiles import NamedSettingsProfiles

    NamedSettingsProfiles(service.session_factory).save("Mine", settings)
    preview = service.preview_named_settings_profile("Mine")
    service.load_named_settings_profile("Mine", confirmation_id=preview["confirmation_id"])


@pytest.mark.parametrize("way", ["file", "named"])
def test_an_import_takes_effect_at_once_as_an_update_does(
    service: AutomationService, tmp_path: Path, way: str
) -> None:
    lanes = LanePolicy(
        load=lambda: _saved(service).research_lane_concurrent,
        load_skip=lambda: _saved(service).research_lane_conflict == "skip_conflicting",
        clock=lambda: 0.0,
    )
    service.activity.lanes = lanes
    lanes.refresh(force=True)
    service.update_scheduler = releases = _Woken()  # type: ignore[assignment]
    service.sqlite_monitor = sqlite = _Woken()  # type: ignore[assignment]
    assert (lanes.concurrent, lanes.skip_conflicting) == (True, True)

    _import(
        service,
        UserSettings(
            research_lane_concurrent=False,
            research_lane_conflict="refuse",
            update_check_schedule="weekly",
        ),
        tmp_path,
        way,
    )

    assert (lanes.concurrent, lanes.skip_conflicting) == (False, False)
    assert (releases.count, sqlite.count) == (1, 1)


# ---- a rescan of changed files follows the scan settings -------------------------------------

_SCAN_SETTINGS = {
    "zero_length_audio_report": "on_audit",
    "cover_facts_at_scan": "record",
    "playlist_files_follow_changes": False,
}


@pytest.fixture
def scans(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, int, int]]:
    seen: list[tuple[int, int, int]] = []
    original = ScanService.scan

    def scan(self: ScanService, *args: Any, **values: Any) -> Any:
        result = original(self, *args, **values)
        seen.append((result.files_seen, result.zero_length_recorded, result.cover_facts_recorded))
        return result

    monkeypatch.setattr(ScanService, "scan", scan)
    return seen


def _library(service: AutomationService, folder: Path) -> tuple[list[Path], list[Any]]:
    empty, song = folder / "empty.mp3", folder / "song.mp3"
    empty.write_bytes(b"")
    song.write_bytes((b"\xff\xfb\x90\x00" + bytes(413)) * 40)
    paths = [empty, song]
    service.update_settings(_SCAN_SETTINGS)
    ScanService.for_settings(
        service.session_factory, _saved(service), inspector=scan_service.inspect_media
    ).scan(OperationScope(roots=(), selected_files=tuple(paths)))
    with service.session_factory() as session:
        repository = InventoryRepository(session)
        return paths, [repository.get_by_path(path) for path in paths]


def _change(paths: list[Path]) -> None:
    for number, path in enumerate(paths):
        os.utime(path, ns=(10**18 + number, 10**18 + number))


def test_a_rescan_of_changed_files_follows_the_scan_settings(
    service: AutomationService, tmp_path: Path, scans: list[tuple[int, int, int]]
) -> None:
    paths, records = _library(service, tmp_path)
    _change(paths)

    refresh = refresh_stale_inventory(service.session_factory, records)

    assert refresh.rescanned == tuple(paths)
    assert scans[1] == scans[0] == (2, 0, 2)


def test_a_rescan_after_an_outage_follows_the_scan_settings(
    service: AutomationService, tmp_path: Path, scans: list[tuple[int, int, int]]
) -> None:
    paths, _records = _library(service, tmp_path)
    _change(paths)
    with service.session_factory.begin() as session:
        for row in session.scalars(select(InventoryRecordModel)):
            row.status = "error"
            row.error_message = "[WinError 1231] The network location cannot be reached"
    with service.session_factory() as session:
        repository = InventoryRepository(session)
        records = [record for path in paths if (record := repository.get_by_path(path))]

    recheck = recheck_unreachable_reads(service.session_factory, records)

    assert recheck.rescanned == tuple(paths)
    assert scans[1] == scans[0]


class _Never:
    def is_cancelled(self) -> bool:
        return False


def test_a_rescan_before_research_follows_the_scan_settings(
    service: AutomationService, tmp_path: Path, scans: list[tuple[int, int, int]]
) -> None:
    paths, _records = _library(service, tmp_path)
    _change(paths)
    processing = LibraryProcessingService(
        session_factory=service.session_factory,
        fingerprint=SimpleNamespace(  # type: ignore[arg-type]
            fingerprint_file=lambda _path: SimpleNamespace(fingerprint_state="failed")
        ),
        identification_factory=lambda: pytest.fail("no identification expected"),
        deep_research_factory=lambda: pytest.fail("no Deep Research expected"),
    )

    result = processing.process(paths, _Never())

    assert result.stale_inventory_rescanned == 2
    assert scans[1] == scans[0]


# ---- whatever the settings accept can be exported --------------------------------------------


def test_the_longest_lists_the_settings_accept_can_be_exported(
    service: AutomationService, tmp_path: Path
) -> None:
    folders = [f"Shelf {number:02d} " + "w" * 240 for number in range(64)]
    service.update_settings(
        {
            "fingerprint_skip_folders": folders,
            "duplicate_copies_analysis_skip_folders": folders,
            "genre_merges": [
                f"{'a' * 90} {number:03d}={'b' * 90} {number:03d}" for number in range(500)
            ],
        }
    )
    profile = tmp_path / "profile.json"

    exported = service.export_settings_profile(profile)

    assert exported["byte_count"] > 65_536
    assert SettingsProfileService().preview_import(profile, UserSettings()).settings == (
        _saved(service)
    )
    service.save_named_settings_profile("Long lists")
    preview = service.preview_named_settings_profile("Long lists")
    service.load_named_settings_profile("Long lists", confirmation_id=preview["confirmation_id"])


def _longest(field: str) -> object | None:
    """The longest list the settings accept for ``field``, each entry of its longest kind."""

    info = UserSettings.model_fields[field]
    limits = [
        limit for item in info.metadata if isinstance(limit := getattr(item, "max_length", 0), int)
    ]
    if "list[str]" not in str(info.annotation) or not limits:
        return None
    for length in (260, 200, 100, 80, 64):
        for shape in ("{}", "{}=Wide", "X:/{}=Y:/{}"):
            entries = []
            for number in range(max(limits)):
                name = f"{number:03d}".ljust(length, "\U00010348")
                entries.append(shape.replace("{}", name))
            try:
                return getattr(UserSettings(**{field: entries}), field)  # type: ignore[arg-type]
            except ValueError:
                continue
    return None


def test_every_list_at_its_longest_fits_in_one_profile(tmp_path: Path) -> None:
    lists = {
        field: longest for field in _PORTABLE_FIELDS if (longest := _longest(field)) is not None
    }
    assert {"fingerprint_skip_folders", "duplicate_copies_analysis_skip_folders"} <= lists.keys()
    settings = UserSettings(**lists)  # type: ignore[arg-type]

    exported = SettingsProfileService().export(settings, tmp_path / "profile.json")

    assert exported.byte_count < _MAXIMUM_PROFILE_BYTES / 2
