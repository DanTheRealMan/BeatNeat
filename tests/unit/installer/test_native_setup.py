"""Native upgrade checks use only invented programs, settings and database files."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest

from beatneat.installer import native_backup
from beatneat.platform_paths import AppPaths, DataFolderStartupError


def _installed(tmp_path: Path) -> Path:
    root = tmp_path / "BeatNeat"
    root.mkdir()
    (root / "BeatNeat Desktop.exe").write_bytes(b"synthetic")
    old = tmp_path / "old"
    held = tmp_path / ("old.previous-" + "a" * 32)
    held.mkdir()
    old_exe = held / "MP3 Cleaner.exe"
    old_exe.write_bytes(b"synthetic previous")
    record = {
        "Version": 1,
        "Scope": "User",
        "Nonce": "a" * 32,
        "Old": str(old),
        "New": str(root),
        "SignIn": True,
        "Files": {old_exe.name: hashlib.sha256(old_exe.read_bytes()).hexdigest()},
    }
    (root / ".beatneat-previous.json").write_text(json.dumps(record), encoding="utf-8")
    return root


def _library(tmp_path: Path, revision: str) -> AppPaths:
    paths = AppPaths.from_base(tmp_path / "library")
    paths.data_dir.mkdir(parents=True)
    with closing(sqlite3.connect(paths.database_path)) as db:
        db.execute("CREATE TABLE alembic_version(version_num TEXT)")
        db.execute("INSERT INTO alembic_version VALUES (?)", (revision,))
        db.commit()
    return paths


def test_no_backup_for_current_revision_or_new_database(tmp_path: Path) -> None:
    root = _installed(tmp_path)
    paths = _library(tmp_path, native_backup.packaged_revision())
    assert native_backup.prepare_backup(root, paths, [], ask=pytest.fail)
    assert native_backup.prepare_backup(root, paths, ["automation", "api"], ask=pytest.fail)
    assert not list(paths.data_dir.glob("inventory-before-upgrade-*"))
    (root / ".beatneat-previous.json").write_text("stale", encoding="utf-8")
    assert native_backup.prepare_backup(root, paths, [], ask=pytest.fail)
    fresh = AppPaths.from_base(tmp_path / "new")
    assert native_backup.prepare_backup(root, fresh, [], ask=pytest.fail)
    assert not fresh.data_dir.exists()


def test_pending_upgrade_offers_a_verified_backup_before_changing_schema(tmp_path: Path) -> None:
    root = _installed(tmp_path)
    paths = _library(tmp_path, "0175_unreadable_outcome_index")
    with pytest.raises(DataFolderStartupError, match="desktop"):
        native_backup.prepare_backup(root, paths, ["automation", "api"], ask=pytest.fail)
    for args in (["doctor"], ["database-backup"], ["plugin", "sandbox", "remove", "--uninstall"]):
        assert native_backup.prepare_backup(root, paths, args, ask=pytest.fail)
    assert not native_backup.prepare_backup(root, paths, [], ask=lambda _: "cancel")
    assert native_backup.prepare_backup(root, paths, [], ask=lambda _: "skip")
    assert not list(paths.data_dir.glob("inventory-before-upgrade-*"))
    assert native_backup.prepare_backup(root, paths, [], ask=lambda _: "backup")
    (backup,) = paths.data_dir.glob("inventory-before-upgrade-*.sqlite3")
    with closing(sqlite3.connect(backup)) as saved:
        assert saved.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert saved.execute("SELECT * FROM alembic_version").fetchall() == [
            ("0175_unreadable_outcome_index",)
        ]
    (receipt,) = (paths.data_dir / "database-backup-receipts").glob("backup-*.json")
    recorded = json.loads(receipt.read_text(encoding="utf-8"))
    assert recorded["size_bytes"] == backup.stat().st_size
    assert recorded["schema_revision"] == "0175_unreadable_outcome_index"


def test_backup_failure_stops_upgrade_and_preserves_every_existing_file(tmp_path: Path) -> None:
    root = _installed(tmp_path)
    paths = _library(tmp_path, "0175_unreadable_outcome_index")
    before = paths.database_path.read_bytes()

    def collision(path: Path) -> str:
        path.write_bytes(b"other")
        return "backup"

    with pytest.raises(DataFolderStartupError, match="backup"):
        native_backup.prepare_backup(root, paths, [], ask=collision)
    assert paths.database_path.read_bytes() == before
    assert [p.read_bytes() for p in paths.data_dir.glob("inventory-before-upgrade-*")] == [b"other"]


def test_native_uninstall_can_start_windows_discovery_in_a_minimal_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from beatneat.installer import native_uninstall, system
    from beatneat.installer.environment import sandbox_locations

    console = _installed(tmp_path) / "beatneat.exe"
    locations = sandbox_locations(tmp_path, "win32")
    monkeypatch.setattr(
        native_uninstall,
        "sys",
        SimpleNamespace(platform="win32", frozen=True, executable=str(console), stderr=sys.stderr),
    )
    monkeypatch.setattr(native_uninstall, "real_locations", lambda **kwargs: locations)
    monkeypatch.setattr(native_uninstall.AppPaths, "from_platform", lambda: locations)
    monkeypatch.setenv("SYSTEMROOT", r"X:\Windows")
    monkeypatch.setenv("UNRELATED_TEST_VALUE", "leave this behind")
    checked = []

    def inspect(env):
        checked.append(env.child_env())
        return [system.ProcessInfo(os.getpid(), str(console), "--native-uninstall-check")]

    monkeypatch.setattr(system, "list_processes", inspect)
    assert native_uninstall.check_uninstall([]) == 0
    assert checked == [{"SYSTEMROOT": r"X:\Windows"}]


@pytest.mark.parametrize("launcher", ["BeatNeat Desktop.exe", "beatneat.exe", "mp3-cleaner.exe"])
def test_native_uninstall_refuses_another_program_in_the_same_folder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    launcher: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from types import SimpleNamespace

    from beatneat.installer import native_uninstall, system
    from beatneat.installer.environment import sandbox_locations

    program = _installed(tmp_path)
    console = program / "beatneat.exe"
    locations = sandbox_locations(tmp_path, "win32")
    current = system.ProcessInfo(os.getpid(), str(console), "--native-uninstall-check")
    unrelated = system.ProcessInfo(22, str(tmp_path / "other" / launcher), "")
    active = system.ProcessInfo(os.getpid() + 42, str(program / launcher), "")
    running = [current, unrelated, active]
    monkeypatch.setattr(
        native_uninstall,
        "sys",
        SimpleNamespace(platform="win32", frozen=True, executable=str(console), stderr=sys.stderr),
    )
    monkeypatch.setattr(native_uninstall, "real_locations", lambda **kwargs: locations)
    monkeypatch.setattr(native_uninstall.AppPaths, "from_platform", lambda: locations)
    monkeypatch.setattr(system, "list_processes", lambda env: running)
    assert native_uninstall.check_uninstall([]) == 1
    assert "Close BeatNeat" in capsys.readouterr().err
    running.remove(active)
    assert native_uninstall.check_uninstall([]) == 0
    capsys.readouterr()

    def unavailable(env: object) -> None:
        raise system.ProcessCheckError("Cannot check running programs. Try again.")

    monkeypatch.setattr(system, "list_processes", unavailable)
    assert native_uninstall.check_uninstall([]) == 1
    assert "Try again" in capsys.readouterr().err


def test_native_uninstall_checks_existing_data_and_never_creates_a_library(tmp_path: Path) -> None:
    from beatneat.installer.environment import sandbox_locations
    from beatneat.installer.native_uninstall import check_active

    program = _installed(tmp_path)
    locations = sandbox_locations(tmp_path, "win32")
    old, current = locations.data_families
    check_active(program, locations)
    assert not old.exists() and not current.exists()
    old.mkdir(parents=True)
    database = old / "inventory.sqlite3"
    nested = program / "custom"
    nested.mkdir()
    with closing(sqlite3.connect(database)) as db:
        db.execute("CREATE TABLE scan_roots(path TEXT)")
        db.execute("INSERT INTO scan_roots VALUES (?)", (str(nested),))
        db.commit()
    locations = sandbox_locations(tmp_path, "win32")
    assert locations.database_path == database
    before = database.read_bytes()
    with pytest.raises(ValueError, match="music folder"):
        check_active(program, locations)
    assert database.read_bytes() == before and not current.exists()


def test_native_uninstall_protects_recovery_and_renamed_database(tmp_path: Path) -> None:
    from beatneat.installer.environment import sandbox_locations
    from beatneat.installer.native_uninstall import check_active

    program = _installed(tmp_path)
    locations = sandbox_locations(tmp_path, "win32")
    nested = program / "my folder"
    nested.mkdir()
    with closing(sqlite3.connect(nested / "not-a-database.data")) as db:
        db.execute("CREATE TABLE artwork(id INT)")
    with pytest.raises(ValueError, match="not-a-database"):
        check_active(program, locations)
    locations.app_data_dir.mkdir(parents=True)
    with closing(sqlite3.connect(locations.database_path)) as db:
        db.execute("CREATE TABLE app_settings(key TEXT, value TEXT)")
        db.execute(
            "INSERT INTO app_settings VALUES ('user-settings-v1', ?)",
            (json.dumps({"backup_directory": str(nested)}),),
        )
        db.commit()
    with pytest.raises(ValueError, match="recovery folder"):
        check_active(program, locations)


def test_native_uninstaller_rechecks_the_held_program_before_recycling(tmp_path: Path) -> None:
    from beatneat.installer.environment import sandbox_locations
    from beatneat.installer.native_uninstall import offer_previous

    program = _installed(tmp_path)
    locations = sandbox_locations(tmp_path, "win32")
    held = tmp_path / ("old.previous-" + "a" * 32)
    recycled: list[Path] = []
    offer_previous(program, locations, confirm=lambda _: False, recycle=recycled.append)
    assert not recycled

    def changed(folder: Path) -> bool:
        assert folder == held
        (folder / "MP3 Cleaner.exe").write_bytes(b"changed")
        return True

    with pytest.raises(ValueError, match="changed"):
        offer_previous(program, locations, confirm=changed, recycle=recycled.append)
    assert not recycled
    (held / "MP3 Cleaner.exe").write_bytes(b"synthetic previous")
    offer_previous(program, locations, confirm=lambda _: True, recycle=recycled.append)
    assert recycled == [held]
    (held / "custom.txt").write_text("mine", encoding="utf-8")
    with pytest.raises(ValueError, match="changed"):
        offer_previous(program, locations, confirm=pytest.fail, recycle=pytest.fail)
    assert (held / "custom.txt").is_file()


def test_native_uninstall_checks_before_removal_and_never_recycles_silently() -> None:
    script = Path(__file__).resolve().parents[3] / "packaging/windows/beatneat.iss"
    source = script.read_text(encoding="utf-8")
    assert "function InitializeUninstall: Boolean;" in source
    assert "--native-uninstall-check" in source
    assert "Step = usUninstall" in source
    assert "--offer-kept" in source and "not UninstallSilent" in source


def test_frozen_dispatch_checks_uninstall_before_backup(monkeypatch: pytest.MonkeyPatch) -> None:
    from beatneat.installer import native_backup, native_uninstall

    calls: list[object] = []

    def authorize(arguments: object) -> int:
        calls.append(arguments)
        return 7

    def backup(arguments: object) -> bool:
        calls.append(arguments)
        return False

    monkeypatch.setattr(native_uninstall, "check_uninstall", authorize)
    monkeypatch.setattr(native_backup, "prepare_native_backup", backup)
    for command in (["--version"], ["--help"], ["automation", "drain"], ["launch-uat"]):
        assert native_backup.prepare_native_launch(command) is None
    assert not calls
    assert native_backup.prepare_native_launch(["--native-uninstall-check", "--offer-kept"]) == 7
    assert calls == [["--offer-kept"]]
    assert native_backup.prepare_native_launch(["--safe-mode"]) == 0
    assert calls == [["--offer-kept"], []]
