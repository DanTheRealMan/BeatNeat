"""Install, update, repair, rollback and uninstall over a fake machine, with a failure injected
before and after every step: each must leave the computer as it was (0.8.36 part IN)."""

from __future__ import annotations

import io
import json
import os
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.installer_fixtures import (
    HEAD,
    FakeMachine,
    add_fake_tool,
    make_environment,
    make_minimal_source,
    make_session,
    snapshot,
)

from beatneat.installation_stamp import read_installation_stamp
from beatneat.installer import steps, validation
from beatneat.installer.environment import CommandResult, InstallerEnvironment, sandbox_locations
from beatneat.installer.flows import (
    EXIT_INCOMPLETE,
    EXIT_OK,
    EXIT_REFUSED,
    EXIT_ROLLED_BACK,
    Session,
    recover_interrupted,
    run_install,
    run_modify,
    run_repair,
    run_rollback,
    run_status,
    run_uninstall,
    run_update,
)
from beatneat.installer.layout import Pointer
from beatneat.installer.logs import Secrets
from beatneat.installer.options import InstallOptions, ToolChoice
from beatneat.installer.planner import detect, plan_install
from beatneat.installer.system import ProcessInfo, SandboxSystemActions
from beatneat.installer.tools import FPCALC
from beatneat.installer.transaction import Transaction, TransactionResult

ACOUSTID = "TEST-ACOUSTID-KEY-0123456789"
DISCOGS = "TEST-DISCOGS-TOKEN-ABCDEFGHIJ"
INSTALL_KINDS = [
    "layout.create",
    "version.stage",
    "version.venv",
    "version.check",
    "tools.install",
    "launchers.write",
    "pointer.switch",
    "database.migrate",
    "settings.apply",
    "credentials.store",
    "shortcuts.create",
    "startup.create",
    "path.add",
    "ai_apps.may_apply",
    "ai_app.connect",
    "speech.model",
    "manifest.write",
    "validate",
]
UPDATE_KINDS = [
    "desktop.close",
    "server.drain",
    "database.backup",
    "version.stage",
    "version.venv",
    "version.check",
    "launchers.write",
    "pointer.switch",
    "database.migrate",
    "settings.apply",
    "manifest.write",
    "validate",
]
UNINSTALL_KINDS = [
    "desktop.close",
    "server.drain",
    "ai_app.disconnect",
    "startup.remove",
    "shortcuts.remove",
    "path.remove",
    "folder.hold",
]


def _package(env: InstallerEnvironment) -> str:
    manager = SandboxSystemActions(env).package_manager() or "apt"
    return FPCALC.packages[manager]


def _claude_app_file(env: InstallerEnvironment) -> Path:
    places = env.locations
    folder = (
        places.roaming_app_data or places.home / "AppData" / "Roaming"
        if env.windows
        else places.home / "Library" / "Application Support"
        if env.platform == "darwin"
        else places.home / ".config"
    )
    return folder / "Claude" / "claude_desktop_config.json"


def _connected(env: InstallerEnvironment) -> dict[str, str]:
    return {
        key: state
        for key, state in SandboxSystemActions(env).ai_apps().look().items()
        if state == "connected"
    }


def _prepare(
    sandbox: Path, machine: FakeMachine, faults: tuple[str, ...] = ()
) -> InstallerEnvironment:
    """A sandbox with Claude Code, a fake fpcalc package (not installed) and a user's ffmpeg."""

    env = make_environment(sandbox, machine, faults=faults, platform=machine.platform)
    (sandbox / "system").mkdir(exist_ok=True)
    (sandbox / "system" / "claude-present").write_text("", encoding="utf-8")
    other = {"mcpServers": {"notes": {"command": "notes", "args": []}}}
    for path in (env.locations.home / ".claude.json", _claude_app_file(env)):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(other, indent=2), encoding="utf-8")
    package = _package(env)
    fake = sandbox / "fake-packages" / package / "fpcalc-1.5.1"
    fake.mkdir(parents=True, exist_ok=True)
    exe = fake / ("fpcalc.exe" if env.windows else "fpcalc")
    exe.write_bytes(b"")
    exe.chmod(0o755)
    if not env.windows:
        installed = SandboxSystemActions(env)._package_folder(package) / "fpcalc-1.5.1"
        env.tool_search_path = os.pathsep.join([str(sandbox / "tools"), str(installed)])
    add_fake_tool(sandbox, "ffmpeg", env.platform)
    (sandbox / "music").mkdir(exist_ok=True)
    return env


def _full_options(sandbox: Path) -> InstallOptions:
    options = InstallOptions()
    options.speech = True
    options.speech_model = "small"
    options.speech_model_download = True
    options.start_server_at_sign_in = True
    options.ai_apps = ["claude_code", "claude_app"]
    options.ai_apps_may_apply = True
    options.online_lookups = True
    options.tools = {"fpcalc": ToolChoice("install"), "ffmpeg": ToolChoice("use_found")}
    options.library_folders = [str(sandbox / "music")]
    options.recovery_folder = str(sandbox / "recovery")
    return options


def _secrets() -> Secrets:
    secrets = Secrets()
    secrets.set("acoustid", ACOUSTID)
    secrets.set("discogs", DISCOGS)
    return secrets


def _install(
    sandbox: Path, machine: FakeMachine, faults: tuple[str, ...] = (), *, version: str = "0.8.36"
) -> tuple[int, Any]:
    env = _prepare(sandbox, machine, faults)
    session = make_session(env)
    source = sandbox / f"source-{version}"
    if not source.exists():
        make_minimal_source(source, version)
    code = run_install(session, _full_options(sandbox), source=source, secrets=_secrets())
    return code, session


def _home_snapshot(sandbox: Path) -> dict[str, str]:
    # Include app data. Caches and the sandbox's winget stand-in are kept by design.
    return snapshot(
        sandbox / "home",
        ignore=(
            ".cache",
            "AppData/Local/Microsoft",
        ),
    )


# Install --------------------------------------------------------------------------------------


