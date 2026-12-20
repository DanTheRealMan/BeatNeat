"""A personal sign-in choice, even when Windows setup installs for everyone."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import sys
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Protocol

from beatneat.installer.native_receipt import NativeReceipt
from beatneat.installer.native_sign_in import setup_active, sign_in_locations
from beatneat.installer.sign_in_file import Image, fingerprint, publish
from beatneat.installer.system import SystemActions

_LINK = "BeatNeat automation server.lnk"
_FORMER_LINK = "MP3 Cleaner automation server.lnk"
_RECEIPT = "personal-status.json"
_PENDING = "personal-status.pending"
_NO_PERSONAL_ENTRY = 3  # CurUninstallStepChanged in packaging/windows/beatneat.iss
_REFUSED = "The sign-in entry changed. Check Windows Startup and review it in Settings."


@dataclass(frozen=True, slots=True)
class Choice:
    use: bool = False
    icon: bool = False
    server: bool = False
    port: int = 8765

    def __post_init__(self) -> None:
        if (
            any(type(flag) is not bool for flag in (self.use, self.icon, self.server))
            or (not self.use and (self.icon or self.server))
            or type(self.port) is not int
            or not 1024 <= self.port <= 65535
        ):
            raise ValueError("Check the sign-in choices and local port.")

    def command(self, *, common: bool) -> tuple[str, ...]:
        if self.icon:
            start = ("--start-server",) if self.server and not common else ()
            return ("tray", *start, "--port", str(self.port))
        if self.server and not common:
            return ("automation", "api", "--port", str(self.port), "--status-origin", "menu")
        return ()


@dataclass(frozen=True, slots=True)
class Review:
    choice: Choice
    legacy: Image | None
    common: bool
    deleted: bool
    entry: Image | None
    receipt: Image | None


def _document(**items: object) -> Image:
    return Image(
        json.dumps(items, sort_keys=True).encode("utf-8"), 0o600 if os.name != "nt" else 0o666
    )


class RunKey(Protocol):
    def read(self) -> Image | None: ...
    def write(self, expected: Image | None, new: Image | None) -> None: ...


class PersonalRun:
    """The original user's direct, quoted command. No shell or Startup shortcut."""

    key = r"Software\Microsoft\Windows\CurrentVersion\Run"
    name = "BeatNeat status"

    def read(self) -> Image | None:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.key) as key:
                value, kind = winreg.QueryValueEx(key, self.name)
        except FileNotFoundError:
            return None
        if kind != winreg.REG_SZ or not isinstance(value, str) or len(value) > 260:
            raise OSError(_REFUSED)
        return Image(value.encode("utf-16-le"), 0)

    def write(self, expected: Image | None, new: Image | None) -> None:
        import winreg

        if self.read() != expected:
            raise OSError(_REFUSED)
        if expected == new:
            return
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, self.key, 0, winreg.KEY_SET_VALUE) as key:
            if self.read() != expected:
                raise OSError(_REFUSED)
            if new is None:
                winreg.DeleteValue(key, self.name)
            else:
                winreg.SetValueEx(key, self.name, 0, winreg.REG_SZ, new.data.decode("utf-16-le"))
        if self.read() != new:
            raise OSError(_REFUSED)


