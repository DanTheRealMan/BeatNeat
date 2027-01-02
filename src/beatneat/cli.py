"""Console entry point for BeatNeat."""

from __future__ import annotations

import argparse
import gc
import json
import sys
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager, ExitStack, suppress
from functools import partial
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Any

from beatneat import __version__
from beatneat.application.diagnostics import DatabaseDiagnostics, inspect_application_database
from beatneat.application.interpreter_lock import (
    answer_while_working,
    freeze_start_up_objects,
)
from beatneat.application.library_version import (
    NEWER_LIBRARY_MESSAGE,
    NewerLibraryError,
    recent_refusal,
    record_refusal,
)
from beatneat.application.parallel_work import in_multiprocessing_child, shutdown_worker_pool
from beatneat.application.startup_progress import (
    StartupEvent,
    StartupStep,
    observe_startup,
    startup_step,
)
from beatneat.application.upgrade_reservation import (
    API_SERVER_KIND,
    MCP_SERVER_KIND,
    UpdatePendingError,
    UpgradeReservationStore,
)
from beatneat.automation.end_writing import (
    SIGNAL_WAIT_SECONDS,
    begin_to_end,
    end_with_the_role,
    finish_writes,
    time_left,
)
from beatneat.automation.stop_signal import ends_in_time, ends_on_stop_signal
from beatneat.config import AppPaths
from beatneat.installation_guard import (
    check_installation_admission,
    monitor_installation,
)

# 0.8.6: seconds the automation API server waits at shutdown for open connections and tasks
# before uvicorn cancels them (uvicorn's own default waits forever).
API_SHUTDOWN_GRACE_SECONDS = 30


def build_parser() -> argparse.ArgumentParser:
    """Build the lightweight CLI wrapper around the desktop app."""
    parser = argparse.ArgumentParser(
        prog="beatneat",
        description="Launch the BeatNeat desktop application.",
    )
    parser.add_argument("--version", action="store_true", help="print the application version")
    parser.add_argument(
        "--safe-mode",
        action="store_true",
        help="launch with online lookup, automatic processing, and media writes disabled",
    )
    commands = parser.add_subparsers(dest="command")
    from beatneat.tray_runtime import add_commands

    add_commands(commands)
    commands.add_parser(
        "doctor",
        help="inspect application health without changing durable state",
    )
    commands.add_parser(
        "integrity-check",
        help="run a read-only integrity check on the application database",
    )
    seed_uat = commands.add_parser(
        "seed-uat",
        help="create a new isolated synthetic writable-UAT sandbox",
    )
    seed_uat.add_argument("--root", required=True, type=Path, help="new absolute UAT root")
    seed_uat.add_argument(
        "--format",
        dest="media_format",
        default="mp3",
        choices=("mp3", "flac", "ogg", "opus", "ape", "mp2", "wma"),
        help="container of the synthetic source (default mp3)",
    )
    launch_uat = commands.add_parser(
        "launch-uat",
        help="launch a completed isolated synthetic UAT sandbox",
    )
    launch_uat.add_argument("--root", required=True, type=Path, help="existing UAT root")
    database_backup = commands.add_parser(
        "database-backup",
        help="create and verify a committed application database backup",
    )
    database_backup.add_argument("--output", required=True, type=Path)
    database_restore = commands.add_parser(
        "database-restore",
        help=(
            "validate and schedule a database backup for restoration at the next start of the "
            "desktop or an automation server (or automation restore-apply)"
        ),
    )
    database_restore.add_argument("--input", required=True, type=Path)
    database_restore.add_argument("--confirm-restart", action="store_true", required=True)
    smb_check = commands.add_parser(
        "smb-check",
        help="run a bounded read-only reliability probe against an absolute UNC share",
    )
    smb_check.add_argument("--root", required=True, type=Path)
    smb_check.add_argument("--timeout", type=float, default=30.0)
    smb_worker = commands.add_parser("smb-probe-worker", help=argparse.SUPPRESS)
    smb_worker.add_argument("--root", required=True, type=Path)
    # 0.8.34 (part SB): the desktop's recovery-folder walk, in a child process (read-only).
    walk_worker = commands.add_parser(
        "recovery-walk-worker", help=argparse.SUPPRESS, description=argparse.SUPPRESS
    )
    walk_worker.add_argument("--root", required=True, type=Path)
    update_check = commands.add_parser(
        "update-check",
        help=(
            "check explicitly for an immutable digest-bound attested Windows release (with the "
            "saved GitHub token, github_credential_ref, sent to api.github.com only)"
        ),
    )
    # 0.7.72: the release channel and the scheduled checks' state.
    update_check.add_argument(
        "--releases",
        choices=("prerelease", "final"),
        default=None,
        help=(
            "the releases to report (default: the saved update_check_releases setting, else "
            "prerelease); a pre-release is announced only, never offered as an installer"
        ),
    )
    update_check.add_argument(
        "--status",
        action="store_true",
        help=(
            "print the scheduled update checks' state (system.update_status) without "
            "contacting GitHub"
        ),
    )
    # 0.7.95: SQLite's releases and the bundled SQLite (system.sqlite_status,
    # system.sqlite_update_check).
    update_check.add_argument(
        "--sqlite",
        action="store_true",
        help=(
            "check SQLite's releases instead (sqlite.org and PyPI's pysqlite3); with "
            "sqlite_auto_update = automatic a newer bundled SQLite is installed beside the "
            "database for the next start when no process holds the writer lease; with "
            "--status, print the SQLite status without a network request"
        ),
    )
    _add_plugin_commands(commands)
    automation = commands.add_parser(
        "automation",
        help="use the terminal, HTTP API, or MCP automation interfaces",
    )
    automation_commands = automation.add_subparsers(dest="automation_command", required=True)
    capabilities = automation_commands.add_parser(
        "capabilities",
        help="list automation operations, safety classifications and platform limits",
    )
    capabilities.add_argument("--json", action="store_true", dest="as_json")
    status = automation_commands.add_parser(
        "status",
        help="show automation health, AcoustID user API key availability and Chromaprint version",
    )
    status.add_argument("--json", action="store_true", dest="as_json")
    status.add_argument(
        "--integrity",
        action="store_true",
        help="also run SQLite's quick_check on the database now (read-only; can take a while)",
    )
    status.add_argument(
        "--full-integrity",
        action="store_true",
        help="run SQLite's full integrity_check on the live database (read-only)",
    )
    call = automation_commands.add_parser(
        "call",
        help="invoke any catalog operation with a JSON object",
        description=(
            "Changes go to the local API server when it holds writing for this library. "
            "Use absolute paths in the JSON. The terminal handles input and output files. "
            "Filtered saved results from library.duplicates.audit add matching_groups to each "
            "summary.patterns entry alongside groups and removable_groups for the whole entry. "
            "matching_skipped counts skipped groups within the chosen pattern and filters "
            "before paging."
        ),
    )
    call.add_argument("operation", help="stable dotted operation name")
    call.add_argument(
        "--input",
        default=None,
        dest="input_json",
        help="JSON object containing operation arguments",
    )
    call.add_argument(
        "--input-file",
        type=Path,
        default=None,
        help="UTF-8 JSON object file (recommended for PowerShell)",
    )
    call.add_argument(
        "--csv-file",
        type=Path,
        help="Read a local CSV for library.tags.import.preview. Supply its mapping as JSON.",
    )
    # 0.8.61: save a report's CSV export (library.missing_albums.report, the album
    # completeness audit) as a file.
    call.add_argument(
        "--csv-output",
        type=Path,
        default=None,
        help=(
            "Write the result's CSV export (its csv field; ask for it with csv_output) to this "
            "UTF-8 file. A result without one writes nothing."
        ),
    )
    acoustid_link = automation_commands.add_parser(
        "acoustid-link", help="connect your AcoustID account using a browser approval code"
    )
    acoustid_link.add_argument(
        "--no-browser", action="store_true", help="show the link and code without opening a browser"
    )
    api = automation_commands.add_parser("api", help="serve the authenticated localhost HTTP API")
    api.add_argument("--host", default="127.0.0.1")
    api.add_argument("--port", type=int, default=8765)
    api.add_argument(
        "--status-origin", choices=("menu", "desktop", "scheduler"), help=argparse.SUPPRESS
    )
    api.add_argument(
        "--token",
        default=None,
        help=(
            "bearer token; defaults to BEATNEAT_API_TOKEN, else the stable token kept in the "
            "OS credential store (generated once)"
        ),
    )
    # 0.7.69: the whole-database foreign-key check runs only after a migration unless asked.
    api.add_argument(
        "--foreign-key-check",
        action="store_true",
        help="validate every foreign key of the database at start (read-only; can take minutes)",
    )
    mcp = automation_commands.add_parser("mcp", help="serve Model Context Protocol tools")
    mcp.add_argument("--transport", choices=("stdio", "streamable-http"), default="stdio")
    mcp.add_argument("--host", default="127.0.0.1")
    mcp.add_argument("--port", type=int, default=8766)
    mcp.add_argument(
        "--foreign-key-check",
        action="store_true",
        help="validate every foreign key of the database at start (read-only; can take minutes)",
    )
    # 0.7.47: the host-safe playback server (no writer lease, read-only database, four tools).
    mcp.add_argument(
        "--playback-only",
        action="store_true",
        help=(
            "serve only library.play/.stop/.status and plex.track.links: no writer lease, "
            "no migrations or recovery, the database opened read-only"
        ),
    )
    # 0.7.54: a client of the running API server (playback tools only, never the database).
    mcp.add_argument(
        "--client",
        action="store_true",
        help=(
            "serve the playback tools by forwarding them to the running API server with the "
            "published playback token (retries while it restarts; never opens the database)"
        ),
    )
    mcp.add_argument(
        "--retry-seconds",
        type=float,
        default=None,
        help="--client: how long a call waits for the server (default: the published setting)",
    )
    mcp.add_argument(
        "--player",
        choices=("default_app", "builtin"),
        default=None,
        help="--playback-only: the default player (default_app: the Windows registered player)",
    )
    mcp.add_argument(
        "--library-root",
        action="append",
        type=Path,
        default=None,
        dest="library_roots",
        help=(
            "--playback-only: a folder whose files may be played (repeatable); replaces the "
            "saved roots, so a path-only play never opens the database"
        ),
    )
    # 0.7.69: drain the running API server for a deploy (no STOP files, no hard kill).
    drain = automation_commands.add_parser(
        "drain",
        help=(
            "drain the running API server for a restart: refuse new writes, wait until none is "
            "in flight, then let it exit (never opens the database)"
        ),
    )
    drain.add_argument(
        "--no-exit",
        action="store_false",
        dest="exit_when_drained",
        help="keep the server running once drained (writes stay refused until --cancel)",
    )
    drain.add_argument(
        "--cancel", action="store_true", help="accept writes again (system.drain.cancel)"
    )
    drain.add_argument(
        "--wait",
        type=float,
        default=3600.0,
        dest="wait_seconds",
        help="seconds to wait for the drain and the exit (default 3600; 0 returns at once)",
    )
    drain.add_argument(
        "--url",
        default=None,
        help="the server's URL (default: the published connection file, else 127.0.0.1:8765)",
    )
    drain.add_argument(
        "--token",
        default=None,
        help=(
            "the full-access API token (default: BEATNEAT_API_TOKEN, the published token "
            "file, else the OS credential store); never printed"
        ),
    )
    drain.add_argument(
        "--connection-file",
        type=Path,
        default=None,
        help="the server's published automation-api.json (default: the application folder's)",
    )
    drain.add_argument("--reason", default=None, help="a short note recorded with the drain")
    # 0.7.78: operation runs stop at their next safe boundary instead of finishing.
    drain.add_argument(
        "--stop-runs",
        action="store_true",
        help=(
            "stop every operation run at its next safe boundary (paused) instead of waiting for "
            "it to finish; the restarted API server resumes them "
            "(operation_runs_resume_after_restart)"
        ),
    )
    drain.add_argument("--json", action="store_true", dest="as_json")
    # 0.8.59: make the running read-only API server the writer now (system.take_writing).
    take_writing = automation_commands.add_parser(
        "take-writing",
        help=(
            "make the running read-only API server the writer now, when no other BeatNeat "
            "process writes (never opens the database)"
        ),
    )
    take_writing.add_argument(
        "--wait",
        type=float,
        default=0.0,
        dest="wait_seconds",
        help="seconds to keep trying while another process still writes (0-60, default 0)",
    )
    take_writing.add_argument(
        "--url",
        default=None,
        help="the server's URL (default: the published connection file, else 127.0.0.1:8765)",
    )
    take_writing.add_argument(
        "--token",
        default=None,
        help=(
            "the full-access API token (default: BEATNEAT_API_TOKEN, the published token "
            "file, else the OS credential store); never printed"
        ),
    )
    take_writing.add_argument(
        "--connection-file",
        type=Path,
        default=None,
        help="the server's published automation-api.json (default: the application folder's)",
    )
    take_writing.add_argument("--json", action="store_true", dest="as_json")
    # 0.8.62 (T0913): Review in a browser on the running API server.
    review_browser = automation_commands.add_parser(
        "review-browser",
        help=(
            "open Review in a browser on this computer, show whether it is ready, or sign out "
            "every browser session (never opens the database; never prints a sign-in code)"
        ),
    )
    review_browser_commands = review_browser.add_subparsers(
        dest="review_browser_command", required=True
    )
    review_browser_open = review_browser_commands.add_parser(
        "open", help="open Review in the default browser with a one-time, 60-second sign-in"
    )
    review_browser_open.add_argument(
        "--ipv6", action="store_true", help="use the IPv6 loopback address ([::1]) instead"
    )
    review_browser_commands.add_parser("status", help="whether Review in a browser is ready")
    review_browser_commands.add_parser(
        "sign-out", help="sign out every browser session and end every unused sign-in link"
    )
    for command in review_browser_commands.choices.values():
        command.add_argument(
            "--url",
            default=None,
            help="the server's URL (default: the published connection file, else 127.0.0.1:8765)",
        )
        command.add_argument(
            "--token",
            default=None,
            help="the full-access API token (default: as automation drain finds it); never printed",
        )
        command.add_argument(
            "--connection-file",
            type=Path,
            default=None,
            help="the server's published automation-api.json (default: the application folder's)",
        )
        command.add_argument("--json", action="store_true", dest="as_json")
    # 0.7.78: operation runs on the running API server (results kept server-side).
    runs = automation_commands.add_parser(
        "runs",
        help=(
            "submit, follow and control operation runs on the running API server; their "
            "results are kept by the server (never opens the database)"
        ),
    )
    runs_commands = runs.add_subparsers(dest="runs_command", required=True)
    runs_submit = runs_commands.add_parser(
        "submit", help="run an operation on the server asynchronously (operations.runs.submit)"
    )
    runs_submit.add_argument("operation", help="stable dotted operation name")
    runs_get = runs_commands.add_parser("get", help="one run with a page of its items")
    runs_get.add_argument("run_id")
    runs_get.add_argument("--items-offset", type=int, default=0)
    runs_get.add_argument("--items-limit", type=int, default=100)
    runs_list = runs_commands.add_parser("list", help="the kept runs, newest first")
    runs_list.add_argument(
        "--status", default=None, help="one or several statuses, comma-separated, or active"
    )
    runs_list.add_argument("--operation", default=None, help="only runs of this operation")
    runs_list.add_argument("--limit", type=int, default=50)
    runs_list.add_argument("--offset", type=int, default=0)
    # 0.8.22: Continue names the same command as resume (the API name stays). 0.8.61: Pause,
    # Continue and Cancel; ``stop`` is a deprecated alias of pause (it used to be cancel's).
    runs_cancel = runs_commands.add_parser(
        "cancel",
        help=(
            "Cancel a run: end it at its next safe point and discard its progress "
            "(operations.runs.cancel)"
        ),
    )
    runs_cancel.add_argument("run_id")
    runs_cancel.add_argument(
        "--paused-segment", type=int, help="end only this exact paused segment"
    )
    runs_pause = runs_commands.add_parser(
        "pause",
        aliases=["stop"],
        help=(
            "Pause a run at its next safe point and keep its progress for Continue "
            "(operations.runs.pause; stop is a deprecated alias)"
        ),
    )
    runs_pause.add_argument("run_id")
    runs_resume = runs_commands.add_parser(
        "resume",
        aliases=["continue"],
        help="Continue a paused or interrupted run (operations.runs.resume)",
    )
    runs_resume.add_argument("run_id")
    runs_wait = runs_commands.add_parser(
        "wait", help="wait for a run to end, printing its progress to stderr"
    )
    runs_wait.add_argument("run_id")
    for command in (runs_submit, runs_resume):
        command.add_argument(
            "--input",
            default=None,
            dest="input_json",
            help="JSON object of the operation's arguments (resume: the arguments to override)",
        )
        command.add_argument(
            "--input-file",
            type=Path,
            default=None,
            help="UTF-8 JSON object file (recommended for PowerShell)",
        )
    for command, default_wait in ((runs_submit, 0.0), (runs_get, 0.0), (runs_wait, 3600.0)):
        command.add_argument(
            "--wait",
            type=float,
            default=default_wait,
            dest="wait_seconds",
            help=(
                "seconds to wait: submit and wait follow the run until it ends; get waits for "
                f"its status to change (default {default_wait:g})"
            ),
        )
    for command in (
        runs_submit,
        runs_get,
        runs_list,
        runs_cancel,
        runs_pause,
        runs_resume,
        runs_wait,
    ):
        command.add_argument(
            "--url",
            default=None,
            help="the server's URL (default: the published connection file, else 127.0.0.1:8765)",
        )
        command.add_argument(
            "--token",
            default=None,
            help="the full-access API token (default: as automation drain finds it); never printed",
        )
        command.add_argument(
            "--connection-file",
            type=Path,
            default=None,
            help="the server's published automation-api.json (default: the application folder's)",
        )
    # 0.7.83: apply a scheduled database restore with no server or desktop running.
    restore_apply = automation_commands.add_parser(
        "restore-apply",
        help=(
            "apply the scheduled database restore and compaction now (no automation server or "
            "desktop may hold the database writer lease; exit 0 applied or none scheduled, 1 "
            "postponed, 2 failed)"
        ),
    )
    restore_apply.add_argument("--json", action="store_true", dest="as_json")
    bridge = automation_commands.add_parser(
        "playback-bridge",
        help="copy the standard-library playback bridge out of the installation",
    )
    bridge.add_argument(
        "--install",
        type=Path,
        nargs="?",
        const=None,
        default=None,
        dest="install_directory",
        metavar="DIRECTORY",
        help="where to copy it (default: the application folder's bridge subfolder)",
    )
    extension = automation_commands.add_parser(
        "claude-extension",
        help="save BeatNeat.mcpb, which adds playback with BeatNeat to the Claude app",
    )
    extension.add_argument(
        "--output",
        type=Path,
        default=Path(),
        metavar="FILE",
        help="where to save it (default: BeatNeat.mcpb in the current folder)",
    )
    return parser