def test_the_full_install_plan_has_every_step_in_order(sandbox: Path, machine: FakeMachine) -> None:
    env = _prepare(sandbox, machine)
    session = make_session(env)
    options = _full_options(sandbox)
    detected = detect(env, session.layout, session.system)
    plan = plan_install(
        env,
        session.layout,
        session.system,
        options,
        detected,
        source=make_minimal_source(sandbox / "src", "0.8.36"),
        version="0.8.36",
        source_description={"kind": "folder"},
        secrets=_secrets(),
    )

    assert list(dict.fromkeys(step.kind for step in plan.steps)) == INSTALL_KINDS
    assert [step.title for step in plan.steps if step.kind == "ai_app.connect"] == [
        "Connect Claude Code",
        "Connect Claude app",
    ]
    assert json.dumps([step.to_json() for step in plan.steps]).count(ACOUSTID) == 0
    assert plan.manifest.tools["fpcalc"].installed_by_setup
    assert not plan.manifest.tools["ffmpeg"].installed_by_setup


def test_a_minimal_install_has_no_optional_steps(sandbox: Path, machine: FakeMachine) -> None:
    env = make_environment(sandbox, machine)
    session = make_session(env)
    options = InstallOptions(
        cli=False,
        add_to_path=False,
        start_menu_shortcut=False,
        desktop_shortcut=False,
        tools={"fpcalc": ToolChoice("skip"), "ffmpeg": ToolChoice("skip")},
    )
    plan = plan_install(
        env,
        session.layout,
        session.system,
        options,
        detect(env, session.layout, session.system),
        source=make_minimal_source(sandbox / "src", "0.8.36"),
        version="0.8.36",
        source_description={},
        secrets=Secrets(),
    )

    assert [step.kind for step in plan.steps] == [
        "layout.create",
        "version.stage",
        "version.venv",
        "version.check",
        "launchers.write",
        "pointer.switch",
        "database.migrate",
        "settings.apply",
        "manifest.write",
        "validate",
    ]


def test_install_installs_records_and_validates_everything(
    sandbox: Path, machine: FakeMachine
) -> None:
    code, session = _install(sandbox, machine)
    env = session.env
    layout = session.layout

    assert code == EXIT_OK, session.console.out.getvalue()
    manifest = layout.read_manifest()
    pointer = layout.read_pointer()
    assert manifest is not None and pointer is not None
    assert pointer.active == manifest.active and pointer.previous is None
    fpcalc = manifest.tools["fpcalc"]
    assert fpcalc.installed_by_setup and fpcalc.manager and fpcalc.path
    assert "fake-packages" not in fpcalc.path and Path(fpcalc.path).is_file()
    assert not manifest.tools["ffmpeg"].installed_by_setup
    assert machine.settings["fingerprint_executable"] == fpcalc.path
    assert machine.settings["ffmpeg_executable"] == manifest.tools["ffmpeg"].path
    assert machine.settings["backup_directory"] == str(sandbox / "recovery")
    assert machine.settings["acoustid_credential_ref"] == "keyring:beatneat/acoustid"
    assert machine.settings["content_speech_recognition"] == "local_whisper"
    assert machine.roots == [str(sandbox / "music")]
    assert set(machine.keyring) == {"keyring:beatneat/acoustid", "keyring:beatneat/discogs"}
    assert manifest.credentials == ["keyring:beatneat/acoustid", "keyring:beatneat/discogs"]
    for item in [*manifest.shortcuts, manifest.startup]:
        assert item is not None and Path(item["path"]).is_file()
    assert SandboxSystemActions(env).path_contains(layout.bin)
    assert set(_connected(env)) == {"claude_code", "claude_app"}
    assert machine.ai_app_choice == {"may_apply": True, "why": "chosen"}
    assert machine.revision() == HEAD and machine.server is None
    output = session.console.out.getvalue()
    assert "[FAIL]" not in output and "is installed and validated" in output
    assert (layout.bin / "launcher.py").is_file()
    assert (layout.bin / ("beatneat.cmd" if env.windows else "beatneat")).is_file()
    assert not (layout.bin / ("mp3-cleaner.cmd" if env.windows else "mp3-cleaner")).exists()
    site = layout.site_packages(pointer.active, env.platform)
    assert site is not None and (site / "beatneat_setup.pth").read_text().strip().endswith("src")
    stamp = read_installation_stamp(layout.version_dir(pointer.active) / "src" / "beatneat")
    assert stamp is not None and stamp.version == manifest.versions[pointer.active].version
    _assert_app_bytecode_prepared(machine, session, pointer.active)


def _assert_app_bytecode_prepared(machine: FakeMachine, session: Session, version_id: str) -> None:
    layout = session.layout
    python = str(layout.venv_python(version_id, session.env.platform))
    package = str(layout.version_dir(version_id) / "src" / "beatneat")
    compile_command = (python, "-I", "-m", "compileall", "-q", package)
    commands = [argv for argv, _ in machine.calls]
    compile_at = commands.index(compile_command)
    sync_at = next(
        index
        for index, argv in enumerate(commands)
        if argv[1:2] == ("sync",) and str(layout.version_dir(version_id)) in argv
    )
    validation_at = commands.index((python, "-m", "beatneat", "--version"))
    assert sync_at < compile_at < validation_at


def test_secrets_never_reach_a_file_a_log_a_command_line_or_the_screen(
    sandbox: Path, machine: FakeMachine
) -> None:
    code, session = _install(sandbox, machine)
    assert code == EXIT_OK

    for path in sandbox.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            assert ACOUSTID.encode() not in data and DISCOGS.encode() not in data, path
    assert ACOUSTID not in session.console.out.getvalue()
    assert all(ACOUSTID not in " ".join(argv) for argv, _ in machine.calls)
    stdins = [stdin for argv, stdin in machine.calls if "store-credential" in argv]
    assert any(stdin and ACOUSTID in stdin for stdin in stdins)
    assert all(ACOUSTID not in line for line in session.log.lines)


