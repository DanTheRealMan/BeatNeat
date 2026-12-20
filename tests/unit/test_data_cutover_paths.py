from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat import platform_paths
from beatneat.config import AppPaths


def _directories(base: Path) -> SimpleNamespace:
    return SimpleNamespace(
        user_data_dir=str(base / "data"),
        user_cache_dir=str(base / "cache"),
        user_log_dir=str(base / "logs"),
    )


def test_splash_and_normal_start_use_the_same_legacy_layout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(platform_paths, "_ADMITTED_PATHS", None)
    monkeypatch.setattr(
        platform_paths,
        "PlatformDirs",
        lambda name, author, version: _directories(
            tmp_path if name == "MP3 Cleaner" else tmp_path / name
        ),
    )
    paths = AppPaths.from_platform()
    assert paths.data_dir == platform_paths.platform_data_dir() == tmp_path / "data"
    assert paths.cache_dir == platform_paths.platform_cache_dir() == tmp_path / "cache"
    assert (
        paths.database_path
        == platform_paths.platform_database_path()
        == (tmp_path / "data" / "inventory.sqlite3")
    )
    assert paths.log_dir == tmp_path / "logs"
    assert not paths.database_path.exists()


def test_data_families_keep_the_two_platform_names_separate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    def directories(name: str, author: str, *, version: str) -> SimpleNamespace:
        calls.append((name, author, version))
        return _directories(tmp_path / name / version)

    monkeypatch.setattr(platform_paths, "PlatformDirs", directories)
    legacy, beatneat = platform_paths.platform_data_families()
    assert legacy.data_dir == tmp_path / "MP3 Cleaner" / platform_paths.PATH_VERSION / "data"
    assert beatneat.data_dir == tmp_path / "BeatNeat" / platform_paths.PATH_VERSION / "data"
    assert legacy.database_path.parent != beatneat.database_path.parent
    assert calls == [
        ("MP3 Cleaner", platform_paths.APP_AUTHOR, platform_paths.PATH_VERSION),
        ("BeatNeat", platform_paths.APP_AUTHOR, platform_paths.PATH_VERSION),
    ]
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("flavor", ("linux", "macos"))
def test_platform_backend_keeps_data_and_cache_names_distinct(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flavor: str
) -> None:
    from platformdirs.macos import MacOS
    from platformdirs.unix import Unix

    if flavor == "linux":
        monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
        monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
        backend = Unix
    else:
        monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
        backend = MacOS
    monkeypatch.setattr(platform_paths, "PlatformDirs", backend)
    old, new = platform_paths.platform_data_families()
    for layout, name in ((old, "MP3 Cleaner"), (new, "BeatNeat")):
        assert name in layout.data_dir.parts
        assert name in layout.cache_dir.parts
        assert layout.data_dir != layout.cache_dir
        assert layout.database_path.parent == layout.data_dir
        assert layout.data_dir.name == platform_paths.PATH_VERSION
    assert old.data_dir != new.data_dir
    assert old.cache_dir != new.cache_dir
