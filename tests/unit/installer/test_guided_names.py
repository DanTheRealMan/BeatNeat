"""A first update run by MP3 Cleaner leaves the old guided launch entries in place."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from tests.installer_fixtures import FakeMachine, make_environment, make_session, snapshot

from beatneat.installer import steps
from beatneat.installer.environment import sandbox_locations
from beatneat.installer.flows import Session, run_plan
from beatneat.installer.layout import Manifest, Pointer, VersionRecord
from beatneat.installer.logs import Secrets
from beatneat.installer.options import InstallOptions
from beatneat.installer.planner import plan_rollback, shortcut_specs


def _legacy_setup(tmp_path: Path, platform: str) -> tuple[Session, Path, Manifest]:
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    sandbox_locations(sandbox, platform).data_families[0].mkdir(parents=True)
    machine = FakeMachine(sandbox, platform=platform)
    env = make_environment(sandbox, machine, platform=platform)
    session = make_session(env, root=sandbox / "Program folder")
    layout = session.layout
    layout.bin.mkdir(parents=True)
    layout.marker.write_bytes(
        b"This folder is a BeatNeat installation, managed by mp3-cleaner-setup.\n"
    )
    active, previous = "0.8.66", "0.8.65"
    layout.write_pointer(Pointer(active, previous))
    for version, icon in (
        (active, "beatneat.ico" if env.windows else "beatneat-icon.svg"),
        (previous, "mp3-cleaner.ico" if env.windows else "mp3-cleaner.svg"),
    ):
        assets = layout.version_dir(version) / "src" / "beatneat" / "assets"
        assets.mkdir(parents=True)
        (assets.parent / "__init__.py").write_text(f'__version__ = "{version}"\n', encoding="utf-8")
        (assets / icon).write_bytes(b"synthetic icon")
        python = layout.venv_python(version, platform)
        python.parent.mkdir(parents=True)
        python.touch()
    module = layout.version_dir(active) / "src" / "beatneat" / "installer" / "guided_names.py"
    module.parent.mkdir(parents=True)
    module.touch()
    settings = InstallOptions(
        desktop=True,
        desktop_shortcut=True,
        start_menu_shortcut=True,
        start_server_at_sign_in=True,
        server_port=18883,
    )
    shortcuts, startup = shortcut_specs(env, layout, session.system, settings, branded=False)
    assert shortcuts and startup
    if env.windows:
        from dataclasses import replace

        shortcuts = [
            replace(spec, target=str(layout.bin / "mp3-cleaner-setup.cmd"))
            if Path(spec.path).name == "MP3 Cleaner setup.lnk"
            else spec
            for spec in shortcuts
        ]
    for spec in [*shortcuts, startup]:
        session.system.create_shortcut(spec)
        path = Path(spec.path)
        if path.suffix == ".command":
            path.write_text(path.read_text().replace("# BeatNeat setup:", "# MP3 Cleaner setup:"))
    if env.windows:
        assert session.system.add_to_path(layout.bin)
    else:
        user_bin = env.locations.user_bin
        assert user_bin
        user_bin.mkdir(parents=True)
        legacy = user_bin / "mp3-cleaner"
        legacy.write_bytes(
            f'#!/bin/sh\n# MP3 Cleaner setup\nexec "{layout.bin / "mp3-cleaner"}" "$@"\n'.encode()
        )
        legacy.chmod(0o755)
    (layout.bin / ("mp3-cleaner.cmd" if env.windows else "mp3-cleaner")).write_bytes(
        (steps._windows_runner(env.python) + "cli %*\r\n").encode()
        if env.windows
        else (
            b"#!/bin/sh\n"
            b'ROOT="$(cd "$(dirname "$0")/.." && pwd)"\n'
            b'ACTIVE="$(head -n 1 "$ROOT/current.txt")"\n'
            b'exec "$ROOT/versions/$ACTIVE/.venv/bin/python" -m mp3_cleaner "$@"\n'
        )
    )
    manifest = Manifest(
        root=str(layout.root),
        python=str(env.python),
        active=active,
        previous=previous,
        versions={key: VersionRecord(key, key, "test") for key in (active, previous)},
        options=settings.to_json(),
        shortcuts=[spec.to_json() for spec in shortcuts],
        startup=startup.to_json(),
        path_entry=str(layout.bin),
        mcp={"name": "mp3-cleaner"},
        data_dir=str(env.locations.app_data_dir),
    )
    layout.write_manifest(manifest)
    return session, module, manifest


def _paths(manifest: Manifest) -> list[Path]:
    assert manifest.startup is not None
    return [Path(item["path"]) for item in [*manifest.shortcuts, manifest.startup]]


@pytest.mark.parametrize("platform", ["win32", "linux", "darwin"])
def test_desktop_rename_is_optional_and_reversible(tmp_path: Path, platform: str) -> None:
    from beatneat.installer import guided_names

    session, module, manifest = _legacy_setup(tmp_path, platform)
    layout = session.layout
    before = snapshot(tmp_path)
    assert not guided_names.guided_rename_pending()
    with (
        patch.object(guided_names, "__file__", str(module)),
        patch.object(guided_names, "_session", return_value=session),
    ):
        assert guided_names.guided_rename_pending()
        assert snapshot(tmp_path) == before
        guided_names.rename_guided_entries()
        assert not guided_names.guided_rename_pending()
    after = layout.read_manifest()
    assert after and after.startup and manifest.startup
    assert after.options == manifest.options and after.mcp == manifest.mcp
    assert after.data_dir == manifest.data_dir and after.active == manifest.active
    assert after.startup["arguments"] == manifest.startup["arguments"]
    assert all(not path.exists() for path in _paths(manifest))
    assert all(path.is_file() and "beatneat" in path.name.lower() for path in _paths(after))
    assert session.system.path_contains(layout.bin)
    assert not (layout.bin / ("mp3-cleaner.cmd" if session.env.windows else "mp3-cleaner")).exists()
    user_bin = session.env.locations.user_bin
    if user_bin is not None:
        assert not (user_bin / "mp3-cleaner").exists()
    plan = plan_rollback(session.env, layout, after, system=session.system, restore_database=False)
    with (
        patch.object(steps.DesktopClose, "apply"),
        patch.object(steps.ServerDrain, "apply"),
        patch.object(steps.ValidateStaged, "apply"),
        patch.object(steps.Validate, "apply"),
    ):
        result, _ = run_plan(session, plan, Secrets())
    assert result.committed, result.error
    restored = layout.read_manifest()
    assert restored and restored.active == manifest.previous
    assert _paths(restored) == _paths(manifest)
    assert all(path.is_file() for path in _paths(manifest))
    assert all(not path.exists() for path in _paths(after))
    assert session.system.path_contains(layout.bin)
    assert restored.startup == manifest.startup and restored.mcp == manifest.mcp
    with patch.object(guided_names, "__file__", str(module)):
        assert not guided_names.guided_rename_pending()


@pytest.mark.parametrize("phase", ["path.add", "startup.create", "manifest.write"])
def test_failed_name_change_restores_the_installed_commands_and_shortcuts(
    tmp_path: Path, phase: str
) -> None:
    from beatneat.installer import guided_names

    session, module, manifest = _legacy_setup(tmp_path, "linux")
    session.env.faults = frozenset({f"step-after:{phase}"})
    legacy = [*_paths(manifest), session.layout.bin / "mp3-cleaner"]
    before = {path: path.read_bytes() for path in legacy}
    with (
        patch.object(guided_names, "__file__", str(module)),
        patch.object(guided_names, "_session", return_value=session),
    ):
        with pytest.raises(RuntimeError, match="restored"):
            guided_names.rename_guided_entries()
        assert guided_names.guided_rename_pending()
    assert session.layout.read_manifest() == manifest
    assert {path: path.read_bytes() for path in legacy} == before
    user_bin = session.env.locations.user_bin
    assert user_bin and not (user_bin / "beatneat").exists()
    assert not (session.layout.bin / "beatneat").exists()


@pytest.mark.parametrize("kind", ["OneDrive", "junction", "symbolic link"])
def test_guided_checks_only_the_selected_desktop_folder(tmp_path: Path, kind: str) -> None:
    from types import SimpleNamespace
    from unittest.mock import Mock

    from beatneat.installer import planner
    from beatneat.installer.options import AnswersError
    from beatneat.installer.system import shortcut_folder_redirected

    # A OneDrive cloud folder is a reparse point. It is neither a symlink nor a junction.
    folder = Mock(spec=Path)
    folder.lstat.return_value = SimpleNamespace(st_file_attributes=0x400, st_reparse_tag=0x9000001A)
    folder.is_symlink.return_value = kind == "symbolic link"
    folder.is_junction.return_value = kind == "junction"
    redirected = shortcut_folder_redirected(folder)
    assert redirected == (kind != "OneDrive")
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    session = make_session(
        make_environment(sandbox, FakeMachine(sandbox, platform="win32"), platform="win32")
    )
    options = InstallOptions(desktop=True, start_menu_shortcut=False, desktop_shortcut=False)
    args = session.env, session.layout, session.system, options
    with patch.object(planner, "shortcut_folder_redirected", return_value=redirected) as checked:
        assert shortcut_specs(*args, branded=True) == ([], None)
        checked.assert_not_called()
        options.desktop_shortcut = True
        if redirected:
            with pytest.raises(AnswersError, match="Desktop"):
                shortcut_specs(*args, branded=True)
        else:
            shortcuts, _ = shortcut_specs(*args, branded=True)
            assert len(shortcuts) == 1
        checked.assert_called_once_with(session.env.locations.desktop)


@pytest.mark.parametrize("edited", [False, True])
def test_renaming_respects_removed_and_replaced_entries(tmp_path: Path, edited: bool) -> None:
    from beatneat.installer import guided_names

    session, module, manifest = _legacy_setup(tmp_path, "win32")
    desktop = session.env.locations.desktop
    assert desktop and manifest.startup
    paths = [desktop / "MP3 Cleaner.lnk", Path(manifest.startup["path"])]
    for path in paths:
        if edited:
            path.write_bytes(b"my shortcut")
        else:
            path.unlink()
    with (
        patch.object(guided_names, "__file__", str(module)),
        patch.object(guided_names, "_session", return_value=session),
    ):
        changed = guided_names.rename_guided_entries()
        assert not guided_names.guided_rename_pending()
    assert bool(changed) == edited
    after = session.layout.read_manifest()
    assert after and not after.startup
    assert not (desktop / "BeatNeat.lnk").exists()
    assert len(after.shortcuts) == 2
    rollback = plan_rollback(
        session.env, session.layout, after, system=session.system, restore_database=False
    )
    assert len(rollback.manifest.shortcuts) == 2
    assert not rollback.manifest.startup
    for path in paths:
        if edited:
            assert path.read_bytes() == b"my shortcut"
        else:
            assert not path.exists()


@pytest.mark.parametrize("platform", ["win32", "linux", "darwin"])
def test_an_update_by_the_068_planner_still_offers_to_retire_its_wrappers(
    tmp_path: Path, platform: str
) -> None:
    from beatneat.installer import guided_names

    session, module, _ = _legacy_setup(tmp_path, platform)
    folder = session.layout.bin
    with (
        patch.object(guided_names, "__file__", str(module)),
        patch.object(guided_names, "_session", return_value=session),
    ):
        guided_names.rename_guided_entries()
        assert not guided_names.guided_rename_pending()
        # 0.8.68 already renamed every shortcut. Its own setup left both wrappers.
        suffix = ".cmd" if session.env.windows else ""
        new = (folder / ("beatneat" + suffix)).read_bytes()
        message = "Use beatneat. The old command ends after 0.8.68."
        extra = f"@echo {message} 1>&2\r\n" if session.env.windows else f"echo '{message}' >&2\n"
        old = folder / ("mp3-cleaner" + suffix)
        old.write_bytes(new.replace(b"\n", b"\n" + extra.encode(), 1))
        assert guided_names.guided_rename_pending()
        guided_names.rename_guided_entries()
        assert not old.exists()
        assert not guided_names.guided_rename_pending()
        old.write_bytes(b"personal")
        assert not guided_names.guided_rename_pending()