@pytest.mark.parametrize("when", ["step", "step-after"])
@pytest.mark.parametrize("kind", INSTALL_KINDS)
def test_install_rolls_back_from_a_failure_at_every_step(
    sandbox: Path, machine: FakeMachine, kind: str, when: str
) -> None:
    _prepare(sandbox, machine)
    before = _home_snapshot(sandbox)

    code, session = _install(sandbox, machine, (f"{when}:{kind}",))

    output = session.console.out.getvalue()
    assert code == EXIT_ROLLED_BACK, output
    assert "Setup changes were rolled back" in output
    assert not session.layout.root.exists()
    assert _home_snapshot(sandbox) == before
    actions = SandboxSystemActions(session.env)
    assert not actions.path_contains(session.layout.bin)
    assert _connected(session.env) == {} and machine.ai_app_choice is None
    assert machine.keyring == {}
    assert {key: value for key, value in machine.settings.items() if value is not None} == {}
    assert machine.roots == []
    assert not actions._package_folder(_package(session.env)).exists()


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
@pytest.mark.parametrize("fault", ["database.migrate", "settings.apply"])
def test_fresh_install_rollback_restores_the_platform_app_data_snapshot(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch, platform: str, fault: str
) -> None:
    fake = FakeMachine(sandbox, platform)
    monkeypatch.setattr(steps, "health", fake.health)
    monkeypatch.setattr(validation, "health", fake.health)
    env = make_environment(sandbox, fake, platform=platform, faults=(f"step-after:{fault}",))
    kept = fake.locations.app_data_dir / "unrelated.txt"
    kept.parent.mkdir(parents=True)
    kept.write_text("Keep this", encoding="utf-8")
    before = _home_snapshot(sandbox)

    session = make_session(env)
    options = InstallOptions(
        cli=False,
        add_to_path=False,
        start_menu_shortcut=False,
        desktop_shortcut=False,
        tools={"fpcalc": ToolChoice("skip"), "ffmpeg": ToolChoice("skip")},
    )
    code = run_install(session, options, source=make_minimal_source(sandbox / "source", "0.8.36"))

    output = session.console.out.getvalue()
    assert code == EXIT_ROLLED_BACK, output
    assert f"injected failure: step-after:{fault}" in output
    assert "Setup changes were rolled back" in output
    assert not fake.locations.database_path.exists()
    assert _home_snapshot(sandbox) == before


