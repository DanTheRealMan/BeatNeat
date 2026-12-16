"""Remove plugin sandbox (0.8.62, phase 5): the plugin AppContainer profiles and the runtime folder.

On Windows the tests create profiles under a namespace of their own
(``MP3Cleaner.Test.PluginHost.<random>``, one per plugin as the app names them) and delete
exactly those in teardown; the guard in ``tests/conftest.py`` keeps every other removal to a
namespace nobody creates, so no profile the app made on this computer is touched. The runtime
folders are synthetic folders in the test's temporary folder.
"""

from __future__ import annotations

import json
import secrets
import stat
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.conftest import GUARDED_PLUGIN_PROFILE_PREFIX

from beatneat import cli
from beatneat.application import plugin_sandbox_cleanup as cleanup
from beatneat.config import AppPaths

WINDOWS = sys.platform == "win32"


def _runtime(data_dir: Path) -> Path:
    folder = cleanup.runtime_folder(data_dir)
    runtime = folder / "runtime-0123456789abcdef"
    (runtime / "Lib").mkdir(parents=True)
    (runtime / "python.exe").write_bytes(b"x" * 2048)
    (runtime / "Lib" / "os.py").write_text("# synthetic\n", encoding="utf-8")
    (runtime / "ready.json").write_text("{}", encoding="utf-8")
    (runtime / "ready.json").chmod(stat.S_IREAD)  # read-only, as the runtime folder's files are
    return folder


