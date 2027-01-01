"""The operations, screen by screen: install, update, repair, rollback, uninstall and status.

Each operation looks first (nothing changes), asks (or reads the answers file), shows a summary,
and only then runs its transaction, with a progress bar and a final checklist. Exit codes:
0 done; 1 failed and rolled back; 2 refused before anything changed; 3 a rollback that could not
finish (the report says what is left); 130 cancelled before anything changed.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import webbrowser
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from beatneat.ai_app_choice import starting_point
from beatneat.application.job_progress import ScopeProgress, eta_text
from beatneat.application.recovery_root_names import suggested_folder
from beatneat.domain.byte_sizes import size_text
from beatneat.installer import (
    DEFAULT_DOWNLOAD_RETENTION_DAYS,
    MAX_DOWNLOAD_RETENTION_DAYS,
    ai_app_texts,
)
from beatneat.installer.ai_apps import APP
from beatneat.installer.app import AppVersion, BridgeError
from beatneat.installer.data_safety import require_folder_support
from beatneat.installer.environment import APP_AUTHOR, InstallerEnvironment, is_within
from beatneat.installer.layout import InstallLayout, LayoutError, Manifest
from beatneat.installer.logs import OperationLog, Secrets, utc_stamp
from beatneat.installer.mood_models import mood_assets
from beatneat.installer.options import (
    CREDENTIALS,
    FILE_UNDO_NOTE,
    SHORTCUT_SETTINGS,
    AnswersError,
    InstallOptions,
    ToolChoice,
    load_answers,
    options_from_answers,
)
from beatneat.installer.pinned_download import discard_saved_download, inspect_saved_download
from beatneat.installer.planner import (
    Detected,
    Plan,
    ai_app_access,
    chosen_ai_apps,
    detect,
    package_candidate_problem,
    plan_install,
    plan_modify,
    plan_repair,
    plan_rollback,
    plan_shortcuts,
    plan_uninstall,
    plan_update,
    tools_from_manifest,
    unusable_tool_problem,
    validation_from_manifest,
)
from beatneat.installer.programs import (
    DOWNLOAD_PAGES,
    PROGRAM_ROUTES,
    no_archive_message,
    program_archive,
    recorded_program_route,
    route_choices,
    route_text,
)
from beatneat.installer.progress import InstallControl
from beatneat.installer.setup_labels import addon_title, check_title, tool_title
from beatneat.installer.setup_wizard import NEVER_TOUCHED, InstallDraft, InstallSelection
from beatneat.installer.sources import (
    GITHUB_API,
    JsonFetcher,
    PreparedSource,
    SourceError,
    prepare_git,
    prepare_github,
    prepare_local,
)
from beatneat.installer.steps import (
    ManifestWrite,
    RepairCheck,
    remove_tree,
    retired_commands,
    start_server,
)
from beatneat.installer.system import ShortcutSpec, SystemActions
from beatneat.installer.terminal import fit_paths, progress_bar
from beatneat.installer.tools import (
    APP_SIZE,
    SPEECH_MODELS,
    TOOLS,
    TOOLS_BY_NAME,
    find_tool,
)
from beatneat.installer.transaction import (
    Context,
    StepFailed,
    Transaction,
    TransactionResult,
    pending_journal,
    resume_rollback,
)
from beatneat.installer.ui import Cancelled, Console, Toggle, pasted_path
from beatneat.installer.uninstall_data import check_program_files
from beatneat.installer.validation import CheckResult, ValidationPlan, run_validation
from beatneat.optional_addons import (
    ADDONS,
    ADDONS_BY_KEY,
    ESSENTIA_LICENSE,
    ESSENTIA_MODEL_PAGE,
    ESSENTIA_NOTICE,
    addon_keys,
)
from beatneat.providers.acoustid_keys import packaged_application_key_state
from beatneat.ui import review_messages as words

EXIT_OK: Final = 0
EXIT_ROLLED_BACK: Final = 1
EXIT_REFUSED: Final = 2
EXIT_INCOMPLETE: Final = 3
EXIT_CANCELLED: Final = 130
INSTALL_STEPS: Final = 9


@dataclass(slots=True)
class Session:
    env: InstallerEnvironment
    layout: InstallLayout
    system: SystemActions
    console: Console
    interactive: bool
    assume_yes: bool
    log: OperationLog
    offer_start: bool = True
    results: dict[str, Any] = field(default_factory=dict)
    control: InstallControl | None = None
    run_transaction: (
        Callable[[Callable[[], TransactionResult], InstallControl, OperationLog], TransactionResult]
        | None
    ) = None
    wizard: Callable[[InstallDraft], InstallSelection | None] | None = None
    management_menu: Callable[[Manifest], str] | None = None

    def confirm(self, question: str, default: bool = True, *, writes: bool = False) -> bool:
        if self.interactive:
            return self.console.confirm(question, default, writes=writes)
        return self.assume_yes or default


def _manifest(session: Session) -> Manifest | None:
    try:
        return session.layout.read_manifest()
    except LayoutError as exc:
        session.console.status("fail", "The installation's record cannot be read", str(exc))
        return None


# Interrupted operations -----------------------------------------------------------------------


def journal_dirs(layout: InstallLayout) -> list[Path]:
    return layout.journal_dirs


def recover_interrupted(session: Session) -> int | None:
    """Roll back an operation an earlier run left unfinished; None when there is none."""

    for folder in journal_dirs(session.layout):
        journal = pending_journal(folder)
        if journal is None:
            continue
        console = session.console
        console.screen("An earlier operation did not finish")
        console.paragraph(
            f"The {journal.operation} started {journal.started} stopped before it finished "
            "(the computer or the setup was stopped). It is rolled back from its journal: the "
            "steps it took are undone, newest first."
        )
        if not session.confirm("Roll it back now?", True, writes=True):
            return EXIT_REFUSED
        manifest = _manifest(session) or Manifest(root=str(session.layout.root), python="")
        ctx = _context(session, manifest, Secrets(), {})
        result = resume_rollback(ctx, journal)
        _report_rollback(session, result)
        return EXIT_OK if result.rolled_back else EXIT_INCOMPLETE
    return None


# Running a plan ---------------------------------------------------------------------------------


def _context(
    session: Session, manifest: Manifest, secrets: Secrets, notes: dict[str, Any]
) -> Context:
    console = session.console
    pace = ScopeProgress()
    pace.start(1000)

    def progress(title: str, message: str, fraction: float) -> None:
        if message == "done":
            console.status("pass", title)
        elif message == "failed":
            console.status("fail", title)
        elif message == "undoing":
            console.status("info", f"Undoing: {title}")
        else:
            pace.advance(round(fraction * 1000))
            eta = eta_text(pace.eta_seconds())
            detail = "" if message == "running" else message
            console.progress(fraction, title, " | ".join(part for part in (eta, detail) if part))

    return Context(
        env=session.env,
        layout=session.layout,
        system=session.system,
        log=session.log,
        manifest=manifest,
        secrets=secrets,
        progress=progress if session.run_transaction is None else None,
        notes=dict(notes),
        control=session.control,
    )


def run_plan(
    session: Session,
    plan: Plan,
    secrets: Secrets,
    commit_actions: list[tuple[str, Callable[[Context], None]]] | None = None,
) -> tuple[TransactionResult, Context]:
    ctx = _context(session, plan.manifest, secrets, plan.notes)
    for path in plan.notes.get("changed_shortcuts", []):
        session.log.warn(f"Left your changed shortcut in place at {path}.")
        session.console.status("warn", "Left your changed shortcut in place", path)
    ctx.notes.setdefault("log_name", f"setup-{plan.operation}-{utc_stamp()}.log")
    session.log.register_secrets(secrets)
    transaction = Transaction(
        ctx,
        plan.operation,
        plan.steps,
        journal_dir=plan.journal_dir or session.layout.journal_dir,
        commit_actions=commit_actions,
    )
    try:
        if session.control is not None and session.run_transaction is not None:
            result = session.run_transaction(transaction.run, session.control, session.log)
        else:
            result = transaction.run()
    finally:
        session.console.write()
    if result.failed_step and result.error != "Setup was stopped by request.":
        for step in plan.steps:
            if step.title == result.failed_step and step.kind in {"tools.install", "tools.archive"}:
                name = str(step.params["tool"])
                session.results["program_fallback"] = (
                    TOOLS_BY_NAME[name].title,
                    DOWNLOAD_PAGES[name],
                )
                break
    return result, ctx


def _checklist(session: Session, results: list[CheckResult], title: str | None = None) -> None:
    console = session.console
    console.section(words.INSTALLER_VALIDATION() if title is None else title)
    labels = [check_title(result.id, result.title) for result in results]
    column = console.column_for(labels)
    for result, label in zip(results, labels, strict=True):
        console.status(result.status, label, result.detail, column=column)
        if result.status == "fail" and result.hint:
            console.write("      " + console_hint(console, result.hint))
    counts = {
        status: sum(1 for r in results if r.status == status)
        for status in ("pass", "fail", "warn", "skip")
    }
    console.write()
    console.write(
        f"  {counts['pass']} passed, {counts['fail']} failed, "
        f"{_plural(counts['warn'], 'warning')}, {counts['skip']} not applicable"
    )


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" + ("" if count == 1 else "s")


def console_hint(console: Console, hint: str) -> str:
    from beatneat.installer.terminal import style

    return style(console.caps, f"Fix: {hint}", "yellow")


def _report_rollback(session: Session, result: TransactionResult) -> None:
    console = session.console
    console.section("What happened")
    if result.failed_step:
        console.status("fail", f"Stopped at: {result.failed_step}", result.error or "")
    if result.hint:
        console.write("      " + console_hint(console, result.hint))
    if result.undone:
        console.status("info", "Undone, newest first", "; ".join(result.undone))
    if result.undo_failures:
        console.status("fail", "Could not be undone", "; ".join(result.undo_failures))
        console.paragraph(
            "Run the setup's repair, or follow the log, to finish the clean-up.", "yellow"
        )
    else:
        console.status("pass", "Setup changes were rolled back")
    if session.log.path is not None:
        console.status("info", "The log", str(session.log.path))
    fallback = session.results.get("program_fallback")
    if fallback:
        title, page = fallback
        console.paragraph(f"For {title}, run setup again and choose Point at a copy in Programs.")
        console.write(f" Official download page: {page}")


def _finish(session: Session, result: TransactionResult, ctx: Context, done_text: str) -> int:
    console = session.console
    if session.control is not None and session.console.caps.vt:
        console.screen("Setup finished" if result.committed else "Setup stopped")
    validation = ctx.notes.get("validation")
    if isinstance(validation, list) and validation:
        _checklist(session, validation)
    if not result.committed:
        _report_rollback(session, result)
        restored = ctx.notes.get("restored")
        if restored:
            names = ", ".join(Path(str(item)).parent.name for item in restored)
            console.status("pass", "Database restored", f"from the backup {names}")
        return EXIT_ROLLED_BACK if result.rolled_back else EXIT_INCOMPLETE
    console.write()
    console.status("pass", done_text)
    for name, warning in ctx.notes.get("program_warnings", {}).items():
        console.status("warn", tool_title(name), warning)
        console.paragraph("Point at a copy using the tool path in Settings.")
        console.write(f" Official download page: {DOWNLOAD_PAGES[name]}")
    for warning in result.commit_warnings:
        console.status("warn", "After the change", warning)
    if session.log.path is not None:
        console.status("info", "The log", str(session.log.path))
    return EXIT_OK


# Install --------------------------------------------------------------------------------------


def default_source() -> Path:
    """The source tree this installer belongs to (a checkout, or an installed version)."""

    return Path(os.path.abspath(__file__)).parents[3]


def welcome(session: Session, prepared: PreparedSource) -> None:
    console = session.console
    console.screen(words.STEP_WELCOME(), (1, INSTALL_STEPS))
    console.paragraph(
        "This guide installs BeatNeat step by step. Nothing changes until you confirm the "
        "summary. If a step fails, setup rolls back its changes and reports any remaining work."
    )
    console.write()
    console.box(
        "What will be installed",
        [
            f"BeatNeat {prepared.version}: the desktop app, the command line and the "
            f"background server ({APP_SIZE}).",
            "Optional: add-ons, fpcalc and FFmpeg, shortcuts, the server at sign-in, Claude Code.",
        ],
    )
    console.key_values(
        [
            ("Program folder", str(session.layout.root)),
            ("Your data", str(session.env.locations.app_data_dir)),
            ("From", prepared.description.get("location", "")),
        ]
    )
    console.write()
    console.paragraph(
        "The setup never changes your music files. Free software (GPL-3.0-or-later).", "dim"
    )
    if session.interactive:
        console.write()
        console.pause()


def show_checks(session: Session, detected: Detected) -> None:
    console = session.console
    console.screen(words.INSTALLER_CHECKING(), (2, INSTALL_STEPS))
    column = console.column_for([row.title for row in detected.rows])
    for row in detected.rows:
        console.status(row.status, row.title, row.detail, column=column)
    if session.interactive and not detected.blocked:
        console.write()
        console.pause()


def choose_sign_in(console: Console, options: InstallOptions, *, first: bool) -> None:
    if not options.use_server:
        options.set_sign_in(icon=False, server=False)
        return
    values = console.toggles(
        [
            Toggle(
                "show_icon_at_sign_in",
                words.INSTALLER_SHOW_ICON(),
                "See what is running.",
                first or options.show_icon_at_sign_in,
            ),
            Toggle(
                "start_server_at_sign_in",
                words.INSTALLER_START_SERVER(),
                "Run the local server as you.",
                options.start_server_at_sign_in,
                recommended=False,
            ),
        ]
    )
    options.set_sign_in(
        icon=values["show_icon_at_sign_in"], server=values["start_server_at_sign_in"]
    )


def choose_options(session: Session, options: InstallOptions, detected: Detected) -> InstallOptions:
    console = session.console
    console.screen(words.INSTALLER_CHOOSE(), (3, INSTALL_STEPS))
    windows = session.env.windows
    items = [
        Toggle(
            "desktop",
            words.INSTALLER_DESKTOP(),
            "The BeatNeat window: scan, review, apply and undo.",
            options.desktop,
        ),
        Toggle(
            "cli",
            words.INSTALLER_CLI(),
            "Use BeatNeat in a terminal.",
            options.cli,
        ),
        Toggle(
            "add_to_path",
            words.INSTALLER_PATH(),
            "Type beatneat in any new terminal window.",
            options.add_to_path,
        ),
        Toggle(
            "start_menu_shortcut",
            words.INSTALLER_MENU() if windows else words.INSTALLER_APPLICATIONS(),
            "BeatNeat (and its setup) in the Start Menu."
            if windows
            else "An entry in your desktop's applications menu.",
            options.start_menu_shortcut,
        ),
        Toggle(
            "desktop_shortcut",
            words.INSTALLER_DESKTOP_SHORTCUT(),
            "A BeatNeat icon on the desktop.",
            options.desktop_shortcut,
        ),
        Toggle(
            "use_server",
            words.INSTALLER_SERVER_USE(),
            words.INSTALLER_SERVER_DETAIL(),
            options.use_server,
            recommended=False,
        ),
    ]
    values = console.toggles(
        items, redraw=lambda: console.screen(words.INSTALLER_CHOOSE(), (3, INSTALL_STEPS))
    )
    first = not options.use_server
    for key, value in values.items():
        setattr(options, key, value)
    choose_sign_in(console, options, first=first)
    options.set_extras(choose_addons(session, options.extras(), step=(4, INSTALL_STEPS)))
    if options.speech:
        console.section(words.INSTALLER_SPEECH_MODEL())
        model = console.choose(
            "Which Whisper model should the add-on use?",
            [(name, f"{name} ({size})", "") for name, size in SPEECH_MODELS.items()],
            options.speech_model if options.speech_model in SPEECH_MODELS else "large-v3",
        )
        options.speech_model = model
        options.speech_model_download = console.confirm(
            f"Download it now ({SPEECH_MODELS[model]}) so it works offline?", False
        )
    console.section(ai_app_texts.TITLE)
    for note in ai_app_notes(detected):
        console.paragraph(note)
    choose_ai_apps(console, options, detected)
    choose_tools(session, options, detected)
    first_run_settings(session, options)
    return options


def choose_addons(
    session: Session, current: list[str], *, step: tuple[int, int] | None = None
) -> list[str]:
    if not session.interactive:
        return addon_keys(current)
    console = session.console

    def redraw() -> None:
        console.screen(words.INSTALLER_ADDONS(), step)
        console.paragraph("Sizes are approximate Windows x64 examples. Shared packages count once.")

    redraw()
    choices = console.toggles(
        [
            Toggle(
                addon.key,
                addon_title(addon.key),
                addon.setup_text,
                addon.key in current,
                recommended=False,
            )
            for addon in ADDONS
        ],
        redraw=redraw,
    )
    return addon_keys(key for key, enabled in choices.items() if enabled)


def requested_addons(
    current: list[str], *, include: list[str] | None = None, exclude: list[str] | None = None
) -> list[str]:
    added, removed = set(addon_keys(include or ())), set(addon_keys(exclude or ()))
    if overlap := added & removed:
        raise ValueError(f"Choose to add or remove {', '.join(sorted(overlap))}.")
    return addon_keys((set(current) | added) - removed)


def choose_tools(session: Session, options: InstallOptions, detected: Detected) -> None:
    console = session.console
    manager = detected.package_manager
    for number, tool in enumerate(TOOLS, start=1):
        console.screen(
            words.INSTALLER_EXTERNAL_NUMBER(number=number, total=len(TOOLS)), (5, INSTALL_STEPS)
        )
        status = detected.tools.get(tool.name)
        console.write(f" {_bold(console, tool_title(tool.name))}")
        console.paragraph(tool.purpose, "dim")
        console.write()
        choices: list[tuple[str, str, str]] = []
        default = "skip"
        if status is not None and status.usable:
            choices.append(
                ("use_found", f"Use the copy found ({status.version})", str(status.path))
            )
            default = "use_found"
        package = tool.packages.get(manager or "")
        candidate_problem = package_candidate_problem(tool, detected)
        existing_problem = unusable_tool_problem(status)
        if candidate_problem or existing_problem:
            console.paragraph(existing_problem or candidate_problem or "", "yellow")
        elif manager and package and options.program_route != "link-only":
            choices.append(("install", f"Install it for me with {manager}", f"package {package}"))
            if default == "skip":
                default = "install"
        choices.append(("path", "Point at a copy I already have", "you type its path"))
        if detected.database_exists:
            default = "skip"
            choices.append(("skip", words.INSTALLER_KEEP(), "use your current tool settings"))
        else:
            choices.append(("skip", "Skip it", "its features stay off until it is set in Settings"))
        pin = program_archive(tool.name, detected.platform, detected.machine)
        if pin is not None and not session.env.offline and options.program_route == "auto":
            label = (
                "Verified third-party build" if tool.name == "ffmpeg" else "Verified AcoustID build"
            )
            choices.append(("archive", label, pin.description))
            if (
                candidate_problem
                and not existing_problem
                and default == "skip"
                and not detected.database_exists
            ):
                default = "archive"
        elif pin is None and options.program_route == "auto":
            console.paragraph(no_archive_message(detected.platform), "dim")
        choices.append(("download", "Open the official download page", DOWNLOAD_PAGES[tool.name]))
        current = options.tools.get(tool.name)
        if current is not None and any(key == current.action for key, _, _ in choices):
            default = current.action
        while True:
            action = console.choose("Which one?", choices, default)
            if action == "download":
                if session.env.sandbox is None:
                    webbrowser.open(DOWNLOAD_PAGES[tool.name])
                continue
            if action != "path":
                options.tools[tool.name] = ToolChoice(action)
                break
            path = pasted_path(console.ask(f"Path of {tool.executable}"))
            found = find_tool(tool, session.env, explicit=path)
            if found.usable and found.path:
                console.status("pass", f"{tool.executable} {found.version}", found.path)
                options.tools[tool.name] = ToolChoice("path", found.path)
                detected.tools[tool.name] = found
                break
            console.status("fail", "That copy cannot be used", found.problem or "not found")


def _bold(console: Console, text: str) -> str:
    from beatneat.installer.terminal import style

    return style(console.caps, text, "bold", "bright")


def _same_volume(first: Path, second: Path) -> bool | None:
    def existing(path: Path) -> Path | None:
        probe = path
        while not probe.exists():
            if probe.parent == probe:
                return None
            probe = probe.parent
        return probe

    left, right = existing(first), existing(second)
    if left is None or right is None:
        return None
    try:
        return os.stat(left).st_dev == os.stat(right).st_dev
    except OSError:
        return None


def first_run_settings(session: Session, options: InstallOptions) -> None:
    console = session.console
    console.screen(words.INSTALLER_LIBRARY(), (6, INSTALL_STEPS))
    console.write(f" {_bold(console, 'Music folders')}")
    console.paragraph(
        "Type each folder that holds your music, one per line, then press Enter on an empty "
        "line. You can add more later in the app."
    )
    folders = list(options.library_folders)
    while True:
        folder = pasted_path(console.ask("Music folder (Enter when done)"))
        if not folder:
            break
        if not Path(folder).expanduser().is_dir():
            console.status("warn", "That folder does not exist", folder)
            continue
        folders.append(str(Path(folder).expanduser()))
    options.library_folders = folders
    console.write()
    console.write(f" {_bold(console, words.HOME_RECOVERY())}")
    console.paragraph(
        f"BeatNeat keeps removed songs here. {FILE_UNDO_NOTE} "
        "Choose a folder on the same drive as your music so a move there is instant "
        "and needs no extra space."
    )
    suggestion = options.recovery_folder or (
        str(suggested_folder(Path(Path(folders[0]).anchor))) if folders else ""
    )
    while True:
        recovery = pasted_path(console.ask("Recovery folder (Enter for none yet)", suggestion))
        if not recovery:
            options.recovery_folder = None
            break
        path = Path(recovery).expanduser()
        if folders and any(is_within(path, Path(folder)) for folder in folders):
            console.status("warn", "Choose a folder outside your music folders", recovery)
            continue
        same = _same_volume(path, Path(folders[0])) if folders else None
        if same is False:
            console.status(
                "warn",
                "This is another drive than your music",
                "Moves to it copy the files and need free space; the same drive is better.",
            )
            if not console.confirm("Use it anyway?", False):
                continue
        options.recovery_folder = str(path)
        break
    console.screen(words.INSTALLER_ACCOUNTS(), (7, INSTALL_STEPS))
    console.write(f" {_bold(console, 'Online identification')}")
    console.paragraph(
        "Online lookups send only fingerprints and short title or artist queries to "
        "MusicBrainz, AcoustID and the cover archives; never audio or your file paths.",
        "dim",
    )
    options.online_lookups = console.confirm("Allow online lookups?", options.online_lookups)
    options.musicbrainz_mirror_url = _ask_url(
        console,
        "MusicBrainz mirror URL (advanced, see docs/providers.md; Enter to skip)",
        options.musicbrainz_mirror_url,
    )
    console.write()
    console.write(f" {_bold(console, 'Accounts (optional)')}")
    console.paragraph(
        "Keys you enter here go in the system's credential store. They stay out of logs and "
        "settings. Press Enter to skip any of them.",
        "dim",
    )
    options.plex_server_url = _ask_url(
        console,
        "Plex server address, such as http://localhost:32400 (Enter to skip)",
        options.plex_server_url,
    )


def _ask_url(console: Console, question: str, current: str | None) -> str | None:
    """An http(s) address, asked again until it is one; empty skips it."""

    while True:
        value = console.ask(question, current or "")
        if not value:
            return None
        if value.startswith(("http://", "https://")):
            return value
        console.status("warn", "Type an address that starts with http:// or https://", value)


def acoustid_setup_advice() -> str:
    """Explain the next account step for this build without reading personal credentials."""
    if packaged_application_key_state() == "built_in":
        return (
            "BeatNeat includes the AcoustID application key. For fingerprint lookups, "
            "choose Connect account… in Settings to link your free AcoustID account."
        )
    return (
        "From 1 January 2027, AcoustID lookups need your AcoustID user API key "
        "(from acoustid.org's API key page) in Settings."
    )


def ask_secrets(session: Session, options: InstallOptions) -> Secrets:
    secrets = Secrets()
    console = session.console
    for spec in CREDENTIALS:
        if spec.name == "acoustid":
            if not options.online_lookups:
                continue
            if packaged_application_key_state() == "built_in":
                console.paragraph(acoustid_setup_advice(), "dim")
                continue
        if spec.name == "plex" and not options.plex_server_url:
            continue
        console.paragraph(f"{spec.title}: {spec.purpose}", "dim")
        value = console.secret(spec.title)
        if value:
            secrets.set(spec.name, value)
            session.log.register_secret(value)
            console.status("pass", f"{spec.title} received", "it will be stored securely")
    return secrets


def show_summary(
    session: Session,
    plan: Plan,
    options: InstallOptions,
    secrets: Secrets,
    version: str,
    detected: Detected,
) -> None:
    console = session.console
    console.screen(words.STEP_SUMMARY(), (8, INSTALL_STEPS))
    rows = install_summary_rows(plan, options, secrets, version, detected=detected)
    console.box("What will happen", rows)
    console.paragraph(
        "Never touched: your music files, the recovery folder's contents, your other programs.",
        "green",
    )
    console.write()


def choose_ai_apps(console: Console, options: InstallOptions, detected: Detected) -> None:
    """The AI apps to connect, and what they may do (0.8.67). Nothing is ticked at first."""

    states = {key: state for key, state in detected.ai_apps.items() if state != "blocked"}
    chosen = chosen_ai_apps(options, detected)
    ticks = console.toggles(
        [
            Toggle(
                key,
                APP[key].name,
                ai_app_texts.row_note(key, state, state == "connected"),
                state == "connected" if chosen is None else key in chosen,
                recommended=False,
            )
            for key, state in states.items()
        ]
    )
    options.ai_apps = [key for key, ticked in ticks.items() if ticked]
    options.ai_apps_may_apply = None
    if not options.ai_apps:
        return
    title, detail = ai_app_texts.MAY_APPLY
    if ai_app_texts.before_update(states, options.ai_apps, detected.ai_app_access):
        detail = f"Allowed before this setup. {detail}"
    initial = starting_point(detected.ai_app_access, connected="connected" in states.values())
    answer = console.choose(
        ai_app_texts.SWITCH_TITLE,
        [("prepare", *ai_app_texts.MAY_PREPARE), ("apply", title, detail)],
        "apply" if initial.may_apply else "prepare",
    )
    options.ai_apps_may_apply = answer == "apply"


def ai_app_notes(detected: Detected) -> list[str]:
    """What a text setup says above the list."""

    if not detected.ai_apps:
        return [ai_app_texts.NONE_FOUND, ai_app_texts.WITHOUT]
    return [
        ai_app_texts.INTRO,
        ai_app_texts.READS,
        *(
            f"{ai_app_texts.subject(key)}: {ai_app_texts.row_note(key, state, False)}"
            for key, state in detected.ai_apps.items()
            if state == "blocked"
        ),
    ]


def _connected_apps_row(session: Session) -> list[str]:
    names = [APP[key].name for key in session.system.ai_apps().connected_to(session.layout.root)]
    if not names:
        return []
    listed = " and in ".join(names)
    return [f"BeatNeat's entry in {listed}. Nothing else in these apps changes."]


def install_summary_rows(
    plan: Plan,
    options: InstallOptions,
    secrets: Secrets,
    version: str,
    *,
    program_warnings: Mapping[str, str] | None = None,
    detected: Detected | None = None,
) -> list[str]:
    rows = [f"Install BeatNeat {version} in {plan.manifest.root}"]
    rows.append(words.INSTALLER_PROGRAM_ROUTE_LINE(route=route_text(options.program_route)[0]))
    if options.speech:
        model = (
            f" and the {options.speech_model} model ({SPEECH_MODELS[options.speech_model]})"
            if options.speech_model_download
            else ""
        )
        rows.append(f"Install {ADDONS_BY_KEY['speech'].title}{model}")
    rows.extend(
        f"Install {ADDONS_BY_KEY[name].title}" for name in options.extras() if name != "speech"
    )
    if "mood" in options.extras():
        rows.append(f"{ESSENTIA_NOTICE} {ESSENTIA_MODEL_PAGE} · {ESSENTIA_LICENSE}")
    for name, tool_plan in plan.tools.items():
        title = TOOLS_BY_NAME[name].title
        if warning := (program_warnings or {}).get(name):
            rows.append(f"{title} skipped. {warning}")
        elif tool_plan.action == "install":
            rows.append(f"Install {title} with {tool_plan.manager} (accepts its license)")
        elif tool_plan.archive is not None:
            publisher = (
                "a third-party build linked from ffmpeg.org" if name == "ffmpeg" else "upstream"
            )
            rows.append(f"Download {title}: {tool_plan.archive.description} ({publisher})")
        elif tool_plan.action == "use":
            rows.append(f"Use {title}: {tool_plan.path}")
        else:
            rows.append(f"{title}: not set ({tool_plan.note or 'skipped'})")
    shortcuts = [ShortcutSpec.from_json(item) for item in plan.manifest.shortcuts]
    places = sorted({"desktop" if "Desktop" in spec.path else "Start Menu" for spec in shortcuts})
    extras = []
    if places:
        extras.append("shortcuts (" + " and ".join(places) + ")")
    if plan.manifest.startup:
        if options.show_icon_at_sign_in:
            extras.append("the status icon at sign-in")
        if options.start_server_at_sign_in:
            extras.append("the server at sign-in")
    if plan.manifest.path_entry:
        extras.append("beatneat on PATH")
    if extras:
        rows.append("Add " + ", ".join(extras))
    rows.extend(f"Music: {folder}" for folder in options.library_folders)
    if options.recovery_folder:
        rows.append(f"Recovery folder: {options.recovery_folder}")
    accounts = [spec.title.split(" ")[0] for spec in CREDENTIALS if secrets.get(spec.name)]
    rows.append(
        "Online lookups "
        + ("on" if options.online_lookups else "off")
        + (f"; keys stored securely: {', '.join(accounts)}" if accounts else "")
    )
    if detected is not None:
        rows.extend(
            ai_app_texts.review_rows(
                detected.ai_apps,
                chosen_ai_apps(options, detected),
                ai_app_access(options, detected),
            )
        )
    return rows


def run_install(
    session: Session,
    options: InstallOptions,
    *,
    source: Path,
    secrets: Secrets | None = None,
) -> int:
    staging = session.env.locations.temp / f"beatneat-setup-{utc_stamp()}"
    try:
        return _install(session, options, source=source, secrets=secrets, staging=staging)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _install(
    session: Session,
    options: InstallOptions,
    *,
    source: Path,
    secrets: Secrets | None,
    staging: Path,
) -> int:
    console = session.console
    layout = session.layout
    plan: Plan | None
    try:
        prepared = prepare_local(source, staging)
    except (SourceError, LayoutError) as exc:
        console.status("fail", "The source cannot be installed", str(exc))
        return EXIT_REFUSED
    try:
        require_folder_support(session.env.locations, prepared.folder, prepared.version)
        if session.wizard is None:
            welcome(session, prepared)
        detected = detect(session.env, layout, session.system, tool_paths=_explicit_paths(options))
        if session.wizard is None or detected.blocked:
            show_checks(session, detected)
        if detected.blocked:
            console.status(
                "fail",
                "The installation cannot continue",
                "; ".join(r.title for r in detected.blocked),
            )
            return EXIT_REFUSED
        if detected.manifest is not None or layout.pointer_path.exists():
            console.status(
                "fail",
                "BeatNeat is already installed here",
                "Use 'beatneat-setup update', 'repair' or 'uninstall' instead.",
            )
            return EXIT_REFUSED
        if session.wizard is not None:
            selected = session.wizard(
                InstallDraft(
                    session.env,
                    layout,
                    session.system,
                    prepared,
                    detected,
                    options,
                    secrets or Secrets(),
                )
            )
            if selected is None:
                raise Cancelled
            session.layout, options, plan, secrets = (
                selected.layout,
                selected.options,
                selected.plan,
                selected.secrets,
            )
        else:
            plan, options, secrets = _review_legacy_setup(
                session, prepared, detected, options, secrets
            )
        if plan is not None and "mood" in options.extras():
            _offer_saved_download(session, can_continue=True)
    except AnswersError as exc:
        console.status("fail", "The installation cannot continue", str(exc))
        return EXIT_REFUSED
    except Cancelled:
        console.write()
        console.status("info", "Setup cancelled", "Nothing was changed.")
        return EXIT_CANCELLED
    if plan is None:
        return EXIT_REFUSED
    console.screen(words.INSTALLER_INSTALLING(), (9, INSTALL_STEPS))
    result, ctx = run_plan(session, plan, secrets)
    command_warning = next(
        (
            check.detail
            for check in ctx.notes.get("validation", [])
            if check.id == "command" and check.status == "warn"
        ),
        None,
    )
    done = f"BeatNeat {prepared.version} is installed"
    code = _finish(session, result, ctx, done if command_warning else done + " and validated")
    if code == EXIT_OK:
        session.results["install_review"] = install_summary_rows(
            plan,
            options,
            secrets,
            prepared.version,
            program_warnings=ctx.notes.get("program_warnings"),
        )
        if command_warning:
            session.results["command_warning"] = command_warning
            session.results["install_review"].insert(0, command_warning)
        session.results["program_warnings"] = ctx.notes.get("program_warnings", {})
        session.results["ai_apps"] = ai_app_texts.result_rows(
            detected.ai_apps,
            chosen_ai_apps(options, detected),
            ai_app_access(options, detected),
            ctx.notes.get("ai_app_warnings", {}),
        )
        session.results["open_desktop"] = options.desktop
        session.results["server_port"] = options.server_port if options.cli else None
        _after_install(session, ctx, options)
    return code


def _review_legacy_setup(
    session: Session,
    prepared: PreparedSource,
    detected: Detected,
    options: InstallOptions,
    secrets: Secrets | None,
) -> tuple[Plan | None, InstallOptions, Secrets]:
    console = session.console
    if session.interactive:
        options = choose_options(session, options, detected)
        secrets = ask_secrets(session, options)
    secrets = secrets or Secrets()
    options.install_root = str(session.layout.root)
    options.validate()
    plan = plan_install(
        session.env,
        session.layout,
        session.system,
        options,
        detected,
        source=prepared.folder,
        version=prepared.version,
        source_description=prepared.description,
        secrets=secrets,
    )
    show_summary(session, plan, options, secrets, prepared.version, detected)
    if session.interactive:
        if not console.confirm("Install now?", True, writes=True):
            raise Cancelled
    elif not session.assume_yes:
        console.status("fail", "Not confirmed", "Run with --yes to install without questions.")
        return None, options, secrets
    return plan, options, secrets


def _explicit_paths(options: InstallOptions) -> dict[str, str]:
    return {
        name: choice.path
        for name, choice in options.tools.items()
        if choice.action == "path" and choice.path
    }


def _after_install(session: Session, ctx: Context, options: InstallOptions) -> None:
    console = session.console
    if session.control is not None and console.caps.vt:
        seconds = max(0, int(session.control.snapshot().elapsed))
        minutes, seconds = divmod(seconds, 60)
        elapsed = f"{minutes} min {seconds} s" if minutes else f"{seconds} s"
        console.write()
        console.paragraph(f"BeatNeat is ready · Completed in {elapsed}", "green", "bold")
        console.write(" " + progress_bar(console.caps, 100, 100, width=32))
        if rows := session.results.get("install_review"):
            console.section("What setup did")
            for row in rows:
                console.paragraph(row)
        console.paragraph(NEVER_TOUCHED, "green")
    if not session.results.get("command_warning"):
        console.section("Next")
        if session.env.windows and options.cli:
            console.write("  Open a new terminal to use: beatneat --help")
        setup = "beatneat-setup.cmd" if session.env.windows else "beatneat-setup"
        console.write(
            "  Update, modify add-ons, repair or uninstall later: "
            + fit_paths(str(session.layout.bin / setup), console.caps.width - 40)
        )
    if not session.interactive or not session.offer_start or session.env.sandbox is not None:
        return
    choices = [("none", "Not now", "")]
    if options.desktop:
        choices.insert(0, ("desktop", "Start the desktop app", "the first-run guide opens"))
    if options.cli:
        choices.append(("server", "Start the background server", f"on port {options.server_port}"))
    if session.control is not None and console.caps.vt:
        # Keep the completion checklist visible while asking how to start.
        choice = Console.choose(console, "Start BeatNeat now?", choices, choices[0][0])
    else:
        choice = console.choose("Start BeatNeat now?", choices, choices[0][0])
    start_choice(session, choice, options.server_port)


def start_choice(session: Session, choice: str, port: int = 8765) -> None:
    launcher = session.layout.bin / "launcher.py"
    env = session.env
    if choice == "desktop":
        windowed = env.python.with_name("pythonw.exe") if env.windows else env.python
        env.spawn(
            [windowed if windowed.is_file() else env.python, launcher, "desktop"],
            extra_env={"BEATNEAT_SETUP_DESKTOP": "1"},
        )
        session.console.status("pass", "The desktop app is starting")
    elif choice == "server":
        ctx = _context(
            session, Manifest(root=str(session.layout.root), python=str(env.python)), Secrets(), {}
        )
        try:
            start_server(ctx, port)
            session.console.status("pass", f"The background server answers on port {port}")
        except Exception as exc:
            session.console.status("fail", "The background server did not start", str(exc))


# Update -----------------------------------------------------------------------------------------


def prepare_update_source(
    session: Session,
    spec: str,
    *,
    github_api: str | None = None,
    github_token: str | None = None,
) -> PreparedSource:
    staging = session.env.locations.temp / f"beatneat-update-{utc_stamp()}"
    if spec == "github":
        api = github_api or GITHUB_API
        if api != GITHUB_API and session.env.sandbox is None:
            raise SourceError("--github-api is for tests in a sandbox only")
        fetcher = JsonFetcher(
            allow_loopback_http=session.env.sandbox is not None, token=github_token
        )
        if api == GITHUB_API:
            return prepare_github(fetcher, staging)
        return prepare_github(
            fetcher,
            staging,
            api_base=api,
            download_prefix=f"{api}/download/",
            page_prefix=f"{api}/release/",
        )
    if spec.startswith("git:"):
        return prepare_git(spec.removeprefix("git:"), session.env, staging)
    return prepare_local(Path(spec).expanduser(), staging)


def run_update(
    session: Session,
    *,
    source_spec: str | None,
    update_tools: bool = False,
    allow_downgrade: bool = False,
    github_api: str | None = None,
    include_addons: list[str] | None = None,
    exclude_addons: list[str] | None = None,
) -> int:
    console = session.console
    manifest = _manifest(session)
    if manifest is None or manifest.active is None:
        console.status("fail", "BeatNeat is not installed here", str(session.layout.root))
        return EXIT_REFUSED
    current = manifest.versions.get(manifest.active)
    console.screen(words.INSTALLER_UPDATE())
    console.key_values(
        [
            ("Installed", f"{current.version if current else '?'} ({manifest.active})"),
            ("Program folder", str(session.layout.root)),
        ]
    )
    try:
        if source_spec is None:
            if not session.interactive:
                console.status(
                    "fail",
                    "No source given",
                    "Use --source github, a folder, an archive or git:REPO#REF.",
                )
                return EXIT_REFUSED
            choice = console.choose(
                "Where is the new version?",
                [
                    (
                        "github",
                        "The newest GitHub release",
                        "verified: final, immutable, digest-checked and attested",
                    ),
                    (
                        "folder",
                        "A folder or an archive on this computer",
                        "a source tree or an sdist (.tar.gz/.zip)",
                    ),
                    ("git", "A git ref of a local repository", "git:REPOSITORY#REF"),
                ],
                "github",
            )
            if choice == "github":
                source_spec = "github"
            elif choice == "folder":
                source_spec = console.ask("Folder or archive")
            else:
                source_spec = "git:" + console.ask("Repository#ref")
        try:
            prepared = prepare_update_source(session, source_spec, github_api=github_api)
        except (SourceError, LayoutError, OSError) as exc:
            console.status("fail", "The new version cannot be used", str(exc))
            return EXIT_REFUSED
        try:
            choices = requested_addons(
                list(current.extras) if current is not None else [],
                include=include_addons,
                exclude=exclude_addons,
            )
            extras = choose_addons(session, choices)
            plan = plan_update(
                session.env,
                session.layout,
                manifest,
                source=prepared.folder,
                version=prepared.version,
                source_description=prepared.description,
                update_tools=update_tools,
                allow_downgrade=allow_downgrade,
                extras=extras,
                system=session.system,
            )
        except ValueError as exc:
            console.status("fail", "The update cannot run", str(exc))
            return EXIT_REFUSED
        console.write()
        console.box(
            f"Update to {prepared.version}",
            [
                "1. BeatNeat's windows are asked to close; the background server's runs "
                "pause and resume afterwards.",
                "2. Your database is backed up and checked.",
                "3. The new version is installed beside the current one, with its own "
                "packages, and checked before anything switches.",
                "4. It becomes the active version and upgrades the database at its first start.",
                "5. Everything is validated. If any step fails, the previous version and the "
                "database backup come back.",
            ],
        )
        _show_selected_addons(console, extras)
        if "mood" in extras:
            _offer_saved_download(session, can_continue=True)
        if update_tools:
            if recorded_program_route(manifest.options) == "link-only":
                console.status("info", "Link only keeps external programs as they are")
            elif any(step.kind == "tools.upgrade" for step in plan.steps):
                console.status("info", "Tools installed by the setup are updated too")
        _explain_commands(session)
        if not session.confirm(f"Update to {prepared.version} now?", True, writes=True):
            raise Cancelled
    except Cancelled:
        console.status("info", "Update cancelled", "Nothing was changed.")
        return EXIT_CANCELLED
    session.log.attach(session.layout.logs / f"setup-update-{utc_stamp()}.log")
    console.section("Updating")
    result, ctx = run_plan(session, plan, Secrets(), commit_actions=_update_commit_actions())
    return _finish(session, result, ctx, f"BeatNeat {prepared.version} is installed and validated")


def _explain_commands(session: Session) -> None:
    text = (
        "Setup removes its old commands. Replace mp3-cleaner with beatneat and "
        "mp3-cleaner-setup with beatneat-setup. Keep the same arguments."
    )
    if session.env.platform == "darwin":
        text += " Open beatneat-addons.command instead of mp3-cleaner-addons.command."
    session.console.paragraph(text)


def _show_selected_addons(console: Console, extras: list[str]) -> None:
    console.key_values([("Add-ons", ", ".join(addon_title(k) for k in extras) or "None")])


def _local_download_retention(session: Session) -> int | None:
    pointer = session.layout.read_pointer()
    if pointer is None:
        return DEFAULT_DOWNLOAD_RETENTION_DAYS
    app = AppVersion(session.env, session.layout, pointer.active, session.log)
    try:
        days = app.bridge("installer-download-retention", timeout=10.0, log_output=False).get(
            "days"
        )
    except BridgeError:
        return None
    return days if type(days) is int and 1 <= days <= MAX_DOWNLOAD_RETENTION_DAYS else None


def _offer_saved_download(
    session: Session, *, can_continue: bool = False, discard: bool = False
) -> int:
    console = session.console
    root = session.env.guard(session.layout.model_downloads)
    assets = mood_assets()
    try:
        if not root.exists() and not root.is_symlink():
            if discard:
                console.status("info", "There is no saved Mood model download")
            return EXIT_OK
        preview = inspect_saved_download(
            root, assets, retention_days=_local_download_retention(session)
        )
        if not preview.staged:
            if discard:
                console.status("info", "There is no saved Mood model download")
            return EXIT_OK
        remaining = preview.total - preview.saved
        detail = (
            f"{size_text(preview.saved)} saved · {size_text(remaining)} left "
            f"· {preview.saved / preview.total:.0%}"
        )
        if not preview.saved:
            detail = "Setup will download the models from the beginning."
        if discard:
            console.status("info", "Saved Mood model download", detail)
            if not session.confirm(
                f"Discard saved download and free {preview.staged:,} staged bytes?",
                False,
                writes=True,
            ):
                return EXIT_CANCELLED
        elif session.interactive:
            continuation = (
                words.INSTALLER_CONTINUE_DOWNLOAD()
                if can_continue and preview.saved
                else "Keep saved download"
            )
            choice = console.choose(
                "Saved Mood model download",
                [
                    ("keep", continuation, detail),
                    ("discard", "Discard saved download", f"Free {preview.staged:,} staged bytes"),
                ],
                "keep",
            )
            if choice != "discard":
                return EXIT_OK
        else:
            console.status("info", "Saved Mood model download", detail)
            return EXIT_OK
        freed = discard_saved_download(root, assets, preview)
        console.status(
            "pass", "Discarded the saved Mood model download", f"{size_text(freed)} cleared"
        )
        return EXIT_OK
    except (OSError, LayoutError, ValueError) as error:
        console.status("warn", "Setup could not check the saved Mood model download", str(error))
        return EXIT_REFUSED


def run_modify(
    session: Session,
    *,
    include_addons: list[str] | None = None,
    exclude_addons: list[str] | None = None,
    discard_saved_download: bool = False,
) -> int:
    console = session.console
    if discard_saved_download:
        return _offer_saved_download(session, discard=True)
    manifest = _manifest(session)
    active = manifest.active if manifest is not None else None
    if manifest is None or active is None or active not in manifest.versions:
        console.status("fail", "BeatNeat is not installed here", str(session.layout.root))
        return EXIT_REFUSED
    current = manifest.versions[active].extras
    try:
        requested = requested_addons(current, include=include_addons, exclude=exclude_addons)
        extras = choose_addons(session, requested)
        _offer_saved_download(
            session, can_continue="mood" in extras and set(extras) != set(current)
        )
        if set(extras) == set(current):
            console.status("info", "The optional add-ons are unchanged")
            return EXIT_OK
        plan = plan_modify(session.env, session.layout, manifest, extras=extras)
        console.screen(words.INSTALLER_MODIFY_TITLE())
        _show_selected_addons(console, extras)
        console.paragraph(
            "BeatNeat will close its windows, create and check a separate environment, "
            "then switch to it. A failed installation keeps the previous environment."
        )
        _explain_commands(session)
        if not session.confirm("Change the optional add-ons now?", True, writes=True):
            raise Cancelled
    except ValueError as error:
        console.status("fail", "The add-ons cannot be changed", str(error))
        return EXIT_REFUSED
    except Cancelled:
        console.status("info", "Add-on changes cancelled", "Nothing was changed.")
        return EXIT_CANCELLED
    session.log.attach(session.layout.logs / f"setup-modify-{utc_stamp()}.log")
    # Keep the existing version folders. An optional package change need not prune app history.
    result, ctx = run_plan(session, plan, Secrets(), commit_actions=_update_commit_actions()[1:])
    return _finish(session, result, ctx, "Optional add-ons updated")


def _update_commit_actions() -> list[tuple[str, Callable[[Context], None]]]:
    def prune(ctx: Context) -> None:
        keep = {ctx.manifest.active, ctx.manifest.previous}
        for version_id in ctx.layout.installed_versions():
            if version_id in keep:
                continue
            remove_tree(ctx, ctx.layout.version_dir(version_id), within=ctx.layout.versions)
            ctx.manifest.versions.pop(version_id, None)
            ctx.log.info(f"removed the old version {version_id}")
        ctx.layout.write_manifest(ctx.manifest)

    def restart_server(ctx: Context) -> None:
        port = ctx.notes.get("server_was_running")
        if port:
            start_server(ctx, int(port))

    return [
        ("remove the version before the previous one", prune),
        ("restart the server", restart_server),
    ]


# Repair, status and rollback ---------------------------------------------------------------------


def run_repair(session: Session, *, resync: bool = False) -> int:
    console = session.console
    manifest = _manifest(session)
    if manifest is None or manifest.active is None:
        console.status("fail", "BeatNeat is not installed here", str(session.layout.root))
        return EXIT_REFUSED
    record = manifest.versions[manifest.active]
    try:
        require_folder_support(
            session.env.locations, session.layout.version_dir(manifest.active), record.version
        )
    except AnswersError as exc:
        console.status("fail", "Repair is not possible", str(exc))
        return EXIT_REFUSED
    console.screen(words.INSTALLER_REPAIR())
    console.paragraph("Checking the installation first (nothing changes during the checks).")
    plan_data = validation_from_manifest(manifest, manifest.active, record.version)
    ctx = _context(
        session, manifest, Secrets(), {"tools": tools_from_manifest(manifest, session.env)}
    )
    try:
        RepairCheck.ensure_ready(ctx)
    except StepFailed as exc:
        console.status("fail", "Repair cannot start", str(exc))
        return EXIT_REFUSED
    results = run_validation(ctx, ValidationPlan.from_json(plan_data))
    _checklist(session, results, "Before the repair")
    failures = [r for r in results if r.status == "fail"]
    if not failures and not resync and not retired_commands(ctx):
        console.status("pass", "Nothing needs repairing")
        return EXIT_OK
    needs_resync = resync or any(
        r.id in {"version", "qt", "speech", "database", "doctor"} for r in failures
    )
    _explain_commands(session)
    if not session.confirm("Repair it now?", True, writes=True):
        return EXIT_CANCELLED
    session.log.attach(session.layout.logs / f"setup-repair-{utc_stamp()}.log")
    plan = plan_repair(
        session.env, session.layout, manifest, resync=needs_resync, system=session.system
    )
    plan.notes["tools"] = _refresh_tools(session, manifest)
    console.section("Repairing")
    result, run_ctx = run_plan(session, plan, Secrets())
    return _finish(session, result, run_ctx, "The installation is repaired and validated")


def _refresh_tools(session: Session, manifest: Manifest) -> dict[str, Any]:
    """Each recorded tool found again (a moved or upgraded program gets its new real path)."""

    found: dict[str, Any] = {}
    for name, record in manifest.tools.items():
        if not record.path and record.choice == "skip":
            continue
        spec = TOOLS_BY_NAME.get(name)
        if spec is None:
            continue
        status = find_tool(
            spec,
            session.env,
            explicit=record.path if record.path and Path(record.path).is_file() else None,
        )
        if not status.usable:
            status = find_tool(spec, session.env)
        if status.usable:
            found[name] = status
    return found


def run_status(session: Session, *, as_json: bool = False) -> int:
    console = session.console
    manifest = _manifest(session)
    if manifest is None:
        if as_json:
            console.write(json.dumps({"installed": False, "root": str(session.layout.root)}))
        else:
            console.status("info", "BeatNeat is not installed here", str(session.layout.root))
        return EXIT_REFUSED
    pointer = session.layout.read_pointer()
    if as_json:
        data = manifest.to_json()
        data["installed"] = True
        data["pointer"] = (
            {"active": pointer.active, "previous": pointer.previous} if pointer else None
        )
        console.write(json.dumps(data, indent=2, sort_keys=True))
        return EXIT_OK
    console.screen("Status")
    active = manifest.versions.get(manifest.active or "")
    previous = manifest.versions.get(manifest.previous or "")
    rows = [
        (words.INSTALLER_VERSION(), f"{active.version} ({manifest.active})" if active else "none"),
        (
            "Previous (rollback)",
            f"{previous.version} ({manifest.previous})" if previous else "none",
        ),
        ("Program folder", manifest.root),
        ("Your data", str(session.env.locations.app_data_dir)),
        (words.HOME_RECOVERY(), manifest.recovery_folder or "not set by the setup"),
        ("Pointer", pointer.active if pointer else "missing"),
    ]
    console.key_values(rows)
    console.section("Options")
    options = manifest.options
    console.key_values(
        [
            (words.INSTALLER_DESKTOP(), _yes(options.get("desktop"))),
            (words.INSTALLER_CLI(), _yes(options.get("cli"))),
            (
                words.INSTALLER_ADDONS(),
                ", ".join(active.extras) if active and active.extras else "None",
            ),
            (
                "Icon at sign-in",
                _yes(bool(manifest.startup and manifest.options.get("show_icon_at_sign_in"))),
            ),
            (
                "Server at sign-in",
                _yes(
                    bool(manifest.startup and manifest.options.get("start_server_at_sign_in", True))
                ),
            ),
            ("On PATH", manifest.path_entry or "no"),
            (
                words.INSTALLER_AI_APPS(),
                ", ".join(
                    APP[key].name
                    for key in session.system.ai_apps().connected_to(session.layout.root)
                )
                or "none connected",
            ),
            (words.INSTALLER_PROGRAM_ROUTE(), route_text(recorded_program_route(options))[0]),
        ]
    )
    console.section(words.INSTALLER_EXTERNAL())
    for name, record in manifest.tools.items():
        detail = f"{record.version or '?'} at {record.path}" if record.path else "not set"
        origin = (
            "verified archive installed by the setup"
            if record.choice == "archive"
            else f"installed by the setup with {record.manager}"
            if record.installed_by_setup and record.manager
            else "yours"
        )
        console.status(
            "info",
            tool_title(name) if name in TOOLS_BY_NAME else name,
            f"{detail} ({origin})",
        )
    if manifest.shortcuts:
        console.section("Shortcuts")
        for item in manifest.shortcuts:
            console.write(f"  {item.get('path')}")
    if manifest.database_backups:
        console.section("Database backups kept")
        for item in manifest.database_backups[-5:]:
            console.write(f"  {item.get('taken_at')}  {item.get('path')}")
    if manifest.history:
        console.section("History")
        for item in manifest.history[-8:]:
            console.write(f"  {item.get('at')}  {item.get('operation')}  {item.get('version')}")
    return EXIT_OK


def _yes(value: object) -> str:
    return "yes" if value else "no"


def run_programs(session: Session, *, route: str | None) -> int:
    """Change the setup-only route preference through the same manifest transaction."""
    manifest = _manifest(session)
    console = session.console
    if manifest is None or not session.layout.is_install_root():
        console.status("fail", "BeatNeat is not installed here", str(session.layout.root))
        return EXIT_REFUSED
    current = recorded_program_route(manifest.options)
    console.screen(words.INSTALLER_EXTERNAL())
    console.paragraph(words.INSTALLER_ROUTE_INFO())
    console.key_values([(words.INSTALLER_CURRENT_ROUTE(), route_text(current)[0])])
    if route is None:
        if not session.interactive:
            return EXIT_OK
        route = console.choose(
            "How should setup obtain programs?",
            route_choices(),
            current,
        )
    if route not in PROGRAM_ROUTES:
        console.status("fail", "Unknown Programs route", route)
        return EXIT_REFUSED
    label, description = route_text(route)
    console.status("info", label, description)
    if route == current:
        return EXIT_OK
    if not session.confirm("Save this choice for future setup runs?", False, writes=True):
        return EXIT_CANCELLED
    manifest.options["program_route"] = route
    session.layout.journal_dir.mkdir(exist_ok=True)
    session.log.attach(session.layout.logs / f"setup-programs-{utc_stamp()}.log")
    plan = Plan(
        "programs", [ManifestWrite("Save the Programs route", {"operation": "programs"})], manifest
    )
    result, ctx = run_plan(session, plan, Secrets())
    return _finish(session, result, ctx, "The Programs route was saved")


def run_shortcuts(session: Session, *, answers: Path | None = None) -> int:
    manifest = _manifest(session)
    console = session.console
    if manifest is None or not session.layout.is_install_root():
        console.status("fail", "BeatNeat is not installed here", str(session.layout.root))
        return EXIT_REFUSED
    base = options_from_answers(
        {
            key: manifest.options[key]
            for key in (*SHORTCUT_SETTINGS, "desktop", "cli")
            if key in manifest.options
        }
    )
    if answers is not None:
        selected = load_answers(answers, base=deepcopy(base))
        for key in SHORTCUT_SETTINGS:
            setattr(base, key, getattr(selected, key))
    elif session.interactive:
        console.screen(words.INSTALLER_SHORTCUTS())
        console.paragraph(f"AI apps are in BeatNeat's {ai_app_texts.LATER}.")
        items = [
            Toggle(key, title, detail, bool(getattr(base, key)))
            for key, title, detail in (
                (
                    "start_menu_shortcut",
                    words.INSTALLER_SHORTCUT(),
                    "Add the application menu entry.",
                ),
                (
                    "desktop_shortcut",
                    words.INSTALLER_DESKTOP_SHORTCUT(),
                    "Add an icon to the desktop.",
                ),
                ("add_to_path", words.INSTALLER_PUT_COMMAND(), "Use beatneat from a new terminal."),
                (
                    "use_server",
                    words.INSTALLER_SERVER_USE(),
                    words.INSTALLER_SERVER_DETAIL(),
                ),
            )
        ]
        first = not base.use_server
        for key, value in console.toggles(items).items():
            setattr(base, key, value)
        choose_sign_in(console, base, first=first)
        if base.has_sign_in:
            port = console.ask("Local server port", str(base.server_port))
            if not port.isascii() or not port.isdecimal() or len(port) > 5:
                console.status("fail", "Enter a port from 1024 to 65535")
                return EXIT_REFUSED
            base.server_port = int(port)
        base.validate()
    else:
        console.status("info", "Run interactively or provide a setup answers file")
        return EXIT_OK
    plan = plan_shortcuts(session.env, session.layout, session.system, manifest, base)
    if not plan.steps:
        console.status("pass", "The shortcuts are unchanged")
        return EXIT_OK
    console.screen("Review the shortcut changes")
    console.box("What will change", [step.title for step in plan.steps])
    if not session.confirm("Apply these setup changes?", False, writes=True):
        return EXIT_CANCELLED
    session.log.attach(session.layout.logs / f"setup-shortcuts-{utc_stamp()}.log")
    result, ctx = run_plan(session, plan, Secrets())
    return _finish(session, result, ctx, "The shortcut choices were saved")


def run_rollback(session: Session, *, restore_database: bool | None = None) -> int:
    console = session.console
    manifest = _manifest(session)
    if manifest is None or not manifest.previous:
        console.status("fail", "There is no previous version to roll back to")
        return EXIT_REFUSED
    active = manifest.versions.get(manifest.active or "")
    previous = manifest.versions.get(manifest.previous)
    if previous is None:
        console.status("fail", "The previous version is not recorded")
        return EXIT_REFUSED
    console.screen(words.INSTALLER_ROLLBACK())
    console.key_values(
        [
            ("Now", f"{active.version if active else '?'} ({manifest.active})"),
            ("Back to", f"{previous.version} ({manifest.previous})"),
        ]
    )
    try:
        require_folder_support(
            session.env.locations, session.layout.version_dir(manifest.previous), previous.version
        )
    except AnswersError as exc:
        console.status("fail", "Roll back is not possible", str(exc))
        return EXIT_REFUSED
    _explain_commands(session)
    needs_restore = False
    if session.env.locations.database_path.is_file():
        doctor = AppVersion(session.env, session.layout, manifest.previous, session.log).cli(
            "doctor", timeout=1800
        )
        needs_restore = doctor.returncode != 0
    backup = next(
        (b for b in reversed(manifest.database_backups) if b.get("before") == manifest.previous),
        None,
    )
    if needs_restore:
        console.paragraph(
            f"Your database was upgraded for {active.version if active else 'the newer version'}"
            f" and {previous.version} cannot open it. The backup taken before the update "
            f"({backup.get('taken_at') if backup else 'none found'}) can be restored; changes "
            "made since then are lost (the current database is backed up first).",
            "yellow",
        )
        if backup is None:
            console.status("fail", "No backup to restore", "Roll back is not possible safely.")
            return EXIT_REFUSED
        if restore_database is False:
            console.status("fail", "The database must be restored to roll back")
            return EXIT_REFUSED
        if restore_database is None and not session.confirm(
            "Restore that backup and roll back?", False, writes=True
        ):
            return EXIT_CANCELLED
    elif not session.confirm(f"Roll back to {previous.version}?", True, writes=True):
        return EXIT_CANCELLED
    try:
        plan = plan_rollback(
            session.env,
            session.layout,
            manifest,
            restore_database=needs_restore,
            system=session.system,
        )
    except ValueError as exc:
        console.status("fail", "Roll back is not possible", str(exc))
        return EXIT_REFUSED
    session.log.attach(session.layout.logs / f"setup-rollback-{utc_stamp()}.log")
    console.section("Rolling back")
    result, ctx = run_plan(session, plan, Secrets())
    return _finish(session, result, ctx, f"BeatNeat {previous.version} is active again")


# Uninstall --------------------------------------------------------------------------------------


def run_uninstall(
    session: Session, *, remove_user_data: bool | None = None, remove_tools: bool | None = None
) -> int:
    console = session.console
    manifest = _manifest(session)
    if manifest is None:
        console.status("fail", "BeatNeat is not installed here", str(session.layout.root))
        return EXIT_REFUSED
    console.screen(words.INSTALLER_UNINSTALL())
    installed_tools = [
        name
        for name, record in manifest.tools.items()
        if record.installed_by_setup and record.package
    ]
    console.box(
        "Will be removed",
        [
            f"The program folder {manifest.root} (every version and its packages)",
            *(f"Shortcut: {item.get('path')}" for item in manifest.shortcuts),
            *(["The selected sign-in start"] if manifest.startup else []),
            *([f"{manifest.path_entry} from your PATH"] if manifest.path_entry else []),
            *_connected_apps_row(session),
            *(
                [
                    "The plugin sandbox: each plugin's Windows AppContainer profile and the "
                    "plugin-host runtime folder"
                ]
                if session.env.platform == "win32"
                else []
            ),
        ],
    )
    console.write()
    console.box(
        "Kept unless you choose otherwise",
        [
            f"Your data: {session.env.locations.app_data_dir} "
            "(the database, settings, logs and backups)",
            *(
                f"{TOOLS_BY_NAME[name].title}, installed by the setup"
                for name in installed_tools
                if name in TOOLS_BY_NAME
            ),
        ],
        color="yellow",
    )
    console.write()
    console.box(
        "Never touched",
        ["Your music files and the recovery folder's contents; programs you installed yourself."],
        color="green",
    )
    try:
        if remove_user_data is None:
            remove_user_data = (
                console.confirm(
                    "Also remove your data (to the Recycle Bin, so it can be restored)?", False
                )
                if session.interactive
                else False
            )
        if remove_tools is None:
            remove_tools = (
                bool(installed_tools)
                and session.interactive
                and console.confirm("Also uninstall the programs the setup installed?", False)
            )
        if not session.confirm("Uninstall BeatNeat now?", session.assume_yes, writes=True):
            raise Cancelled
    except Cancelled:
        console.status("info", "Uninstall cancelled", "Nothing was changed.")
        return EXIT_CANCELLED
    session.log.attach(session.env.locations.temp / f"beatneat-setup-uninstall-{utc_stamp()}.log")
    try:
        plan = plan_uninstall(
            session.env,
            session.layout,
            manifest,
            system=session.system,
            remove_user_data=bool(remove_user_data),
        )
    except (OSError, ValueError) as exc:
        console.status("fail", "Uninstall stopped", str(exc))
        return EXIT_REFUSED
    held = [Path(path) for path in plan.notes["held_data"]]
    originals = [
        Path(str(step.params["source"])) for step in plan.steps if step.kind == "folder.hold"
    ][: len(held)]
    tools_to_remove = installed_tools if remove_tools else []

    def delete_program(ctx: Context) -> None:
        hold = Path(str(plan.notes["program_hold"]))
        if (
            hold.parent == session.layout.root.parent
            and hold.name.startswith(".mp3-cleaner-removing-")
            and hold.exists()
        ):
            session.env.guard(hold)
            tree = check_program_files(hold, expected=ctx.notes["program_identity"])
            shutil.rmtree(tree)

    def recycle_data(ctx: Context) -> None:
        for original, hold in zip(originals, held, strict=True):
            if hold.exists() and not original.exists():
                os.rename(hold, original)
                session.system.recycle(original)
                if original.parent.name == APP_AUTHOR:
                    with contextlib.suppress(OSError):
                        original.parent.rmdir()  # only when nothing else is in it

    runtime_folder = session.env.locations.app_data_dir / "plugins" / "host"
    sandbox_removal: dict[str, object] = {}

    def remove_plugin_sandbox(ctx: Context) -> None:
        # 0.8.62: the plugin AppContainer profiles and the runtime folder go whether or not the
        # data stays (the folder is a copy of the program, not data). A data folder set aside
        # above holds the runtime folder until it is recycled, so it is removed from there.
        folder = runtime_folder
        for original, hold in zip(originals, held, strict=True):
            if is_within(folder, original):
                folder = hold / folder.relative_to(original)
        sandbox_removal.update(session.system.remove_plugin_sandbox(folder))
        if not sandbox_removal.get("removed", False):
            raise RuntimeError(
                "the plugin sandbox was not removed completely: "
                f"{sandbox_removal.get('failed_profiles') or sandbox_removal.get('runtime_error')}"
            )

    def uninstall_tools(ctx: Context) -> None:
        for name in tools_to_remove:
            record = manifest.tools[name]
            result = session.system.package_command(
                str(record.manager), "uninstall", str(record.package)
            )
            if not result.ok:
                raise RuntimeError(f"{record.package}: {result.summary()}")

    def clean_journal(ctx: Context) -> None:
        if plan.journal_dir is not None and plan.journal_dir.is_dir():
            shutil.rmtree(plan.journal_dir, ignore_errors=True)

    console.section("Uninstalling")
    result, ctx = run_plan(
        session,
        plan,
        Secrets(),
        commit_actions=[
            ("delete the program files", delete_program),
            ("remove the plugin sandbox", remove_plugin_sandbox),
            ("move your data to the Recycle Bin", recycle_data),
            ("uninstall the programs the setup installed", uninstall_tools),
            ("clean up", clean_journal),
        ],
    )
    if not result.committed:
        return _finish(session, result, ctx, "")
    report = verify_uninstall(
        session,
        manifest,
        bool(remove_user_data),
        tools_to_remove,
        {
            **plan.notes,
            "plugin_runtime_folder": str(runtime_folder),
            "ai_app_warnings": ctx.notes.get("ai_app_warnings", {}),
        },
    )
    _checklist(session, report, "What was removed")
    left = [r for r in report if r.status == "fail"]
    for warning in result.commit_warnings:
        console.status("warn", "After the uninstall", warning)
    console.status("info", "The log", str(session.log.path))
    if left:
        console.status("warn", "Some items were left behind", "see the list above")
        return EXIT_INCOMPLETE
    console.status("pass", "BeatNeat is uninstalled")
    return EXIT_OK


def verify_uninstall(
    session: Session,
    manifest: Manifest,
    removed_data: bool,
    removed_tools: list[str],
    notes: dict[str, Any],
) -> list[CheckResult]:
    """Check that everything listed was removed, and what was kept is still there."""

    results: list[CheckResult] = []

    def check(check_id: str, title: str, ok: bool, detail: str, fail_detail: str) -> None:
        results.append(
            CheckResult(check_id, title, "pass" if ok else "fail", detail if ok else fail_detail)
        )

    root = Path(manifest.root)
    check("program", "Program folder", not root.exists(), "removed", f"still there: {root}")
    if notes.get("plugin_runtime_folder"):
        left = session.system.plugin_sandbox_profiles()
        runtime = Path(str(notes["plugin_runtime_folder"]))
        check(
            "plugin-sandbox",
            "Plugin sandbox",
            not left and not runtime.exists(),
            "removed (its profiles and the runtime folder)",
            f"left: {', '.join(left) or runtime}",
        )
    hold = Path(str(notes.get("program_hold", "")))
    check("hold", "Program files deleted", not hold.exists(), "deleted", f"left: {hold}")
    for item in manifest.shortcuts + ([manifest.startup] if manifest.startup else []):
        path = Path(str(item.get("path")))
        check(
            "shortcut",
            "Shortcut",
            not path.exists(),
            f"removed: {path.name}",
            f"still there: {path}",
        )
    if manifest.path_entry:
        on_path = session.system.path_contains(Path(manifest.path_entry))
        check("path", "PATH entry", not on_path, "removed", "still on PATH")
    for key, warning in notes.get("ai_app_warnings", {}).items():
        check("ai_app", APP[key].name, False, "", warning)
    data = session.env.locations.app_data_dir
    if removed_data:
        kept = notes.get("kept_data", [])
        check(
            "data",
            "Your data",
            not data.exists() or any(is_within(data, Path(k)) for k in kept),
            "moved to the Recycle Bin",
            f"still there: {data}",
        )
    else:
        results.append(
            CheckResult(
                "data",
                "Your data",
                "pass",
                f"kept: {data}" if data.exists() else "kept (there was none yet)",
            )
        )
    if manifest.recovery_folder:
        recovery = Path(manifest.recovery_folder)
        results.append(
            CheckResult(
                "recovery",
                "Recovery folder",
                "pass",
                f"untouched: {recovery}"
                if recovery.exists()
                else "untouched (BeatNeat creates it at its first change)",
            )
        )
    for name in removed_tools:
        spec = TOOLS_BY_NAME[name]
        still = find_tool(spec, session.env)
        check(
            f"tool:{name}",
            spec.title,
            not still.found,
            "uninstalled",
            f"still installed at {still.path}",
        )
    return results


__all__ = [
    "EXIT_CANCELLED",
    "EXIT_INCOMPLETE",
    "EXIT_OK",
    "EXIT_REFUSED",
    "EXIT_ROLLED_BACK",
    "Session",
    "acoustid_setup_advice",
    "default_source",
    "recover_interrupted",
    "run_install",
    "run_plan",
    "run_repair",
    "run_rollback",
    "run_status",
    "run_uninstall",
    "run_update",
    "start_choice",
    "verify_uninstall",
]
