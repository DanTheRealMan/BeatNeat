"""A rename must never decide to move a library from a background process."""

from pathlib import Path

import pytest

from beatneat import platform_paths
from beatneat.application import update_bootstrap
from beatneat.automation.access import default_token_directory
from beatneat.platform_paths import AppPaths


@pytest.fixture
def families(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[AppPaths, AppPaths]:
    def paths(name: str) -> AppPaths:
        directory = tmp_path / name / platform_paths.PATH_VERSION
        return AppPaths(
            directory, directory / "Cache", directory / "Logs", directory / "inventory.sqlite3"
        )

    def unexpected(text: str, **kwargs: object) -> None:
        pytest.fail(text)

    monkeypatch.setattr("beatneat.application.folder_startup._inform_desktop", unexpected)
    monkeypatch.setattr("beatneat.application.folder_startup._ask_desktop", unexpected)
    pair = paths("MP3 Cleaner"), paths("BeatNeat")
    monkeypatch.setattr(platform_paths, "platform_data_families", lambda: pair)
    monkeypatch.setattr(platform_paths, "_ADMITTED_PATHS", None)
    monkeypatch.setattr(platform_paths, "_HAS_RETAINED_ROOT", False)
    monkeypatch.setattr(platform_paths, "_MOVED_ROOTS", None)
    monkeypatch.setattr(platform_paths, "_BLOCKED_OLD_NAME", False, raising=False)
    return pair


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize(
    "command",
    [
        (),
        ("--safe-mode",),
        ("automation", "api"),
        ("automation", "mcp"),
        ("library", "scan"),
        ("doctor",),
        ("plugin", "sandbox", "remove", "--uninstall"),
    ],
)
def test_no_launcher_starts_a_move(
    families: tuple[AppPaths, AppPaths],
    existing: bool,
    command: tuple[str, ...],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    old, new = families
    if existing:
        old.data_dir.mkdir(parents=True)
    for var in ("MP3_CLEANER_DATABASE_URL", "BEATNEAT_DATABASE_URL"):
        monkeypatch.setenv(var, f"sqlite:///{tmp_path.as_posix()}/ignored.sqlite3")
    assert not platform_paths.DATA_CUTOVER_ENABLED
    assert update_bootstrap.prepare_launch(command) == (True, None)
    expected = old if existing else new
    assert AppPaths.from_platform() == expected
    assert platform_paths.platform_database_path() == expected.database_path
    assert platform_paths.platform_cache_dir() == expected.cache_dir
    assert default_token_directory() == expected.data_dir.parent
    assert not (new if existing else old).data_dir.exists()
    assert not expected.database_path.exists()
    assert not (tmp_path / "ignored.sqlite3").exists()
    if "--uninstall" in command or command == ("doctor",):
        assert not new.data_dir.exists()


def test_no_implicit_database_setting_even_in_the_parked_move(
    families: tuple[AppPaths, AppPaths], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from beatneat.application.data_cutover_launch import _store

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MP3_CLEANER_DATABASE_URL", "sqlite:///ignored.sqlite3")
    assert _store().layout.legacy == families[0]
    assert _store().layout.beatneat == families[1]


def test_early_folder_refusal_is_visible_before_sqlite_or_worker_start(
    families: tuple[AppPaths, AppPaths], monkeypatch: pytest.MonkeyPatch
) -> None:
    from contextlib import nullcontext

    from beatneat import data_folders
    from beatneat.application import folder_startup

    reports = []

    def refuse(*args: object, **kwargs: object) -> object:
        raise data_folders.DataFolderStartupError("Open BeatNeat once from the Start menu first.")

    monkeypatch.setattr(data_folders, "library_reader", refuse)
    monkeypatch.setattr(folder_startup, "_inform_desktop", lambda text, **kw: reports.append(text))
    for command in ([], ["--safe-mode"], ["automation", "mcp"]):
        with (
            pytest.raises(data_folders.DataFolderStartupError, match="Start menu"),
            update_bootstrap.reader_for_launch(command),
        ):
            pytest.fail("the startup reached the worker")
    assert reports == ["Open BeatNeat once from the Start menu first."] * 2
    assert isinstance(update_bootstrap.reader_for_launch(["--help"]), nullcontext)


def test_two_histories_need_the_desktop_before_any_answer_is_persisted(
    families: tuple[AppPaths, AppPaths], monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3
    from contextlib import closing

    from beatneat import data_folders
    from beatneat.application import folder_startup

    old, new = families
    for index, paths in enumerate(families, 1):
        paths.data_dir.mkdir(parents=True)
        with closing(sqlite3.connect(paths.database_path)) as db, db:
            db.execute("CREATE TABLE inventory_records(id INTEGER PRIMARY KEY, discovered_at TEXT)")
            db.executemany(
                "INSERT INTO inventory_records VALUES (?, '2025-04-07 12:00:00')",
                [(i,) for i in range(index)],
            )
    before = old.database_path.read_bytes(), new.database_path.read_bytes()
    answer = data_folders.choice_file(old.data_dir, new.data_dir)
    for args in (["automation", "api"], ["automation", "mcp"], ["doctor"]):
        with pytest.raises(data_folders.FolderChoiceRequired, match="Open BeatNeat") as declined:
            update_bootstrap.prepare_launch(args)
        assert str(old.data_dir) in str(declined.value)
        assert str(new.data_dir) in str(declined.value)
    monkeypatch.setattr(folder_startup, "_ask_desktop", lambda problem: (None, None))
    assert update_bootstrap.prepare_launch([]) == (False, None)
    assert not answer.exists()
    assert platform_paths._ADMITTED_PATHS is None

    def select(problem: data_folders.FolderChoiceRequired) -> tuple[Path, None]:
        assert problem.legacy.songs == 1 and problem.current.songs == 2
        assert "2025-04-07" in problem.current.last_change
        return problem.current.path, None

    monkeypatch.setattr(folder_startup, "_ask_desktop", select)
    assert update_bootstrap.prepare_launch([]) == (True, None)
    assert answer.read_bytes() == b"current"
    assert update_bootstrap.prepare_launch(["automation", "mcp"]) == (True, None)
    assert platform_paths.AppPaths.from_platform() == new
    assert before == (old.database_path.read_bytes(), new.database_path.read_bytes())


def test_a_server_remembers_one_history_before_the_desktop_starts(
    families: tuple[AppPaths, AppPaths], monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3
    from contextlib import closing

    from beatneat import data_folders
    from beatneat.application import folder_startup

    old, new = families
    for paths in families:
        paths.data_dir.mkdir(parents=True)
    with closing(sqlite3.connect(old.database_path)) as db, db:
        db.execute("CREATE TABLE inventory_records(id INTEGER PRIMARY KEY, discovered_at TEXT)")
        db.execute("INSERT INTO inventory_records VALUES (1, '2025-04-07 12:00:00')")
    notices = []
    monkeypatch.setattr(folder_startup, "_inform_desktop", lambda text, **kw: notices.append(text))
    for args in (["automation", "api"], [], []):
        assert update_bootstrap.prepare_launch(args) == (True, None)
        assert AppPaths.from_platform() == old
    assert len(notices) == 1 and str(new.data_dir) in notices[0]
    answer = data_folders.choice_file(old.data_dir, new.data_dir)
    assert answer.read_bytes().startswith(b"legacy:one_history:")


@pytest.mark.parametrize("role", ["api", "mcp"])
def test_blocked_old_location_is_explained_once_to_desktop_and_logged_by_server(
    families: tuple[AppPaths, AppPaths],
    role: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from contextlib import closing

    from beatneat.application import folder_startup
    from beatneat.db import sqlite_library

    old, new = families
    old.data_dir.parent.mkdir(parents=True)
    old.data_dir.write_text("Do not display this text.", encoding="utf-8")
    new.data_dir.mkdir(parents=True)
    with closing(sqlite_library.connect(new.database_path)) as db:
        db.execute("CREATE TABLE inventory_records(discovered_at TEXT)")
    notices = []
    monkeypatch.setattr(folder_startup, "_inform_desktop", lambda text, **kw: notices.append(text))
    for command in (["automation", role], [], []):
        assert update_bootstrap.prepare_launch(command) == (True, None)
    assert len(notices) == 1
    sentence = notices[0]
    assert "BeatNeat" in sentence and "old" in sentence and "empty library" in sentence
    assert sentence in caplog.messages
    assert "Do not display" not in sentence and str(old.data_dir) not in caplog.text
    assert old.data_dir.read_text(encoding="utf-8") == "Do not display this text."
    assert platform_paths.managed_path(old.data_dir / "x") == old.data_dir / "x"
