"""Exercise the native setup journal with real links and a disposable registry stub."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from beatneat.installer.windows_link import WINDOWS_APP_USER_MODEL_ID, set_shortcut_app_id

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows shell links")
PROJECT = Path(__file__).resolve().parents[3]
UPGRADE = PROJECT / "packaging/windows/brand-upgrade.ps1"


@pytest.fixture
def machine_paths(tmp_path: Path) -> dict[str, Path]:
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
    return paths


def _powershell(args: list[str], *, env: dict[str, str] | None = None) -> str:
    tool = shutil.which("powershell.exe")
    assert tool is not None
    result = subprocess.run(
        [tool, "-NoProfile", "-NonInteractive", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout.strip()


def _upgrade_args(paths: dict[str, Path], phase: str) -> list[str]:
    args = ["-ExecutionPolicy", "Bypass", "-File", str(UPGRADE), "-Phase", phase]
    for name, path in paths.items():
        args.extend((f"-{name}", str(path)))
    return args


def _upgrade(paths: dict[str, Path], phase: str) -> None:
    _powershell(_upgrade_args(paths, phase))


def _shortcut(path: Path, target: Path | None = None, arguments: str = "") -> tuple[str, str]:
    env = {**os.environ, "TEST_LINK": str(path)}
    if target is not None:
        env.update(TEST_TARGET=str(target), TEST_ARGS=arguments)
    script = (
        "$ErrorActionPreference='Stop';"
        "$link=(New-Object -ComObject WScript.Shell).CreateShortcut($env:TEST_LINK);"
        "if($env:TEST_TARGET){$link.TargetPath=$env:TEST_TARGET;"
        "$link.Arguments=$env:TEST_ARGS;$link.Save()};"
        "ConvertTo-Json -InputObject @($link.TargetPath,$link.Arguments) -Compress"
    )
    result = json.loads(_powershell(["-Command", script], env=env))
    return result[0], result[1]


def _app_id(path: Path) -> str:
    return _powershell(
        [
            "-Command",
            "$name=Split-Path -Leaf $env:TEST_LINK;"
            "$parent=Split-Path -LiteralPath $env:TEST_LINK;"
            "$folder=(New-Object -ComObject Shell.Application).NameSpace([string]$parent);"
            "$folder.ParseName($name).ExtendedProperty('System.AppUserModel.ID')",
        ],
        env={**os.environ, "TEST_LINK": str(path)},
    )


def _old_install(paths: dict[str, Path]) -> tuple[Path, dict[Path, bytes]]:
    old = paths["Destination"].with_name("MP3 Cleaner")
    old.mkdir(parents=True)
    exe = old / "MP3 Cleaner.exe"
    exe.write_bytes(b"synthetic old program")
    (old / "unins000.exe").write_bytes(b"synthetic old uninstaller")
    paths["RegistryFile"].write_text(
        json.dumps({"InstallLocation": str(old), "UninstallString": f'"{old / "unins000.exe"}"'}),
        encoding="utf-8",
    )
    links = [
        paths["Programs"] / "MP3 Cleaner.lnk",
        paths["Desktop"] / "MP3 Cleaner.lnk",
        paths["Startup"] / "MP3 Cleaner automation server.lnk",
        paths["Pins"] / "MP3 Cleaner.lnk",
    ]
    for link in links:
        arguments = "automation api --port 18554" if link.parent == paths["Startup"] else ""
        _shortcut(link, exe, arguments)
    return old, {path: path.read_bytes() for path in links}


def _new_install(paths: dict[str, Path]) -> None:
    root = paths["Destination"]
    for name in ("BeatNeat Desktop.exe", "beatneat.exe"):
        (root / name).write_bytes(b"synthetic new program")
    paths["RegistryFile"].write_text(
        json.dumps({"InstallLocation": str(root), "UninstallString": f'"{root / "unins000.exe"}"'}),
        encoding="utf-8",
    )
    _shortcut(paths["Programs"] / "BeatNeat.lnk", root / "BeatNeat Desktop.exe")


@pytest.mark.parametrize("launcher", ["BeatNeat Desktop.exe", "beatneat.exe", "mp3-cleaner.exe"])
def test_in_place_setup_refuses_before_copy_when_a_launcher_is_busy(
    machine_paths: dict[str, Path], launcher: str
) -> None:
    import _winapi

    root = machine_paths["Destination"]
    root.mkdir(parents=True)
    _new_install(machine_paths)
    (root / "mp3-cleaner.exe").write_bytes(b"earlier command")
    registry = machine_paths["RegistryFile"]
    shortcut = machine_paths["Programs"] / "BeatNeat.lnk"
    originals = {p: p.read_bytes() for p in (*root.iterdir(), registry, shortcut)}
    # An in-use image allows reads but prevents setup opening the file for writing.
    handle = _winapi.CreateFile(
        str(root / launcher), _winapi.GENERIC_READ, 1, 0, _winapi.OPEN_EXISTING, 0, 0
    )
    try:
        with pytest.raises(AssertionError, match="Close BeatNeat"):
            _upgrade(machine_paths, "Prepare")
    finally:
        _winapi.CloseHandle(handle)
    assert not (machine_paths["StateDirectory"] / "upgrade-User.json").exists()
    _upgrade(machine_paths, "Prepare")
    assert {p: p.read_bytes() for p in originals} == originals


def test_in_place_setup_refuses_a_redirected_console_before_checking_use(
    machine_paths: dict[str, Path],
) -> None:
    import _winapi

    root = machine_paths["Destination"]
    root.mkdir(parents=True)
    _new_install(machine_paths)
    console = root / "beatneat.exe"
    console.unlink()
    _winapi.CreateJunction(str(machine_paths["Programs"]), str(console))
    try:
        with pytest.raises(AssertionError, match="redirected"):
            _upgrade(machine_paths, "Prepare")
    finally:
        console.rmdir()


@pytest.mark.parametrize("stage", ["prepare", "copy", "publish"])
def test_abandoned_native_upgrade_restores_old_program_registration_and_links(
    machine_paths: dict[str, Path], tmp_path: Path, stage: str
) -> None:
    old, links = _old_install(machine_paths)
    registry = json.loads(machine_paths["RegistryFile"].read_text(encoding="utf-8"))
    unrelated = tmp_path / "synthetic-user-data.bin"
    unrelated.write_bytes(b"unrelated user data")

    _upgrade(machine_paths, "Prepare")
    startup = machine_paths["Startup"] / "MP3 Cleaner automation server.lnk"
    assert old.is_dir() and not startup.exists()
    if stage != "prepare":
        _new_install(machine_paths)
    if stage == "publish":
        _upgrade(machine_paths, "Publish")
        assert not old.exists()
    _upgrade(machine_paths, "Recover")
    _upgrade(machine_paths, "Recover")

    assert (old / "MP3 Cleaner.exe").read_bytes() == b"synthetic old program"
    assert json.loads(machine_paths["RegistryFile"].read_text(encoding="utf-8-sig")) == registry
    assert {path: path.read_bytes() for path in links} == links
    assert not machine_paths["Destination"].exists()
    assert not (machine_paths["Programs"] / "BeatNeat.lnk").exists()
    assert unrelated.read_bytes() == b"unrelated user data"


@pytest.mark.parametrize("block_recovery", [False, True])
def test_held_old_folder_after_copy_restores_the_previous_setup_before_exit(
    machine_paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch, block_recovery: bool
) -> None:
    """Hold the old folder open during Publish, as when the old app starts during copy."""
    old, links = _old_install(machine_paths)
    registry = json.loads(machine_paths["RegistryFile"].read_text(encoding="utf-8"))
    _upgrade(machine_paths, "Prepare")
    _new_install(machine_paths)
    receipt = machine_paths["StateDirectory"] / "upgrade-User.json"
    nonce = json.loads(receipt.read_bytes())["Nonce"]
    with monkeypatch.context() as patch:
        patch.chdir(old)  # Windows refuses the directory rename while the old folder is in use.
        with pytest.raises(AssertionError, match="Move"):
            _upgrade(machine_paths, "Publish")
        assert json.loads(receipt.read_bytes())["Stage"] == "publishing"
        if block_recovery:
            before = receipt.read_bytes()
            patch.chdir(machine_paths["Destination"])
            with pytest.raises(AssertionError, match="Move"):
                _upgrade(machine_paths, "Recover")
            assert receipt.read_bytes() == before
            assert (old / "MP3 Cleaner.exe").read_bytes() == b"synthetic old program"
            patch.chdir(old)
        _upgrade(machine_paths, "Recover")

    assert (old / "MP3 Cleaner.exe").read_bytes() == b"synthetic old program"
    assert json.loads(machine_paths["RegistryFile"].read_bytes()) == registry
    assert {path: path.read_bytes() for path in links} == links
    assert not receipt.exists()
    assert not (machine_paths["Programs"] / "BeatNeat.lnk").exists()
    assert not (machine_paths["Startup"] / "BeatNeat automation server.lnk").exists()
    new = machine_paths["Destination"]
    assert not new.exists()
    interrupted = new.with_name(f"{new.name}.interrupted-{nonce}")
    assert (interrupted / "BeatNeat Desktop.exe").read_bytes() == b"synthetic new program"
    _upgrade(machine_paths, "Recover")
    assert not new.exists() and interrupted.is_dir()


def test_committed_upgrade_retargets_the_pin_and_restores_server_sign_in(
    machine_paths: dict[str, Path],
) -> None:
    old, links = _old_install(machine_paths)
    unrelated = machine_paths["Programs"] / "Song Shelf.lnk"
    _shortcut(unrelated, old / "MP3 Cleaner.exe", "--safe-mode")
    unrelated_bytes = unrelated.read_bytes()
    pin = machine_paths["Pins"] / "MP3 Cleaner.lnk"
    set_shortcut_app_id(pin)
    assert _app_id(pin) == WINDOWS_APP_USER_MODEL_ID

    _upgrade(machine_paths, "Prepare")
    _new_install(machine_paths)
    _upgrade(machine_paths, "Publish")
    _upgrade(machine_paths, "Commit")
    _upgrade(machine_paths, "Recover")

    root = machine_paths["Destination"]
    assert _shortcut(pin) == (str(root / "BeatNeat Desktop.exe"), "")
    assert _app_id(pin) == WINDOWS_APP_USER_MODEL_ID
    startup = machine_paths["Startup"] / "BeatNeat automation server.lnk"
    assert _shortcut(startup) == (
        str(root / "BeatNeat Desktop.exe"),
        "automation api --port 18554",
    )
    assert all(not path.exists() or path == pin for path in links)
    assert not old.exists()
    assert unrelated.read_bytes() == unrelated_bytes


@pytest.mark.parametrize(
    "case", ["occupied shortcut", "lookalike shortcut", "unexpected old program file"]
)
def test_native_upgrade_leaves_unowned_entries_untouched(
    machine_paths: dict[str, Path], case: str
) -> None:
    old, links = _old_install(machine_paths)
    if case in {"occupied shortcut", "lookalike shortcut"}:
        unowned = machine_paths["Programs"] / "BeatNeat.lnk"
        if case == "lookalike shortcut":
            _shortcut(unowned, machine_paths["Destination"] / "BeatNeat Desktop.exe")
        else:
            _shortcut(unowned, old / "MP3 Cleaner.exe", "--safe-mode")
        expected = "Another shortcut occupies"
    else:
        unowned = old / "my own settings.txt"
        unowned.write_bytes(b"this does not belong to setup")
        expected = "outside the installed program"
    original = unowned.read_bytes()

    with pytest.raises(AssertionError, match=expected):
        _upgrade(machine_paths, "Prepare")

    assert old.is_dir() and unowned.read_bytes() == original
    assert all(path.read_bytes() == previous for path, previous in links.items())
    assert not machine_paths["Destination"].exists()


def test_missing_registration_names_the_active_uninstaller_but_never_runs_it(
    machine_paths: dict[str, Path],
) -> None:
    _old_install(machine_paths)
    _upgrade(machine_paths, "Prepare")
    _new_install(machine_paths)
    _upgrade(machine_paths, "Publish")
    _upgrade(machine_paths, "Commit")
    root = machine_paths["Destination"]
    active = root / "unins000.exe"
    active.write_bytes(b"synthetic active uninstaller")
    active.with_suffix(".dat").write_bytes(b"synthetic active data")
    # Running the *saved* program's uninstaller removes the shared registration.
    machine_paths["RegistryFile"].unlink()
    link = machine_paths["Programs"] / "BeatNeat.lnk"
    before = link.read_bytes()

    def refusal() -> str:
        with pytest.raises(AssertionError) as failed:
            _upgrade(machine_paths, "Prepare")
        assert not machine_paths["RegistryFile"].exists()
        assert active.read_bytes() == b"synthetic active uninstaller"
        # Inno displays only the first error line.
        return str(failed.value).splitlines()[0]

    message = refusal()
    assert str(active) in message
    assert "keep the saved version and your data" in message
    assert "run setup again" in message
    assert ".previous-" not in message
    assert link.read_bytes() == before
    # A planted link or a copied record cannot direct someone to another program.
    _shortcut(link, root / "BeatNeat Desktop.exe", "--other")
    assert "unins000" not in refusal()
    _shortcut(link, root / "BeatNeat Desktop.exe")
    record = root / ".beatneat-previous.json"
    saved = json.loads(record.read_text(encoding="utf-8"))
    saved["New"] = str(root.with_name("Other"))
    record.write_text(json.dumps(saved), encoding="utf-8")
    assert "unins000" not in refusal()


@pytest.fixture(scope="module")
def native_image(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    """Use real Windows version resources. Never launch the synthetic image."""
    image = tmp_path_factory.mktemp("image") / "beatneat.exe"
    _powershell(
        [
            "-Command",
            """
            $ErrorActionPreference = 'Stop'
        Add-Type -OutputAssembly $env:TEST_IMAGE -OutputType ConsoleApplication -TypeDefinition @'
