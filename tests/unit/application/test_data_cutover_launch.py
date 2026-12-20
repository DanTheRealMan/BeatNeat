from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat import platform_paths
from beatneat.application import update_bootstrap
from beatneat.platform_paths import AppPaths


@pytest.fixture(autouse=True)
def _private_startup_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    for name in ("MP3_CLEANER_DATABASE_URL", "BEATNEAT_DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(platform_paths, "_HAS_RETAINED_ROOT", False)


@pytest.mark.parametrize("arguments", [("automation", "api"), ("automation", "mcp"), ("doctor",)])
def test_standard_headless_start_binds_the_fresh_family(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    arguments: tuple[str, ...],
) -> None:
    old = AppPaths.from_base(tmp_path / "legacy")
    new = AppPaths.from_base(tmp_path / "new")
    monkeypatch.setattr(
        platform_paths,
        "_platform_dirs",
        lambda: SimpleNamespace(
            user_data_dir=str(old.data_dir),
            user_cache_dir=str(old.cache_dir),
            user_log_dir=str(old.log_dir),
        ),
    )
    monkeypatch.setattr(platform_paths, "platform_data_families", lambda: (old, new))
    monkeypatch.setattr(platform_paths, "DATA_CUTOVER_ENABLED", True, raising=False)
    monkeypatch.setattr(platform_paths, "_ADMITTED_PATHS", None, raising=False)
    monkeypatch.chdir(tmp_path)

    proceed, application = update_bootstrap.prepare_launch(arguments)

    assert proceed and application is None
    assert AppPaths.from_platform() == new
    assert platform_paths.platform_data_dir() == new.data_dir
    assert platform_paths.platform_database_path() == new.database_path
    assert platform_paths.platform_cache_dir() == new.cache_dir
    assert not old.data_dir.exists()


def test_help_does_not_prepare_either_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(platform_paths, "DATA_CUTOVER_ENABLED", True, raising=False)

    def unexpected():
        pytest.fail("Help tried to resolve the data folders.")

    monkeypatch.setattr(platform_paths, "platform_data_families", unexpected)
    assert update_bootstrap.prepare_launch(["--help"]) == (True, None)


def test_first_launch_does_not_introduce_a_database_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = AppPaths.from_base(tmp_path / "legacy")
    new = AppPaths.from_base(tmp_path / "new")
    external = tmp_path / "external.sqlite3"
    monkeypatch.setattr(platform_paths, "platform_data_families", lambda: (old, new))
    monkeypatch.setattr(platform_paths, "DATA_CUTOVER_ENABLED", True)
    monkeypatch.setattr(platform_paths, "_ADMITTED_PATHS", None)
    monkeypatch.setattr(platform_paths, "_HAS_RETAINED_ROOT", False)
    monkeypatch.setenv("BEATNEAT_DATABASE_URL", f"sqlite:///{external.as_posix()}")
    monkeypatch.chdir(tmp_path)
    assert update_bootstrap.prepare_launch(["automation", "api"]) == (True, None)
    assert platform_paths.platform_database_path() == new.database_path
    assert not external.exists()


def test_read_only_doctor_keeps_the_original_location_before_a_move(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old = AppPaths.from_base(tmp_path / "legacy")
    new = AppPaths.from_base(tmp_path / "new")
    old.data_dir.mkdir(parents=True)
    monkeypatch.setattr(platform_paths, "platform_data_families", lambda: (old, new))
    monkeypatch.setattr(platform_paths, "DATA_CUTOVER_ENABLED", True)
    monkeypatch.setattr(platform_paths, "_ADMITTED_PATHS", None)
    assert update_bootstrap.prepare_launch(["doctor"]) == (True, None)
    assert AppPaths.from_platform() == old
    assert not new.data_dir.parent.exists()