@dataclass(frozen=True, slots=True)
class NativeStatus:
    root: Path
    state: Path
    startup: Path
    common: Path
    account: str
    system: SystemActions
    run_key: RunKey
    sandbox: Path | None = None

    @contextmanager
    def exclusive(self) -> Iterator[None]:
        if self.sandbox is not None:
            yield
            return
        from beatneat.application.local_peer import Channel

        with Channel("personal-sign-in"):
            yield

    @property
    def receipt(self) -> Path:
        return self.state / _RECEIPT

    @property
    def _intent(self) -> Path:
        return self.state / _PENDING

    @property
    def _identity(self) -> str:
        return hashlib.sha256(
            f"User|{self.account}|{self.root}|{self.startup}".encode()
        ).hexdigest()

    @property
    def _exe(self) -> Path:
        return self.root / "BeatNeat Desktop.exe"

    def _legacy(self, folder: Path, scope: str, entry: Image) -> Choice:
        proof = NativeReceipt.read(self.root)
        if (
            not proof
            or proof.scope != scope
            or not proof.sign_in
            or hashlib.sha256(entry.data).hexdigest() != proof.sign_in_hash.lower()
        ):
            raise OSError(_REFUSED)
        command = self.system.read_shortcut(folder / _LINK)
        if not command or Path(command.target) != self._exe:
            raise OSError(_REFUSED)
        args = command.arguments
        if args == ("automation", "api"):
            return Choice(True, False, True)
        if (
            len(args) == 4
            and args[:3] == ("automation", "api", "--port")
            and args[3].isascii()
            and args[3].isdecimal()
        ):
            return Choice(True, False, True, int(args[3]))
        raise OSError("Keep the custom server command in Windows setup.")

    def _entry(self, choice: Choice, common: bool) -> Image | None:
        args = choice.command(common=common)
        if not args:
            return None
        # Only the fixed target and fixed flags with a numeric port. HKCU Run is
        # limited to 260 characters. Never truncate the program or its arguments.
        command = f'"{self._exe}" ' + " ".join(args)
        raw = command.encode("utf-16-le")
        if len(raw) > 518:
            raise OSError("The program path is too long for a Windows sign-in command.")
        return Image(raw, 0)

    def _personal(self, common: bool, entry: Image | None, receipt: Image) -> Choice:
        data = json.loads(receipt.data)
        if not isinstance(data, dict) or not isinstance(data.get("choice"), dict):
            raise OSError(_REFUSED)
        choice = Choice(**data["choice"])
        expected = self._entry(choice, common)
        if (
            data.get("version") != 1
            or data.get("identity") != self._identity
            or data.get("common") is not common
            or data.get("digest") != fingerprint(expected)
            or (entry and entry != expected)
        ):
            raise OSError(_REFUSED)
        return choice

    def review(self) -> Review:
        if (
            self.root.resolve(strict=True) != self.root
            or not self._exe.is_file()
            or self._exe.is_symlink()
        ):
            raise OSError("Repair this installation before changing sign-in.")
        for folder in (self.common, self.startup):
            if os.path.lexists(folder / _FORMER_LINK):
                raise OSError("Review the previous sign-in entry in Windows setup.")
        shared = Image.read(self.common / _LINK)
        fixed = self._legacy(self.common, "Machine", shared) if shared else None
        legacy = Image.read(self.startup / _LINK)
        entry = self.run_key.read()
        receipt = Image.read(self.receipt)
        if legacy and (entry or receipt or shared):
            raise OSError(_REFUSED)
        if receipt:
            choice = self._personal(bool(shared), entry, receipt)
            if fixed and (not choice.server or choice.port != fixed.port):
                raise OSError(_REFUSED)
        elif entry:
            raise OSError(_REFUSED)
        elif legacy:
            choice = self._legacy(self.startup, "User", legacy)
        else:
            choice = fixed or Choice()
        if Image.read(self.startup / _LINK) != legacy or Image.read(self.common / _LINK) != shared:
            raise OSError(_REFUSED)
        deleted = legacy is None and entry is None and bool(choice.command(common=bool(shared)))
        return Review(choice, legacy, bool(shared), deleted, entry, receipt)

    def install(self, mode: str) -> None:
        self.recover()
        initial = self.review()
        if initial.receipt or initial.legacy or initial.common or NativeReceipt.read(self.root):
            return
        if mode not in {"both", "icon", "server", "manual"}:
            raise ValueError("Invalid setup choice.")
        self.change(initial, Choice(True, mode in {"icon", "both"}, mode in {"server", "both"}))

    def remove(self) -> None:
        self.recover()
        current = self.review()
        if current.legacy or current.receipt:
            self._commit(current, None, None)

    def change(self, current: Review, choice: Choice) -> None:
        if current.common and (not choice.server or choice.port != current.choice.port):
            raise OSError("An administrator changes the shared server in Windows setup.")
        entry = self._entry(choice, current.common)
        receipt = _document(
            version=1,
            identity=self._identity,
            common=current.common,
            choice=asdict(choice),
            digest=fingerprint(entry),
        )
        self._commit(current, entry, receipt)

    def _commit(self, current: Review, entry: Image | None, receipt: Image | None) -> None:
        if self.review() != current:
            raise OSError(_REFUSED)
        before = (current.entry, current.receipt, current.legacy)
        after = (entry, receipt)
        intent = _document(
            identity=self._identity,
            common=current.common,
            before=[i.json() if i else None for i in before],
            after=[i.json() if i else None for i in after],
        )
        if len(intent.data) > 1024 * 1024:
            raise OSError("The saved sign-in entry is too large.")
        publish(self._intent, None, intent)
        try:
            if self.review() != current:
                raise OSError(_REFUSED)
            if current.legacy:
                publish(self.startup / _LINK, current.legacy, None)
            self.run_key.write(current.entry, entry)
            publish(self.receipt, current.receipt, receipt)
            publish(self._intent, intent, None)
        except Exception:
            self.recover()
            raise

    def recover(self) -> None:
        """A published receipt commits. Otherwise restore only this transaction's bytes."""
        pending = Image.read(self._intent)
        if not pending:
            return
        data = json.loads(pending.data)
        if (
            not isinstance(data, dict)
            or data.get("identity") != self._identity
            or type(data.get("common")) is not bool
        ):
            raise OSError(_REFUSED)
        before, previous, legacy = (Image.parse(i) for i in data["before"])
        after, receipt = (Image.parse(i) for i in data["after"])
        path = self.startup / _LINK
        link, record, entry = Image.read(path), Image.read(self.receipt), self.run_key.read()
        if (entry, record, link) != (after, receipt, None):
            if (
                link not in (None, legacy)
                or entry not in (before, after)
                or record not in (None, previous, receipt)
                or (before and not previous)
                or (legacy and (before or previous or data["common"]))
            ):
                raise OSError(_REFUSED)
            # Recompute both commands before accepting journal bytes as authority.
            for image, proof in ((before, previous), (after, receipt)):
                if proof:
                    self._personal(data["common"], image, proof)
                elif image:
                    raise OSError(_REFUSED)
            if legacy:
                with tempfile.TemporaryDirectory(dir=self.sandbox) as folder:
                    staged = Path(folder) / _LINK
                    staged.write_bytes(legacy.data)
                    self._legacy(Path(folder), "User", legacy)
            self.run_key.write(entry, before)
            publish(path, link, legacy)
            publish(self.receipt, record, previous)
        publish(self._intent, pending, None)