def test_the_runtime_folder_is_listed_and_removed_and_nothing_else(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    folder = _runtime(data_dir)
    (data_dir / "inventory.sqlite3").write_bytes(b"database")
    (data_dir / "plugins" / "installed" / "example").mkdir(parents=True)
    found = cleanup.preview(folder)
    assert found["runtime_exists"] is True and found["runtime_bytes"] > 2048
    assert found["profiles"] == [] and found["empty"] is False
    assert str(folder) in found["summary"] and "Installed plugins" in found["summary"]
    assert len(found["confirmation_id"]) == 64
    result = cleanup.remove(folder, confirmation_id=found["confirmation_id"])
    assert result["removed"] is True and result["runtime_removed"] is True
    assert result["message"].startswith("Removed the runtime folder")
    assert not folder.exists()
    # The database and the installed plugins stay.
    assert (data_dir / "inventory.sqlite3").read_bytes() == b"database"
    assert (data_dir / "plugins" / "installed" / "example").is_dir()
    again = cleanup.preview(folder)
    assert again["empty"] is True and "no plugin has started" in again["summary"]
    assert cleanup.remove(folder, confirmation_id=None)["message"] == "There was nothing to remove."


def test_a_changed_sandbox_needs_a_new_preview_and_only_the_runtime_folder_is_accepted(
    tmp_path: Path,
) -> None:
    folder = cleanup.runtime_folder(tmp_path / "data")
    empty = cleanup.preview(folder)
    _runtime(tmp_path / "data")  # a plugin started since the preview
    with pytest.raises(cleanup.SandboxRemovalRefused, match="Preview again"):
        cleanup.remove(folder, confirmation_id=empty["confirmation_id"])
    assert folder.is_dir()
    for other in (tmp_path / "data", tmp_path / "data" / "plugins", tmp_path / "host"):
        with pytest.raises(cleanup.SandboxRemovalRefused, match="plugins"):
            cleanup.preview(other)


def test_the_tests_never_list_the_apps_own_profiles() -> None:
    assert cleanup.PROFILE_PREFIX == GUARDED_PLUGIN_PROFILE_PREFIX
    if WINDOWS:
        from beatneat.application import plugin_sandbox_windows as windows

        assert windows.PROFILE_NAME == "MP3Cleaner.PluginHost"
        assert cleanup.profiles() == ()
    assert cleanup.profiles(platform="linux") == ()


@pytest.fixture
def namespace() -> Iterator[str]:
    if not WINDOWS:
        pytest.skip("AppContainer profiles are Windows'")
    from beatneat.application import plugin_sandbox_windows as windows

    prefix = "MP3Cleaner.Test.PluginHost." + secrets.token_hex(4)

    def ours() -> list[str]:
        # Everything this test's random prefix starts, the neighbour decoy (prefix + "x")
        # included, so a failure before the test's own last line still leaves nothing behind.
        folded = prefix.casefold()
        return [
            name for name in windows.registered_profiles() if name.casefold().startswith(folded)
        ]

    try:
        yield prefix
    finally:
        for name in ours():
            windows.delete_profile(name)
        assert not ours()


def test_every_plugin_profile_and_the_runtime_folder_are_removed_after_the_preview(
    namespace: str, tmp_path: Path
) -> None:
    from beatneat.application import plugin_sandbox_windows as windows

    names = [
        namespace,
        windows.plugin_profile(namespace, "credits-index"),
        windows.plugin_profile(namespace, "capital-letters-check"),
    ]
    neighbour = namespace + "x"  # another name that merely starts the same way
    for name in [*names, neighbour]:
        windows.ensure_profile(name).free()
    folder = _runtime(tmp_path / "data")
    found = cleanup.preview(folder, prefix=namespace)
    # Windows keeps the names in lower case.
    assert found["profiles"] == sorted(name.casefold() for name in names)
    assert f"{len(names)} plugin sandbox profiles" in found["summary"]
    result = cleanup.remove(folder, confirmation_id=found["confirmation_id"], prefix=namespace)
    assert result["removed"] is True
    assert sorted(result["removed_profiles"]) == sorted(name.casefold() for name in names)
    assert result["message"].startswith("Removed 3 plugin sandbox profiles and the runtime folder")
    assert not any(windows.profile_exists(name) for name in names)
    assert windows.profile_exists(neighbour)
    assert not folder.exists()
    windows.delete_profile(neighbour)


def test_the_command_line_previews_and_removes_the_sandbox_in_this_users_data_folder(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # The tests' platform folders are a private root (tests/platform_path_isolation.py).
    folder = _runtime(AppPaths.from_platform().data_dir)
    assert cli.main(["plugin", "sandbox", "preview", "--json"]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["runtime_folder"] == str(folder) and preview["runtime_exists"] is True
    assert cli.main(["plugin", "sandbox", "remove", "--confirm", "0" * 64]) == 2
    assert "Preview again" in capsys.readouterr().err
    assert folder.is_dir()
    assert cli.main(["plugin", "sandbox", "remove", "--confirm", preview["confirmation_id"]]) == 0
    assert capsys.readouterr().out.startswith("Removed the runtime folder")
    assert not folder.exists()
    _runtime(AppPaths.from_platform().data_dir)
    assert cli.main(["plugin", "sandbox", "remove", "--uninstall", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["runtime_removed"] is True
    assert cli.main(["plugin", "sandbox", "preview"]) == 0
    assert "no plugin has started" in capsys.readouterr().out


def test_the_windows_uninstaller_removes_the_plugin_sandbox() -> None:
    root = Path(__file__).resolve().parents[3]
    script = (root / "packaging" / "windows" / "beatneat.iss").read_text(encoding="utf-8")
    section = script.split("[UninstallRun]", 1)[1]
    assert 'Parameters: "plugin sandbox remove --uninstall"' in section
    assert "runhidden" in section and 'RunOnceId: "RemovePluginSandbox"' in section
    # Its output goes to the uninstall log; the command itself never fails the uninstall.
    assert "logoutput" in section and "waituntilterminated" in section
    parser = cli.build_parser()
    parsed = parser.parse_args(["plugin", "sandbox", "remove", "--uninstall"])
    assert parsed.uninstall is True and parsed.confirm is None


def test_the_uninstall_removal_exits_0_on_an_error_and_says_why(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(folder: Path, *, confirmation_id: str | None) -> dict[str, object]:
        raise OSError("the profile store is locked")

    monkeypatch.setattr(cleanup, "remove", broken)
    assert cli.main(["plugin", "sandbox", "remove", "--uninstall"]) == 0
    assert "could not be removed: OSError: the profile store is locked" in capsys.readouterr().out


def test_the_uninstall_removal_gives_up_in_time_and_exits_0(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import threading
    import time

    release = threading.Event()

    def stuck(folder: Path, *, confirmation_id: str | None) -> dict[str, object]:
        release.wait(10)
        return {"removed": True, "message": "too late"}

    monkeypatch.setattr(cleanup, "remove", stuck)
    monkeypatch.setattr(cli, "UNINSTALL_SANDBOX_SECONDS", 0.2)
    started = time.monotonic()
    try:
        assert cli.main(["plugin", "sandbox", "remove", "--uninstall", "--json"]) == 0
        assert time.monotonic() - started < 5
        assert json.loads(capsys.readouterr().out) == {"removed": False, "timed_out": True}
    finally:
        release.set()
