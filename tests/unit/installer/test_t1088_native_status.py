"""Native sign-in changes simulated in two isolated startup folders."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest
from tests.unit.installer.test_guided_commands import _context

from beatneat.installer import native_status
from beatneat.installer.native_status import Choice, NativeStatus
from beatneat.installer.sign_in_file import Image
from beatneat.installer.system import ShortcutSpec


class FakeRun:
    value: Image | None = None

    def read(self) -> Image | None:
        return self.value

    def write(self, expected: Image | None, new: Image | None) -> None:
        if self.value != expected:
            raise OSError("other writer")
        self.value = new


def _native(tmp_path: Path) -> NativeStatus:
    ctx = _context(tmp_path, "win32")
    root = ctx.layout.root
    root.mkdir(parents=True)
    (root / "BeatNeat Desktop.exe").touch()
    (root / "beatneat.exe").touch()
    sandbox = ctx.env.sandbox
    assert sandbox
    return NativeStatus(
        root,
        sandbox / "state",
        sandbox / "user",
        sandbox / "common",
        "alice",
        ctx.system,
        FakeRun(),
        sandbox,
    )


@pytest.mark.parametrize(
    ("icon", "server", "args"),
    [
        (False, False, None),
        (False, True, ("automation", "api", "--port", "18881", "--status-origin", "menu")),
        (True, False, ("tray", "--port", "18881")),
        (True, True, ("tray", "--start-server", "--port", "18881")),
    ],
)
def test_native_choices_have_one_or_no_start(
    tmp_path: Path, icon: bool, server: bool, args: tuple[str, ...] | None
) -> None:
    app = _native(tmp_path)
    expected = Choice(True, icon, server, 18881)
    app.change(app.review(), expected)
    review = app.review()
    assert review.choice == expected
    assert not list(app.startup.glob("*.lnk"))
    if args:
        assert review.entry
        expected_command = f'"{app.root / "BeatNeat Desktop.exe"}" ' + " ".join(args)
        assert review.entry.data.decode("utf-16-le") == expected_command
    else:
        assert not review.entry
    app.remove()
    assert not app.run_key.read() and not app.receipt.exists()


def test_missing_program_leaves_no_broken_shortcut_at_login(tmp_path: Path) -> None:
    app = _native(tmp_path)
    app.install("both")
    program = app.root / "BeatNeat Desktop.exe"
    program.unlink()
    # A machine uninstall never edits a personal entry. A direct HKCU Run command
    # has no shell link to resolve, search for or prompt about when the file is gone.
    entry = app.run_key.read()
    assert (
        entry and entry.data.decode("utf-16-le") == f'"{program}" tray --start-server --port 8765'
    )
    assert not list(app.startup.glob("*.lnk"))


def test_link_edits_and_account_changes_block_removal(tmp_path: Path) -> None:
    app = _native(tmp_path)
    app.change(app.review(), Choice(True, True, True))
    with pytest.raises(OSError):
        replace(app, account="bob").remove()
    previous = app.review()
    assert previous.entry
    edited = Image(previous.entry.data + b"  ", 0)
    app.run_key.write(previous.entry, edited)
    with pytest.raises(OSError):
        app.change(previous, Choice())
    with pytest.raises(OSError):
        app.remove()
    assert app.run_key.read() == edited


def test_existing_or_deleted_entry_is_not_recreated_on_setup(tmp_path: Path) -> None:
    app = _native(tmp_path)
    app.install("server")
    before = app.run_key.read()
    assert before
    app.install("both")
    assert app.run_key.read() == before
    app.run_key.write(before, None)
    app.install("both")
    assert not app.run_key.read()
    assert app.review().deleted
    app.change(app.review(), Choice(True, True, False))
    assert app.run_key.read()


def _legacy(app: NativeStatus, machine: bool) -> Path:
    link = (app.common if machine else app.startup) / "BeatNeat automation server.lnk"
    app.system.create_shortcut(
        ShortcutSpec(
            str(link),
            str(app.root / "BeatNeat Desktop.exe"),
            ("automation", "api", "--port", "18882"),
        )
    )
    (app.root / ".beatneat-previous.json").write_text(
        json.dumps(
            {
                "Version": 1,
                "Scope": "Machine" if machine else "User",
                "Old": str(app.root.parent / "old"),
                "New": str(app.root),
                "Nonce": "a" * 32,
                "SignIn": True,
                "Files": {"MP3 Cleaner.exe": "b" * 64},
                "SignInHash": hashlib.sha256(link.read_bytes()).hexdigest().upper(),
            }
        )
    )
    return link


def test_common_starter_stays_fixed_and_personal_icon_only_watches(tmp_path: Path) -> None:
    app = _native(tmp_path)
    common = _legacy(app, True)
    before = common.read_bytes()
    current = app.review()
    assert current.common and current.choice.server and current.choice.port == 18882
    with pytest.raises(OSError):
        app.change(current, Choice())
    app.change(current, Choice(True, True, True, 18882))
    own = app.run_key.read()
    assert own and own.data.decode("utf-16-le").endswith(" tray --port 18882")
    app.remove()
    assert common.read_bytes() == before


def test_migrated_user_entry_retains_port(tmp_path: Path) -> None:
    app = _native(tmp_path)
    link = _legacy(app, False)
    current = app.review()
    assert current.choice == Choice(True, False, True, 18882)
    app.change(current, Choice(True, True, True, 18882))
    assert not link.exists()
    assert app.run_key.read() and app.review().choice.port == 18882


@pytest.mark.parametrize("after", [True, False])
def test_interrupted_setup_restores_exact_previous_bytes(tmp_path: Path, after: bool) -> None:
    app = _native(tmp_path)
    app.install("server")
    initial = app.review()
    before = app.run_key.read()
    real = app.run_key.write

    def interruption(*args: object) -> None:
        if after:
            real(*args)
        raise KeyboardInterrupt()

    with (
        patch.object(app.run_key, "write", side_effect=interruption),
        pytest.raises(KeyboardInterrupt),
    ):
        app.change(initial, Choice(True, True, True))
    app.recover()
    assert app.run_key.read() == before and app.review() == initial


def test_elevation_cannot_write_the_administrators_startup() -> None:
    with (
        patch.object(native_status, "elevated", return_value=True),
        patch.object(native_status, "current_user") as current,
    ):
        assert native_status.run(["setup", "both"]) != 0
        current.assert_not_called()


@pytest.mark.parametrize(
    "case",
    ["absent", "foreign", "legacy", "former", "receipt", "pending", "unreadable", "no_setup"],
)
def test_elevated_uninstall_reports_only_confirmed_absence(tmp_path: Path, case: str) -> None:
    """An elevated process may report absence, never alter or trust a sign-in entry."""
    state, startup = tmp_path / "state", tmp_path / "startup"
    state.mkdir()
    startup.mkdir()
    files = {
        "legacy": startup / "BeatNeat automation server.lnk",
        "former": startup / "MP3 Cleaner automation server.lnk",
        "receipt": state / "personal-status.json",
        "pending": state / "personal-status.pending",
    }
    if case in files:
        files[case].write_bytes(b"unverified")
    with (
        patch.object(native_status, "elevated", return_value=True),
        patch.object(native_status, "setup_active", return_value=case != "no_setup"),
        patch.object(native_status, "sign_in_locations", return_value=(state, startup)) as folders,
        patch.object(native_status.PersonalRun, "read", return_value=None) as read,
        patch.object(native_status.PersonalRun, "write") as write,
        patch.object(native_status, "current_user") as current,
    ):
        if case == "foreign":
            read.return_value = Image(b"another program", 0)
        if case == "unreadable":
            read.side_effect = PermissionError
        assert native_status.run(["remove"]) == (3 if case == "absent" else 2)
        if case == "absent":
            folders.assert_called_once_with("User")
            read.assert_called_once_with()
        if case == "no_setup":
            read.assert_not_called()
        write.assert_not_called()
        current.assert_not_called()
    if case in files:
        assert files[case].read_bytes() == b"unverified"


@pytest.mark.parametrize("redirected", [True, False])
def test_unknown_startup_location_is_not_absence(tmp_path: Path, redirected: bool) -> None:
    with (
        patch.object(native_status, "elevated", return_value=True),
        patch.object(native_status, "setup_active", return_value=True),
        patch.object(native_status, "sign_in_locations", return_value=(tmp_path, tmp_path)),
        patch.object(Path, "is_symlink", return_value=False),
        patch.object(Path, "is_junction", return_value=redirected),
        patch.object(Path, "lstat", side_effect=PermissionError) as probe,
        patch.object(native_status, "PersonalRun") as registry,
        patch.object(native_status, "current_user") as current,
    ):
        assert native_status.run(["remove"]) == 2
        if redirected:
            probe.assert_not_called()
        registry.assert_not_called()
        current.assert_not_called()


def test_normal_uninstall_still_removes_a_verified_personal_entry(tmp_path: Path) -> None:
    app = _native(tmp_path)
    app.install("both")
    assert app.run_key.read() and app.receipt.exists()
    with (
        patch.object(native_status, "elevated", return_value=False),
        patch.object(native_status, "setup_active", return_value=True),
        patch.object(native_status, "current_user", return_value=app),
    ):
        assert native_status.run(["remove"]) == 0
    assert app.run_key.read() is None and not app.receipt.exists()


def test_uninstall_keeps_the_warning_for_failures_and_unexpected_exit_codes() -> None:
    text = Path("packaging/windows/beatneat.iss").read_text(encoding="utf-8")
    check = text.split("--native-status-sign-in remove", 1)[1].split("SuppressibleMsgBox", 1)[0]
    assert (
        "if not Exec("
        in text.split("--native-status-sign-in remove", 1)[0].split(
            "procedure CurUninstallStepChanged", 1
        )[1]
    )
    assert "or ((ResultCode <> 0) and (ResultCode <> 3))" in check
    assert "Your sign-in entry could not be verified and was kept." in text


def test_setup_runs_only_as_original_user_after_success() -> None:
    text = Path("packaging/windows/beatneat.iss").read_text(encoding="utf-8")
    assert "ExecAsOriginalUser" in text
    assert "Use BeatNeat with AI apps, scripts or the browser Review." in text
    assert "Show the icon when I sign in" in text and "Start the server when I sign in" in text
    assert "not WizardSilent" in text and "not RegValueExists" in text
    assert "Settings > Updates and diagnostics" in text


def test_fresh_windows_setup_explains_how_to_show_the_icon_once() -> None:
    text = Path("packaging/windows/beatneat.iss").read_text(encoding="utf-8")
    guide = Path("docs/user-guide/automation-server.md").read_text(encoding="utf-8")
    tip = "Click the taskbar arrow and drag the BeatNeat icon next to the clock."
    assert text.count(tip) == guide.count(tip) == 1
    page = text.split("procedure CurPageChanged", 1)[1].split(tip, 1)[0]
    assert "(PageID = wpFinished) and FreshInteractive" in page
    assert "ServerPage.Values[0] and SignInPage.Values[0]" in page
    assert "WizardForm.FinishedLabel.Caption :=" in page


def test_run_adapter_is_per_account_and_rechecks_before_change() -> None:
    import sys
    from unittest.mock import MagicMock

    key = native_status.PersonalRun()
    registry = MagicMock()
    old = Image("old".encode("utf-16-le"), 0)
    new = Image("new".encode("utf-16-le"), 0)
    with patch.dict(sys.modules, {"winreg": registry}):
        registry.QueryValueEx.side_effect = [
            ("old", registry.REG_SZ),
            ("someone else", registry.REG_SZ),
        ]
        with pytest.raises(OSError):
            key.write(old, new)
        registry.SetValueEx.assert_not_called()
        registry.QueryValueEx.side_effect = [
            ("old", registry.REG_SZ),
            ("old", registry.REG_SZ),
            ("new", registry.REG_SZ),
        ]
        key.write(old, new)
        assert registry.CreateKeyEx.call_args.args[:2] == (
            registry.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
        )
        assert registry.SetValueEx.call_args.args[1:] == (
            "BeatNeat status",
            0,
            registry.REG_SZ,
            "new",
        )
        registry.QueryValueEx.side_effect = None
        registry.QueryValueEx.return_value = ("new", registry.REG_EXPAND_SZ)
        with pytest.raises(OSError):
            key.write(new, None)
        registry.DeleteValue.assert_not_called()


def test_interruption_after_retiring_a_migrated_link_restores_it(tmp_path: Path) -> None:
    app = _native(tmp_path)
    link = _legacy(app, False)
    before = link.read_bytes()
    with (
        patch.object(app.run_key, "write", side_effect=KeyboardInterrupt),
        pytest.raises(KeyboardInterrupt),
    ):
        app.change(app.review(), Choice(True, True, True, 18882))
    assert not link.exists()
    app.recover()
    assert link.read_bytes() == before and app.run_key.read() is None


def test_machine_uninstall_never_runs_the_personal_remove_command() -> None:
    text = Path("packaging/windows/beatneat.iss").read_text(encoding="utf-8")
    assert "if (Step = usUninstall) and not IsAdminInstallMode then" in text
    assert text.count("--native-status-sign-in remove") == 1
    assert "Each person can turn off the two sign-in choices in Settings" in text
