"""Second review of the rename (0.8.66): upgrades, way back and the two kinds of setup.

Red tests. Each names what a person would meet. Everything is invented and stays in tmp_path.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from tests.installer_fixtures import (
    FakeMachine,
    make_environment,
    make_minimal_source,
    make_session,
)

from beatneat import __version__
from beatneat.cli import main
from beatneat.installer import steps, validation
from beatneat.installer.flows import (
    EXIT_OK,
    run_install,
    run_rollback,
    run_uninstall,
)
from beatneat.installer.options import InstallOptions


def _version_of_0865(stdout: str) -> str | None:
    """``installer/app.py`` ``version_of`` exactly as v0.8.65 (dc204c0078) shipped it.

    The first guided update is run by the installed 0.8.65 setup, so this code judges 0.8.66.
    """
    for line in stdout.splitlines():
        if line.startswith("MP3 Cleaner "):
            return line.removeprefix("MP3 Cleaner ").strip()
    return None


def test_the_setup_of_0865_accepts_the_new_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--version"]) == 0
    assert _version_of_0865(capsys.readouterr().out) == __version__


def _patched(machine: FakeMachine):
    return (
        patch.object(steps, "health", machine.health),
        patch.object(validation, "health", machine.health),
        patch.object(validation, "free_port", return_value=1),
    )


def test_guided_setup_never_shares_the_folder_of_the_windows_installer(tmp_path: Path) -> None:
    """Docs: "Switching from the Windows packaged app" says the guided app gets its own folder."""
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    machine = FakeMachine(sandbox, platform="win32")
    env = make_environment(sandbox, machine, platform="win32")
    # What packaging/windows/beatneat.iss installs by default:
    # {localappdata}\Programs\BeatNeat
    assert env.locations.local_app_data is not None
    native = env.locations.local_app_data / "Programs" / "BeatNeat"
    (native / "_internal").mkdir(parents=True)
    packaged = [
        native / "BeatNeat Desktop.exe",
        native / "beatneat.exe",
        native / "unins000.exe",
        native / "_internal" / "python312.dll",
    ]
    for path in packaged:
        path.write_bytes(b"synthetic packaged program")
    options = InstallOptions(desktop=False, cli=True, add_to_path=False, desktop_shortcut=False)
    first, second, third = _patched(machine)
    with first, second, third:
        session = make_session(env)
        code = run_install(session, options, source=make_minimal_source(sandbox / "one", "0.8.66"))
        if code == EXIT_OK:
            run_uninstall(make_session(env), remove_user_data=False, remove_tools=False)
    missing = [path.name for path in packaged if not path.is_file()]
    assert not missing, f"guided uninstall removed the Windows installer's program: {missing}"


def test_a_deleted_desktop_icon_does_not_block_the_way_back(tmp_path: Path) -> None:
    """A person takes the new names, deletes the desktop icon, then needs 0.8.65 again."""
    from tests.unit.installer.test_guided_names import _legacy_setup

    from beatneat.installer import guided_names

    session, module, manifest = _legacy_setup(tmp_path, "win32")
    with (
        patch.object(guided_names, "__file__", str(module)),
        patch.object(guided_names, "_session", return_value=session),
    ):
        guided_names.rename_guided_entries()
    icon = session.env.locations.desktop
    assert icon is not None
    (icon / "BeatNeat.lnk").unlink()
    out = io.StringIO()
    back = make_session(session.env, root=session.layout.root, out=out)
    with (
        patch.object(steps.DesktopClose, "apply"),
        patch.object(steps.ServerDrain, "apply"),
        patch.object(steps.ValidateStaged, "apply"),
        patch.object(steps.Validate, "apply"),
    ):
        code = run_rollback(back)
    assert code == EXIT_OK, out.getvalue()[-600:]
    restored = session.layout.read_manifest()
    assert restored is not None and restored.active == manifest.previous


def test_a_deleted_desktop_icon_does_not_block_the_new_names(tmp_path: Path) -> None:
    from tests.unit.installer.test_guided_names import _legacy_setup

    from beatneat.installer import guided_names

    session, module, _ = _legacy_setup(tmp_path, "win32")
    assert session.env.locations.desktop is not None
    (session.env.locations.desktop / "MP3 Cleaner.lnk").unlink()
    with (
        patch.object(guided_names, "__file__", str(module)),
        patch.object(guided_names, "_session", return_value=session),
    ):
        guided_names.rename_guided_entries()
        assert not guided_names.guided_rename_pending()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell setup step")
def test_windows_setup_can_repair_a_folder_where_0865_was_installed_on_top(
    tmp_path: Path,
) -> None:
    """0.8.65's installer has the same AppId and reuses the registered folder.

    A person who goes back by running the old installer gets both programs in
    ``Programs\\BeatNeat``. The next BeatNeat setup must offer a way on, not a dead end.
    """
    import subprocess

    from tests.unit.installer.test_windows_brand_upgrade import _upgrade_args

    paths = {
        "StateDirectory": tmp_path / "setup-state",
        "Destination": tmp_path / "programs" / "BeatNeat",
        "Programs": tmp_path / "start-menu",
        "Desktop": tmp_path / "desktop",
        "Startup": tmp_path / "startup",
        "Pins": tmp_path / "taskbar",
        "RegistryFile": tmp_path / "registry-stub.json",
    }
    for name in ("Programs", "Desktop", "Startup", "Pins"):
        paths[name].mkdir()
    root = paths["Destination"]
    (root / "_internal").mkdir(parents=True)
    for name in ("BeatNeat Desktop.exe", "beatneat.exe", "mp3-cleaner.exe", "MP3 Cleaner.exe"):
        (root / name).write_bytes(b"synthetic program")
    (root / "unins000.exe").write_bytes(b"synthetic uninstaller")
    paths["RegistryFile"].write_text(
        json.dumps({"InstallLocation": str(root), "UninstallString": f'"{root / "unins000.exe"}"'}),
        encoding="utf-8",
    )
    said = []
    for destination in (root, root.with_name("BeatNeat 2")):
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                *_upgrade_args({**paths, "Destination": destination}, "Prepare"),
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if result.returncode == 0:
            return
        said.append(result.stderr.strip())
    pytest.fail("Setup refuses the registered folder and every other folder: " + " | ".join(said))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell setup step")
def test_windows_setup_opens_for_a_person_whose_profile_was_moved(tmp_path: Path) -> None:
    """A moved profile or AppData (a junction to another drive) worked with 0.8.65's setup."""
    import _winapi
    import subprocess

    from tests.unit.installer.test_windows_brand_upgrade import _upgrade_args

    real = tmp_path / "moved" / "Local"
    real.mkdir(parents=True)
    profile = tmp_path / "AppData"
    _winapi.CreateJunction(str(tmp_path / "moved"), str(profile))
    paths = {
        "StateDirectory": profile / "Local" / "BeatNeat Setup",
        "Destination": profile / "Local" / "Programs" / "BeatNeat",
        **{name: tmp_path / name for name in ("Programs", "Desktop", "Startup", "Pins")},
        "RegistryFile": profile / "Local" / "registry-stub.json",
    }
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", *_upgrade_args(paths, "Recover")],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    finally:
        profile.rmdir()  # the junction only
    assert result.returncode == 0, result.stderr.strip()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell setup step")
