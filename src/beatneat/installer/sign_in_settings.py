"""Read, review and recheck setup's sign-in choice from desktop Settings."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from beatneat.installer import guided_names, launcher
from beatneat.installer.layout import InstallLayout, Manifest
from beatneat.installer.native_sign_in import setup_active
from beatneat.installer.native_status import Choice, NativeStatus, Review, current_user

_CHANGED = "The installation changed. Reopen Settings to review the current sign-in choices."


@dataclass(frozen=True, slots=True)
class Selection:
    choice: Choice
    native: Review | None = None
    guided: Manifest | None = None

    @property
    def common(self) -> bool:
        return bool(self.native and self.native.common)


def supported() -> bool:
    if getattr(sys, "frozen", False):
        return sys.platform == "win32"
    parents = Path(__file__).parents
    return len(parents) >= 6 and parents[4].name == "versions"


def native_app() -> NativeStatus | None:
    if not getattr(sys, "frozen", False):
        return None
    if setup_active():
        raise RuntimeError("Finish Windows setup before changing sign-in.")
    return current_user()


def check_status_launch() -> None:
    """A retained version can have unchanged files after setup selected another one."""
    if getattr(sys, "frozen", False):
        if sys.platform == "win32" and setup_active():
            raise RuntimeError("Finish Windows setup before starting BeatNeat.")
    elif supported():
        _guided()


def sign_in_start(arguments: list[str], port: int) -> bool:
    from_launcher = os.environ.pop("BEATNEAT_LOGIN_LAUNCH", None) == "1"
    if getattr(sys, "frozen", False):
        from_launcher = launcher.shell_started()
    return from_launcher and direct_server(arguments, port)


def direct_server(arguments: list[str], port: int) -> bool:
    """Allow restart only for the exact verified direct API command."""
    from beatneat.installer.options import InstallOptions
    from beatneat.installer.planner import shortcut_specs
    from beatneat.installer.sign_in_file import Image, fingerprint
    from beatneat.installer.system import shortcut_sidecar

    expected = ["automation", "api", "--port", str(port)]
    if arguments != expected and not (port == 8765 and arguments == ["automation", "api"]):
        return False
    try:
        if app := native_app():
            current = app.review()
            if not (current.common or current.legacy) or current.choice.port != port:
                return False
            folder = app.common if current.common else app.startup
            link = app.system.read_shortcut(folder / "BeatNeat automation server.lnk")
            return bool(link and link.arguments == tuple(arguments))
        if arguments != expected:
            return False
        layout, manifest = _guided()
        if not manifest.startup or manifest.options.get("server_port", 8765) != port:
            return False
        session = guided_names._session(layout)
        options = InstallOptions(
            desktop=False,
            start_menu_shortcut=False,
            desktop_shortcut=False,
            start_server_at_sign_in=True,
            server_port=port,
        )
        for branded in (True, False):
            _, link = shortcut_specs(session.env, layout, session.system, options, branded=branded)
            if not link or manifest.startup != link.to_json():
                continue
            path = Path(link.path)
            images = Image.read(path), Image.read(shortcut_sidecar(path))
            if not images[0] or (
                manifest.startup_digest and manifest.startup_digest != fingerprint(*images)
            ):
                return False
            current_link = session.system.read_shortcut(path)
            return bool(
                current_link
                and current_link.target == link.target
                and current_link.arguments == link.arguments
                and current_link.working_dir == link.working_dir
                and images[0] == Image.read(path)
            )
    except (KeyError, OSError, RuntimeError, TypeError, ValueError):
        return False
    return False


def _guided() -> tuple[InstallLayout, Manifest]:
    from beatneat.installer.transaction import JOURNAL_NAME, pending_journal

    active = guided_names.active_installation()
    if active is None:
        raise RuntimeError(_CHANGED)
    layout, _ = active
    # The status icon need not import the full installer and its integrations to
    # launch a program. Load the step registry only when there is a journal to read.
    for folder in layout.journal_dirs:
        try:
            (folder / JOURNAL_NAME).stat()
        except FileNotFoundError:
            continue
        from beatneat.installer import steps  # noqa: F401  # Register setup's journal steps.

        if pending_journal(folder):
            raise RuntimeError("Finish the interrupted setup before continuing.")
    return active


def read() -> Selection:
    if app := native_app():
        with app.exclusive():
            app.recover()
            initial = app.review()
        return Selection(initial.choice, native=initial)
    _, manifest = _guided()
    opts = manifest.options
    choice = Choice(
        bool(manifest.startup) or opts.get("use_server", False),
        bool(manifest.startup) and opts.get("show_icon_at_sign_in", False),
        bool(manifest.startup) and opts.get("start_server_at_sign_in", True),
        opts.get("server_port", 8765),
    )
    return Selection(choice, guided=manifest)


def apply(previous: Selection, choice: Choice) -> None:
    if read() != previous:
        raise RuntimeError(_CHANGED)
    if previous.native:
        app = native_app()
        if not app:
            raise RuntimeError(_CHANGED)
        with app.exclusive():
            app.change(previous.native, choice)
        return
    from beatneat.installer.flows import run_plan
    from beatneat.installer.logs import Secrets
    from beatneat.installer.options import InstallOptions
    from beatneat.installer.planner import plan_sign_in

    layout, manifest = _guided()
    if manifest != previous.guided:
        raise RuntimeError(_CHANGED)
    session = guided_names._session(layout)
    if choice.icon:
        command = layout.bin / "launcher.py"
        if (
            command.is_symlink()
            or not command.is_file()
            or command.read_text(encoding="utf-8")
            != Path(launcher.__file__).read_text(encoding="utf-8")
        ):
            raise RuntimeError("Run Repair in guided setup to update the sign-in launcher.")
    options = InstallOptions(
        desktop=False,
        desktop_shortcut=False,
        start_menu_shortcut=False,
        use_server=choice.use,
        show_icon_at_sign_in=choice.icon,
        start_server_at_sign_in=choice.server,
        server_port=choice.port,
    )
    plan = plan_sign_in(session.env, layout, session.system, manifest, options)
    if _guided()[1] != previous.guided:
        raise RuntimeError(_CHANGED)
    result, _ = run_plan(session, plan, Secrets())
    if not result.committed:
        raise RuntimeError("Setup could not save sign-in. Check the shortcut in guided setup.")