def _add_plugin_commands(commands: Any) -> None:
    """Check and pack a plugin and manage the reviewer signing step."""

    plugin = commands.add_parser(
        "plugin",
        help=(
            "check and pack a plugin, or sign the reviewed list with the designated "
            "reviewer key in this computer's keyring"
        ),
    )
    plugin_commands = plugin.add_subparsers(dest="plugin_command", required=True)
    check = plugin_commands.add_parser(
        "check", help="check a plugin folder (with its built component) or a .mp3cplugin package"
    )
    check.add_argument("path", type=Path, help="the plugin folder or the .mp3cplugin package")
    check.add_argument(
        "--component", type=Path, help="a plugin folder's built component (plugin.wasm)"
    )
    check.add_argument(
        "--memory-mb",
        type=int,
        default=512,
        help="the Memory per plugin to check the component against (default 512)",
    )
    check.add_argument("--json", action="store_true", dest="as_json")
    pack = plugin_commands.add_parser(
        "pack",
        help="build a .mp3cplugin from a plugin folder and its component, signed with the "
        "author key in this computer's keyring",
    )
    pack.add_argument("folder", type=Path, help="the plugin folder")
    pack.add_argument("--component", type=Path, required=True, help="its built component")
    pack.add_argument("--output", type=Path, required=True, help="the package to write")
    key = plugin_commands.add_parser("key", help="the signing keys in this computer's keyring")
    key_commands = key.add_subparsers(dest="key_command", required=True)
    for name, text in (
        ("create", "create the key in the keyring (never replaces one) and print its public key"),
        ("export", "print the public key only (never the private key)"),
    ):
        command = key_commands.add_parser(name, help=text)
        command.add_argument(
            "--role",
            choices=("reviewer", "author"),
            default="reviewer",
            help="the reviewer's key (default) or the author key of the project's own plugins",
        )
        command.add_argument("--output", type=Path, help="also write the public key to this file")
    sandbox = plugin_commands.add_parser(
        "sandbox",
        help="Remove plugin sandbox: the plugin AppContainer profiles and the runtime folder",
    )
    sandbox_commands = sandbox.add_subparsers(dest="sandbox_command", required=True)
    sandbox_preview = sandbox_commands.add_parser(
        "preview", help="show what Remove plugin sandbox removes and its confirmation id"
    )
    sandbox_preview.add_argument("--json", action="store_true", dest="as_json")
    sandbox_remove = sandbox_commands.add_parser(
        "remove", help="remove the plugin sandbox the preview showed and say what was removed"
    )
    chosen = sandbox_remove.add_mutually_exclusive_group(required=True)
    chosen.add_argument("--confirm", help="the confirmation id the preview printed")
    chosen.add_argument(
        "--uninstall",
        action="store_true",
        help=(
            "for an uninstaller: remove whatever plugin sandbox there is, without a preview; "
            "always exits 0 and gives up after 30 seconds, so it never holds up an uninstall"
        ),
    )
    sandbox_remove.add_argument("--json", action="store_true", dest="as_json")
    review = plugin_commands.add_parser(
        "review", help="preview and sign the reviewed list with the reviewer key"
    )
    review_commands = review.add_subparsers(dest="review_command", required=True)
    for name, text in (
        ("preview", "show exactly what signing would cover, and the list's SHA-256"),
        ("sign", "sign the list the preview showed and write reviewed.json and its signature"),
    ):
        command = review_commands.add_parser(name, help=text)
        command.add_argument("packages", type=Path, nargs="+", help="the reviewed packages")
        command.add_argument(
            "--author-key",
            type=Path,
            action="append",
            required=True,
            dest="author_keys",
            help="an author's exported public key (repeat for each author)",
        )
        command.add_argument("--sequence", type=int, required=True, help="the list's number")
        command.add_argument("--issued", required=True, help="the list's date, YYYY-MM-DD")
        if name == "preview":
            command.add_argument("--json", action="store_true", dest="as_json")
        else:
            command.add_argument(
                "--confirm",
                required=True,
                help="the list SHA-256 the preview printed (signing refuses any other list)",
            )
            command.add_argument(
                "--output",
                type=Path,
                required=True,
                help="a new (or empty) folder for the list and its signature, published together",
            )


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line interface."""
    parser = build_parser()
    args = parser.parse_args(argv)
    check_installation_admission()
    if args.version:
        print(f"BeatNeat {__version__}")
        # Keep the exact line read by guided setup for as long as direct upgrades
        # from 0.8.65 or older are supported, independently of the CLI alias.
        if sys.stdout is not None and not sys.stdout.isatty():
            print(f"MP3 Cleaner {__version__}")
        return 0
    if args.command in {None, "launch-uat"} and in_multiprocessing_child():
        return 0
    if args.command in {"tray", "status", "start", "stop", "restart"}:
        # A direct call to cli.main uses the same protected entry as the installed command.
        from beatneat.__main__ import main as guarded_main

        if args.safe_mode:
            parser.error("Start BeatNeat without a server command to use Safe Mode.")
        return guarded_main(argv)
    if args.command in {"doctor", "integrity-check"}:
        diagnostics = inspect_application_database(AppPaths.from_platform().database_path)
        if args.command == "doctor":
            return _print_doctor(diagnostics)
        return _print_integrity(diagnostics)
    if args.command == "seed-uat":
        from beatneat.application.uat_seed import seed_synthetic_uat

        try:
            uat_result = seed_synthetic_uat(args.root, media_format=args.media_format)
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"seed-uat: {exc}", file=sys.stderr)
            return 2
        _print_uat_seed(uat_result)
        return 0
    if args.command == "launch-uat":
        from beatneat.application.uat_seed import load_synthetic_uat

        try:
            paths = load_synthetic_uat(args.root)
        except (OSError, ValueError) as exc:
            print(f"launch-uat: {exc}", file=sys.stderr)
            return 2

        from beatneat.ui.app import end_desktop_process, launch_app

        return end_desktop_process(
            launch_app(paths=paths, safe_mode=True) if args.safe_mode else launch_app(paths=paths)
        )
    if args.command in {"database-backup", "database-restore"}:
        from beatneat.application.database_maintenance import (
            DatabaseMaintenanceError,
            DatabaseMaintenanceService,
        )

        paths = AppPaths.from_platform()
        service = DatabaseMaintenanceService(paths.database_path, paths.data_dir)
        try:
            if args.command == "database-backup":
                receipt = service.create_backup(args.output)
                print("database backup: ready")
                print(f"bytes: {receipt.size_bytes}")
                print(f"sha256: {receipt.sha256}")
                print(f"schema revision: {receipt.schema_revision}")
            else:
                pending = service.schedule_restore(args.input)
                # 0.7.83: the automation servers apply it too, and restore-apply does now.
                print(
                    "database restore: scheduled for the next start of the desktop or an "
                    "automation server (or run: beatneat automation restore-apply)"
                )
                print(f"bytes: {pending.size_bytes}")
                print(f"sha256: {pending.sha256}")
                print(f"schema revision: {pending.schema_revision}")
        except (DatabaseMaintenanceError, OSError, ValueError) as exc:
            print(f"{args.command}: {exc}", file=sys.stderr)
            return 2
        return 0
    if args.command == "recovery-walk-worker":
        from beatneat.application.recovery_capacity import recovery_walk_worker

        answer, code = recovery_walk_worker(args.root, watch_input=True, progress_stream=sys.stderr)
        print(answer, flush=True)
        return code
    if args.command in {"smb-check", "smb-probe-worker"}:
        from beatneat.application.smb_validation import (
            probe_smb_root,
            run_bounded_smb_probe,
        )

        try:
            report = (
                probe_smb_root(args.root)
                if args.command == "smb-probe-worker"
                else run_bounded_smb_probe(args.root, timeout_seconds=args.timeout)
            )
        except (OSError, ValueError) as exc:
            print(f"{args.command}: {exc}", file=sys.stderr)
            return 2
        print(report.to_json())
        return 0 if report.status in {"ready", "reconnected"} else 1
    if args.command == "update-check":
        return _run_update_check(args)

    if args.command == "automation":
        if args.automation_command == "api" and 0 < args.port <= 65535:
            from beatneat.application.service_control import Origin
            from beatneat.automation.tray_server import serving
            from beatneat.installation_guard import current_installation

            if (guard := current_installation()) is not None:
                origin: Origin = args.status_origin or (
                    "terminal" if sys.stdin and sys.stdin.isatty() else "scheduler"
                )
                if origin == "scheduler" and not args.status_origin:
                    from beatneat.installer.sign_in_settings import sign_in_start

                    if sign_in_start(list(sys.argv[1:] if argv is None else argv), args.port):
                        origin = "menu"
                with serving(args.port, origin, guard):
                    return _run_automation(args)
        try:
            return _run_automation(args)
        except KeyboardInterrupt:
            if args.automation_command == "mcp":
                return 0
            raise
    if args.command == "plugin":
        return _run_plugin(args)

    from beatneat.ui.app import end_desktop_process, launch_app

    # 0.8.37 (part UX): a read still running when the window closed ends with the process.
    return end_desktop_process(launch_app(safe_mode=True) if args.safe_mode else launch_app())


def _print_review_preview(preview: dict[str, Any]) -> None:
    print("Signing the reviewed list covers exactly these plugins:")
    for item in preview["plugins"]:
        print(f"  {item['id']} {item['version']} ({item['package']})")
        print(f"    package SHA-256:   {item['package_sha256']}")
        print(f"    component SHA-256: {item['component_sha256']}")
        print(f"    file list SHA-256: {item['files_sha256']}")
        print(f"    author key:        {item['author_key_id']}")
        print(f"    permissions:       {json.dumps(item['permissions'], sort_keys=True)}")
    print(
        f"Sequence {preview['sequence']}, issued {preview['issued']}, {preview['revoked']} revoked."
    )
    print(f"List SHA-256 (sign with --confirm {preview['list_sha256']}):")
    print(f"  {preview['list_sha256']}")


def _run_plugin_sandbox(args: argparse.Namespace) -> int:
    """``plugin sandbox preview|remove``: this user's plugin AppContainer profiles and the data
    folder's plugin-host runtime folder (``application/plugin_sandbox_cleanup``)."""

    from beatneat.application import plugin_sandbox_cleanup as cleanup

    folder = cleanup.runtime_folder(AppPaths.from_platform().data_dir)
    if args.sandbox_command == "preview":
        document = cleanup.preview(folder)
        if args.as_json:
            print(json.dumps(document, indent=2, sort_keys=True))
        else:
            print(document["summary"])
            for name in document["profiles"]:
                print(f"  profile: {name}")
            if not document["empty"]:
                print(f"Remove with: --confirm {document['confirmation_id']}")
        return 0
    if args.uninstall:
        return _uninstall_plugin_sandbox(cleanup, folder, as_json=args.as_json)
    result = cleanup.remove(folder, confirmation_id=args.confirm)
    if args.as_json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(result["message"])
    return 0 if result["removed"] else 1


