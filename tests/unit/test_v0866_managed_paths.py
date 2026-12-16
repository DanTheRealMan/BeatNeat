"""Only the identity of a renamed versioned library can translate its managed files."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from beatneat import data_folders, platform_paths
from beatneat.application import folder_startup
from beatneat.platform_paths import AppPaths


@pytest.fixture
def moved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    def paths(name: str) -> AppPaths:
        p = tmp_path / name / "v0"
        return AppPaths(p, p / "cache", p / "logs", p / "inventory.sqlite3")

    legacy, current = paths("old"), paths("new")
    old, new = legacy.data_dir, current.data_dir
    new.mkdir(parents=True)
    old.parent.mkdir()
    with closing(sqlite3.connect(current.database_path)) as db:
        db.execute("CREATE TABLE inventory_records(discovered_at TEXT)")
    (new / ".beatneat-library.json").write_text(
        json.dumps(dict(schema=1, former_family="legacy", version="v0", id="a" * 32, extra=True)),
        encoding="utf-8",
    )
    monkeypatch.setattr(platform_paths, "platform_data_families", lambda: (legacy, current))
    monkeypatch.setattr(platform_paths, "_ADMITTED_PATHS", None)
    monkeypatch.setattr(platform_paths, "_BLOCKED_OLD_NAME", False)
    monkeypatch.setattr(platform_paths, "_MOVED_ROOTS", None)
    monkeypatch.setattr(platform_paths, "_EMPTY_LEGACY", False, raising=False)
    return old, new


def test_a_diagnostic_reader_leaves_a_missing_blocker_alone(moved: tuple[Path, Path]) -> None:
    old, new = moved
    with data_folders.library_reader(old, new, create=False):
        assert not old.exists()
    assert not old.exists()


def test_reader_repairs_only_the_missing_blocker(moved: tuple[Path, Path]) -> None:
    old, new = moved
    before = (new / "inventory.sqlite3").read_bytes()
    with data_folders.library_reader(old, new):
        assert old.is_file() and str(new) in old.read_text(encoding="utf-8")
        assert "Do not delete this file" in old.read_text(encoding="utf-8")
        assert folder_startup.prepare_folder(["automation", "api"]) == (True, None)
        assert not data_folders.choice_file(old, new).exists()
        assert platform_paths.managed_path(old / "reports/a.json") == new / "reports/a.json"
        assert platform_paths.managed_path(old / "../escape") == old / "../escape"
        assert platform_paths.managed_path(old.parent / "v01/a") == old.parent / "v01/a"
    old.write_text("someone else's file", encoding="utf-8")
    with data_folders.library_reader(old, new):
        assert old.read_text(encoding="utf-8") == "someone else's file"
    assert (new / "inventory.sqlite3").read_bytes() == before


@pytest.mark.parametrize(
    "change",
    ["absent", "invalid", "wrong-version", "wrong-family", "no-db", "bad-id", "wrong-type"],
)
def test_no_blocker_or_translation_without_move_proof(
    moved: tuple[Path, Path], change: str
) -> None:
    old, new = moved
    marker = new / ".beatneat-library.json"
    info = json.loads(marker.read_bytes())
    if change == "absent":
        marker.unlink()
    elif change == "invalid":
        marker.write_bytes(b"\xff")
    elif change == "no-db":
        (new / "inventory.sqlite3").unlink()
    else:
        info.update(
            {
                "wrong-version": {"version": "v1"},
                "wrong-family": {"former_family": "current"},
                "bad-id": {"id": "../../outside"},
                "wrong-type": {"schema": True},
            }[change]
        )
        marker.write_text(json.dumps(info), encoding="utf-8")
    with data_folders.library_reader(old, new):
        assert folder_startup.prepare_folder(["automation", "mcp"]) == (True, None)
        assert not old.exists()
        assert not data_folders.choice_file(old, new).exists()
        assert platform_paths.managed_path(old / "backups/a") == old / "backups/a"


def test_a_recreated_legacy_directory_is_never_replaced(moved: tuple[Path, Path]) -> None:
    old, new = moved
    old.mkdir()
    with data_folders.library_reader(old, new):
        assert old.is_dir()
        assert platform_paths.managed_path(old / "a") == old / "a"


@pytest.mark.parametrize("answer", ["automatic", "remembered"])
def test_only_a_proven_empty_library_allows_a_moved_library_to_read_its_own_backups(
    moved: tuple[Path, Path], answer: str
) -> None:
    from beatneat.db import sqlite_library

    old, new = moved
    old.mkdir()
    with closing(sqlite_library.connect(old / "inventory.sqlite3")) as db:
        db.execute("CREATE TABLE inventory_records(discovered_at TEXT)")
    with closing(sqlite_library.connect(new / "inventory.sqlite3")) as db, db:
        db.execute("INSERT INTO inventory_records VALUES ('2026-12-01')")
    if answer == "remembered":
        data_folders.remember_data_folder(old, new, new)
    (old / "copy").write_bytes(b"wrong")
    (new / "copy").write_bytes(b"correct")
    with data_folders.library_reader(old, new):
        assert folder_startup.prepare_folder(["automation", "api"]) == (True, None)
        assert platform_paths.managed_path(old / "copy").read_bytes() == b"correct"
        assert (old / "copy").read_bytes() == b"wrong"
    if answer == "automatic":
        data_folders.remember_data_folder(old, new, new)
    with closing(sqlite_library.connect(old / "inventory.sqlite3")) as db, db:
        db.execute("INSERT INTO inventory_records VALUES ('2026-12-03')")
    with data_folders.library_reader(old, new):
        assert folder_startup.prepare_folder(["automation", "api"]) == (True, None)
        assert platform_paths.managed_path(old / "copy") == old / "copy"


def test_settings_use_the_current_paths_but_keep_the_stored_values(
    moved: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from beatneat.config import UserSettings
    from beatneat.db import settings_repository as repo
    from beatneat.db.models import AppSettingModel

    old, new = moved
    with data_folders.library_reader(old, new):
        assert folder_startup.prepare_folder(["automation", "api"]) == (True, None)
        monkeypatch.setattr(repo, "_apply_process_settings", lambda _: None)
        monkeypatch.setattr(repo, "_remember_screen_choices", lambda *_: None)
        engine = create_engine("sqlite://")
        try:
            AppSettingModel.metadata.create_all(engine, tables=[AppSettingModel.__table__])
            with Session(engine) as session:
                preferences = repo.UserSettingsRepository(session)
                settings = UserSettings(
                    plugin_folder=str(old / "plugins"), backup_directory=str(old / "recovery")
                )
                preferences.save(settings)
                active = preferences.read()
                assert active.plugin_folder == str(new / "plugins")
                assert active.backup_directory == str(new / "recovery")
                preferences.save(active)
                stored = session.get(AppSettingModel, repo.USER_SETTINGS_KEY)
                assert stored is not None
                raw = json.loads(stored.value)
                assert raw["plugin_folder"] == settings.plugin_folder
                assert raw["backup_directory"] == settings.backup_directory
                outside = str(old.parent / "external")
                preferences.save(active.model_copy(update={"plugin_folder": outside}))
                assert json.loads(stored.value)["plugin_folder"] == outside
        finally:
            engine.dispose()
