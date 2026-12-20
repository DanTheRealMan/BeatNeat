"""``beatneat-setup``: the guided installer's command line.

``install.ps1`` / ``install.sh`` start it from a source tree; after an install,
``<install root>/bin/beatneat-setup`` starts the active version's copy. Without a command it
installs (nothing installed yet) or offers a menu of status, update, repair, roll back and
uninstall. ``--yes`` (with an optional ``--answers`` file) runs without questions.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path

from beatneat.data_folders import (
    DataFolderStartupError,
    FolderChoice,
    choose_data_folder,
    library_reader,
)
from beatneat.installer.bootstrap_qt import (
    graphical_session_available,
    launch_graphical,
    mark_graphical_ready,
)
from beatneat.installer.environment import (
    InstallerEnvironment,
    SelectFolder,
    base_python,
    find_uv,
    install_sandbox_hooks,
    is_within,
    parse_faults,
    real_locations,
    run_command,
    sandbox_locations,
)
from beatneat.installer.flows import (
    EXIT_CANCELLED,
    EXIT_OK,
    EXIT_REFUSED,
    Session,
    default_source,
    recover_interrupted,
    requested_addons,
    run_install,
    run_modify,
    run_programs,
    run_repair,
    run_rollback,
    run_shortcuts,
    run_status,
    run_uninstall,
    run_update,
    start_choice,
)
from beatneat.installer.layout import InstallLayout, default_guided_root
from beatneat.installer.logs import OperationLog, Secrets
from beatneat.installer.options import AnswersError, InstallOptions, ToolChoice, load_answers
from beatneat.installer.programs import PROGRAM_ROUTES
from beatneat.installer.progress import InstallControl
from beatneat.installer.system import system_actions_for
from beatneat.installer.terminal import detect_caps
from beatneat.installer.tools import TOOLS_BY_NAME
from beatneat.installer.ui import Cancelled, Console
from beatneat.optional_addons import ADDONS, addon_keys
from beatneat.ui import review_messages as words

# Import every step module up front: an uninstall moves the program folder this code runs from.
from beatneat.installer import steps as _steps  # noqa: F401  # isort: skip
from beatneat.installer import validation as _validation  # noqa: F401  # isort: skip


def _addon_argument(value: str) -> list[str]:
    try:
        return addon_keys(key.strip() for key in value.split(","))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _addon_flags(parser: argparse.ArgumentParser) -> None:
    names = ", ".join(addon.key for addon in ADDONS)
    parser.add_argument(
        "--with",
        dest="include_addons",
        type=_addon_argument,
        metavar="ADD_ONS",
        help=f"add these comma-separated extras ({names})",
    )
    parser.add_argument(
        "--without",
        dest="exclude_addons",
        type=_addon_argument,
        metavar="ADD_ONS",
        help=f"remove these comma-separated extras ({names})",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="beatneat-setup",
        description=(
            "BeatNeat's guided installer: install, update, modify, repair, roll back, uninstall "
            "and status."
        ),
    )
    parser.add_argument("--root", type=Path, help="the install folder (default: per user)")
    parser.add_argument(
        "--sandbox",
        type=Path,
        help="tests: redirect every folder, the keyring and system actions under this folder",
    )
    parser.add_argument("--uv", type=Path, help="the uv executable (default: found on PATH)")
    parser.add_argument("--yes", "-y", action="store_true", help="no questions; defaults apply")
    parser.add_argument("--answers", type=Path, help="a JSON answers file (implies no questions)")
    parser.add_argument("--plain", action="store_true", help="plain text: no colour or boxes")
    parser.add_argument("--text", action="store_true", help="run setup in the terminal")
    parser.add_argument("--no-color", action="store_true", help="keep layout without colour")
    parser.add_argument("--quiet", action="store_true", help="plain lines for CI or a pipe")
    parser.add_argument("--ascii", action="store_true", help="ASCII boxes only")
    parser.add_argument("--no-clear", action="store_true", help="never clear the screen")
    parser.add_argument("--offline", action="store_true", help="use uv's cache only")
    parser.add_argument("--size", help=argparse.SUPPRESS)
    parser.add_argument("--graphical-handoff", type=Path, help=argparse.SUPPRESS)
    commands = parser.add_subparsers(dest="command")
    install = commands.add_parser("install", help="install BeatNeat")
    install.add_argument("--source", type=Path, help="a source tree or archive (default: this one)")
    install.add_argument("--program-route", choices=tuple(PROGRAM_ROUTES))
    install.add_argument(
        "--archive-program",
        action="append",
        choices=tuple(TOOLS_BY_NAME),
        help="explicitly select the verified archive described in the installation guide",
    )
    _addon_flags(install)
    update = commands.add_parser("update", help="update to a newer version")
    _addon_flags(update)
    update.add_argument("--source", help="github, a folder, an archive, or git:REPOSITORY#REF")
    update.add_argument(
        "--update-tools", action="store_true", help="also update tools it installed"
    )
    update.add_argument("--allow-downgrade", action="store_true")
    update.add_argument("--github-api", help=argparse.SUPPRESS)
    modify = commands.add_parser("modify", help="add or remove optional add-ons")
    _addon_flags(modify)
    modify.add_argument(
        "--discard-saved-download",
        action="store_true",
        help="review and discard the saved Mood model download",
    )
    programs = commands.add_parser("programs", help="show or change the external program route")
    programs.add_argument("--program-route", choices=tuple(PROGRAM_ROUTES))
    commands.add_parser("shortcuts", help="change shortcuts and AI assistant setup")
    uninstall = commands.add_parser("uninstall", help="remove BeatNeat (keeps your data)")
    data = uninstall.add_mutually_exclusive_group()
    data.add_argument("--remove-user-data", action="store_true", default=None)
    data.add_argument("--keep-user-data", dest="remove_user_data", action="store_false")
    uninstall.add_argument("--remove-tools", action="store_true", default=None)
    repair = commands.add_parser("repair", help="validate and fix the installation")
    repair.add_argument("--reinstall-packages", action="store_true")
    rollback = commands.add_parser("rollback", help="return to the previous version")
    restore = rollback.add_mutually_exclusive_group()
    restore.add_argument("--restore-database", action="store_true", default=None)
    restore.add_argument("--keep-database", dest="restore_database", action="store_false")
    status = commands.add_parser("status", help="the installed version, options and paths")
    status.add_argument("--json", action="store_true", dest="as_json")
    start = commands.add_parser("start", help="start the desktop app or the server")
    start.add_argument("what", choices=("desktop", "server"))
    start.add_argument("--port", type=int, default=8765)
    return parser


def _uv_cache_dir(uv: Path | None) -> str | None:
    if uv is None:
        return None
    result = run_command([str(uv), "cache", "dir"], timeout=60)
    text = result.stdout.strip().splitlines()
    return text[-1].strip() if result.ok and text else None


def build_environment(
    args: argparse.Namespace, *, select: SelectFolder = choose_data_folder
) -> InstallerEnvironment:
    platform = sys.platform
    environ = dict(os.environ)
    uv = find_uv(str(args.uv) if args.uv else None, environ, Path.home())
    if args.sandbox is not None:
        root = Path(os.path.abspath(args.sandbox))
        locations = sandbox_locations(root, platform, select=select)
        for folder in (locations.home, locations.temp):
            folder.mkdir(parents=True, exist_ok=True)
        install_sandbox_hooks(root)
        return InstallerEnvironment(
            platform=platform,
            locations=locations,
            python=base_python(),
            uv=uv,
            sandbox=root,
            offline=True,
            base_environ=environ,
            faults=parse_faults(environ),
            uv_cache_dir=environ.get("UV_CACHE_DIR") or _uv_cache_dir(uv),
        )
    return InstallerEnvironment(
        platform=platform,
        locations=real_locations(platform, environ, select=select),
        python=base_python(),
        uv=uv,
        offline=bool(args.offline),
        base_environ=environ,
    )


def _size(text: str | None) -> tuple[int, int] | None:
    if not text:
        return None
    width, _, height = text.lower().partition("x")
    return (int(width), int(height)) if width.isdigit() and height.isdigit() else None


def main(argv: Sequence[str] | None = None) -> int:
    from beatneat.environment_names import startup_allowed

    if not startup_allowed():
        return EXIT_REFUSED
    arguments = list(sys.argv[1:] if argv is None else argv)
    args = build_parser().parse_args(arguments)
    caps = detect_caps(
        force_plain=args.plain or args.quiet, force_ascii=args.ascii, size=_size(args.size)
    )
    if args.no_color:
        caps = replace(caps, color=False)
    console = Console(caps, clear=not args.no_clear)
    with ExitStack() as lifetime:

        def select(legacy: Path, current: Path) -> FolderChoice:
            create = args.command not in {"uninstall", "status"}
            lifetime.enter_context(library_reader(legacy, current, create=create))
            return choose_data_folder(legacy, current, remember=create)

        try:
            env = build_environment(args, select=select)
            return _start(args, arguments, env, console)
        except DataFolderStartupError as exc:
            console.status("fail", "Data folder", str(exc))
            return EXIT_REFUSED


def _start(
    args: argparse.Namespace, arguments: list[str], env: InstallerEnvironment, console: Console
) -> int:
    caps = console.caps
    if env.locations.data_notice and not getattr(args, "as_json", False):
        console.status("info", "Data folder", env.locations.data_notice)
    root = (
        Path(os.path.abspath(args.root))
        if args.root
        else default_guided_root(env.locations.default_install_root)
    )
    if env.sandbox is not None and not is_within(root, env.sandbox):
        console.status("fail", "Refused", f"{root} is outside the sandbox {env.sandbox}")
        return EXIT_REFUSED
    if is_within(Path.cwd(), root):
        os.chdir(root.parent if root.parent.is_dir() else Path.home())
    layout = InstallLayout(root)
    scripted = args.yes or args.answers is not None
    command = args.command
    if command is None:
        command = "menu" if layout.manifest_path.is_file() else "install"
    session = Session(
        env=env,
        layout=layout,
        system=system_actions_for(env),
        console=console,
        interactive=caps.interactive and not scripted,
        assume_yes=bool(args.yes or args.answers is not None),
        log=OperationLog(command),
    )
    if args.graphical_handoff is not None:
        from PySide6.QtWidgets import QApplication

        from beatneat.installer.setup_qt import apply_setup_theme
        from beatneat.installer.setup_qt_runtime import run_graphical

        app = QApplication([])
        apply_setup_theme(app)
        mark_graphical_ready(args.graphical_handoff, env)
        return run_graphical(app, session, lambda: _run(session, args, command))
    if (
        session.interactive
        and not (args.text or args.plain or args.quiet or args.no_color or args.sandbox)
        and command in {"menu", "install"}
        and graphical_session_available(env.platform, env.base_environ)
    ):
        result = launch_graphical(env, layout, default_source(), arguments, console)
        if result is not None:
            return result
        console.status("info", "Opening terminal setup")
    if session.interactive and caps.vt and not args.no_clear:
        from beatneat.installer.setup_terminal import TerminalSetupConsole

        terminal = TerminalSetupConsole(caps)
        session.console = terminal
        session.control = InstallControl()
        session.wizard = terminal.run_install_wizard
        session.run_transaction = terminal.run_install_progress
    return _run(session, args, command)


def _run(session: Session, args: argparse.Namespace, command: str) -> int:
    console = session.console
    try:
        recovered = recover_interrupted(session)
        if recovered is not None and recovered != EXIT_OK and command != "status":
            return recovered
        return _dispatch(session, args, command)
    except Cancelled:
        console.status("info", "Cancelled", "Nothing was changed.")
        return EXIT_CANCELLED
    except DataFolderStartupError as exc:
        console.status("fail", "Data folder", str(exc))
        return EXIT_REFUSED
    except AnswersError as exc:
        console.status("fail", "The answers cannot be used", str(exc))
        return EXIT_REFUSED
    except KeyboardInterrupt:
        console.write()
        console.status("info", "Cancelled")
        return EXIT_CANCELLED


def _dispatch(session: Session, args: argparse.Namespace, command: str) -> int:
    from_menu = command == "menu"
    if command == "menu":
        command = _menu(session)
        if command == "quit":
            return EXIT_OK
    if command == "open-desktop":
        start_choice(session, "desktop")
        return EXIT_OK
    if from_menu:
        session.log.operation = command
    include = getattr(args, "include_addons", None)
    exclude = getattr(args, "exclude_addons", None)
    if command == "install":
        options = InstallOptions()
        if getattr(args, "answers", None) is not None:
            options = load_answers(args.answers)
        route = getattr(args, "program_route", None)
        if route is not None:
            options.program_route = route
        for name in getattr(args, "archive_program", None) or ():
            options.tools[name] = ToolChoice("archive")
        try:
            options.set_extras(requested_addons(options.extras(), include=include, exclude=exclude))
        except ValueError as exc:
            raise AnswersError(str(exc)) from exc
        secrets = Secrets.from_environment(options.credentials_from_env, os.environ)
        source = getattr(args, "source", None) or default_source()
        return run_install(session, options, source=Path(source), secrets=secrets)
    if command == "update":
        return run_update(
            session,
            source_spec=getattr(args, "source", None),
            update_tools=bool(getattr(args, "update_tools", False)),
            allow_downgrade=bool(getattr(args, "allow_downgrade", False)),
            github_api=getattr(args, "github_api", None),
            include_addons=include,
            exclude_addons=exclude,
        )
    if command == "modify":
        return run_modify(
            session,
            include_addons=include,
            exclude_addons=exclude,
            discard_saved_download=bool(getattr(args, "discard_saved_download", False)),
        )
    if command == "programs":
        return run_programs(session, route=getattr(args, "program_route", None))
    if command == "shortcuts":
        return run_shortcuts(session, answers=args.answers)
    if command == "uninstall":
        return run_uninstall(
            session,
            remove_user_data=getattr(args, "remove_user_data", None),
            remove_tools=getattr(args, "remove_tools", None),
        )
    if command == "repair":
        return run_repair(session, resync=bool(getattr(args, "reinstall_packages", False)))
    if command == "rollback":
        return run_rollback(session, restore_database=getattr(args, "restore_database", None))
    if command == "status":
        return run_status(session, as_json=bool(getattr(args, "as_json", False)))
    if command == "start":
        start_choice(session, args.what, args.port)
        return EXIT_OK
    return EXIT_REFUSED


def _menu(session: Session) -> str:
    console = session.console
    if not session.interactive:
        return "status"
    if session.management_menu is not None:
        manifest = session.layout.read_manifest()
        if manifest is not None:
            return session.management_menu(manifest)
    console.screen("BeatNeat is installed")
    run_status(session)
    console.write()
    return console.choose(
        "What would you like to do?",
        [
            (
                "update",
                words.INSTALLER_UPDATE(),
                "install a newer version (verified), keeping the current one",
            ),
            ("modify", words.INSTALLER_MODIFY(), "change optional packages"),
            (
                "programs",
                words.INSTALLER_PROGRAMS(),
                "show or change how setup obtains external programs",
            ),
            ("shortcuts", words.INSTALLER_ASSISTANTS(), "change menu, PATH or assistant entries"),
            ("repair", words.INSTALLER_REPAIR(), "check everything and fix what it can"),
            ("rollback", words.INSTALLER_ROLLBACK(), "return to the previous version"),
            (
                "uninstall",
                words.INSTALLER_UNINSTALL(),
                "remove BeatNeat; your data is kept unless you choose",
            ),
            ("quit", words.INSTALLER_QUIT(), ""),
        ],
        "quit",
    )


if __name__ == "__main__":
    raise SystemExit(main())