# An uninstaller waits for ``plugin sandbox remove --uninstall``: it gives up after this long.
UNINSTALL_SANDBOX_SECONDS = 30.0


def _uninstall_plugin_sandbox(cleanup: Any, folder: Path, *, as_json: bool) -> int:
    """Remove the plugin sandbox for an uninstaller: never fails it and never holds it up.

    The removal runs on a daemon thread that is given ``UNINSTALL_SANDBOX_SECONDS``; whatever
    happens (done, refused, an error, out of time) is printed for the uninstall log and the
    exit code is 0. Anything left behind is what Settings > Plugins > Remove plugin sandbox
    or a later uninstall can still remove."""

    import threading

    outcome: dict[str, Any] = {}

    def remove() -> None:
        try:
            outcome["result"] = cleanup.remove(folder, confirmation_id=None)
        except Exception as exc:  # reported, never raised: the uninstall goes on
            outcome["error"] = f"{type(exc).__name__}: {exc}"

    worker = threading.Thread(target=remove, name="uninstall-plugin-sandbox", daemon=True)
    worker.start()
    worker.join(UNINSTALL_SANDBOX_SECONDS)
    if "result" in outcome:
        result = outcome["result"]
        message = str(result.get("message", ""))
    elif "error" in outcome:
        result = {"removed": False, "error": outcome["error"]}
        message = f"The plugin sandbox could not be removed: {outcome['error']}"
    else:
        result = {"removed": False, "timed_out": True}
        message = (
            f"Removing the plugin sandbox took longer than {UNINSTALL_SANDBOX_SECONDS:.0f} s; "
            "the uninstall goes on without it."
        )
    print(json.dumps(result, indent=2, sort_keys=True) if as_json else message)
    return 0


def _run_plugin(args: argparse.Namespace) -> int:
    """``plugin check|pack|key|review`` (0.8.62, plugins that propose).

    ``key`` and ``review sign`` use this computer's keyring (Windows: the Credential Manager): a
    key is created there and never leaves it; only its public half is printed or written.
    """

    from beatneat.application.plugin_author import (
        PluginCheckError,
        check_folder,
        check_package,
        pack,
    )
    from beatneat.application.plugin_signing import (
        SigningError,
        SigningKeys,
        preview_list,
        read_public_key,
    )
    from beatneat.domain.plugin_package import PluginPackageError

    command = args.plugin_command
    try:
        if command == "check":
            if args.path.is_dir():
                component = args.component.read_bytes() if args.component else None
                report = check_folder(args.path, component, memory_mb=args.memory_mb)
            else:
                report = check_package(args.path, memory_mb=args.memory_mb)
            if args.as_json:
                print(json.dumps(report.document(), ensure_ascii=False, indent=2, sort_keys=True))
            else:
                plugin = report.manifest
                name = "" if plugin is None else f" {plugin.id} {plugin.version}"
                print(f"plugin check{name}: {'passed' if report.passed else 'refused'}")
                for line in report.problems:
                    print(f"  problem: {line}")
                for line in report.warnings:
                    print(f"  warning: {line}")
            return 0 if report.passed else 1
        if command == "sandbox":
            return _run_plugin_sandbox(args)
        keys = SigningKeys()
        if command == "pack":
            result = pack(
                args.folder,
                args.component.read_bytes(),
                args.output,
                lambda data: keys.signature("author", data),
            )
            print(json.dumps(result, indent=2, sort_keys=True))
            return 0
        if command == "key":
            public = (
                keys.create(args.role) if args.key_command == "create" else keys.export(args.role)
            )
            document = public.document()
            if args.output is not None:
                args.output.write_text(
                    json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8"
                )
            print(json.dumps(document, indent=2, sort_keys=True))
            return 0
        author_keys = dict(read_public_key(path) for path in args.author_keys)
        if args.review_command == "preview":
            preview = preview_list(
                args.packages, author_keys=author_keys, sequence=args.sequence, issued=args.issued
            )
            if args.as_json:
                print(json.dumps(preview, indent=2, sort_keys=True))
            else:
                _print_review_preview(preview)
            return 0
        signed = keys.sign_list(
            args.packages,
            author_keys=author_keys,
            sequence=args.sequence,
            issued=args.issued,
            confirmation_id=args.confirm,
            output=args.output,
        )
        print(json.dumps(signed, indent=2, sort_keys=True))
        return 0
    except (PluginCheckError, PluginPackageError, SigningError, OSError, ValueError) as exc:
        print(f"plugin {command}: {exc}", file=sys.stderr)
        return 2