def elevated() -> bool:
    return bool(ctypes.WinDLL("shell32").IsUserAnAdmin())


def current_user() -> NativeStatus:
    from beatneat.application.local_peer import this_process
    from beatneat.installer.environment import InstallerEnvironment, Locations
    from beatneat.installer.system import RealSystemActions

    if sys.platform != "win32" or not getattr(sys, "frozen", False) or elevated():
        raise OSError("Open BeatNeat from your own Windows account to change sign-in.")
    root = Path(sys.executable).parent
    state, startup = sign_in_locations("User")
    _, common = sign_in_locations("Machine")
    # Shell links need no library paths, data-folder selection or application startup.
    locations = Locations("win32", Path.home(), Path(tempfile.gettempdir()), root, state, ())
    env = InstallerEnvironment(
        "win32", locations, Path(sys.executable), offline=True, base_environ=dict(os.environ)
    )
    return NativeStatus(
        root, state, startup, common, this_process().account, RealSystemActions(env), PersonalRun()
    )


def _no_personal_entry() -> bool:
    """Check absence only. Never open a shortcut, read a receipt or recover as administrator."""
    state, startup = sign_in_locations("User")
    for path in (startup / _LINK, startup / _FORMER_LINK, state / _RECEIPT, state / _PENDING):
        if any(parent.is_symlink() or parent.is_junction() for parent in path.parents):
            return False
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        return False
    return PersonalRun().read() is None


def run(arguments: Sequence[str]) -> int:
    """Inno uses the original user. Refuse its fallback to the elevated installer."""
    try:
        if elevated():
            if list(arguments) == ["remove"] and setup_active() and _no_personal_entry():
                return _NO_PERSONAL_ENTRY
            return 2
        if len(arguments) == 2 and arguments[0] == "setup" and setup_active():
            app = current_user()
            with app.exclusive():
                app.install(arguments[1])
        elif list(arguments) == ["remove"] and setup_active():
            app = current_user()
            with app.exclusive():
                app.remove()
        else:
            return 2
    except (OSError, ValueError, RuntimeError, TypeError, KeyError):
        return 2
    return 0