using System.Reflection;
[assembly: AssemblyCompany("DanTheRealMan")]
[assembly: AssemblyTitle("BeatNeat")]
[assembly: AssemblyProduct("BeatNeat")]
[assembly: AssemblyVersion("0.8.68.0")]
public class Placeholder { public static void Main() { } }
'@
            """,
        ],
        env={**os.environ, "TEST_IMAGE": str(image)},
    )
    return image.read_bytes()


@pytest.fixture
def unregistered(machine_paths: dict[str, Path], native_image: bytes) -> dict[str, Path]:
    root = machine_paths["Destination"]
    (root / "_internal").mkdir(parents=True)
    (root / "_internal" / "runtime.dll").write_bytes(b"synthetic")
    for name in ("BeatNeat Desktop.exe", "beatneat.exe", "mp3-cleaner.exe", "unins000.exe"):
        (root / name).write_bytes(native_image)
    (root / "unins000.dat").write_bytes(b"synthetic")
    record = {
        "Version": 1,
        "Scope": "User",
        "Nonce": "a" * 32,
        "Old": str(root.with_name("Earlier")),
        "New": str(root),
        "SignIn": False,
        "SignInHash": "",
        "Files": {"MP3 Cleaner.exe": "b" * 64},
    }
    (root / ".beatneat-previous.json").write_text(json.dumps(record), encoding="utf-8")
    menu = machine_paths["Programs"] / "BeatNeat.lnk"
    _powershell(
        [
            "-Command",
            "$link=(New-Object -ComObject WScript.Shell).CreateShortcut($env:TEST_LINK);"
            "$link.TargetPath=$env:TEST_TARGET;$link.WorkingDirectory=$env:TEST_ROOT;$link.Save()",
        ],
        env={
            **os.environ,
            "TEST_LINK": str(menu),
            "TEST_TARGET": str(root / "BeatNeat Desktop.exe"),
            "TEST_ROOT": str(root),
        },
    )
    set_shortcut_app_id(menu)
    shutil.copyfile(menu, machine_paths["Desktop"] / menu.name)
    return machine_paths


def _fixture_contents(folder: Path) -> dict[Path, bytes]:
    return {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}


@pytest.mark.parametrize("desktop", ["owned", "absent", "not requested"])
def test_repair_without_registration_admits_only_the_verified_copy(
    unregistered: dict[str, Path], tmp_path: Path, desktop: str
) -> None:
    icon = unregistered["Desktop"] / "BeatNeat.lnk"
    args = _upgrade_args(unregistered, "Prepare")
    if desktop == "absent":
        icon.unlink()
    if desktop == "not requested":
        _shortcut(icon, tmp_path / "Personal.exe")
        args.append("-SkipDesktop")
    before = _fixture_contents(tmp_path)
    expected = hashlib.sha256(
        (unregistered["Destination"] / "beatneat.exe").read_bytes()
    ).hexdigest()
    assert _powershell(args).lower().splitlines() == ["restore-registration", f"retire-{expected}"]
    # Only Inno, after the checks, can write the registration and install files.
    assert _fixture_contents(tmp_path) == before


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("arguments", "arguments"),
        ("personal", "identity"),
        ("missing shortcut", "Start menu"),
        ("two copies", "target"),
        ("moved", "folder"),
        ("wrong scope", "account"),
        ("overlapping programs", "record"),
        ("inconsistent sign-in", "record"),
        ("incomplete inventory", "record"),
        ("empty runtime", "runtime"),
        ("extra uninstaller", "uninstall"),
        ("missing uninstall data", "uninstall"),
        ("incomplete registration", "incomplete"),
        ("replaced launcher", "program version"),
        ("mismatched commands", "commands"),
        ("redirected", "redirected"),
        ("busy", "Close BeatNeat"),
    ],
)
def test_uncertain_unregistered_repair_names_the_conflict_and_changes_nothing(
    unregistered: dict[str, Path], tmp_path: Path, change: str, reason: str
) -> None:
    import _winapi

    root = unregistered["Destination"]
    menu = unregistered["Programs"] / "BeatNeat.lnk"
    icon = unregistered["Desktop"] / menu.name
    program = root / "BeatNeat Desktop.exe"
    junction = root / "_internal" / "other"
    handle = None
    if change == "arguments":
        _shortcut(icon, program, "--safe-mode")
    elif change == "personal":
        menu.unlink()
        _shortcut(menu, program)
    elif change == "missing shortcut":
        menu.unlink()
    elif change == "two copies":
        other = tmp_path / "Other"
        shutil.copytree(root, other)
        _shortcut(icon, other / program.name)
    elif change in (
        "moved",
        "wrong scope",
        "overlapping programs",
        "inconsistent sign-in",
        "incomplete inventory",
    ):
        path = root / ".beatneat-previous.json"
        record = json.loads(path.read_bytes())
        if change == "moved":
            record["New"] = str(tmp_path / "Before")
        elif change == "wrong scope":
            record["Scope"] = "Machine"
        elif change == "overlapping programs":
            record["Old"] = str(root / "Earlier")
        elif change == "inconsistent sign-in":
            record["SignIn"] = True
        else:
            record["Files"]["_internal/data.dll"] = "missing digest"
        path.write_text(json.dumps(record), encoding="utf-8")
    elif change == "empty runtime":
        (root / "_internal" / "runtime.dll").unlink()
    elif change == "extra uninstaller":
        shutil.copyfile(root / "unins000.exe", root / "unins001.exe")
    elif change == "missing uninstall data":
        (root / "unins000.dat").unlink()
    elif change == "incomplete registration":
        unregistered["RegistryFile"].write_text('{"DisplayName":"BeatNeat"}', encoding="utf-8")
    elif change == "replaced launcher":
        program.write_bytes(b"another program")
    elif change == "mismatched commands":
        with (root / "beatneat.exe").open("ab") as stream:
            stream.write(b"altered")
    elif change == "redirected":
        _winapi.CreateJunction(str(unregistered["Programs"]), str(junction))
    elif change == "busy":
        handle = _winapi.CreateFile(
            str(program), _winapi.GENERIC_READ, 1, 0, _winapi.OPEN_EXISTING, 0, 0
        )
    try:
        before = _fixture_contents(tmp_path)
        with pytest.raises(AssertionError) as refusal:
            _upgrade(unregistered, "Prepare")
        assert reason in str(refusal.value).splitlines()[0]
        assert _fixture_contents(tmp_path) == before
    finally:
        if handle is not None:
            _winapi.CloseHandle(handle)
        if change == "redirected":
            junction.rmdir()


def test_repair_requires_inno_to_restore_the_checked_installation(
    unregistered: dict[str, Path], tmp_path: Path
) -> None:
    root = unregistered["Destination"]
    publish = [*_upgrade_args(unregistered, "Publish"), "-RestoreRegistration"]
    for location in (None, tmp_path / "Elsewhere", root):
        if location:
            registration = {
                "InstallLocation": str(location),
                "UninstallString": f'"{location / "unins000.exe"}"',
            }
            unregistered["RegistryFile"].write_text(json.dumps(registration), encoding="utf-8")
        if location == root:
            _powershell(publish)
        else:
            with pytest.raises(AssertionError, match="Installed apps"):
                _powershell(publish)


@pytest.mark.parametrize("slot", ["Programs", "Desktop"])
def test_repair_rechecks_shortcuts_after_copy_without_replacing_a_personal_edit(
    unregistered: dict[str, Path], tmp_path: Path, slot: str
) -> None:
    root = unregistered["Destination"]
    _upgrade(unregistered, "Prepare")
    command = {"InstallLocation": str(root), "UninstallString": str(root / "unins000.exe")}
    unregistered["RegistryFile"].write_text(json.dumps(command), encoding="utf-8")
    _shortcut(unregistered[slot] / "BeatNeat.lnk", root / "BeatNeat Desktop.exe", "--custom")
    before = _fixture_contents(tmp_path)
    publish = [*_upgrade_args(unregistered, "Publish"), "-RestoreRegistration"]
    with pytest.raises(AssertionError, match="arguments"):
        _powershell(publish)
    if slot == "Desktop":
        _powershell([*publish, "-SkipDesktop"])
    assert _fixture_contents(tmp_path) == before


def test_windows_setup_skips_new_sign_in_choices_when_restoring_registration() -> None:
    setup = UPGRADE.with_name("beatneat.iss").read_text(encoding="utf-8")
    assert "if PageID = ServerPage.ID then Result := not FirstInstall" in setup
    assert "if PageID = SignInPage.ID then Result := not FirstInstall" in setup
    assert "if RestoringRegistration then FreshInteractive := False" in setup
    assert "' -RestoreRegistration'" in setup


def test_inno_keeps_present_shortcuts_during_the_registration_repair() -> None:
    setup = UPGRADE.with_name("beatneat.iss").read_text(encoding="utf-8")
    icons = setup.split("[Icons]", 1)[1].split("[Tasks]", 1)[0]
    assert "Check: CreateStartMenuShortcut" in icons
    assert "Check: CreateDesktopShortcut" in icons
    assert "Result := not RestoringRegistration;" in setup
    assert r"not FileExists(ExpandConstant('{autodesktop}\BeatNeat.lnk'))" in setup


def test_new_setup_refuses_an_unowned_nonempty_program_folder(
    machine_paths: dict[str, Path],
) -> None:
    folder = machine_paths["Destination"]
    folder.mkdir(parents=True)
    unowned = folder / "my own settings.txt"
    unowned.write_bytes(b"unrelated application data")

    with pytest.raises(AssertionError, match="program folder is not empty"):
        _upgrade(machine_paths, "Prepare")

    assert unowned.read_bytes() == b"unrelated application data"
    assert not machine_paths["RegistryFile"].exists()


def test_start_afresh_archives_only_the_reviewed_stale_receipt(
    machine_paths: dict[str, Path],
) -> None:
    import hashlib

    old, _ = _old_install(machine_paths)
    _upgrade(machine_paths, "Prepare")
    program = old / "MP3 Cleaner.exe"
    program.write_bytes(b"newer installation outside setup")
    receipt = machine_paths["StateDirectory"] / "upgrade-User.json"
    recorded = receipt.read_bytes()
    digest = hashlib.sha256(recorded).hexdigest()
    with pytest.raises(AssertionError, match="old program changed") as error:
        _upgrade(machine_paths, "Recover")
    assert digest in str(error.value).lower()
    args = [*_upgrade_args(machine_paths, "StartAfresh"), "-ReceiptDigest"]
    with pytest.raises(AssertionError, match="receipt changed"):
        _powershell([*args, "0" * 64])
    assert receipt.read_bytes() == recorded
    _powershell([*args, digest])
    assert not receipt.exists()
    archives = list(receipt.parent.glob("upgrade-User.*.previous.json"))
    assert [path.read_bytes() for path in archives] == [recorded]
    assert program.read_bytes() == b"newer installation outside setup"
    _upgrade(machine_paths, "Recover")


def test_unrequested_desktop_link_is_ignored_even_during_recovery(
    machine_paths: dict[str, Path],
) -> None:
    old, _ = _old_install(machine_paths)
    desktop = machine_paths["Desktop"]
    foreign = desktop / "BeatNeat.lnk"
    _shortcut(foreign, old / "MP3 Cleaner.exe", "--safe-mode")
    before = {item: item.read_bytes() for item in desktop.iterdir()}
    _powershell([*_upgrade_args(machine_paths, "Prepare"), "-SkipDesktop"])
    _new_install(machine_paths)
    _upgrade(machine_paths, "Recover")
    assert {item: item.read_bytes() for item in desktop.iterdir()} == before


@pytest.mark.parametrize(
    ("result", "message"),
    [
        ("once", "Try again"),
        ("twice", "signing out and back in"),
        ("empty", "signing out and back in"),
        ("unknown", "signing out and back in"),
        ("busy", "Close BeatNeat"),
        ("idle", "Idle"),
        ("other", "Idle"),
    ],
)
def test_native_process_query_never_turns_unknown_into_idle(
    tmp_path: Path, result: str, message: str
) -> None:
    # Evaluate only the guard, with no real process discovery or registry.
    script = r"""
    $ErrorActionPreference = 'Stop'
    $ast = [Management.Automation.Language.Parser]::ParseFile(
        $env:UPGRADE_SCRIPT, [ref]$null, [ref]$null)
    $guard = $ast.Find({param($n)
        $n -is [Management.Automation.Language.FunctionDefinitionAst] -and
        $n.Name -eq 'Assert-Stopped'
    }, $true).Body.GetScriptBlock()
    $script:calls = 0
    function Get-CimInstance {
        $script:calls++
        if ($env:RESULT_KIND -eq 'twice' -or
            ($env:RESULT_KIND -eq 'once' -and $script:calls -eq 1)) {
            throw 'Internal discovery detail'
        }
        if ($env:RESULT_KIND -eq 'empty') { return }
        [pscustomobject]@{ProcessId=$PID; Name='powershell.exe'; ExecutablePath='shell'}
        $exe = Join-Path $env:TRIAL_ROOT 'beatneat.exe'
        if ($env:RESULT_KIND -eq 'unknown') { $exe = $null }
        if ($env:RESULT_KIND -eq 'other') {
            $exe = Join-Path $env:TRIAL_ROOT 'elsewhere\beatneat.exe'
        }
        if ($env:RESULT_KIND -in @('busy','unknown','other')) {
            [pscustomobject]@{ProcessId=($PID+1); Name='beatneat.exe'; ExecutablePath=$exe}
        }
    }
    # The extracted body excludes the function's parameter declaration.
    $Directory = $env:TRIAL_ROOT
    try { & $guard; Write-Output 'Idle' } catch { Write-Output $_.Exception.Message }
    Write-Output $script:calls
    """
    output = _powershell(
        ["-Command", script],
        env={
            **os.environ,
            "UPGRADE_SCRIPT": str(UPGRADE),
            "RESULT_KIND": result,
            "TRIAL_ROOT": str(tmp_path),
        },
    )
    assert message in output
    assert output.endswith("1" if result in {"busy", "idle", "other"} else "2")
    assert "Internal discovery detail" not in output
    if result == "once":
        assert "signing out" not in output


def test_only_cloud_placeholders_are_safe_for_a_desktop_shortcut() -> None:
    # Stand in for Windows placeholder tags. Never require a signed-in OneDrive account.
    script = """
    $ErrorActionPreference = 'Stop'
    $ast = [Management.Automation.Language.Parser]::ParseFile(
        $env:UPGRADE_SCRIPT, [ref]$null, [ref]$null)
    $decision = $ast.Find({param($n)
        $n -is [Management.Automation.Language.FunctionDefinitionAst] -and
        $n.Name -eq 'Test-CloudTag'
    }, $true).Body.GetScriptBlock()
    $read = $ast.Find({param($n)
        $n -is [Management.Automation.Language.FunctionDefinitionAst] -and
        $n.Name -eq 'Get-DesktopReparseTag'
    }, $true).Body.GetScriptBlock()
    if ((& $read $env:UPGRADE_SCRIPT) -ne 0) { throw 'Unexpected setup source reparse tag' }
    foreach ($tag in @('9000001A','9000F01A','A0000003','A000000C','00000000','8000001B')) {
        & $decision ([Convert]::ToUInt32($tag, 16))
    }
    """
    output = _powershell(["-Command", script], env={**os.environ, "UPGRADE_SCRIPT": str(UPGRADE)})
    assert output.splitlines() == ["True", "True", "False", "False", "False", "False"]


def test_native_upgrade_preserves_a_program_receipt_and_names_the_way_back(
    machine_paths: dict[str, Path],
) -> None:
    import hashlib

    old, _ = _old_install(machine_paths)
    libraries = old / "_internal"
    libraries.mkdir()
    (libraries / "runtime.dll").write_bytes(b"runtime")
    _upgrade(machine_paths, "Prepare")
    _new_install(machine_paths)
    _upgrade(machine_paths, "Publish")
    nonce = _powershell(_upgrade_args(machine_paths, "Commit"))
    root = machine_paths["Destination"]
    saved = json.loads((root / ".beatneat-previous.json").read_text(encoding="utf-8"))
    assert saved["New"] == str(root) and saved["Old"] == str(old)
    assert saved["Nonce"] == nonce and len(nonce) == 32
    assert saved["Scope"] == "User" and saved["SignIn"] is True
    assert saved["Files"]["_internal/runtime.dll"] == hashlib.sha256(b"runtime").hexdigest()
    assert (Path(f"{old}.previous-{nonce}") / "MP3 Cleaner.exe").is_file()
    assert not (root / ".beatneat-upgrade").exists()
    script = UPGRADE.with_name("beatneat.iss").read_text(encoding="utf-8")
    assert all(text in script for text in ("wpFinished", "MCP", "Task Scheduler", ".previous-"))


def test_interrupted_upgrade_offers_to_put_back_only_the_exact_server_entry(
    machine_paths: dict[str, Path],
) -> None:
    from beatneat.installer.native_sign_in import recover_sign_in

    _old_install(machine_paths)
    _upgrade(machine_paths, "Prepare")
    _new_install(machine_paths)
    program = machine_paths["Destination"]
    state = machine_paths["StateDirectory"]
    folder = machine_paths["Startup"]
    entry = folder / "BeatNeat automation server.lnk"
    saved = state / "upgrade-User.json"
    previous = saved.read_bytes()
    assert not recover_sign_in(program, state, folder, confirm=lambda _: False)
    assert not entry.exists()
    receipt = json.loads(previous)
    receipt["StartupAfter"] = "Zm9yZWlnbg=="
    saved.write_text(json.dumps(receipt), encoding="utf-8")
    with pytest.raises(ValueError, match="sign-in"):
        recover_sign_in(program, state, folder, confirm=pytest.fail)
    saved.write_bytes(previous)

    def race(_: Path) -> bool:
        entry.write_bytes(b"someone else's shortcut")
        return True

    assert not recover_sign_in(program, state, folder, confirm=race)
    assert entry.read_bytes() == b"someone else's shortcut"
    entry.unlink()
    assert recover_sign_in(program, state, folder, confirm=lambda _: True)
    assert _shortcut(entry) == (
        str(program / "BeatNeat Desktop.exe"),
        "automation api --port 18554",
    )
    assert not recover_sign_in(program, state, folder, confirm=pytest.fail)
    _upgrade(machine_paths, "Recover")
    assert not entry.exists()
    assert (folder / "MP3 Cleaner automation server.lnk").is_file()


@pytest.mark.parametrize("change", ["unchanged", "changed", "foreign", "junction"])
def test_mixed_native_installation_requires_exact_ownership(
    machine_paths: dict[str, Path], change: str
) -> None:
    import _winapi

    root = machine_paths["Destination"]
    internal = root / "_internal"
    internal.mkdir(parents=True)
    assets = internal / "mp3_cleaner" / "assets"
    assets.mkdir(parents=True)
    icons = (assets / "mp3-cleaner.ico", assets / "mp3-cleaner.svg")
    for icon in icons:
        icon.write_bytes(b"previous icon")
    old = root / "MP3 Cleaner.exe"
    for name in (
        "BeatNeat Desktop.exe",
        "mp3-cleaner.exe",
        "beatneat.exe",
        old.name,
        "unins000.exe",
    ):
        (root / name).write_bytes(b"program")
    registry = {"InstallLocation": str(root), "UninstallString": str(root / "unins000.exe")}
    machine_paths["RegistryFile"].write_text(json.dumps(registry), encoding="utf-8")
    if change in {"foreign", "junction"}:
        other = root / "unrelated.txt"
        if change == "foreign":
            other.write_bytes(b"mine")
        else:
            _winapi.CreateJunction(str(machine_paths["Programs"]), str(internal / "redirect"))
        try:
            with pytest.raises(AssertionError, match=r"repair|redirected"):
                _upgrade(machine_paths, "Prepare")
        finally:
            if change == "junction":
                (internal / "redirect").rmdir()
        assert old.is_file()
        return
    digest = _powershell(_upgrade_args(machine_paths, "Prepare"))
    assert len(digest) == 64
    assert old.is_file()
    # The installer copies the new _internal tree between Prepare and Commit.
    for icon in icons:
        icon.write_bytes(b"new artwork")
    args = [*_upgrade_args(machine_paths, "Commit"), "-RepairDigest", digest]
    if change == "changed":
        old.write_bytes(b"replaced")
        with pytest.raises(AssertionError, match="changed"):
            _powershell(args)
        assert old.read_bytes() == b"replaced"
    else:
        _powershell(args)
        assert not old.exists()
        assert all(icon.read_bytes() == b"new artwork" for icon in icons)
        assert (root / "beatneat.exe").read_bytes() == b"program"


def test_uninstall_distinguishes_a_broken_program_from_a_refusal() -> None:
    script = (UPGRADE.parent / "beatneat.iss").read_text(encoding="utf-8")
    uninstall = script.split("function InitializeUninstall", 1)[1].split(
        "function PreferredProgramDirectory", 1
    )[0]
    assert "uninstall-check-started" in uninstall
    assert "Run setup again" in uninstall
    assert "MB_DEFBUTTON2" in uninstall
    assert r"DeleteFile(ExpandConstant('{app}\.beatneat-previous.json'))" in uninstall


def test_native_script_compiles_with_a_synthetic_bundle(tmp_path: Path) -> None:
    """ISCC processes Pascal and preprocessor directives which text checks cannot verify."""
    import tomllib

    compiler = shutil.which("ISCC.exe")
    if compiler is None:
        for name in ("LOCALAPPDATA", "ProgramFiles(x86)", "ProgramFiles"):
            if not os.environ.get(name):
                continue
            folder = Path(os.environ[name])
            if name == "LOCALAPPDATA":
                folder /= "Programs"
            candidate = folder / "Inno Setup 6" / "ISCC.exe"
            if candidate.is_file():
                compiler = str(candidate)
                break
    if compiler is None:
        pytest.skip("Inno Setup 6 compiler is not installed")
    bundle = tmp_path / "synthetic bundle"
    bundle.mkdir()
    (bundle / "_internal").mkdir()
    (bundle / "_internal" / "example.txt").write_bytes(b"synthetic")
    (bundle / "BeatNeat Desktop.exe").write_bytes(b"synthetic desktop")
    (bundle / "beatneat.exe").write_bytes(b"synthetic console")
    version = tomllib.loads((PROJECT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "version"
    ]
    result = subprocess.run(
        [
            compiler,
            "/Q",
            f"/DAppVersion={version}",
            f"/DBundleRoot={bundle}",
            f"/O{tmp_path}",
            "/Fsynthetic",
            str(UPGRADE.with_name("beatneat.iss")),
        ],
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "synthetic.exe").is_file()


def test_unregistered_repair_requires_both_commands_only_for_earlier_builds(
    unregistered: dict[str, Path],
    native_image: bytes,
) -> None:
    root = unregistered["Destination"]
    (root / "mp3-cleaner.exe").unlink()
    with pytest.raises(AssertionError, match="missing"):
        _upgrade(unregistered, "Prepare")
    # Change only the synthetic file's version strings, never launch it.
    current = native_image.replace("0.8.68.0".encode("utf-16-le"), "0.8.69.0".encode("utf-16-le"))
    assert current != native_image
    for name in ("BeatNeat Desktop.exe", "beatneat.exe"):
        (root / name).write_bytes(current)
    assert _powershell(_upgrade_args(unregistered, "Prepare")) == "restore-registration"


@pytest.mark.parametrize(
    "change", ["owned", "changed", "personal", "hard link", "missing", "registration"]
)
def test_only_the_verified_old_console_is_retired_at_commit(
    unregistered: dict[str, Path], change: str, native_image: bytes
) -> None:
    root = unregistered["Destination"]
    registration = {"InstallLocation": str(root), "UninstallString": str(root / "unins000.exe")}
    unregistered["RegistryFile"].write_text(json.dumps(registration), encoding="utf-8")
    alias = root / "mp3-cleaner.exe"
    if change == "personal":
        alias.write_bytes(b"personal command")
    elif change == "missing":
        alias.unlink()
    before = _fixture_contents(root)
    proof = _powershell(_upgrade_args(unregistered, "Prepare"))
    assert _fixture_contents(root) == before
    if change in {"personal", "missing"}:
        assert not proof
        _upgrade(unregistered, "Commit")
        assert _fixture_contents(root) == before
        return
    expected = hashlib.sha256(native_image).hexdigest()
    assert proof.lower() == f"retire-{expected}"
    # Simulate the installation step. Only Commit may remove the old command.
    (root / "beatneat.exe").write_bytes(b"new program")
    if change == "hard link":
        os.link(alias, root / "mine.exe")
    if change == "changed":
        alias.write_bytes(b"personal")
    if change == "registration":
        unregistered["RegistryFile"].write_text("{}", encoding="utf-8")
    args = [*_upgrade_args(unregistered, "Commit"), "-RetireDigest", expected]
    if change == "registration":
        with pytest.raises(AssertionError, match="registration"):
            _powershell(args)
    else:
        _powershell(args)
    if change == "owned":
        assert not alias.exists()
    else:
        assert alias.read_bytes() == (b"personal" if change == "changed" else native_image)
    assert (root / "beatneat.exe").read_bytes() == b"new program"


def test_a_later_personal_copy_is_not_a_setup_wrapper(
    unregistered: dict[str, Path], native_image: bytes
) -> None:
    root = unregistered["Destination"]
    registration = {"InstallLocation": str(root), "UninstallString": str(root / "unins000.exe")}
    unregistered["RegistryFile"].write_text(json.dumps(registration), encoding="utf-8")
    current = native_image.replace("0.8.68.0".encode("utf-16-le"), "0.8.69.0".encode("utf-16-le"))
    for name in ("BeatNeat Desktop.exe", "beatneat.exe", "mp3-cleaner.exe"):
        (root / name).write_bytes(current)
    assert not _powershell(_upgrade_args(unregistered, "Prepare"))
    _upgrade(unregistered, "Commit")
    assert (root / "mp3-cleaner.exe").read_bytes() == current