def _run_update_check(args: argparse.Namespace) -> int:
    """``update-check`` (0.7.72: the saved channel, ``--releases``, ``--status``).

    The saved settings are read through a read-only connection (no writer, no migration); a
    completed or failed check is recorded in the shared state the desktop and the API server
    schedule from (``update-check-state.json`` in the data folder).
    """

    from beatneat.application.update_check import (
        ReleaseUpdateChecker,
        UpdateCheckError,
        github_token_source,
    )
    from beatneat.application.update_schedule import (
        STATE_FILE_NAME,
        UpdateCheckStateStore,
        failure_kind,
        saved_github_credential_ref,
        saved_update_settings,
        update_status_document,
        utc_now,
    )
    from beatneat.providers.http import ProviderHttpError, ProviderResponseError

    paths = AppPaths.from_platform()
    if getattr(args, "sqlite", False):
        return _run_sqlite_check(paths, status_only=bool(args.status))
    schedule, saved_channel = saved_update_settings(paths.database_path)
    # 0.7.72 part C: the saved GitHub token reference (the token is resolved at the check).
    github_reference = saved_github_credential_ref(paths.database_path)
    channel = args.releases or saved_channel
    store = UpdateCheckStateStore(paths.data_dir / STATE_FILE_NAME)
    if args.status:
        status = update_status_document(
            schedule=schedule,
            channel=channel,
            state=store.load(),
            now=utc_now(),
            scheduler=None,
            authenticated=github_reference is not None,
        )
        print(json.dumps(status, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    try:
        update_result = ReleaseUpdateChecker(
            releases=channel, github_token=github_token_source(github_reference)
        ).check()
    except (
        OSError,
        ProviderHttpError,
        ProviderResponseError,
        UpdateCheckError,
        ValueError,
    ) as exc:
        kind = failure_kind(exc)
        store.record_failure(channel, kind, at=utc_now())
        # The cause (never a token, URL, header or response body).
        print(f"update check: unavailable: {kind}", file=sys.stderr)
        return 2
    store.record_success(channel, update_result, at=utc_now(), trigger="manual")
    print(f"update status: {update_result.status}")
    print(f"current version: {update_result.current_version}")
    print(f"releases checked: {update_result.channel}")
    print(f"github token sent: {'yes' if update_result.authenticated else 'no'}")
    if update_result.latest_version is not None:
        print(f"latest version: {update_result.latest_version}")
    if update_result.release_url is not None:
        print(f"release page: {update_result.release_url}")
    print(update_result.summary)
    succeeded = {"current", "no_release", "update_available", "prerelease_available"}
    return 0 if update_result.status in succeeded else 1


def _run_sqlite_check(paths: AppPaths, *, status_only: bool) -> int:
    """``update-check --sqlite [--status]`` (0.7.95): the SQLite status, or a check
    that stages a newer bundled SQLite (automatic) only while no process holds the writer
    lease. The shared state is ``sqlite-update-state.json`` in the data folder."""

    from beatneat.application.sqlite_updates import (
        STATE_FILE_NAME,
        SqliteUpdateError,
        SqliteUpdates,
        SqliteUpdateStateStore,
        saved_sqlite_settings,
        status_document,
    )
    from beatneat.db.writer_lease import live_holder

    schedule, auto_update = saved_sqlite_settings(paths.database_path)
    folder = paths.database_path.parent
    store = SqliteUpdateStateStore(paths.data_dir / STATE_FILE_NAME)
    if not status_only:
        updates = SqliteUpdates(store=store, folder=folder)
        try:
            outcome = updates.check(
                auto_update=auto_update,
                idle=lambda: live_holder(paths.database_path) is None,
                trigger="manual",
            )
        except SqliteUpdateError as exc:
            print(f"sqlite check: unavailable: {exc} [{exc.kind}]", file=sys.stderr)
            return 2
        stage = outcome.get("stage")
        if stage:
            print(f"sqlite update {stage.get('version')}: {stage.get('outcome')}")
    status = status_document(store=store, folder=folder, schedule=schedule, auto_update=auto_update)
    print(json.dumps(status, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _run_automation(args: argparse.Namespace) -> int:
    """Run one headless automation interface without importing Qt."""

    import os

    _configure_automation_output(server=args.automation_command == "api")
    if args.automation_command == "acoustid-link" and args.safe_mode:
        print("AcoustID linking is off in Safe Mode.", file=sys.stderr)
        return 2
    if args.automation_command == "call":
        from beatneat.automation.interface_map import CLI_SESSION_COMMANDS

        if command := CLI_SESSION_COMMANDS.get(args.operation):
            print(f"Use beatneat {command} for this approval session.", file=sys.stderr)
            return 2
    if args.automation_command == "playback-bridge":
        return _install_playback_bridge(args.install_directory)
    if args.automation_command == "claude-extension":
        return _save_claude_extension(args.output)
    if args.automation_command == "drain":
        return _run_drain(args)
    if args.automation_command == "take-writing":
        return _run_take_writing(args)
    if args.automation_command == "runs":
        return _run_runs(args)
    if args.automation_command == "review-browser":
        return _run_review_browser(args)
    if args.automation_command == "restore-apply":
        return _run_restore_apply(args)
    if args.automation_command == "mcp" and args.client:
        return _run_client_mcp(args)
    if args.automation_command == "mcp" and (
        args.playback_only or args.player is not None or args.library_roots
    ):
        return _run_playback_mcp(args)

    if args.automation_command in {"api", "mcp"}:
        from beatneat.application.update_bootstrap import check_replacement_startup

        kind = API_SERVER_KIND if args.automation_command == "api" else MCP_SERVER_KIND
        try:
            check_replacement_startup(
                UpgradeReservationStore(AppPaths.from_platform().data_dir), kind=kind
            )
        except UpdatePendingError as exc:
            print(str(exc), file=sys.stderr)
            return 2

    from beatneat.automation.service import AutomationService

    # 0.7.83: a server applies a scheduled database restore before it opens the database, under
    # the desktop's lease rule (postponed while another live process holds the writer lease).
    label = f"automation {args.automation_command}"
    report_startup = partial(_print_startup_step, label)
    from beatneat.db.interrupted_upgrade import InterruptedUpgradeError
    from beatneat.db.writer_lease import MigrationRefusedError, WriterLease

    if args.automation_command == "api":
        record_refusal(args.port, None)
    try:
        with observe_startup(report_startup):
            startup_restore = (
                _apply_startup_restore(label) if args.automation_command in {"api", "mcp"} else None
            )
            service = AutomationService.open(
                foreign_key_check=bool(getattr(args, "foreign_key_check", False))
            )
    except (MigrationRefusedError, NewerLibraryError, InterruptedUpgradeError) as refused:
        if args.automation_command == "api" and isinstance(refused, NewerLibraryError):
            record_refusal(args.port, refused)
        print(f"automation {args.automation_command}: {refused}", file=sys.stderr)
        return 2
    service.startup_restore = startup_restore
    call_writer: WriterLease | None = None
    server_writer: WriterLease | None = None
    signals = ExitStack()
    try:
        if args.automation_command == "acoustid-link":
            from beatneat.cli_acoustid_link import run_acoustid_link

            return run_acoustid_link(service, open_browser=not args.no_browser)
        if args.automation_command in {"capabilities", "status"}:
            payload = (
                service.capabilities()
                if args.automation_command == "capabilities"
                else service.system_status(
                    integrity_check=args.integrity, full_integrity_check=args.full_integrity
                )
            )
            if args.as_json:
                print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
            else:
                _print_mapping(payload)
            return 0
        if args.automation_command == "call":
            try:
                arguments = _runs_input(args) or {}
                if args.csv_file is not None:
                    from base64 import b64encode

                    from beatneat.application.tag_import import read_tag_import_file
                    from beatneat.automation.tag_import import TAG_IMPORT_PREVIEW

                    if args.operation != TAG_IMPORT_PREVIEW or "csv_base64" in arguments:
                        raise ValueError(
                            "Use --csv-file only for a tag import preview without csv_base64."
                        )
                    csv_data = read_tag_import_file(args.csv_file)
                    arguments["csv_base64"] = b64encode(csv_data).decode("ascii")
                from beatneat.automation.argument_rules import check_arguments
                from beatneat.automation.call_client import call_server
                from beatneat.automation.service import changes_library

                check_arguments(args.operation, arguments)
                if changes_library(args.operation):
                    call_writer = WriterLease(
                        service.engine, kind="automation call", acquire_in_background=False
                    )
                    if call_writer.start():
                        service.writer_lease = call_writer
                        _keep_recovery_figures(service, "call")  # 0.9.7
                forwarded = call_server(service, args.operation, arguments, call_writer)
                if forwarded is not None:
                    payload = forwarded
                else:
                    # The writer performs its own lane check and activity tracking.
                    lanes = service.activity.lanes
                    if lanes is not None and service.activity.lane_of(args.operation) is not None:
                        lanes.refresh()
                    with service.activity.track(
                        args.operation, transport="cli", arguments=arguments
                    ):
                        payload = service.invoke(args.operation, arguments)
            except (json.JSONDecodeError, OSError, RuntimeError, TypeError, ValueError) as exc:
                print(f"automation call: {exc}", file=sys.stderr)
                from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationError
                from beatneat.automation.transaction_refusals import media_write_error_detail

                if isinstance(exc, BulkMetadataMutationError) and exc.stopped is not None:
                    print(json.dumps(media_write_error_detail(exc)), file=sys.stderr)
                # 0.8.x (unreleased; part H): a structured refusal's next steps follow it.
                for step in getattr(exc, "next_steps", ()) or ():
                    print(f"automation call: next step: {step}", file=sys.stderr)
                return 2
            print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
            _print_setting_warnings(args.operation, payload)
            if args.operation == "library.play" and payload.get("player") == "builtin":
                _wait_for_cli_playback(service, payload)
            if args.csv_output is not None:
                return _write_csv_output(args.csv_output, payload)
            return 0
        if args.automation_command == "api":
            if args.host not in {"127.0.0.1", "::1", "localhost"}:
                print("automation api: only loopback hosts are permitted", file=sys.stderr)
                return 2
            import uvicorn

            from beatneat.application.home_status import record_home_api_server
            from beatneat.automation.access import publish_api_access, resolve_api_tokens
            from beatneat.automation.api import create_api_app
            from beatneat.logging import uvicorn_log_config

            with observe_startup(report_startup), startup_step(StartupStep.SETTINGS):
                settings = service._settings()
            try:
                tokens = resolve_api_tokens(settings, explicit=args.token, environment=os.environ)
            except ValueError as exc:
                print(f"automation api: {exc}", file=sys.stderr)
                return 2
            for warning in tokens.warnings:
                print(f"automation api: {warning}", file=sys.stderr)
            asked_to_stop = signals.enter_context(ends_in_time(service))
            server_writer = _start_writer_lease(service, API_SERVER_KIND, "automation api")
            # 0.7.78: operation runs execute in the background (their flusher and retention).
            # 0.7.92 (finding 7): the API server resumes the runs a drain paused once it accepts
            # writes (operation_runs_resume_after_restart).
            service.operation_runs.serve(resume_after_restart=True)
            # 0.7.94 (part A, F3): the query-planner statistics, on a daemon thread.
            start_optimize = getattr(service, "start_database_optimize", None)
            if callable(start_optimize):
                start_optimize(reason="server_start")
            # 0.8.4 part C: the library statistics snapshots (the first look of each day, after
            # a completed scan, after a burst of applies), written only while this server writes.
            _start_library_statistics(service, "automation api")
            # 0.9.7: the recovery folder's figures are kept in the database (a restart, a deploy
            # or a take-over starts with them); stored before the shutdown below.
            _keep_recovery_figures(service, "server")
            # 0.8.63: the recovery folder's start-up count, so the first write's check finds its
            # figures (stopped by a drain, a deploy and the shutdown below).
            recovery_count = _start_recovery_count(service)
            # 0.8.64: the checks of every library folder for new playlists (Check for new
            # playlists), on a daemon thread while the server is quiet.
            playlist_checks = _start_playlist_checks(service)
            # 0.7.72: scheduled update checks (update_check_schedule) on a daemon thread; it
            # never holds the writer lease, defers while draining and stops before the exit.
            service.start_update_scheduler(
                report=lambda message: print(
                    f"automation api: {message}", file=sys.stderr, flush=True
                )
            )
            try:
                # 0.7.54: clients find the server and its tokens in user-only files.
                # 0.8.20: with how this server was started, so a desktop that
                # drains it (Take over writing) starts it again when it closes.
                from beatneat.automation.server_restart import describe_process

                published = publish_api_access(
                    settings,
                    tokens,
                    host=args.host,
                    port=args.port,
                    restart=describe_process(),
                )
                _print_publication(tokens, published)
                # 0.8.62 (T0913): Review in a browser on its own loopback port, in this process.
                review_runtime, review_listener, review_bound = _start_browser_review(
                    service, settings, tokens
                )
                http_server = uvicorn.Server(
                    uvicorn.Config(
                        create_api_app(service, tokens=tokens, browser_review=review_runtime),
                        host=args.host,
                        port=args.port,
                        log_config=uvicorn_log_config(),
                        log_level="info",
                        # 0.8.6: bound the shutdown wait. A drained server could hang at
                        # "Shutting down" (Windows, Python 3.12): asyncio's
                        # Server.wait_closed() still counted a dropped connection and has no
                        # limit of its own. After the grace period uvicorn cancels what is
                        # left and the server exits.
                        timeout_graceful_shutdown=API_SHUTDOWN_GRACE_SECONDS,
                    )
                )
                # 0.7.69: system.drain ends the server gracefully once no write is in flight.
                # 0.7.72: the update scheduler is told to stop at once (joined below).
                api_readiness: Any = service.writer_readiness

                def exit_drained() -> None:
                    service.stop_update_scheduler(timeout=0)
                    service.stop_review_index_maintenance()
                    http_server.should_exit = True

                api_readiness.exit_hook = exit_drained
                from beatneat.automation import tray_server

                tray_server.ready(
                    service, settings.browser_review_port if review_bound is not None else None
                )

                def end_requests() -> None:
                    begin_to_end(service, SIGNAL_WAIT_SECONDS)
                    # uvicorn may not listen for the signal yet, or Review's server hears it first.
                    http_server.config.timeout_graceful_shutdown = min(
                        API_SHUTDOWN_GRACE_SECONDS, int(SIGNAL_WAIT_SECONDS) - 1
                    )
                    http_server.should_exit = True

                def listening() -> bool:
                    return bool(getattr(http_server, "started", False))

                service.start_earlier_failure_count(ready=listening)
                service.start_review_index_maintenance(
                    ready=listening,
                    report=lambda message: print(f"automation api: {message}", file=sys.stderr),
                )
                # 0.8.35 (part QD): requests are answered while operations run Python.
                restore_lock = answer_while_working()
                try:
                    with (
                        monitor_installation(
                            on_change=lambda: _restart_changed_server(service, api_readiness)
                        ),
                        tray_server.watch_session(service),
                        ends_on_stop_signal(end_requests),
                    ):
                        if asked_to_stop():
                            return 0
                        record_home_api_server(service.paths.data_dir)
                        # 0.8.65: the first request doesn't wait for a walk of every module.
                        freeze_start_up_objects()
                        if review_listener is None:
                            service.start_warming_review()
                            http_server.run()
                        else:
                            from beatneat.automation.browser_review.listener import (
                                run_with_review,
                            )

                            run_with_review(http_server, review_listener, review_bound)
                finally:
                    restore_lock()
                    gc.unfreeze()
            finally:
                _finish_server_writes(service, "automation api")  # 0.9.11: before anything ends
                service.stop_update_scheduler()
                service.stop_review_index_maintenance()
                _stop_library_statistics(service)
                # 0.8.63 (T1005 finding 11): a bounded wait for the count's own walk to end.
                recovery_count.close(wait_seconds=_RECOVERY_COUNT_CLOSE_SECONDS)
                playlist_checks.close(wait_seconds=_RECOVERY_COUNT_CLOSE_SECONDS)
                _flush_recovery_figures()  # 0.9.7: while this server still writes
                # 0.8.35 (part QD): the worker processes end with the server.
                shutdown_worker_pool()
            return 0
        if args.automation_command == "mcp":
            from beatneat.automation.mcp_server import create_mcp_server

            mcp_started = Event()
            server = create_mcp_server(service, on_ready=mcp_started.set)
            if args.transport != "stdio" and args.host not in {"127.0.0.1", "::1", "localhost"}:
                print("automation mcp: only loopback hosts are permitted", file=sys.stderr)
                return 2
            asked_to_stop = signals.enter_context(ends_in_time(service))
            server_writer = _start_writer_lease(service, MCP_SERVER_KIND, "automation mcp")
            _keep_recovery_figures(service, "mcp")  # 0.9.7
            # 0.7.78: operation runs execute in the background (their flusher and retention).
            # 0.7.92: it never resumes the runs a drain paused on its own (a stdio MCP server
            # lives only as long as its client); operations.runs.resume does.
            service.operation_runs.serve()
            service.start_earlier_failure_count(ready=mcp_started.is_set)
            service.start_review_index_maintenance(
                ready=mcp_started.is_set,
                report=lambda message: print(f"automation mcp: {message}", file=sys.stderr),
            )
            service.start_warming_review(after=mcp_started)
            # 0.8.4 part C: the library statistics snapshots, while this server writes.
            _start_library_statistics(service, "automation mcp")
            # 0.7.69: system.drain ends the process once no write is in flight (an MCP transport
            # has no graceful stop of its own): the lease is released and the database closed.
            mcp_readiness: Any = service.writer_readiness
            mcp_readiness.exit_hook = lambda: _exit_drained_process(server_writer, service)
            # 0.8.35 (part QD): requests are answered while operations run Python.
            restore_lock = answer_while_working()
            try:
                with (
                    monitor_installation(
                        on_change=lambda: _restart_changed_server(service, mcp_readiness)
                    ),
                    # Its transport does not end while the app keeps it open.
                    ends_on_stop_signal(
                        lambda: _exit_drained_process(
                            server_writer, service, wait_seconds=SIGNAL_WAIT_SECONDS
                        )
                    ),
                ):
                    if asked_to_stop():
                        return 0
                    freeze_start_up_objects()
                    if args.transport == "stdio":
                        _serve_stdio(lambda: server.run(transport="stdio"), server_writer, service)
                    else:
                        server.run(transport="streamable-http", host=args.host, port=args.port)
            finally:
                restore_lock()
                gc.unfreeze()
                _finish_server_writes(service, "automation mcp")  # 0.9.11: before anything ends
                service.stop_review_index_maintenance()
                _stop_library_statistics(service)
                _flush_recovery_figures()  # 0.9.7: while this server still writes
                shutdown_worker_pool()
            return 0
    finally:
        if server_writer is not None:  # also after a start that failed half way
            _finish_server_writes(service, f"automation {args.automation_command}")
        _flush_recovery_figures()  # 0.9.7: while this writer still holds the lease
        try:
            service.close()
        finally:
            # Keep the lease through the final flush (0.9.11: a server's too).
            _give_writing_back(call_writer or server_writer, service)
            _stop_keeping_recovery_figures()
            signals.close()
        # 0.7.47: stop the playback engine (and delete its Qt objects) before Python exits.
        from beatneat.audio.playback import close_shared_engine

        close_shared_engine()
    return 2


def _start_browser_review(service: Any, settings: Any, tokens: Any) -> tuple[Any, Any, Any]:
    """Review in a browser beside the API server (0.8.62, T0913): its runtime, its Uvicorn
    server and its bound sockets, or (None, None, None) while it is off or its port is taken.

    A port collision leaves the automation API running without Review and says so on stderr.
    0.8.62 hardening (T0976): the runtime reads the configured full-access token again while it
    runs (``access.configured_full_token_reader``, a token from the credential store), and a
    changed one ends every browser session; it never holds or prints the value.
    """

    if getattr(settings, "browser_review_mode", "off") == "off":
        return None, None, None
    from beatneat.automation.access import configured_full_token_reader
    from beatneat.automation.browser_review.app import (
        BrowserReviewRuntime,
        create_browser_review_app,
    )
    from beatneat.automation.browser_review.listener import (
        ReviewPortInUse,
        bind_review_listener,
        review_server,
    )
    from beatneat.automation.browser_review.sessions import (
        authentication_generation,
        credential_generation,
    )

    try:
        bound = bind_review_listener(int(settings.browser_review_port))
    except (ReviewPortInUse, OSError, ValueError) as exc:
        print(f"automation api: {exc}", file=sys.stderr, flush=True)
        return None, None, None
    for note in bound.notes:
        print(f"automation api: {note}", file=sys.stderr, flush=True)
    read = configured_full_token_reader(tokens)
    runtime = BrowserReviewRuntime(
        service,
        generation=authentication_generation(tokens.full),
        bound=bound,
        credential=None if read is None else credential_generation(read),
    )
    # What the first page needs (the genre spellings and the default state's walk), then the
    # filters' index of the whole queue, are made in the background now, so the first browser
    # page does not wait for them.
    runtime.start_warming()
    origins = ", ".join(address.origin for address in bound.addresses)
    print(f"automation api: Review in a browser listens on {origins}", file=sys.stderr, flush=True)
    return runtime, review_server(create_browser_review_app(runtime), bound), bound


def _start_library_statistics(service: Any, label: str) -> None:
    """Start the server's library statistics monitor (0.8.4 part C); reported on stderr."""

    start = getattr(service, "start_library_statistics_monitor", None)
    if callable(start):
        start(report=lambda message: print(f"{label}: {message}", file=sys.stderr, flush=True))


# 0.8.63 (T1005 finding 11): how long the API server's shutdown waits for its start-up count.
_RECOVERY_COUNT_CLOSE_SECONDS = 3.0


def _keep_recovery_figures(service: Any, by: str) -> None:
    """0.9.7: keep the recovery folder's figures in this program's database
    (``application/recovery_ledger``): each count, and the room every allowed write holds."""

    factory = getattr(service, "session_factory", None)
    if factory is None:
        return
    from beatneat.application.recovery_ledger import use_recovery_ledger

    try:
        use_recovery_ledger(factory, by=by)
    except Exception as error:  # the figures then live in this process only, as before
        print(f"automation {by}: recovery figures are not kept: {error}", file=sys.stderr)


def _flush_recovery_figures() -> None:
    """0.9.7: store what is waiting of the recovery figures (a bounded wait), while this
    program still holds writing (a program that does not write stores nothing)."""

    module = sys.modules.get("beatneat.application.recovery_ledger")
    if module is not None:
        with suppress(Exception):
            module.flush_recovery_ledger(module.CLOSE_WAIT_SECONDS, closing=True)


def _stop_keeping_recovery_figures() -> None:
    """0.9.7: store nothing more, once the lease is released (review fix: a write that ends
    after this finds its room refused or marked as not counted, never taken as stored)."""

    module = sys.modules.get("beatneat.application.recovery_ledger")
    if module is not None:
        with suppress(Exception):
            module.stop_using_recovery_ledger()


def _start_recovery_count(service: Any) -> Any:
    """0.8.63: the API server's start-up count of the recovery folder (on a daemon thread, after
    a delay; ``automation/recovery_count_start.py``), kept on the service for its status reads."""

    from beatneat.automation.recovery_count_start import ServerRecoveryCount

    count = ServerRecoveryCount(service)
    with suppress(AttributeError):  # a service that keeps no attributes of its own
        service.recovery_count = count
    count.start()
    return count


def _start_playlist_checks(service: Any) -> Any:
    """0.8.64: the API server's checks of every library folder for new playlists
    (``automation/playlist_check_server.py``), kept on the service for the check operations."""

    from beatneat.automation.playlist_check_server import ServerPlaylistChecks

    checks = ServerPlaylistChecks(service)
    with suppress(AttributeError):  # a service that keeps no attributes of its own
        service.playlist_checks = checks
    checks.start()
    return checks


def _restart_changed_server(service: Any, readiness: Any) -> None:
    from beatneat.automation.tray_server import updating

    updating()
    # The process fence already refuses new work. Request a safe stop at the
    # existing per-run boundary before the drain starts counting work.
    try:
        service.operation_runs.stop_all_for_drain()
    finally:
        readiness.restart_after_installation_change()


def _stop_library_statistics(service: Any) -> None:
    stop = getattr(service, "stop_library_statistics_monitor", None)
    if callable(stop):
        stop()


def _apply_startup_restore(label: str) -> Any:
    """Apply a scheduled database restore at a server's start (0.7.83); reported on stderr."""

    from beatneat.application.startup_restore import apply_pending_restore_at_startup

    paths = AppPaths.from_platform()
    outcome = apply_pending_restore_at_startup(paths.database_path, paths.data_dir)
    message = outcome.message()
    if message is not None:
        print(f"{label}: {message}", file=sys.stderr, flush=True)
    return outcome


def _print_startup_step(label: str, event: StartupEvent) -> None:
    if label == "automation api":
        from beatneat.automation.tray_server import progress

        progress(event)
    if event.state == "working":
        if event.step == StartupStep.MIGRATIONS and event.detail:
            print(f"{label}: {event.detail}", file=sys.stderr, flush=True)
    else:
        # MCP stdio and CLI JSON stay on stdout.
        print(
            f"{label}: {event.step.value} ({event.state}, {event.elapsed:.2f} s)", file=sys.stderr
        )


def _run_restore_apply(args: argparse.Namespace) -> int:
    """``automation restore-apply`` (0.7.83): apply the scheduled restore with nothing running.

    Never opens the database as a writer (no engine, no migration); the lease rule decides as at
    a start: postponed (exit 1) while another live process holds the writer lease, failed (exit
    2) when the staged copy no longer validates (the current database is kept).

    0.8.36 (part LM): a scheduled compaction too (``maintenance.database.compact``
    ``at_next_start``), after the restore; the exit code is the worse of the two.
    """

    from beatneat.application.startup_restore import apply_pending_restore_at_startup

    paths = AppPaths.from_platform()
    outcome = apply_pending_restore_at_startup(paths.database_path, paths.data_dir)
    document = outcome.document()
    codes = {"applied": 0, "none": 0, "postponed": 1, "failed": 2}
    compaction = outcome.compaction
    if args.as_json:
        print(json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(f"database restore: {outcome.status}")
        if compaction is not None:
            print(f"database compaction: {compaction.status}")
        print(outcome.message() or "no database restore or compaction is scheduled")
    return max(codes[outcome.status], 0 if compaction is None else codes[compaction.status])


def _run_drain(args: argparse.Namespace) -> int:
    """Drain the running API server for a restart (0.7.69; see automation/drain_client.py)."""

    from beatneat.automation.drain_client import DrainClient, DrainClientError, resolve_target

    def say(message: str) -> None:
        print(f"automation drain: {message}", file=sys.stderr, flush=True)

    try:
        target = resolve_target(
            url=args.url, token=args.token, connection_file=args.connection_file
        )
        client = DrainClient(target)
        if args.cancel:
            document = client.cancel()
            outcome = "cancelled" if document.get("cancelled") else "not_draining"
        else:
            if args.wait_seconds < 0:
                raise DrainClientError("--wait must not be negative.")
            # 0.7.78: --stop-runs stops the operation runs at their next safe boundary.
            options: dict[str, Any] = {"stop_runs": True} if args.stop_runs else {}
            document = client.drain(
                exit_when_drained=args.exit_when_drained, reason=args.reason, **options
            )
            say(f"requested at {target.url} (token from {target.token_source})")
            outcome = client.wait(
                exit_when_drained=args.exit_when_drained,
                wait_seconds=args.wait_seconds,
                progress=say,
            )
    except (DrainClientError, OSError, ValueError) as exc:
        print(f"automation drain: {exc}", file=sys.stderr)
        return 2
    if args.as_json:
        print(json.dumps({"outcome": outcome, "writer": document.get("writer", document)}))
    else:
        print(f"drain: {outcome}")
    if outcome == "timeout":
        say(
            "not drained within --wait; new writes stay refused (run again to keep waiting, "
            "or --cancel)"
        )
        return 1
    return 0


def _run_take_writing(args: argparse.Namespace) -> int:
    """Make the running read-only API server the writer now (0.8.59, ``system.take_writing``).

    Exit status: 0 the server writes now, 1 another process still writes, 2 the server could not
    be reached or refused the request.
    """

    from beatneat.automation.drain_client import DrainClient, DrainClientError, resolve_target

    try:
        if not 0.0 <= args.wait_seconds <= 60.0:
            raise DrainClientError("--wait must be between 0 and 60.")
        target = resolve_target(
            url=args.url, token=args.token, connection_file=args.connection_file
        )
        document = DrainClient(target).take_writing(wait_seconds=args.wait_seconds)
    except (DrainClientError, OSError, ValueError) as exc:
        print(f"automation take-writing: {exc}", file=sys.stderr)
        return 2
    taken = bool(document.get("taken"))
    if args.as_json:
        print(json.dumps(document))
    else:
        print(f"take-writing: {'taken' if taken else 'not taken'}")
        message = document.get("message")
        if isinstance(message, str) and message:
            print(f"automation take-writing: {message}", file=sys.stderr)
    return 0 if taken else 1


def _run_review_browser(args: argparse.Namespace) -> int:
    """``automation review-browser open|status|sign-out`` (0.8.62, T0913).

    ``open`` asks the running API server for a one-time launch over a direct local connection
    and hands it to the operating system's URL opener; the sign-in code is never printed. Exit
    status: 0 done, 2 the server could not be reached or refused (Review off, port taken).
    """

    from beatneat.automation.browser_review.broker import (
        SIGN_OUT_ROUTE,
        STATUS_ROUTE,
        call_from,
        endpoint_of,
        launch_from,
        open_launch,
    )
    from beatneat.automation.desktop_server import (
        DesktopServerDisconnected,
        DesktopServerUnavailable,
    )
    from beatneat.automation.drain_client import DEFAULT_URL, DrainClientError, resolve_target

    label = f"automation review-browser {args.review_browser_command}"
    endpoint = None
    try:
        target = resolve_target(
            url=args.url, token=args.token, connection_file=args.connection_file
        )
        endpoint = endpoint_of(target.url)
        if args.review_browser_command == "open":
            launch = launch_from(endpoint, target.token, family="ipv6" if args.ipv6 else "ipv4")
            opened = open_launch(launch)
            document: dict[str, Any] = {**launch.document(), "opened": opened}
        elif args.review_browser_command == "status":
            document = call_from(endpoint, target.token, "GET", STATUS_ROUTE)
        else:
            document = call_from(endpoint, target.token, "POST", SIGN_OUT_ROUTE)
    except (DesktopServerUnavailable, DrainClientError, OSError, ValueError) as exc:
        if args.review_browser_command in {"open", "status"}:
            # Only a missing publication or a disconnected server can use a notice.
            # A real reply, in particular a permission refusal, always speaks for itself.
            if isinstance(exc, DrainClientError) and args.connection_file is None:
                with suppress(ValueError):
                    endpoint = endpoint_of(args.url or DEFAULT_URL)
            if (
                endpoint is not None
                and isinstance(exc, (DesktopServerDisconnected, DrainClientError))
                and (refused := recent_refusal(endpoint[1]))
            ):
                print(f"{label}: {refused}", file=sys.stderr)
                return 2
        print(f"{label}: {exc}", file=sys.stderr)
        return 2
    if args.as_json:
        print(json.dumps(document, sort_keys=True))
    elif args.review_browser_command == "open":
        if not document.get("opened"):
            print(f"{label}: no browser could be opened on this computer", file=sys.stderr)
            return 2
        print(f"Review in a browser: opened {document['origin']} (sign in within a minute)")
    elif args.review_browser_command == "status":
        state = "on" if document.get("enabled") else "off"
        print(f"Review in a browser: {state} ({document.get('mode')})")
        for origin in document.get("origins") or []:
            print(f"  {origin}")
        print(f"  signed-in sessions: {document.get('sessions', 0)}")
    else:
        print(f"Review in a browser: signed out {document.get('signed_out', 0)} session(s)")
    return 0


def _runs_input(args: argparse.Namespace) -> dict[str, Any] | None:
    """``--input`` / ``--input-file`` of ``automation runs submit|resume`` (as ``call``)."""

    input_json = getattr(args, "input_json", None)
    input_file = getattr(args, "input_file", None)
    if input_json is not None and input_file is not None:
        raise ValueError("Use either --input or --input-file, not both.")
    if input_file is not None:
        # A locally supplied path list can exceed a MiB even when every name is short.
        # Do not read a pipe or device until EOF.
        if not input_file.is_file():
            raise ValueError("Choose a JSON file for --input-file.")
        input_json = input_file.read_text(encoding="utf-8")
    if input_json is None:
        return None
    arguments = json.loads(input_json)
    if not isinstance(arguments, dict):
        raise ValueError("--input must contain a JSON object.")
    return arguments


def _run_runs(args: argparse.Namespace) -> int:
    """Operation runs on the running API server (0.7.78; see automation/runs_client.py)."""

    from beatneat.automation.drain_client import DrainClientError, resolve_target
    from beatneat.automation.runs_client import RunsClient

    def say(message: str) -> None:
        print(f"automation runs: {message}", file=sys.stderr, flush=True)

    # 0.8.22: ``continue`` is ``resume``. 0.8.61: ``stop`` is a deprecated alias of ``pause``.
    if args.runs_command == "stop":
        say("stop is deprecated: it pauses the run (use pause; cancel discards its progress)")
    command = {"stop": "pause", "continue": "resume"}.get(args.runs_command, args.runs_command)
    followed = False
    try:
        submitted: dict[str, Any] = {}
        if command == "submit":
            from beatneat.automation.argument_rules import check_arguments

            submitted = _runs_input(args) or {}
            check_arguments(args.operation, submitted)
        target = resolve_target(
            url=args.url, token=args.token, connection_file=args.connection_file
        )
        client = RunsClient(target)
        if getattr(args, "wait_seconds", 0.0) < 0:
            raise ValueError("--wait must not be negative.")
        if command == "submit":
            document = client.submit(args.operation, submitted)
            say(f"submitted run {document.get('run_id')} ({document.get('status')})")
            if args.wait_seconds > 0 and isinstance(document.get("run_id"), str):
                document = client.wait_for(
                    str(document["run_id"]), wait_seconds=args.wait_seconds, progress=say
                )
                followed = True
        elif command == "get":
            document = client.get(
                args.run_id,
                items_offset=args.items_offset,
                items_limit=args.items_limit,
                wait_seconds=args.wait_seconds,
            )
        elif command == "list":
            document = client.list(
                status=args.status, operation=args.operation, limit=args.limit, offset=args.offset
            )
        elif command == "cancel" and args.paused_segment is not None:
            document = client.control(args.run_id, command, paused_segment=args.paused_segment)
        elif command in {"cancel", "pause"}:
            document = client.control(args.run_id, command)
        elif command == "resume":
            document = client.resume(args.run_id, _runs_input(args))
        else:
            document = client.wait_for(args.run_id, wait_seconds=args.wait_seconds, progress=say)
            followed = True
    except (DrainClientError, OSError, ValueError) as exc:
        print(f"automation runs: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True))
    if followed:
        return 0 if document.get("status") == "completed" else 1
    return 0


def _finish_server_writes(service: Any, label: str) -> None:
    """0.9.11: this server's running changes end at their next safe point, or the process ends
    here with the writer's role still in its name (``automation/end_writing``)."""

    try:
        finished = finish_writes(service, label=label)
    except KeyboardInterrupt:  # Ctrl+C once more: end now, whatever still runs
        finished = False
    if not finished:
        end_with_the_role()


def _give_writing_back(lease: Any, service: Any) -> None:
    """The last step of a program that wrote: nothing of it writes any more (0.9.11).

    Releasing after the close briefly reopens the engine, so its last connection is closed too.
    A role that could not be given back stays in this process's name, which ends now: the next
    program takes it as from one that died.
    """

    if lease is None:
        return
    lease.stop(wait_seconds=time_left(service))
    service.engine.dispose()


def _serve_stdio(serve: Callable[[], None], lease: Any, service: Any) -> None:
    """Keep the main thread available for Ctrl+C while a client holds its input pipe open.

    The transport may wait indefinitely for a blocking stdin read, even during cancellation.
    Keep that wait off the signal-handling thread. A normal EOF or exception still follows
    the caller's regular cleanup path.
    """
    from concurrent.futures import Future

    finished: Future[None] = Future()

    def run() -> None:
        try:
            serve()
        except BaseException as exc:
            finished.set_exception(exc)
        else:
            finished.set_result(None)

    worker = Thread(target=run, name="beatneat-stdio", daemon=True)
    worker.start()
    try:
        while worker.is_alive():
            # Windows delivers the Python signal handler between bounded waits.
            worker.join(timeout=0.1)
        finished.result()
    except KeyboardInterrupt:
        _exit_drained_process(lease, service, wait_seconds=SIGNAL_WAIT_SECONDS)


def _exit_drained_process(lease: Any, service: Any, *, wait_seconds: float | None = None) -> None:
    """End a drained MCP server: close the database, release the lease, exit (0.7.69).
    0.9.11: a stop signal too, with less time (``wait_seconds``)."""

    import os

    try:
        if service is not None:
            if wait_seconds is not None:
                begin_to_end(service, wait_seconds)
            # A repair of interrupted work can have begun after the drain had counted.
            _finish_server_writes(service, "automation mcp")
        _flush_recovery_figures()
        try:
            if service is not None:
                service.close()
        finally:
            if lease is not None:
                lease.stop(wait_seconds=time_left(service))
            _stop_keeping_recovery_figures()
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(0)


def _run_playback_mcp(args: argparse.Namespace) -> int:
    """Serve the four playback tools without a writer lease, migrations or recovery (0.7.47)."""

    if not args.playback_only:
        print("automation mcp: --player and --library-root need --playback-only", file=sys.stderr)
        return 2
    if args.transport != "stdio" and args.host not in {"127.0.0.1", "::1", "localhost"}:
        print("automation mcp: only loopback hosts are permitted", file=sys.stderr)
        return 2
    from beatneat.automation.playback_server import (
        PlaybackOnlyService,
        create_playback_mcp_server,
    )

    try:
        service = PlaybackOnlyService(
            AppPaths.from_platform(),
            default_player=args.player or "default_app",
            library_roots=args.library_roots,
        )
    except ValueError as exc:
        print(f"automation mcp: {exc}", file=sys.stderr)
        return 2
    server = create_playback_mcp_server(service)
    try:
        with _watch_read_only_mcp(service.activity, service):
            if args.transport == "stdio":
                _serve_stdio(lambda: server.run(transport="stdio"), None, service)
            else:
                server.run(transport="streamable-http", host=args.host, port=args.port)
    finally:
        service.close()
    return 0


def _print_publication(tokens: Any, published: Any) -> None:
    """Say where the tokens came from and where they were published (never the tokens)."""

    print(
        f"automation api: API token from {tokens.full_source}"
        + (
            f"; playback token from {tokens.playback_source}"
            if tokens.playback is not None
            else "; no playback token (setting off)"
        ),
        file=sys.stderr,
    )
    for label, path in (
        ("API token file", published.token_file),
        ("playback token file", published.playback_token_file),
        ("connection file", published.connection_file),
    ):
        if path is not None:
            print(f"automation api: published the {label} {path} (user-only)", file=sys.stderr)
    for reason in published.refused:
        print(f"automation api: not published: {reason}", file=sys.stderr)


def _run_client_mcp(args: argparse.Namespace) -> int:
    """Serve the playback tools as a client of the running API server (0.7.54)."""

    if args.playback_only or args.library_roots or args.player is not None:
        print(
            "automation mcp: --client forwards to the running server; it takes no "
            "--playback-only, --player or --library-root",
            file=sys.stderr,
        )
        return 2
    if args.transport != "stdio":
        print("automation mcp: --client serves stdio only", file=sys.stderr)
        return 2
    from beatneat.automation.activity import ActivityRegistry
    from beatneat.automation.playback_bridge import PlaybackApiClient, serve

    client = PlaybackApiClient(retry_seconds=args.retry_seconds)
    reconfigure = getattr(sys.stdin, "reconfigure", None)
    if callable(reconfigure):
        reconfigure(encoding="utf-8")
    activity = ActivityRegistry()
    with _watch_read_only_mcp(activity, None):
        _serve_stdio(
            lambda: serve(
                client,
                sys.stdin,
                sys.stdout,
                request_context=lambda: activity.track("MCP playback request", transport="mcp"),
            ),
            None,
            None,
        )
    return 0


def _watch_read_only_mcp(activity: Any, service: Any) -> AbstractContextManager[None]:
    """Exit after admitted playback requests finish, without taking a writer lease."""
    from beatneat.automation.writer_readiness import WriterReadiness

    readiness = WriterReadiness(
        recover=lambda: None,
        writes_in_flight=lambda: 0,
        activities_in_flight=activity.activities_in_flight,
        label="automation MCP playback",
        report=lambda message: print(message, file=sys.stderr, flush=True),
    )
    readiness.exit_hook = lambda: _exit_drained_process(None, service)
    return monitor_installation(on_change=readiness.restart_after_installation_change)


def _install_playback_bridge(directory: Path | None) -> int:
    """Copy the standard-library bridge out of the installation and say how to register it."""

    from beatneat.automation.access import default_token_directory
    from beatneat.automation.bridge_export import standalone_source
    from beatneat.file_locations import ensure_folder_location, verify_file_location

    target_directory = directory or default_token_directory() / "bridge"
    target = target_directory / "beatneat_playback_bridge.py"
    try:
        ensure_folder_location(target_directory)
        verify_file_location(target)
        target.write_text(standalone_source(), encoding="utf-8")
    except (OSError, ValueError) as exc:
        print(f"automation playback-bridge: {exc}", file=sys.stderr)
        return 2
    interpreter = getattr(sys, "_base_executable", None) or sys.executable
    print(f"installed: {target}")
    print("register it once (any Python 3.10+ outside the BeatNeat installation works):")
    print(f'  claude mcp add --scope user beatneat-playback -- "{interpreter}" "{target}"')
    return 0


def _save_claude_extension(output: Path) -> int:
    """Save BeatNeat.mcpb and say how to install it."""

    from beatneat.automation import claude_extension

    try:
        saved = claude_extension.save(output)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"automation claude-extension: not saved. {exc}", file=sys.stderr)
        return 2
    print(f"saved: {saved}")
    print(claude_extension.INSTALL_STEPS)
    return 0


def _wait_for_cli_playback(service: Any, started: dict[str, Any]) -> None:
    """A CLI process owns its player: keep it playing until the track ends or Ctrl+C."""

    if started.get("state") not in {"loading", "playing", "paused"}:
        return
    print(
        f"automation call: playing {Path(str(started.get('path'))).name}; Ctrl+C stops.",
        file=sys.stderr,
    )
    try:
        while service.wait_for_playback(1.0).get("state") in {"loading", "playing", "paused"}:
            pass
    except KeyboardInterrupt:
        service.stop_playback()


def _start_writer_lease(service: Any, kind: str, label: str) -> Any:
    """Take the database write lease; without it this server runs read-only (0.7.9).

    0.7.69: startup recovery runs whenever the lease is taken: here when it is free at start
    (before the server answers, as since 0.7.14), else as soon as the heartbeat or a write's
    retry takes it after the other holder stopped. Writes are refused (HTTP 503
    ``writer_lease_unavailable`` / ``writer_recovering``) until recovery has finished; before
    0.7.69 a lease taken late never recovered and the first write failed with a 500. The
    readiness is ``service.writer_readiness`` (``system.activity``'s ``writer``; ``system.drain``).
    """

    from beatneat.automation.upgrade_handoff import ServerUpgradeHandoff
    from beatneat.automation.writer_readiness import WriterReadiness
    from beatneat.db.writer_lease import WriterLease

    lease = WriterLease(service.engine, kind=kind)
    paths = getattr(service, "paths", None)
    database = getattr(paths, "database_path", None)
    data_dir = getattr(paths, "data_dir", None)
    upgrade_handoff = (
        ServerUpgradeHandoff(data_dir, database, lease)
        if isinstance(data_dir, Path) and isinstance(database, Path)
        else None
    )
    activity = getattr(service, "activity", None)
    in_flight = getattr(activity, "writes_in_flight", None)
    all_activity = getattr(activity, "activities_in_flight", None)

    def recover() -> dict[str, Any]:
        with startup_step(StartupStep.RECOVERY):
            return _run_startup_recovery(service, label)

    readiness = WriterReadiness(
        recover=recover,
        writes_in_flight=in_flight if callable(in_flight) else (lambda: 0),
        activities_in_flight=all_activity if callable(all_activity) else None,
        label=kind,
        upgrade_handoff=upgrade_handoff,
        report=lambda message: print(message, file=sys.stderr, flush=True),
    )
    readiness.attach(lease)
    readiness.after_recovery = partial(_start_saved_cover_catch_up, service, label)
    service.writer_lease = lease
    service.writer_readiness = readiness
    if activity is not None and hasattr(activity, "write_gate"):
        activity.write_gate = readiness.admit_operation
    with observe_startup(partial(_print_startup_step, label)), startup_step(StartupStep.LEASE):
        if not lease.start():
            with startup_step(StartupStep.RECOVERY) as recovery:
                recovery.skip()
            reason = lease.waiting_for_owner or (
                f"another BeatNeat writer holds the database ({lease.other_holder})."
            )
            print(
                f"{label}: read-only - {reason} When writing is free, this server checks "
                "for interrupted work before accepting changes.",
                file=sys.stderr,
            )
    return lease


def _start_saved_cover_catch_up(service: Any, label: str) -> None:
    """0.8.65 verification: once recovery has finished and writes are accepted, the saved
    covers an Apply's confirmation listed and that were held or failed are written by a run of
    their own (Activity, progress, Pause, Continue, Cancel); the server takes other work
    meanwhile. Never raises."""

    start = getattr(service, "start_saved_cover_catch_up", None)
    if not callable(start):
        return
    try:
        run_id = start()
    except Exception as error:  # the covers stay owed; Write them now writes them
        print(f"{label}: saved cover catch-up not started: {type(error).__name__}", file=sys.stderr)
        return
    if run_id:
        print(f"{label}: writing the saved covers still owed (run {run_id})", file=sys.stderr)


def _run_startup_recovery(service: Any, label: str) -> dict[str, Any]:
    """Show the current check even before the server can answer a health request."""
    from beatneat.application.job_progress import ScopeProgress

    count = 6 if getattr(service, "operation_runs", None) is not None else 5
    progress = ScopeProgress()
    progress.start(count)
    finished = Event()
    lock = Lock()

    def show() -> None:
        live = progress.snapshot()
        print(
            f"{label}: Step {progress.done + 1} of {count} · {live.current} · {live.detail()}",
            file=sys.stderr,
            flush=True,
        )

    def step(done: int, name: str) -> None:
        with lock:
            progress.advance(done)
            progress.report(name)
            show()

    def follow() -> None:
        while not finished.wait(3):
            with lock:
                if not finished.is_set():
                    show()

    thread = Thread(target=follow, daemon=True, name="recovery-progress")
    thread.start()
    try:
        return _recover_server(service, label, step)
    finally:
        finished.set()
        thread.join()


def _recover_server(service: Any, label: str, step: Callable[[int, str], None]) -> dict[str, Any]:
    """The writer's startup recovery (0.7.14/0.7.29), reported on stderr; never raises.

    Returns what it did for ``system.activity``'s ``writer.recovery.summary``.
    """

    # 0.7.14: the writer finishes or classifies interrupted media transactions at startup, as
    # the desktop app does; nothing is written to media.
    from dataclasses import asdict

    from beatneat.application.transaction_recovery import (
        recover_interrupted_jobs,
        recover_media_transactions,
    )

    report: dict[str, Any] = {}
    step(0, "Checking interrupted file changes")
    try:
        summary = recover_media_transactions(
            service.session_factory, memo_path=_recovery_memo_path(service), collect_failures=True
        )
    except Exception as error:  # recovery must never keep the server from starting
        where = " ".join((type(error).__name__, *getattr(error, "__notes__", ())))
        print(f"{label}: transaction recovery failed: {where}", file=sys.stderr)
        report["transactions_error"] = where
    else:
        report["transactions"] = asdict(summary)
        if summary.step_failures:
            where = ", ".join(f"{item.step} ({item.error})" for item in summary.step_failures)
            report["transactions_error"] = where
            print(f"{label}: transaction recovery failed: {where}", file=sys.stderr)
        _print_recovery_summary(label, summary)
        from beatneat.automation.playlist_add_operations import recover_additions

        report["playlist_additions"] = recover_additions(service)
    # 0.7.29: and releases scan jobs and research runs a previous process left running, as the
    # desktop app does (Prince of Egypt "Humanity" stayed "querying" on the server).
    step(1, "Checking interrupted scans and research")
    try:
        recovered = recover_interrupted_jobs(service.session_factory)
    except Exception as error:  # recovery must never keep the server from starting
        print(f"{label}: interrupted work recovery failed: {type(error).__name__}", file=sys.stderr)
        report["interrupted_jobs_error"] = type(error).__name__
        report["interrupted_jobs_steps"] = getattr(error, "recovery_steps", ())
    else:
        report["interrupted_jobs_released"] = recovered
        if recovered:
            print(
                f"{label}: released {recovered} interrupted scan job(s) and research run(s)",
                file=sys.stderr,
            )
    # 0.8.65: Plex ratings, plays and playlist places a stopped batch dropped although the
    # files moved are recorded again and carried. Plex is contacted only when there is
    # something to bring back; when it does not answer, the next start looks again.
    # Through ``repair_once``, so the first Plex synchronization of this start does not run it
    # again inside a batch started over the API.
    step(2, "Checking Plex history")
    try:
        from beatneat.automation.plex_history_repair import repair_once

        repaired = (
            repair_once(service) or {"status": "already_looked"}
            if callable(getattr(service, "_configured_plex", None))
            else {"status": "not_available"}
        )
    except Exception as error:  # recovery must never keep the server from starting
        print(f"{label}: Plex history repair failed: {type(error).__name__}", file=sys.stderr)
        report["plex_history_repair_error"] = type(error).__name__
    else:
        report["plex_history_repair"] = repaired
        if repaired.get("status") in {"repaired", "plex_unreachable", "failed"}:
            print(f"{label}: Plex history repair: {repaired}", file=sys.stderr)
    step(3, "Checking maintenance results")
    try:
        from beatneat.application.maintenance_activity import recover_reported_maintenance_events

        maintenance = recover_reported_maintenance_events(service.session_factory)
    except Exception as error:  # outcome recovery must never keep the server from starting
        print(
            f"{label}: maintenance outcome recovery failed: {type(error).__name__}", file=sys.stderr
        )
        report["maintenance_activity_error"] = type(error).__name__
    else:
        if maintenance:
            report["maintenance_activity_interrupted"] = maintenance
    # 0.8.59: a saved choice a release retired is saved as its replacement once, with an
    # Activity row (application/settings_conversions.py); every reader already sees it so.
    step(4, "Checking saved settings")
    try:
        from beatneat.application.settings_conversions import convert_retired_settings

        converted = convert_retired_settings(service.session_factory)
    except Exception as error:  # recovery must never keep the server from starting
        print(f"{label}: settings conversion failed: {type(error).__name__}", file=sys.stderr)
        report["settings_conversion_error"] = type(error).__name__
    else:
        if converted:
            report["settings_converted"] = [value.field for value in converted]
            print(
                f"{label}: converted {len(converted)} saved setting(s) a release no longer "
                "offers to the nearest choice (see Activity)",
                file=sys.stderr,
            )
    # 0.9.12: the desktop shows this once; a server without one names it in its log.
    try:
        from beatneat.db.settings_repository import UserSettingsRepository

        with service.session_factory() as session:
            unread = UserSettingsRepository(session).unread()
    except Exception as error:  # a note must never keep the server from starting
        report["settings_unread_error"] = type(error).__name__
    else:
        if unread is not None:
            report["settings_unread"] = list(unread.names)
            what = ", ".join(unread.names[:20]) or "the saved settings"
            print(
                f"{label}: this version can't read all of what is saved for {what!a}. It uses "
                "the default or a more careful choice; what is saved stays",
                file=sys.stderr,
            )
    # 0.8.65 verification: the saved covers an Apply's confirmation listed and that were held
    # or failed are written after recovery, by a run of their own
    # (``_start_saved_cover_catch_up``), never in here: writes are refused until recovery ends.
    # 0.7.78: operation runs another process left queued or running are interrupted.
    runs = getattr(service, "operation_runs", None)
    if runs is not None:
        step(5, "Checking interrupted server jobs")
        try:
            interrupted = runs.recover_interrupted()
        except Exception as error:  # recovery must never keep the server from starting
            print(
                f"{label}: operation run recovery failed: {type(error).__name__}", file=sys.stderr
            )
            report["operation_runs_error"] = type(error).__name__
        else:
            report["operation_runs_interrupted"] = len(interrupted)
            if interrupted:
                print(
                    f"{label}: {len(interrupted)} operation run(s) a stopped process left are "
                    "now interrupted (operations.runs.resume continues them as new runs)",
                    file=sys.stderr,
                )
        # 0.7.92 (finding 7): an API server resumes the runs a drain paused once it accepts
        # writes, after this recovery (never while read-only, recovering or draining).
        request = getattr(runs, "request_restart_resume", None)
        if callable(request):
            try:
                request()
            except Exception as error:
                report["restart_resume_error"] = type(error).__name__
                print(f"{label}: resuming runs failed: {type(error).__name__}", file=sys.stderr)
    return report


def _recovery_memo_path(service: Any) -> Path | None:
    """0.7.69: where recovery remembers the entries it judged (the cache folder), if known."""

    paths = getattr(service, "paths", None)
    cache_dir = getattr(paths, "cache_dir", None)
    if cache_dir is None:
        return None
    from beatneat.application.recovery_memo import RECOVERY_MEMO_FILE_NAME

    return Path(cache_dir) / RECOVERY_MEMO_FILE_NAME


def _print_recovery_summary(label: str, summary: Any) -> None:
    for failure in getattr(summary, "file_failures", ()):
        # 0.8.65 (ASF3, H1): one change this start could not close; the others went on.
        print(
            f"{label}: could not close the interrupted change of {failure.name} "
            f"({failure.reason}); it stays in Activity and the next start tries again",
            file=sys.stderr,
        )
    if left := getattr(summary, "album_files_left", ()):
        # 0.9.2: files that didn't follow their album. Activity says why.
        print(
            f"{label}: {len(left)} file(s) stay in an old album folder; see Activity",
            file=sys.stderr,
        )
    if returned := getattr(summary, "held_files_returned", 0):
        print(
            f"{label}: put back {returned} file(s) that an interrupted removal held",
            file=sys.stderr,
        )
    for place in getattr(summary, "hidden_folders_left", ()):
        # 0.9.12: named once. Nobody can prove whose files are in there.
        print(
            f"{label}: an interrupted change left files in {place!a}; they stay, see Activity",
            file=sys.stderr,
        )
    if summary.file_examined:
        print(
            f"{label}: recovered {summary.file_examined} interrupted file transaction(s): "
            f"{summary.file_recovered_committed} committed, "
            f"{summary.file_recovered_not_promoted} not promoted, "
            f"{summary.file_recovery_required} need recovery",
            file=sys.stderr,
        )
    if summary.file_rolled_forward:
        # 0.7.38: recovery-required Applies whose exact bytes prove the write.
        print(
            f"{label}: recorded {summary.file_rolled_forward} recovery-required Apply(s) as "
            "committed from their exact bytes"
            + (
                f"; kept {summary.file_rollback_copies_kept} hidden rollback copy(ies)"
                if summary.file_rollback_copies_kept
                else ""
            ),
            file=sys.stderr,
        )
    if summary.artwork_rolled_forward:
        # 0.7.39: recovery-required cover Applies whose exact bytes prove the write.
        print(
            f"{label}: recorded {summary.artwork_rolled_forward} recovery-required artwork "
            "Apply(s) as committed from their exact bytes",
            file=sys.stderr,
        )
    if summary.file_rechecked_not_promoted or summary.file_superseded:
        # 0.7.51: recovery-required Applies interrupted at their intent.
        print(
            f"{label}: recorded {summary.file_rechecked_not_promoted} recovery-required "
            "Apply(s) interrupted at their intent as not promoted and "
            f"{summary.file_superseded} as superseded by a later committed write",
            file=sys.stderr,
        )
    if summary.file_interrupted_stages_set_aside:
        # 0.7.51: their own incomplete staged copies, moved into the recovery folder.
        print(
            f"{label}: moved {summary.file_interrupted_stages_set_aside} incomplete staged "
            "copy(ies) of interrupted Applies into the recovery folder (interrupted-stage)",
            file=sys.stderr,
        )
    if summary.artwork_rechecked_not_promoted or summary.artwork_superseded:
        # 0.7.55: the same rules for cover Applies interrupted at their intent.
        print(
            f"{label}: recorded {summary.artwork_rechecked_not_promoted} recovery-required "
            "cover Apply(s) interrupted at their intent as not promoted and "
            f"{summary.artwork_superseded} as superseded by a later committed write",
            file=sys.stderr,
        )
    if summary.artwork_interrupted_stages_set_aside:
        print(
            f"{label}: moved {summary.artwork_interrupted_stages_set_aside} incomplete "
            "copy(ies) of interrupted cover Applies into the recovery folder "
            "(interrupted-stage)",
            file=sys.stderr,
        )
    if summary.lossless_conversions_examined:
        # 0.7.42: interrupted lossless WAV/SHN -> FLAC conversions.
        print(
            f"{label}: closed {summary.lossless_conversions_examined} interrupted lossless "
            "conversion(s)"
            + (
                f"; {summary.lossless_conversions_recovery_required} need attention"
                if summary.lossless_conversions_recovery_required
                else ""
            ),
            file=sys.stderr,
        )
    if summary.artwork_projections_examined:
        # Completed includes old projections retired as superseded by later writes (0.7.15).
        print(
            f"{label}: finished {summary.artwork_projections_completed} of "
            f"{summary.artwork_projections_examined} pending artwork projection(s)",
            file=sys.stderr,
        )
    remembered = getattr(summary, "judgments_remembered", 0)
    if remembered:
        # 0.7.69: recovery-required entries judged before whose files did not change.
        print(
            f"{label}: skipped {remembered} recovery-required entr(ies) already judged "
            "(their files and journal unchanged)",
            file=sys.stderr,
        )


# 0.7.88 (part A): the operations whose warnings (a recovery limit above the proposal or
# beyond the volume) the CLI repeats on stderr after the JSON result.
_SETTING_WARNING_OPERATIONS = frozenset(
    {
        "settings.update",
        "settings.recovery_limit",
        "settings.profile.preview_import",
        "settings.profile.apply_import",
        "maintenance.backups.status",
    }
)


def _write_csv_output(target: Path, payload: object) -> int:
    """0.8.61: ``automation call --csv-output``: the result's ``csv`` as a UTF-8 file with a
    byte-order mark (a spreadsheet then reads accented titles), written
    beside it first and then put in place, so a failed write never leaves part of a file."""

    text = payload.get("csv") if isinstance(payload, dict) else None
    if not isinstance(text, str):
        note = payload.get("csv_note") if isinstance(payload, dict) else None
        print(
            "automation call: the result has no CSV export, so nothing was written"
            + (f": {note}" if isinstance(note, str) and note else "."),
            file=sys.stderr,
        )
        return 2
    partial_file = target.with_name(target.name + ".partial")
    try:
        partial_file.write_text(text, encoding="utf-8-sig", newline="")
        partial_file.replace(target)
    except OSError as exc:
        partial_file.unlink(missing_ok=True)
        print(f"automation call: the CSV export was not written: {exc}", file=sys.stderr)
        return 2
    print(f"automation call: CSV export written to {target}", file=sys.stderr)
    return 0


def _print_setting_warnings(operation: str, payload: object) -> None:
    if operation not in _SETTING_WARNING_OPERATIONS or not isinstance(payload, dict):
        return
    for warning in payload.get("warnings") or []:
        text = warning.get("message") if isinstance(warning, dict) else warning
        if isinstance(text, str) and text:
            print(f"automation call: warning: {text}", file=sys.stderr)


def _configure_automation_output(*, server: bool) -> None:
    """Emit metadata JSON safely even when Windows inherited a legacy code page."""

    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(reconfigure):
        reconfigure(encoding="utf-8", errors="replace")
    # The installed API server sends both streams to a single log file.
    if server and sys.stderr is not None and not sys.stderr.isatty():
        reconfigure = getattr(sys.stderr, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="backslashreplace")


def _print_mapping(payload: dict[str, object]) -> None:
    for key, value in payload.items():
        if key == "operations" and isinstance(value, list):
            for operation in value:
                if isinstance(operation, dict):
                    print(f"{operation.get('name')}: {operation.get('summary')}")
            continue
        if key == "acoustid_user_key" and isinstance(value, dict):
            print(value["message"])
            continue
        if key == "fpcalc" and isinstance(value, dict):
            print(f"Chromaprint fpcalc: {value['version'] or 'version unavailable'}")
            if value["warning"]:
                print(value["warning"])
                for command in value["upgrade_commands"]:
                    print(f"  {command}")
            continue
        print(f"{key.replace('_', ' ')}: {value}")


def _print_uat_seed(result: object) -> None:
    """Print exact synthetic evidence without touching normal application state."""

    from beatneat.application.uat_seed import UatSeedResult

    if not isinstance(result, UatSeedResult):
        raise TypeError("Synthetic UAT result has an invalid type.")
    print("Synthetic UAT sandbox: ready")
    print(f"root: {result.root}")
    print(f"source: {result.source_path}")
    print(f"source SHA-256: {result.source_sha256}")
    print(f"evidence: {result.evidence_path}")
    print("Review proposal: ready")
    print(f"candidate: {result.candidate_id}")
    print("approval: not created")
    print("write authority: not created")
    print(f'beatneat launch-uat --root "{result.root}"')


def _print_doctor(diagnostics: DatabaseDiagnostics) -> int:
    """Print sanitized application health without disclosing filesystem paths."""
    print(f"BeatNeat {__version__}")
    if diagnostics.newer_library:
        print(NEWER_LIBRARY_MESSAGE)
        return 1
    if diagnostics.status == "not_initialized":
        print("database: not initialized")
        return 0
    if diagnostics.status == "failed":
        print("database: failed")
        print("integrity: failed")
        return 1
    print("database: ready")
    print("integrity: ok")
    print(f"schema revision: {diagnostics.schema_revision}")
    for trigger in diagnostics.missing_database_triggers:
        print(f"missing database trigger: {trigger}")
    return 0


def _print_integrity(diagnostics: DatabaseDiagnostics) -> int:
    """Print the standalone database-integrity result."""
    if diagnostics.newer_library:
        print(NEWER_LIBRARY_MESSAGE)
        return 1
    if diagnostics.status == "not_initialized":
        print("integrity: not initialized")
        return 1
    if diagnostics.status == "failed":
        print("integrity: failed")
        return 1
    print("integrity: ok")
    print(f"schema revision: {diagnostics.schema_revision}")
    return 0