def test_windows_setup_installs_again_after_an_upgrade_was_uninstalled(tmp_path: Path) -> None:
    """Upgrade from 0.8.65, uninstall, install again.

    Inno records ``[UninstallDelete]`` entries while it *installs*, so the script's
    ``Check: RemoveProgramRecord`` is false then (``HasProgramRecord`` is only set by
    ``InitializeUninstall``) and the uninstaller leaves the record behind. The next setup
    then refuses its own former folder.
    """
    import subprocess

    from tests.unit.installer.test_windows_brand_upgrade import _upgrade_args

    paths = {
        "StateDirectory": tmp_path / "setup-state",
        "Destination": tmp_path / "programs" / "BeatNeat",
        **{name: tmp_path / name for name in ("Programs", "Desktop", "Startup", "Pins")},
        "RegistryFile": tmp_path / "registry-stub.json",
    }
    for name in ("Programs", "Desktop", "Startup", "Pins", "Destination"):
        paths[name].mkdir(parents=True)
    (paths["Destination"] / ".beatneat-previous.json").write_text("{}", encoding="utf-8")
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", *_upgrade_args(paths, "Prepare")],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr.strip()


def test_the_uninstaller_decides_at_uninstall_time_whether_to_remove_its_record() -> None:
    root = Path(__file__).resolve().parents[3]
    script = (root / "packaging/windows/beatneat.iss").read_text(encoding="utf-8")
    section = script.split("[UninstallDelete]", 1)[1].split("\n[", 1)[0]
    assert "Check:" not in section