def test_install_reports_incomplete_rollback_when_the_database_is_still_present(
    sandbox: Path, machine: FakeMachine, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = machine.locations.database_path
    unlink = Path.unlink

    def leave_database(path: Path, missing_ok: bool = False) -> None:
        if path != database:
            unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", leave_database)

    code, session = _install(sandbox, machine, ("step-after:database.migrate",))

    output = session.console.out.getvalue()
    assert code == EXIT_INCOMPLETE, output
    assert database.is_file()
    assert "Everything was put back as it was" not in output
    assert "Setup changes were rolled back" not in output
    assert "Could not be undone" in output


def test_install_rollback_keeps_a_replacement_database(
    sandbox: Path, machine: FakeMachine, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = machine.locations.database_path
    moved = database.with_name("created-by-setup.sqlite3")
    original_fault = InstallerEnvironment.fault

    def replace_before_undo(env: InstallerEnvironment, name: str) -> None:
        if name == "undo:database.migrate":
            database.rename(moved)
            database.write_bytes(b"file added by another process")
        original_fault(env, name)

    monkeypatch.setattr(InstallerEnvironment, "fault", replace_before_undo)

    code, session = _install(sandbox, machine, ("step-after:database.migrate",))

    assert code == EXIT_INCOMPLETE, session.console.out.getvalue()
    assert database.read_bytes() == b"file added by another process"
    assert moved.is_file()
    assert "Everything was put back as it was" not in session.console.out.getvalue()
    assert "Setup changes were rolled back" not in session.console.out.getvalue()


def test_first_install_preserves_an_existing_database_companion(
    sandbox: Path, machine: FakeMachine
) -> None:
    database = machine.locations.database_path
    sidecar = database.with_name(database.name + "-wal")
    sidecar.parent.mkdir(parents=True)
    sidecar.write_bytes(b"preexisting SQLite companion")

    code, session = _install(sandbox, machine)

    assert code == EXIT_ROLLED_BACK, session.console.out.getvalue()
    assert "found an existing database companion" in session.console.out.getvalue()
    assert sidecar.read_bytes() == b"preexisting SQLite companion"
    assert not database.exists()


def test_interrupted_first_install_rolls_back_the_database_from_its_saved_journal(
    sandbox: Path, machine: FakeMachine, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _prepare(sandbox, machine)
    before = _home_snapshot(sandbox)

    def interrupt(_operation: Transaction, _result: TransactionResult) -> None:
        raise RuntimeError("setup process exited before undo")

    with monkeypatch.context() as interrupted:
        interrupted.setattr(Transaction, "_rollback", interrupt)
        with pytest.raises(RuntimeError, match="setup process exited before undo"):
            _install(sandbox, machine, ("step-after:database.migrate",))

    session = make_session(env)
    assert env.locations.database_path.is_file()
    assert recover_interrupted(session) == EXIT_OK, session.console.out.getvalue()
    assert "Setup changes were rolled back" in session.console.out.getvalue()
    assert _home_snapshot(sandbox) == before


def test_a_tool_that_cannot_be_installed_warns_and_keeps_the_app(
    sandbox: Path, machine: FakeMachine
) -> None:
    env = _prepare(sandbox, machine)
    for package in (sandbox / "fake-packages").iterdir():
        for item in package.rglob("*"):
            if item.is_file():
                item.unlink()
        for item in sorted(package.rglob("*"), reverse=True):
            item.rmdir()
        package.rmdir()
    session = make_session(env)

    code = run_install(
        session,
        _full_options(sandbox),
        source=make_minimal_source(sandbox / "s", "0.8.36"),
        secrets=Secrets(),
    )

    output = session.console.out.getvalue()
    assert code == EXIT_OK
    assert "Chromaprint fpcalc could not be installed" in output
    assert "Point at a copy" in output
    manifest = session.layout.read_manifest()
    assert manifest is not None
    assert manifest.tools["fpcalc"].choice == "skip"
    assert not manifest.tools["fpcalc"].installed_by_setup


def test_install_refuses_over_an_existing_installation(sandbox: Path, machine: FakeMachine) -> None:
    code, session = _install(sandbox, machine)
    assert code == EXIT_OK
    second = make_session(session.env)

    assert run_install(second, InstallOptions(), source=sandbox / "source-0.8.36") == EXIT_REFUSED
    assert "already installed" in second.console.out.getvalue()


def test_existing_frozen_app_must_close_before_taking_over(
    sandbox: Path, machine: FakeMachine, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _prepare(sandbox, machine)
    if not env.windows:
        pytest.skip("the separate frozen installer is for Windows")
    session = make_session(env)
    frozen_root = env.locations.default_install_root.with_name("MP3 Cleaner")
    executable = str(frozen_root / "MP3 Cleaner.exe")

    def processes(roots):
        if frozen_root in roots:
            return [ProcessInfo(123, executable, executable)]
        return []

    monkeypatch.setattr(session.system, "processes_under", processes)
    code = run_install(
        session, InstallOptions(), source=make_minimal_source(sandbox / "s", "0.8.36")
    )
    assert code == EXIT_REFUSED
    assert "The Windows installer copy is running" in session.console.out.getvalue()
    assert not session.layout.pointer_path.exists()


def test_install_over_existing_data_keeps_automatically_discovered_tool_settings(
    sandbox: Path, machine: FakeMachine
) -> None:
    env = _prepare(sandbox, machine)
    machine._set_revision(HEAD)
    configured = str(sandbox / "custom path" / "ffmpeg")
    machine.settings["ffmpeg_executable"] = configured
    session = make_session(env)

    options = InstallOptions(tools={"fpcalc": ToolChoice("skip")})
    code = run_install(
        session, options, source=make_minimal_source(sandbox / "s", "0.8.36"), secrets=Secrets()
    )

    assert code == EXIT_OK, session.console.out.getvalue()
    assert machine.settings["ffmpeg_executable"] == configured


def test_install_over_existing_data_backs_it_up_and_restores_it_on_failure(
    sandbox: Path, machine: FakeMachine
) -> None:
    env = _prepare(sandbox, machine)
    machine.heads["0.8.36"] = "0093_newer"
    machine._set_revision(HEAD)
    session = make_session(env)
    env.faults = frozenset({"validate:version"})

    code = run_install(
        session,
        _full_options(sandbox),
        source=make_minimal_source(sandbox / "s", "0.8.36"),
        secrets=Secrets(),
    )

    assert code == EXIT_ROLLED_BACK
    assert machine.revision() == HEAD
    backups = list(
        (env.locations.token_directory / "setup-backups").glob("*-before-install/inventory.sqlite3")
    )
    replaced = list((env.locations.token_directory / "setup-backups").glob("*-replaced-database"))
    assert len(backups) == 1 and len(replaced) == 1


# Update ---------------------------------------------------------------------------------------


def _installed(sandbox: Path, machine: FakeMachine) -> Any:
    code, session = _install(sandbox, machine)
    assert code == EXIT_OK, session.console.out.getvalue()
    return session


def _connection(env: InstallerEnvironment, port: int) -> None:
    folder = env.locations.token_directory
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "automation-api.json").write_text(
        json.dumps({"url": f"http://127.0.0.1:{port}", "port": port}), encoding="utf-8"
    )


def test_update_switches_after_validation_and_restarts_the_server(
    sandbox: Path, machine: FakeMachine
) -> None:
    session = _installed(sandbox, machine)
    before = session.layout.read_pointer()
    assert before is not None
    machine.server = ("0.8.36", 8765)
    _connection(session.env, 8765)
    source = make_minimal_source(sandbox / "v2", "0.8.40")
    update = make_session(session.env)

    code = run_update(update, source_spec=str(source))

    assert code == EXIT_OK, update.console.out.getvalue()
    pointer = update.layout.read_pointer()
    assert (
        pointer is not None
        and pointer.active.startswith("0.8.40-")
        and pointer.previous == before.active
    )
    manifest = update.layout.read_manifest()
    assert manifest is not None and manifest.previous == before.active
    assert len(manifest.database_backups) == 1
    assert machine.server == ("0.8.40", 8765)
    _assert_app_bytecode_prepared(machine, update, pointer.active)


def _beatneat_source(sandbox: Path) -> Path:
    source = make_minimal_source(sandbox / "beatneat-source", "0.8.40")
    assets = source / "src" / "beatneat" / "assets"
    (assets / "beatneat.ico").write_bytes(b"synthetic BeatNeat icon")
    (assets / "beatneat-icon.svg").write_text("<svg>BeatNeat</svg>", encoding="utf-8")
    return source


@pytest.mark.parametrize("platform", ["win32", "linux", "darwin"])
def test_brand_upgrade_replaces_the_owned_shortcuts_and_sign_in_entry(
    sandbox: Path, machine: FakeMachine, platform: str
) -> None:
    machine.platform = platform
    machine.locations = sandbox_locations(sandbox, platform)
    session = _installed(sandbox, machine)
    before = session.layout.read_manifest()
    assert before is not None and before.startup is not None
    legacy = [Path(item["path"]) for item in (*before.shortcuts, before.startup)]
    update = make_session(session.env)

    assert run_update(update, source_spec=str(_beatneat_source(sandbox))) == EXIT_OK

    after = update.layout.read_manifest()
    assert after is not None and after.startup is not None
    assert all(not path.exists() for path in legacy)
    for spec in (*after.shortcuts, after.startup):
        path = Path(spec["path"])
        assert path.is_file() and "beatneat" in path.name.lower()
    if platform == "win32":
        desktop_links = [link for link in after.shortcuts if link["arguments"][-1:] == ["desktop"]]
        assert {link["app_user_model_id"] for link in desktop_links} == {"DanTheRealMan.MP3Cleaner"}
    else:
        user_bin = session.env.locations.user_bin
        assert user_bin is not None
        assert (user_bin / "beatneat").is_file()
        assert not (session.layout.bin / "mp3-cleaner").exists()
    entry = Path(after.startup["path"])
    assert update.system.read_shortcut(entry) is not None
    assert after.startup["arguments"] == before.startup["arguments"]


@pytest.mark.parametrize("phase", ["startup.remove", "shortcuts.remove", "startup.create"])
def test_interrupted_brand_upgrade_restores_the_legacy_launch_entries(
    sandbox: Path, machine: FakeMachine, phase: str
) -> None:
    session = _installed(sandbox, machine)
    manifest = session.layout.read_manifest()
    assert manifest is not None and manifest.startup is not None
    entries = [Path(item["path"]) for item in (*manifest.shortcuts, manifest.startup)]
    launchers = {path: path.read_bytes() for path in entries}
    program = snapshot(session.layout.root, ignore=("logs/", "journal/"))
    user_file = session.env.locations.app_data_dir / "example-user-file.txt"
    user_file.write_bytes(b"keep this data")
    session.env.faults = frozenset({f"step-after:{phase}"})
    source = _beatneat_source(sandbox)

    assert run_update(make_session(session.env), source_spec=str(source)) == EXIT_ROLLED_BACK
    assert {path: path.read_bytes() for path in entries} == launchers
    assert snapshot(session.layout.root, ignore=("logs/", "journal/")) == program
    assert session.layout.read_manifest() == manifest
    assert machine.revision() == HEAD
    assert user_file.read_bytes() == b"keep this data"


def test_update_keeps_the_previous_version_if_bytecode_cannot_be_prepared(
    sandbox: Path, machine: FakeMachine
) -> None:
    session = _installed(sandbox, machine)
    before = session.layout.read_pointer()
    assert before is not None
    source = make_minimal_source(sandbox / "v2", "0.8.40")
    machine.fail.add("compile-app-bytecode")
    update = make_session(session.env)

    assert run_update(update, source_spec=str(source)) == EXIT_ROLLED_BACK
    assert update.layout.read_pointer() == before
    assert list(update.layout.installed_versions()) == [before.active]
    assert "Could not prepare Python bytecode" in update.console.out.getvalue()


def test_update_keeps_only_the_previous_version(sandbox: Path, machine: FakeMachine) -> None:
    session = _installed(sandbox, machine)
    first = session.layout.read_pointer()
    assert first is not None
    for index, version in enumerate(("0.8.40", "0.8.41")):
        source = make_minimal_source(sandbox / f"v{index}", version)
        assert run_update(make_session(session.env), source_spec=str(source)) == EXIT_OK
    versions = session.layout.installed_versions()

    assert len(versions) == 2 and first.active not in versions


def test_update_refuses_an_older_version_unless_asked(sandbox: Path, machine: FakeMachine) -> None:
    session = _installed(sandbox, machine)
    source = make_minimal_source(sandbox / "old", "0.8.30")

    assert run_update(make_session(session.env), source_spec=str(source)) == EXIT_REFUSED


@pytest.mark.parametrize("when", ["step", "step-after"])
@pytest.mark.parametrize("kind", UPDATE_KINDS)
def test_update_rolls_back_from_a_failure_at_every_step(
    sandbox: Path, machine: FakeMachine, kind: str, when: str
) -> None:
    session = _installed(sandbox, machine)
    layout = session.layout
    machine.heads["0.8.40"] = "0093_newer"
    machine.server = ("0.8.36", 8765)
    _connection(session.env, 8765)
    pointer_before = layout.pointer_path.read_text(encoding="utf-8")
    manifest_before = layout.manifest_path.read_text(encoding="utf-8")
    program_before = snapshot(layout.root, ignore=("logs/", "journal/"))
    source = make_minimal_source(sandbox / "v2", "0.8.40")
    session.env.faults = frozenset({f"{when}:{kind}"})
    update = make_session(session.env)

    code = run_update(update, source_spec=str(source))

    output = update.console.out.getvalue()
    assert code == EXIT_ROLLED_BACK, output
    assert "Setup changes were rolled back" in output
    assert layout.pointer_path.read_text(encoding="utf-8") == pointer_before
    assert layout.manifest_path.read_text(encoding="utf-8") == manifest_before
    assert snapshot(layout.root, ignore=("logs/", "journal/")) == program_before
    assert machine.revision() == HEAD
    if kind not in {"desktop.close"} and not (kind == "server.drain" and when == "step"):
        assert machine.server == ("0.8.36", 8765)


# Rollback, repair, status -------------------------------------------------------------------------


def test_rollback_returns_to_the_previous_version_and_restores_a_newer_database(
    sandbox: Path, machine: FakeMachine, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _installed(sandbox, machine)
    first = session.layout.read_pointer()
    assert first is not None
    machine.heads["0.8.40"] = "0093_newer"
    assert (
        run_update(
            make_session(session.env),
            source_spec=str(make_minimal_source(sandbox / "v2", "0.8.40")),
        )
        == EXIT_OK
    )
    assert machine.revision() == "0093_newer"
    back = make_session(session.env)

    prompts: list[tuple[str, bool]] = []

    def confirm(question: str, _default: bool, *, writes: bool = False) -> bool:
        prompts.append((question, writes))
        return True

    back.interactive = True
    monkeypatch.setattr(back.console, "confirm", confirm)
    code = run_rollback(back)

    assert prompts == [("Restore that backup and roll back?", True)]
    assert code == EXIT_OK, back.console.out.getvalue()
    pointer = back.layout.read_pointer()
    assert pointer is not None and pointer.active == first.active and pointer.previous
    assert machine.revision() == HEAD


def test_rollback_without_a_previous_version_is_refused(
    sandbox: Path, machine: FakeMachine
) -> None:
    session = _installed(sandbox, machine)

    assert run_rollback(make_session(session.env)) == EXIT_REFUSED


def test_repair_puts_back_what_is_missing(sandbox: Path, machine: FakeMachine) -> None:
    session = _installed(sandbox, machine)
    launcher = session.layout.bin / "launcher.py"
    launcher.unlink()
    manifest = session.layout.read_manifest()
    assert manifest is not None
    Path(manifest.shortcuts[0]["path"]).unlink()
    repair = make_session(session.env)

    code = run_repair(repair)

    assert code == EXIT_OK, repair.console.out.getvalue()
    assert launcher.is_file() and Path(manifest.shortcuts[0]["path"]).is_file()
    assert "Before the repair" in repair.console.out.getvalue()


def test_repair_with_nothing_wrong_changes_nothing(sandbox: Path, machine: FakeMachine) -> None:
    session = _installed(sandbox, machine)
    repair = make_session(session.env)

    assert run_repair(repair) == EXIT_OK
    assert "Nothing needs repairing" in repair.console.out.getvalue()


def test_status_shows_versions_options_tools_and_json(sandbox: Path, machine: FakeMachine) -> None:
    session = _installed(sandbox, machine)
    status = make_session(session.env)
    assert run_status(status) == EXIT_OK
    text = status.console.out.getvalue()
    assert "0.8.36" in text and "installed by the setup" in text and "(yours)" in text
    as_json = make_session(session.env)
    assert run_status(as_json, as_json=True) == EXIT_OK
    data = json.loads(as_json.console.out.getvalue())
    assert data["installed"] and data["pointer"]["active"] == data["active"]


def test_status_without_an_installation(sandbox: Path, machine: FakeMachine) -> None:
    session = make_session(make_environment(sandbox, machine))

    assert run_status(session) == EXIT_REFUSED


# Uninstall ------------------------------------------------------------------------------------


def test_uninstall_keeps_user_data_and_your_tools_by_default(
    sandbox: Path, machine: FakeMachine
) -> None:
    session = _installed(sandbox, machine)
    env = session.env
    manifest = session.layout.read_manifest()
    assert manifest is not None
    data_before = snapshot(env.locations.app_data_dir)
    uninstall = make_session(env)

    code = run_uninstall(uninstall, remove_user_data=None, remove_tools=None)

    assert code == EXIT_OK, uninstall.console.out.getvalue()
    assert not session.layout.root.exists()
    assert snapshot(env.locations.app_data_dir) == data_before
    actions = SandboxSystemActions(env)
    assert not actions.path_contains(session.layout.bin)
    assert _connected(env) == {}
    assert "notes" in (env.locations.home / ".claude.json").read_text(encoding="utf-8")
    for item in [*manifest.shortcuts, manifest.startup]:
        assert item is not None and not Path(item["path"]).exists()
    assert Path(str(manifest.tools["fpcalc"].path)).is_file()
    assert not (sandbox / "recycle-bin").exists()
    assert "BeatNeat is uninstalled" in uninstall.console.out.getvalue()


def test_uninstall_can_remove_data_to_the_recycle_bin_and_the_tools_it_installed(
    sandbox: Path, machine: FakeMachine
) -> None:
    session = _installed(sandbox, machine)
    env = session.env
    manifest = session.layout.read_manifest()
    assert manifest is not None
    uninstall = make_session(env)

    code = run_uninstall(uninstall, remove_user_data=True, remove_tools=True)

    assert code == EXIT_OK, uninstall.console.out.getvalue()
    assert not env.locations.app_data_dir.exists()
    assert any((sandbox / "recycle-bin").iterdir())
    assert not Path(str(manifest.tools["fpcalc"].path)).exists()
    assert Path(str(manifest.tools["ffmpeg"].path)).is_file()


def test_uninstall_never_touches_a_recovery_folder_inside_the_data_folder(
    sandbox: Path, machine: FakeMachine
) -> None:
    session = _installed(sandbox, machine)
    env = session.env
    recovery = env.locations.app_data_roots[0] / "Recovery"
    (recovery / "Album").mkdir(parents=True)
    (recovery / "Album" / "track.mp3").write_bytes(b"ID3 music")
    manifest = session.layout.read_manifest()
    assert manifest is not None
    manifest.recovery_folder = str(recovery)
    session.layout.write_manifest(manifest)
    uninstall = make_session(env)

    code = run_uninstall(uninstall, remove_user_data=True, remove_tools=False)

    assert code == EXIT_OK, uninstall.console.out.getvalue()
    assert (recovery / "Album" / "track.mp3").read_bytes() == b"ID3 music"
    assert not env.locations.app_data_dir.exists()


def _plugin_sandbox(env: InstallerEnvironment) -> Path:
    """The plugin sandbox the app makes on Windows, played in the sandbox: two plugin
    AppContainer profiles and the host's own, another program's profile, and the runtime folder."""

    folder = env.sandbox
    assert folder is not None
    (folder / "system").mkdir(parents=True, exist_ok=True)
    (folder / "system" / "appcontainer-profiles.json").write_text(
        json.dumps(
            [
                "mp3cleaner.pluginhost",
                "mp3cleaner.pluginhost.0123456789abcdef",
                "mp3cleaner.pluginhost.fedcba9876543210",
                "another.program.container",
            ]
        ),
        encoding="utf-8",
    )
    runtime = env.locations.app_data_dir / "plugins" / "host" / "runtime-0123456789abcdef"
    runtime.mkdir(parents=True)
    (runtime / "python.exe").write_bytes(b"synthetic copy of the program")
    return runtime.parent


@pytest.mark.parametrize("remove_data", [False, True])
def test_uninstall_removes_the_plugin_sandbox_whether_or_not_the_data_stays(
    sandbox: Path, machine: FakeMachine, remove_data: bool
) -> None:
    session = _installed(sandbox, machine)
    env = session.env
    folder = _plugin_sandbox(env)
    (env.locations.app_data_dir / "plugins" / "installed").mkdir(parents=True)
    uninstall = make_session(env)

    code = run_uninstall(uninstall, remove_user_data=remove_data, remove_tools=False)

    output = uninstall.console.out.getvalue()
    assert code == EXIT_OK, output
    assert not folder.exists()
    profiles = json.loads((sandbox / "system" / "appcontainer-profiles.json").read_text())
    assert profiles == ["another.program.container"]
    actions = [
        item
        for item in SandboxSystemActions(env).actions()
        if item["action"] == "plugin_sandbox.remove"
    ]
    assert len(actions) == 1 and actions[0]["runtime_removed"] is True
    assert len(actions[0]["profiles"]) == 3  # type: ignore[arg-type]
    assert "Plugin sandbox" in output
    if remove_data:
        # The data went to the Recycle Bin, without the runtime folder (deleted first).
        recycled = list((sandbox / "recycle-bin").rglob("*"))
        assert recycled and not [path for path in recycled if path.name == "host"]
    else:
        assert (env.locations.app_data_dir / "plugins" / "installed").is_dir()
    if env.platform == "win32":
        assert "each plugin's Windows AppContainer profile" in output


def test_an_uninstall_says_when_the_plugin_sandbox_could_not_all_be_removed(
    sandbox: Path, machine: FakeMachine
) -> None:
    session = _installed(sandbox, machine)
    env = replace(session.env, faults=frozenset({"system:plugin_sandbox"}))
    _plugin_sandbox(env)
    uninstall = make_session(env)

    code = run_uninstall(uninstall, remove_user_data=False, remove_tools=False)

    output = uninstall.console.out.getvalue()
    assert code == EXIT_INCOMPLETE, output
    assert "remove the plugin sandbox" in output


@pytest.mark.parametrize("when", ["step", "step-after"])
@pytest.mark.parametrize("kind", UNINSTALL_KINDS)
def test_uninstall_rolls_back_from_a_failure_at_every_step(
    sandbox: Path, machine: FakeMachine, kind: str, when: str
) -> None:
    session = _installed(sandbox, machine)
    env = session.env
    machine.server = ("0.8.36", 8765)
    _connection(env, 8765)
    ignore = ("temp/", "system/actions.jsonl", "pytest", ".mp3-cleaner-setup-journal")
    before = snapshot(sandbox, ignore=ignore)
    path_before = SandboxSystemActions(env).path_contains(session.layout.bin)
    env.faults = frozenset({f"{when}:{kind}"})
    uninstall = make_session(env)

    code = run_uninstall(uninstall, remove_user_data=True, remove_tools=False)

    output = uninstall.console.out.getvalue()
    assert code == EXIT_ROLLED_BACK, output
    after = snapshot(sandbox, ignore=ignore)
    journal_parent = session.layout.root.parent / ".mp3-cleaner-setup-journal"
    after = {
        key: value
        for key, value in after.items()
        if not key.startswith(journal_parent.relative_to(sandbox).as_posix())
    }
    before = {
        key: value
        for key, value in before.items()
        if not key.startswith(journal_parent.relative_to(sandbox).as_posix())
    }
    logs = (session.layout.root / "logs").relative_to(sandbox).as_posix() + "/"
    assert {k: value for k, value in after.items() if not k.startswith(logs)} == {
        k: value for k, value in before.items() if not k.startswith(logs)
    }
    assert SandboxSystemActions(env).path_contains(session.layout.bin) == path_before
    assert set(_connected(env)) == {"claude_code", "claude_app"}


# An interrupted operation -----------------------------------------------------------------------


def test_an_operation_the_installer_died_in_is_rolled_back_at_the_next_start(
    sandbox: Path, machine: FakeMachine
) -> None:
    session = _installed(sandbox, machine)
    layout = session.layout
    pointer = layout.read_pointer()
    assert pointer is not None
    layout.write_pointer(Pointer("0.8.99-broken", pointer.active))
    journal = {
        "operation": "update",
        "id": "1",
        "state": "running",
        "started": "earlier",
        "steps": [
            {
                "kind": "pointer.switch",
                "title": "Switch",
                "params": {"active": "0.8.99-broken", "previous": pointer.active},
                "status": "applied",
                "record": {"before": pointer.render()},
            }
        ],
    }
    (layout.journal_dir / "active.json").write_text(json.dumps(journal), encoding="utf-8")
    again = make_session(session.env)

    assert recover_interrupted(again) == EXIT_OK
    assert layout.read_pointer() == pointer
    assert recover_interrupted(make_session(session.env)) is None


@pytest.mark.parametrize("built_in", [False, True])
def test_the_install_flow_reads_the_answers_interactively(
    sandbox: Path, machine: FakeMachine, built_in: bool, packaged_acoustid: Path
) -> None:
    if built_in:
        packaged_acoustid.write_bytes(b"A1b2C3d4E5")
    env = _prepare(sandbox, machine)
    session = make_session(env)
    session.interactive = True
    answers = "\n".join(
        [
            "",  # welcome
            "",  # checks
            "",  # accept the main choices
            "2",  # switch the speech add-on on
            "",  # accept the add-ons
            "3",  # speech model: small
            "n",  # do not download it now
            "2",  # connect the Claude app
            "",  # accept the list
            "",  # it may look and prepare
            "",  # fpcalc: recommended (install)
            "",  # ffmpeg: recommended (use the copy found)
            str(sandbox / "music"),
            "",  # no more folders
            str(sandbox / "recovery"),
            "y",  # online lookups
            "",  # no mirror
            "",  # no Plex
            "y",  # install now
            "3",  # do not start
        ]
    )
    session.console.inp = io.StringIO(answers + "\n")
    secrets = iter([""] if built_in else [ACOUSTID, "", ""])
    session.console._read_secret = lambda prompt: next(secrets)

    code = run_install(
        session, InstallOptions(), source=make_minimal_source(sandbox / "s", "0.8.36")
    )

    output = session.console.out.getvalue()
    assert code == EXIT_OK, output
    manifest = session.layout.read_manifest()
    assert manifest is not None and manifest.options["speech"] is True
    assert manifest.options["speech_model"] == "small"
    assert set(_connected(env)) == {"claude_app"}
    assert machine.ai_app_choice == {"may_apply": False, "why": "chosen"}
    guidance = " ".join(output.split())
    assert "Full file backup (the default) keeps the originals for Undo." in guidance
    assert "every change can be undone" not in guidance
    assert "Connected AI apps may look and prepare changes, not apply them" in output
    assert machine.settings["acoustid_enabled"] is True
    if built_in:
        assert not machine.keyring and not manifest.credentials
        assert not machine.settings.get("acoustid_credential_ref")
        assert "Connect account" in output and "new-application" not in output
        assert "A1b2C3d4E5" not in output + repr(manifest) + repr(machine.settings)
    else:
        assert machine.keyring == {"keyring:beatneat/acoustid": ACOUSTID}
    assert ACOUSTID not in output


def test_cancelling_at_the_summary_changes_nothing(sandbox: Path, machine: FakeMachine) -> None:
    env = _prepare(sandbox, machine)
    session = make_session(env)
    session.interactive = True
    # Welcome, checks, choices, two tools, folders, recovery, lookups, mirror, Plex: defaults.
    session.console.inp = io.StringIO("\n" * 11 + "n\n")
    session.console._read_secret = lambda prompt: ""
    before = snapshot(sandbox)

    code = run_install(
        session, InstallOptions(), source=make_minimal_source(sandbox / "s", "0.8.36")
    )

    assert code == 130
    after = snapshot(sandbox)
    assert {k for k in after if not k.startswith("s/")} == {k for k in before}


def test_modify_keeps_previous_packages_and_update_preserves_the_new_choices(sandbox, machine):
    session = _installed(sandbox, machine)
    original = session.layout.read_pointer()
    assert original is not None
    old_venv = session.layout.venv_python(original.active, session.env.platform)
    original_db = session.env.locations.database_path.read_bytes()
    modify = make_session(session.env)
    assert (
        run_modify(modify, include_addons=["mood", "audio-analysis"], exclude_addons=["speech"])
        == EXIT_OK
    )
    assert old_venv.is_file()
    assert session.env.locations.database_path.read_bytes() == original_db
    changed = session.layout.read_pointer()
    manifest = session.layout.read_manifest()
    assert changed is not None and manifest is not None and changed.previous == original.active
    assert manifest.versions[original.active].extras == ["speech"]
    assert manifest.versions[changed.active].extras == ["audio-analysis", "mood"]
    after = make_minimal_source(sandbox / "v2-with-addons", "0.8.40")
    assert run_update(make_session(session.env), source_spec=str(after)) == EXIT_OK
    manifest = session.layout.read_manifest()
    assert manifest is not None and manifest.active is not None
    assert manifest.versions[manifest.active].extras == ["audio-analysis", "mood"]
    assert any("--frozen" in argv and "mood" in argv for argv, _stdin in machine.calls)


def test_failed_optional_package_rolls_back_with_the_addon_name(sandbox, machine):
    session = _installed(sandbox, machine)
    layout = session.layout
    pointer_before = layout.pointer_path.read_bytes()
    manifest_before = layout.manifest_path.read_bytes()
    saved = snapshot(layout.root, ignore=("logs/", "journal/"))
    machine.offline_extras.remove("mood")
    modify = make_session(session.env)
    assert run_modify(modify, include_addons=["mood"]) == EXIT_ROLLED_BACK
    report = modify.console.out.getvalue()
    assert "Mood analysis add-on could not be installed" in report
    assert "offline package index is missing mood" in " ".join(report.split())
    assert layout.pointer_path.read_bytes() == pointer_before
    assert layout.manifest_path.read_bytes() == manifest_before
    assert snapshot(layout.root, ignore=("logs/", "journal/")) == saved


def test_link_only_update_leaves_manager_programs_alone(
    sandbox: Path, machine: FakeMachine
) -> None:
    installed = _installed(sandbox, machine)
    manifest = installed.layout.read_manifest()
    assert manifest is not None and manifest.tools["fpcalc"].installed_by_setup
    manifest.options["program_route"] = "link-only"
    installed.layout.write_manifest(manifest)

    env = _prepare(sandbox, machine, (f"package:upgrade:{_package(installed.env)}",))
    session = make_session(env)
    source = make_minimal_source(sandbox / "update", "0.8.40")
    assert run_update(session, source_spec=str(source), update_tools=True) == EXIT_OK
    assert "Link only keeps external programs as they are" in session.console.out.getvalue()
    current = session.layout.read_manifest()
    assert current is not None and current.options["program_route"] == "link-only"
    assert current.active and current.versions[current.active].version == "0.8.40"


def test_a_manager_failure_cleans_up_its_new_package_before_continuing(
    sandbox: Path, machine: FakeMachine, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _prepare(sandbox, machine)
    session = make_session(env)
    package = _package(env)
    command = session.system.package_command
    actions: list[str] = []

    def fail_late(manager: str, action: str, name: str) -> CommandResult:
        result = command(manager, action, name)
        if name != package:
            return result
        actions.append(action)
        if action == "install":
            assert result.ok
            return replace(
                result, returncode=1, stderr="Synthetic error after writing the package."
            )
        return result

    monkeypatch.setattr(session.system, "package_command", fail_late)
    source = make_minimal_source(sandbox / "source", "0.8.57")
    assert run_install(session, _full_options(sandbox), source=source) == EXIT_OK
    assert actions == ["install", "uninstall"]
    manifest = session.layout.read_manifest()
    assert manifest is not None
    assert not manifest.tools["fpcalc"].installed_by_setup
    assert not SandboxSystemActions(env)._package_folder(package).exists()


def test_repair_retires_only_the_earlier_setup_command_even_when_nothing_else_is_wrong(
    sandbox: Path,
    machine: FakeMachine,
) -> None:
    from beatneat.installer.steps import _windows_runner

    session = _installed(sandbox, machine)
    folder = session.layout.bin
    legacy = folder / ("mp3-cleaner.cmd" if session.env.windows else "mp3-cleaner")
    legacy.write_bytes(
        (_windows_runner(session.env.python, folder) + "cli %*\r\n").encode()
        if session.env.windows
        else (
            b"#!/bin/sh\n"
            b'ROOT="$(cd "$(dirname "$0")/.." && pwd)"\n'
            b'ACTIVE="$(head -n 1 "$ROOT/current.txt")"\n'
            b'exec "$ROOT/versions/$ACTIVE/.venv/bin/python" -m mp3_cleaner "$@"\n'
        )
    )
    repair = make_session(session.env)
    assert run_repair(repair) == EXIT_OK
    assert not legacy.exists()
    assert "mp3-cleaner" in repair.console.out.getvalue()
    assert "beatneat-setup" in repair.console.out.getvalue()


def test_setup_respects_network_permission_and_scripted_choice(packaged_acoustid):
    from beatneat.installer.planner import settings_changes

    packaged_acoustid.write_bytes(b"A1b2C3d4E5")
    options = InstallOptions(online_lookups=False)
    secrets = Secrets()
    assert not settings_changes(options, secrets).get("acoustid_enabled")
    options.online_lookups = True
    changes = settings_changes(options, secrets)
    assert changes["online_lookup_enabled"] and changes["musicbrainz_enabled"]
    assert changes["acoustid_enabled"] and not changes.get("acoustid_credential_ref")
    assert "A1b2C3d4E5" not in repr(changes)
    packaged_acoustid.write_bytes(b"invalid")
    assert not settings_changes(options, secrets).get("acoustid_enabled")
    packaged_acoustid.write_bytes(b"A1b2C3d4E5")
    secrets.set("acoustid", ACOUSTID)
    assert (
        settings_changes(options, secrets)["acoustid_credential_ref"] == "keyring:beatneat/acoustid"
    )
