"""A check can inspect a selected library without choosing on the user's behalf."""

from pathlib import Path

import pytest
from tests.unit.test_v0866_data_folders import _database, _paths

from beatneat import data_folders, platform_paths
from beatneat.application import folder_startup, other_library, update_bootstrap
from beatneat.platform_paths import AppPaths


@pytest.fixture
def roots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    old, new = _paths(tmp_path / "publisher")

    def paths(folder: Path) -> AppPaths:
        return AppPaths(folder, folder / "cache", folder / "logs", folder / "inventory.sqlite3")

    monkeypatch.setattr(platform_paths, "platform_data_families", lambda: (paths(old), paths(new)))
    monkeypatch.setattr(platform_paths, "admit_platform_paths", lambda *args, **kwargs: None)
    monkeypatch.setattr(platform_paths, "_ADMITTED_PATHS", None)
    return old, new


@pytest.mark.parametrize(
    "options",
    [
        ["doctor"],
        ["database-backup"],
        ["--native-uninstall-check"],
        ["--help"],
        ["--version"],
        ["automation", "api", "--help"],
    ],
)
def test_checks_do_not_publish_a_choice(roots: tuple[Path, Path], options: list[str]) -> None:
    old, new = roots
    _database(old, songs=3)
    _database(new)
    with update_bootstrap.reader_for_launch(options):
        assert update_bootstrap.prepare_launch(options) == (True, None)
    assert not data_folders.choice_file(old, new).exists()
    assert AppPaths.from_platform().data_dir == old
    assert not data_folders.choice_file(old, new).exists()


def test_diagnostic_with_no_library_leaves_no_files(
    roots: tuple[Path, Path], tmp_path: Path
) -> None:
    old, new = roots
    with update_bootstrap.reader_for_launch(["doctor"]):
        assert folder_startup.prepare_folder(["doctor"]) == (True, None)
    assert not old.exists() and not new.exists()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("server", ["api", "mcp"])
def test_unsettled_server_explains_its_choice(
    roots: tuple[Path, Path], server: str, caplog: pytest.LogCaptureFixture
) -> None:
    old, new = roots
    for folder in roots:
        _database(folder, settings="2026-01-01")
    folder_startup.prepare_folder(["automation", server])
    assert str(new) in caplog.text
    assert not data_folders.choice_file(old, new).exists()


def test_pending_reminder_names_the_unreadable_folder(roots: tuple[Path, Path]) -> None:
    old, new = roots
    _database(old, songs=2)
    db = _database(new, songs=3)
    data_folders.remember_data_folder(old, new, old, reason="one_history")
    item = other_library.inspect_other(old, new)
    assert item
    other_library.respond(item, ask=True)
    db.write_bytes(b"damaged")
    assert not other_library.ask_if_free(old, new, lambda _: pytest.fail("unreadable"))
    assert other_library.requested(old, new)
    assert str(new) in str(other_library.home_notice(old, new))


def test_choice_warns_when_a_server_is_running(
    monkeypatch: pytest.MonkeyPatch, roots: tuple[Path, Path]
) -> None:
    from beatneat.application.upgrade_reservation import API_SERVER_KIND
    from beatneat.db import writer_lease
    from beatneat.ui import folder_choice

    old, new = roots
    problem = data_folders.FolderChoiceRequired(
        data_folders.FolderSummary(old, 0, ""), data_folders.FolderSummary(new, 0, "")
    )
    server = writer_lease.LeaseHolder(API_SERVER_KIND, 57, "example")
    monkeypatch.setattr(writer_lease, "live_holder_record", lambda _: server)
    assert "Restart the server afterwards" in folder_choice.choice_prompt(problem)
    monkeypatch.setattr(writer_lease, "live_holder_record", lambda _: None)
    assert "Restart the server" not in folder_choice.choice_prompt(problem)
