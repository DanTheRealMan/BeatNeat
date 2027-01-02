"""The installer's steps: each one's apply and its undo.

Every step writes what it is about to change into its journal record *before* changing it and
calls :meth:`~beatneat.installer.transaction.Context.checkpoint`, so its undo works from the
record alone, after a failure in this run or after the installer died (``resume_rollback``).
Undo tolerates a partial apply and is harmless when repeated. Nothing here ever deletes a music
file, the recovery folder or user data: user data is only ever *moved aside* (a reversible rename)
and, after the uninstall committed, moved to the Recycle Bin.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import platform
import shlex
import shutil
import stat
import time
from http.client import HTTPException
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Final
from uuid import uuid4

from beatneat.data_folders import (
    ensure_folder_location,
    permission_note,
    verify_file_location,
)
from beatneat.domain.byte_sizes import size_text
from beatneat.installation_stamp import write_installation_stamp
from beatneat.installer import launcher as launcher_module
from beatneat.installer.ai_app_texts import LATER, still_lists
from beatneat.installer.ai_apps import APP, ENTRY_NAME, Change, Remember
from beatneat.installer.app import (
    FIRST_START_NOTE,
    FIRST_START_SECONDS,
    AppVersion,
    BridgeError,
    version_of,
)
from beatneat.installer.data_safety import prepare_database_folder
from beatneat.installer.environment import is_within, missing_parents, remove_empty
from beatneat.installer.layout import (
    MOOD_STAGING_PREFIX,
    Pointer,
    ToolRecord,
    atomic_write_text,
    move_without_replace,
    read_source_version,
    valid_version_id,
)
from beatneat.installer.logs import utc_iso, utc_stamp
from beatneat.installer.mood_transfer import ATTEMPT_PREFIX, interrupt
from beatneat.installer.mood_transfer import read_progress as read_mood_progress
from beatneat.installer.program_archive import fetch_program_archive, stage_program_binaries
from beatneat.installer.programs import program_archive
from beatneat.installer.sign_in_file import Image, fingerprint, prepared, publish
from beatneat.installer.sources import copy_source_tree
from beatneat.installer.speech_model import (
    STAGE_PREFIX,
    checked_stage,
    describe_progress,
    publish_model,
    read_progress,
)
from beatneat.installer.system import (
    ProcessCheckError,
    ProcessInfo,
    ShortcutSpec,
    program_label,
    remove_shortcut_file,
    shortcut_folder_redirected,
    shortcut_sidecar,
)
from beatneat.installer.tools import TOOLS_BY_NAME, executable_name, find_tool
from beatneat.installer.transaction import Context, Step, StepFailed
from beatneat.installer.uninstall_data import (
    check_program_files,
    program_tree_identity,
    program_tree_path,
)
from beatneat.installer.user_commands import (
    change_command,
    change_commands,
    command_scripts,
    undo_command,
    undo_commands,
)
from beatneat.loopback_http import open_server
from beatneat.optional_addons import ADDONS_BY_KEY, addon_keys

PTH_NAME: Final = "beatneat_setup.pth"
SERVER_CONNECTION_FILE: Final = "automation-api.json"
BOOTSTRAP_CODE: Final = launcher_module.BOOTSTRAP_CODE
# Only the exact BeatNeat alias shipped with 0.8.66 may be upgraded in place.
_LEGACY_WINDOWS_ALIAS: Final = "cfe32dfc161b5d803ae6d190b719b6c2266ba8e565fe45451f464c6fe0341001"


def remove_tree(ctx: Context, path: Path, *, within: Path) -> None:
    """Delete an installer-owned folder (program files only, never user data)."""

    ctx.env.guard(path)
    target = Path(os.path.abspath(path))
    boundary = Path(os.path.abspath(within))
    if not is_within(path, within) or target == boundary:
        raise StepFailed(f"refused to delete {path}: it is not inside {within}")
    # A version could have become a junction above its .venv since the step was recorded.
    # Check through the owning folder, leaving relocated profiles above it alone.
    for parent in target.parents:
        program_tree_path(parent)
        if parent == boundary:
            break
    tree = program_tree_path(path)
    if not tree.exists():
        return

    def make_writable(function: Any, target: str, _: Any) -> None:
        if Path(target).is_symlink() or Path(target).is_junction():
            raise StepFailed(f"refused to change a redirected path at {target}")
        os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
        function(target)

    shutil.rmtree(tree, onexc=make_writable)


# Layout ---------------------------------------------------------------------------------------


class LayoutCreate(Step):
    kind = "layout.create"

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        layout = ctx.layout
        layout.require_empty_root()
        record["root_existed"] = layout.root.exists()
        record["created"] = []
        # The folders above the root this step creates (removed again by its undo when empty).
        record["parents_created"] = missing_parents(layout.root)
        ctx.checkpoint()
        for folder in (layout.root, layout.versions, layout.bin, layout.logs, layout.journal_dir):
            ctx.env.guard(folder)
            if not folder.exists():
                folder.mkdir(parents=True)
                record["created"].append(str(folder))
        if not layout.marker.exists():
            layout.marker.write_text(
                "This folder is a BeatNeat installation, managed by beatneat-setup.\n",
                encoding="utf-8",
            )
            record["marker_created"] = True
        log_name = str(ctx.notes.get("log_name", f"setup-{utc_stamp()}.log"))
        ctx.log.attach(layout.logs / log_name)
        if ctx.journal is not None:
            ctx.journal.log_path = str(ctx.log.path or "")
        ctx.checkpoint()

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        layout = ctx.layout
        if record.get("root_existed") is False and layout.root.exists():
            if not layout.marker.is_file():
                raise StepFailed(f"refused to delete {layout.root}: it is not an installation")
            if ctx.log.path is not None and is_within(ctx.log.path, layout.root):
                ctx.log.move_to(ctx.env.locations.temp / f"beatneat-{ctx.log.path.name}")
            ctx.env.guard(layout.root)
            shutil.rmtree(check_program_files(layout.root))
            remove_empty(list(record.get("parents_created", [])))
            return
        for folder in reversed(record.get("created", [])):
            path = Path(folder)
            if path == layout.logs or path == layout.journal_dir:
                continue  # the log and the journal of this very rollback
            with contextlib.suppress(OSError):
                path.rmdir()
        if record.get("marker_created"):
            layout.marker.unlink(missing_ok=True)


# Versions -------------------------------------------------------------------------------------


class SourceStage(Step):
    """Copy a prepared source tree into its new version folder."""

    kind = "version.stage"
    weight = 2

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        target = ctx.layout.version_dir(str(self.params["version_id"]))
        ctx.env.guard(target)
        if target.exists():
            raise StepFailed(f"the version folder {target.name} already exists")
        record["created"] = str(target)
        ctx.checkpoint()
        ctx.report(self.title, "copying files", 0.0)
        copied = copy_source_tree(Path(str(self.params["source"])), target)
        ctx.log.info(f"copied {copied} files into {target}")

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        created = record.get("created")
        if created:
            remove_tree(ctx, Path(created), within=ctx.layout.versions)


class VenvCreate(Step):
    """Install locked dependencies and prepare the staged app's bytecode."""

    kind = "version.venv"
    weight = 6

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        version_id = str(self.params["version_id"])
        folder = ctx.layout.version_dir(version_id)
        venv = ctx.layout.venv(version_id)
        if ctx.env.uv is None:
            raise StepFailed(
                "uv was not found", hint="Run install.ps1 or install.sh, which get uv."
            )
        record["venv"] = str(venv)
        record["existed"] = venv.exists()
        ctx.checkpoint()
        argv: list[str | Path] = [
            ctx.env.uv,
            "sync",
            "--frozen",
            "--no-dev",
            "--no-install-project",
            "--python",
            ctx.env.python,
            "--project",
            folder,
        ]
        extras = addon_keys(self.params.get("extras", []))
        # A staged environment can install incrementally to identify the failing add-on.
        # Repair synchronizes the active environment in one step, as it always did.
        stages: list[str | None] = [None, *extras] if not record["existed"] else [None]
        # 0.8.59: the step's parts, for its share of the bar: each uv stage, then the Mood
        # models' download (its bytes move the last part).
        parts = len(stages) + (1 if "mood" in extras else 0)
        if record["existed"]:
            for installed_extra in extras:
                argv += ["--extra", installed_extra]
        for position, extra in enumerate(stages):
            label = ADDONS_BY_KEY[extra].title if extra is not None else "Python packages"
            if extra is not None:
                argv += ["--extra", extra]
            ctx.report(self.title, f"Installing {label}", position / parts)
            result = ctx.env.run([*argv, "--offline"], cwd=folder, timeout=3600)
            if not result.ok and ctx.env.sandbox is None and not ctx.env.offline:
                ctx.log.info("not everything is in uv's cache: downloading what is missing")
                result = ctx.env.run(argv, cwd=folder, timeout=3600)
            ctx.log.output("uv", f"{result.stdout}\n{result.stderr}")
            if not result.ok:
                problem = (
                    f"The {label} add-on could not be installed"
                    if extra
                    else ("uv could not create the environment")
                )
                raise StepFailed(
                    f"{problem}: {result.summary()}",
                    hint="Check the connection or the offline package cache, then try again.",
                )
        site = ctx.layout.site_packages(version_id, ctx.env.platform)
        if site is None:
            raise StepFailed("the new environment has no site-packages folder")
        # The app's own code runs from the version folder's src (no build step needed).
        (site / PTH_NAME).write_text(str(folder / "src") + "\n", encoding="utf-8")
        package = launcher_module.source_package(folder / "src")
        ctx.env.guard(package)
        if not is_within(package.resolve(), folder.resolve()):
            raise StepFailed("the staged package is outside its version folder")
        write_installation_stamp(
            package, version=read_source_version(folder), commit=self.params.get("source_commit")
        )
        if not record["existed"]:
            ctx.report(self.title, "Preparing the app's Python bytecode", 0.9)
            app = AppVersion(ctx.env, ctx.layout, version_id)
            result = ctx.env.run(
                [app.python, "-I", "-m", "compileall", "-q", package],
                cwd=folder,
                timeout=FIRST_START_SECONDS,
                app_venv=app.venv,
            )
            ctx.log.output("compileall", f"{result.stdout}\n{result.stderr}")
            if not result.ok:
                raise StepFailed(
                    f"Could not prepare Python bytecode: {result.summary()}",
                    hint="Check that the version's folder is writable and try setup again.",
                )
        if "mood" in extras:
            self._prepare_mood_models(ctx, version_id, record, start=len(stages) / parts)

    def _prepare_mood_models(
        self, ctx: Context, version_id: str, record: dict[str, Any], *, start: float = 0.0
    ) -> None:
        pointer = ctx.layout.read_pointer()
        previous = (
            (pointer.previous if pointer.active == version_id else pointer.active)
            if pointer
            else None
        )
        reuse = None
        if previous:
            reuse = ctx.layout.venv(previous)
            ctx.env.guard(reuse)
            if not is_within(reuse.resolve(), ctx.layout.versions.resolve()):
                raise StepFailed("the previous Mood model copy is outside the installer folders")
        record["mood_setup_started"] = True
        ctx.checkpoint()
        ctx.report(self.title, "Checking the official Mood models", start)
        app = AppVersion(ctx.env, ctx.layout, version_id, ctx.log)
        venv = ctx.layout.venv(version_id)
        control = ctx.control
        ctx.env.guard(app.venv)
        ctx.env.guard(ctx.layout.model_downloads)
        try:
            with control.download() if control is not None else contextlib.nullcontext():
                while True:
                    result = self._download_mood_attempt(ctx, app, reuse, start=start)
                    if result.get("interrupted") is not True:
                        break
                    saved, total = result.get("saved"), result.get("total")
                    if type(saved) is int and type(total) is int and 0 <= saved <= total and total:
                        ctx.report(
                            self.title,
                            f"{size_text(saved)} saved · {size_text(total - saved)} left",
                            start + (1.0 - start) * saved / total,
                        )
                    if control is None or not control.wait_after_download_checkpoint():
                        raise StepFailed(
                            "Setup was stopped by request.",
                            hint="Reopen setup to continue any saved Mood model bytes.",
                        )
            descriptions = {
                "verified": "Verified the existing Mood models.",
                "reused": "Reused a verified copy of the Mood models.",
                "continued": "Continued the saved Mood model download and verified it.",
                "downloaded": "Downloaded and verified the Mood models.",
            }
            mode = result.get("transfer")
            message = descriptions.get(mode) if isinstance(mode, str) else None
            if message:
                ctx.log.info(message)
        except BridgeError as error:
            self._remove_mood_staging(ctx, venv)
            raise StepFailed(
                f"The Mood add-on could not verify its models: {error}",
                hint="Connect to the internet or keep a verified copy from an earlier install.",
            ) from error
        except BaseException:
            # Stop (Ctrl+C): the download was ended with its process. Its staging folder goes;
            # the verified bytes saved in the download store stay for Continue (0.8.60).
            self._remove_mood_staging(ctx, venv)
            raise
        ctx.report(self.title, message or "The official Mood models are verified", 1.0)

    @staticmethod
    def _remove_mood_staging(ctx: Context, venv: Path) -> None:
        """Remove what a stopped or failed model download left in the environment (its
        staging folders only; the verified model folder is never touched)."""

        with contextlib.suppress(OSError):
            for entry in venv.iterdir() if venv.is_dir() else ():
                if entry.name.startswith(MOOD_STAGING_PREFIX) and entry.is_dir():
                    remove_tree(ctx, entry, within=ctx.layout.versions)
                    ctx.log.info(f"removed the unfinished Mood model download {entry.name}")

    def _download_mood_attempt(
        self, ctx: Context, app: AppVersion, reuse: Path | None, *, start: float = 0.0
    ) -> dict[str, Any]:
        control = ctx.control
        with TemporaryDirectory(prefix=ATTEMPT_PREFIX, dir=app.venv) as scratch:
            attempt = Path(scratch)
            previous = None
            interruption_sent = False

            def poll() -> bool:
                nonlocal previous, interruption_sent
                sample = read_mood_progress(attempt)
                if sample is not None and sample != previous:
                    ctx.report(
                        self.title,
                        sample.detail(),
                        start + (1.0 - start) * sample.done / sample.total,
                    )
                    previous = sample
                if control is not None and control.download_interrupted() and not interruption_sent:
                    interrupt(attempt)
                    interruption_sent = True
                # The bridge stops writing and closes its checkpoint before acknowledging.
                return True

            result = app.bridge(
                "mood-models",
                {
                    "offline": ctx.env.offline or ctx.env.sandbox is not None,
                    "reuse_venv": str(reuse) if reuse else None,
                    "attempt": scratch,
                },
                timeout=1800.0,
                log_output=False,
                keep_running=poll,
            )
            poll()
            return result

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        venv = record.get("venv")
        if venv and not record.get("existed"):
            remove_tree(ctx, Path(venv), within=ctx.layout.versions)


class VenvResync(Step):
    """Repair: run ``uv sync --frozen`` again in the active version (idempotent)."""

    kind = "version.resync"
    weight = 4

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        VenvCreate(self.title, {**self.params}).apply(ctx, {})

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        return None


class ValidateStaged(Step):
    """Before the switch: the new version starts, opens the current database read-only and
    loads its optional parts."""

    kind = "version.check"
    weight = 2

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        app = AppVersion(ctx.env, ctx.layout, str(self.params["version_id"]), ctx.log)
        ctx.env.fault("validate:staged")
        ctx.report(self.title, f"starting it ({FIRST_START_NOTE})", 0.0)
        found = version_of(app.cli("--version", timeout=FIRST_START_SECONDS))
        expected = str(self.params["version"])
        if found != expected:
            raise StepFailed(
                f"the new version reports {found or 'nothing'} instead of {expected}",
                hint="The download or the source folder may be damaged; try again.",
            )
        if ctx.env.locations.database_path.is_file():
            doctor = app.cli("doctor", timeout=1800)
            if doctor.returncode != 0:
                raise StepFailed(
                    f"the new version cannot read the current database ({doctor.summary()})",
                    hint="A newer database needs a newer version; nothing was changed.",
                )
        try:
            if self.params.get("desktop"):
                ctx.report(
                    self.title, f"loading the desktop's Qt libraries ({FIRST_START_NOTE})", 0.0
                )
                app.bridge("qt-check", {"debug": True}, timeout=FIRST_START_SECONDS)
            if self.params.get("speech"):
                ctx.report(self.title, f"loading the speech add-on ({FIRST_START_NOTE})", 0.0)
                app.bridge(
                    "speech-check",
                    {"model": self.params.get("speech_model")},
                    timeout=FIRST_START_SECONDS,
                )
        except BridgeError as exc:
            raise StepFailed(f"the new version is incomplete: {exc}") from exc
        record["checked"] = True


# Tools ----------------------------------------------------------------------------------------


class ToolInstall(Step):
    kind = "tools.install"
    weight = 3

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        name = str(self.params["tool"])
        spec = TOOLS_BY_NAME[name]
        manager = str(self.params["manager"])
        package = str(self.params["package"])
        if spec.packages.get(manager) != package:
            raise StepFailed("The reviewed package identity is invalid.")
        before = find_tool(spec, ctx.env)
        record["present_before"] = before.found
        ctx.checkpoint()
        if before.usable:
            record["skipped"] = True
            ctx.manifest.tools[name] = ToolRecord(name, choice="use")
            ctx.notes.setdefault("tools", {})[name] = before
            ctx.notes.setdefault("tools_installed", {})[name] = False
            return
        if before.found:
            self._warn(
                ctx,
                name,
                f"{spec.title} already has a copy that setup cannot use. It was left in place.",
            )
            return
        existing = ctx.system.package_is_installed(manager, package)
        if existing is not False:
            reason = "is already installed" if existing else "could not be checked"
            self._warn(ctx, name, f"The package {package} {reason}. Setup left it alone.")
            return
        record["package_was_absent"] = True
        ctx.report(self.title, f"installing {package} with {manager}", 0.0)
        record["installing"] = True
        ctx.checkpoint()
        result = ctx.system.package_command(manager, "install", package)
        ctx.log.info(f"{manager} install {package}: exit {result.returncode}")
        ctx.log.output(manager, f"{result.stdout}\n{result.stderr}")
        if not result.ok:
            self._put_back_failed_install(
                ctx,
                record,
                name,
                f"{spec.title} could not be installed with {manager}: {result.summary()}",
            )
            return
        record["installed"] = True
        ctx.checkpoint()
        after = find_tool(spec, ctx.env)
        if not after.usable or after.path is None:
            self._put_back_failed_install(
                ctx,
                record,
                name,
                f"{spec.title} was installed but cannot be found or does not run"
                + (f" ({after.problem})" if after.problem else ""),
            )
            return
        ctx.notes.setdefault("tools", {})[name] = after
        ctx.notes.setdefault("tools_installed", {})[name] = not record["present_before"]

    def _put_back_failed_install(
        self, ctx: Context, record: dict[str, Any], name: str, message: str
    ) -> None:
        # Keep the durable install intent until the existing Undo has verified clean-up.
        self.undo(ctx, record)
        record["installing"] = False
        ctx.checkpoint()
        self._warn(ctx, name, message)

    @staticmethod
    def _warn(ctx: Context, name: str, message: str) -> None:
        ctx.manifest.tools[name] = ToolRecord(name, choice="skip")
        ctx.notes.setdefault("program_warnings", {})[name] = ctx.log.redact(message)
        ctx.log.warn(message)

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        if not record.get("installing") or record.get("present_before"):
            return
        spec = TOOLS_BY_NAME[str(self.params["tool"])]
        manager, package = str(self.params["manager"]), str(self.params["package"])
        if spec.packages.get(manager) != package:
            raise StepFailed("The recorded package identity is invalid.")
        existing = ctx.system.package_is_installed(manager, package)
        if existing is False:
            return
        if existing is None or not record.get("package_was_absent"):
            raise StepFailed(f"Setup could not prove it owns {package}. It was left in place.")
        result = ctx.system.package_command(manager, "uninstall", package)
        if not result.ok and ctx.system.package_is_installed(manager, package) is not False:
            raise StepFailed(f"{package} could not be uninstalled again")


def _program_directory(ctx: Context, slot: str) -> Path:
    if not valid_version_id(slot):
        raise StepFailed("The external program's setup location is invalid.")
    tools = ctx.layout.root / "tools"
    if tools.is_symlink() or tools.is_junction():
        raise StepFailed("The setup tool folder must be a normal directory.")
    folder = ctx.env.guard(tools / slot)
    if not is_within(folder.resolve(), ctx.layout.root.resolve()):
        raise StepFailed("The external program would be outside setup's own folders.")
    return folder


def _program_directory_identity(folder: Path) -> list[int]:
    if folder.is_symlink() or folder.is_junction():
        raise StepFailed("The external program's setup folder was replaced.")
    current = folder.stat()
    return [current.st_dev, current.st_ino]


class ToolArchive(Step):
    """Use a verified side-by-side copy. No system tool or user's copy is replaced."""

    kind = "tools.archive"
    weight = 3

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        name = str(self.params["tool"])
        spec = TOOLS_BY_NAME[name]
        pin = program_archive(name, ctx.env.platform, platform.machine())
        if pin is None or pin.sha256 != self.params.get("sha256"):
            raise StepFailed("The reviewed external program download is unavailable.")
        folder = _program_directory(ctx, str(self.params["slot"]))
        record["parent_created"] = not folder.parent.exists()
        ctx.checkpoint()
        folder.parent.mkdir(exist_ok=True)
        try:
            folder.mkdir()
        except FileExistsError as exc:
            raise StepFailed("The setup program destination already exists.") from exc
        record["directory_identity"] = _program_directory_identity(folder)
        ctx.checkpoint()
        archive = folder / "verified-download"
        started = time.monotonic()
        last_update = started - 0.25

        def progress(total: int) -> None:
            nonlocal last_update
            if ctx.control is not None and ctx.control.stop_requested():
                raise StepFailed("Setup was stopped by request.")
            now = time.monotonic()
            if now - last_update < 0.25 and total < pin.size:
                return
            mib = total / 1024**2
            rate = total / max(now - started, 0.001)
            detail = f"{mib:.1f} of {pin.size / 1024**2:.1f} MiB"
            if now - started >= 0.25:
                remaining = max(0, pin.size - total) / rate
                detail += f" · {rate / 1024**2:.1f} MiB/s · {remaining:.0f} s left"
            ctx.report(self.title, detail, min(0.95, 0.95 * total / pin.size))
            last_update = now

        fetch_program_archive(pin, archive, ctx.env, progress)
        names = tuple(
            executable_name(binary, ctx.env.platform)
            for binary in (spec.executable, *spec.companions)
        )
        stage_program_binaries(archive, folder, names)
        archive.unlink()
        found = find_tool(spec, ctx.env, explicit=str(folder / names[0]))
        if not found.usable:
            raise StepFailed(
                found.problem or f"The verified {spec.title} did not run.",
                hint="Point at a working copy or use the official download page.",
            )
        (folder / "SOURCE.txt").write_text(
            f"{pin.description}\n{pin.url}\nSHA-256 {pin.sha256}\n", encoding="utf-8"
        )
        ctx.notes.setdefault("tools", {})[name] = found
        ctx.notes.setdefault("tools_installed", {})[name] = True

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        folder = _program_directory(ctx, str(self.params["slot"]))
        identity = record.get("directory_identity")
        if identity is not None and folder.exists():
            if _program_directory_identity(folder) != identity:
                raise StepFailed("The setup program folder was replaced and was left in place.")
            remove_tree(ctx, folder, within=folder.parent)
        if record.get("parent_created"):
            with contextlib.suppress(OSError):
                folder.parent.rmdir()


class ToolUpgrade(Step):
    """Update: upgrade a tool the installer installed (an upgrade is not undone)."""

    kind = "tools.upgrade"

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        name = str(self.params["tool"])
        result = ctx.system.package_command(
            str(self.params["manager"]), "upgrade", str(self.params["package"])
        )
        ctx.log.info(f"upgrade {self.params['package']}: exit {result.returncode}")
        found = find_tool(TOOLS_BY_NAME[name], ctx.env)
        if not found.usable:
            raise StepFailed(f"{TOOLS_BY_NAME[name].title} does not run after its upgrade")
        ctx.notes.setdefault("tools", {})[name] = found

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        return None


# Launchers and the pointer ---------------------------------------------------------------------


def _windows_runner(python: Path, bin_dir: Path | None = None) -> str:
    """Keep a shared Unicode profile out of cmd's code page, without searching PATH."""
    executable = str(python)
    if any(char in executable for char in '"\r\n\x00'):
        raise StepFailed("The setup Python path cannot be used in a Windows command.")
    prefix = ""
    if bin_dir is not None and python.is_absolute() and not executable.isascii():
        with contextlib.suppress(ValueError):  # Different drives have no relative spelling.
            relative = os.path.relpath(python, bin_dir)
            if relative.isascii() and os.path.abspath(bin_dir / relative) == executable:
                prefix, executable = "%~dp0", relative
    escaped = executable.replace("%", "%%")
    return (
        "@echo off\r\nsetlocal EnableExtensions DisableDelayedExpansion\r\n"
        'set "ERRORLEVEL="\r\n'
        f'"{prefix}{escaped}" -I -B "%~dp0launcher.py" '
    )


def launcher_files(ctx: Context, python: Path) -> dict[str, str]:
    """The launchers' names and contents (text) for this platform."""

    launcher_source = Path(launcher_module.__file__).read_text(encoding="utf-8")
    files = {"launcher.py": launcher_source}
    if ctx.env.windows:
        # Keep the pointer out of cmd. Setup can remove its own wrapper. Capture
        # the exit status on the same line without sending arguments through CALL.
        runner = _windows_runner(python, ctx.layout.bin)
        files["beatneat.cmd"] = runner + "cli %*\r\n"
        files["beatneat-setup.cmd"] = runner + "setup %* & call exit /b %%errorlevel%%\r\n"
    else:
        runner = (
            "#!/bin/sh\n"
            'DIR="$(cd "$(dirname "$0")" && pwd)" || exit 3\n'
            f'exec {shlex.quote(str(python))} -I -B "$DIR/launcher.py" '
        )
        files["beatneat"] = runner + 'cli "$@"\n'
        files["beatneat-setup"] = runner + 'setup "$@"\n'
        if ctx.env.platform == "darwin":
            files["beatneat-addons.command"] = (
                '#!/bin/sh\nexec "$(dirname "$0")/beatneat-setup" modify\n'
            )
    return files


def _previous_command(name: str, current: bytes, python: Path, folder: Path) -> bool:
    """Check known launcher bytes from 0.8.65 through 0.8.67."""
    old_code = BOOTSTRAP_CODE.replace("from beatneat.", "from mp3_cleaner.")
    if name in {"beatneat.cmd", "mp3-cleaner.cmd"}:
        digest = hashlib.sha256(current).hexdigest()
        if digest == _LEGACY_WINDOWS_ALIAS or (
            name == "mp3-cleaner.cmd"
            and digest == "f8376453f070746a3655de8a2ef6e43f8dccf97ef874bb373d1f57a6f4638c07"
        ):
            return True
        return any(
            current == (_windows_runner(python, base) + "cli %*\r\n").encode()
            for base in (folder, None)
        )
    if name in {"beatneat", "mp3-cleaner"}:
        return hashlib.sha256(current).hexdigest() == (
            "8b7416024ba4cdfec579df96e1fa55129a72fa0d21e0e5a8d415d27a8d2e9c95"
        )
    if name == "mp3-cleaner-setup.cmd":
        return current in (
            (
                _windows_runner(python, folder) + "setup %* & call exit /b %%errorlevel%%\r\n"
            ).encode(),
            (
                "@echo off\r\nsetlocal\r\n"
                'set "MP3C_ROOT=%~dp0.."\r\n'
                'set "MP3C_ACTIVE="\r\n'
                'set /p MP3C_ACTIVE=<"%MP3C_ROOT%\\current.txt"\r\n'
                f'"{python}" -I -B -c "{old_code}" '
                '"%MP3C_ROOT%\\versions\\%MP3C_ACTIVE%\\src" --root "%MP3C_ROOT%" %* & exit /b\r\n'
            ).encode(),
        )
    if name == "mp3-cleaner-setup":
        command = shlex.join((str(python), "-I", "-B", "-c", old_code))
        return (
            current
            == (
                "#!/bin/sh\n"
                'ROOT="$(cd "$(dirname "$0")/.." && pwd)"\n'
                'ACTIVE="$(head -n 1 "$ROOT/current.txt")"\n'
                f"exec {command} "
                '"$ROOT/versions/$ACTIVE/src" --root "$ROOT" "$@"\n'
            ).encode()
        )
    return name == "mp3-cleaner-addons.command" and current == (
        b'#!/bin/sh\nexec "$(dirname "$0")/mp3-cleaner-setup" modify\n'
    )


def _retired_paths(ctx: Context, recorded: Path) -> dict[str, tuple[Path, tuple[bytes, ...]]]:
    """Reconstruct the former commands here. Never trust a journal to supply a path."""
    marker = ctx.layout.marker
    if not ctx.layout.is_install_root() or marker.is_symlink() or marker.stat().st_nlink != 1:
        return {}
    try:
        mark = Image.read(marker)
    except OSError:
        return {}
    if not mark or mark.data.replace(b"\r\n", b"\n") not in {
        b"This folder is an MP3 Cleaner installation, managed by mp3-cleaner-setup.\n",
        b"This folder is a BeatNeat installation, managed by mp3-cleaner-setup.\n",
        b"This folder is a BeatNeat installation, managed by beatneat-setup.\n",
    }:
        return {}
    folder = ctx.layout.bin
    paths: dict[str, tuple[Path, tuple[bytes, ...]]] = {}
    for name, content in launcher_files(ctx, recorded).items():
        if not name.startswith("beatneat"):
            continue
        # 0.8.68 inserted this exact line after the first line of the current command.
        message = f"Use {name.removesuffix('.cmd')}. The old command ends after 0.8.68."
        notice = f"@echo {message} 1>&2\r\n" if ctx.env.windows else f"echo '{message}' >&2\n"
        old = name.replace("beatneat", "mp3-cleaner")
        previous = content.replace("\n", "\n" + notice, 1)
        paths[old] = (folder / old, (previous.encode(),))
    user_bin = ctx.env.locations.user_bin
    if not ctx.env.windows and user_bin and ctx.manifest.path_entry == str(folder):
        paths["on-path"] = (user_bin / "mp3-cleaner", command_scripts(folder, "mp3-cleaner"))
    return paths


def retired_commands(
    ctx: Context, *, restoring: dict[str, Any] | None = None
) -> dict[str, tuple[Path, Image]]:
    """Only a marked installation and one unmodified, unshared wrapper count as ours."""
    recorded = Path(ctx.manifest.python if restoring is None else restoring["python"])
    found = {}
    for name, (path, expected) in _retired_paths(ctx, recorded).items():
        if restoring is None:
            try:
                if path.lstat().st_nlink != 1:
                    continue
                image = Image.read(path)
            except OSError:
                continue
        else:
            image = Image.parse(restoring.get(name))
        if image is None or not (
            image.data in expected
            or (name != "on-path" and _previous_command(name, image.data, recorded, ctx.layout.bin))
        ):
            continue
        found[name] = (ctx.env.guard(path), image)
    return found


class LaunchersWrite(Step):
    kind = "launchers.write"

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        python = Path(str(self.params["python"]))
        icon = self.params.get("icon")
        bin_dir = ctx.layout.bin
        ctx.env.guard(bin_dir)
        bin_dir.mkdir(parents=True, exist_ok=True)
        files = launcher_files(ctx, python)
        icon_source = Path(str(icon)) if icon else None
        icon_name = icon_source.name if icon_source is not None and icon_source.is_file() else None
        touched = [*files, icon_name] if icon_name else list(files)
        if bin_dir.is_symlink() or bin_dir.is_junction():
            raise StepFailed(f"The launcher folder was redirected at {bin_dir}.")
        for name in touched:
            destination = bin_dir / name
            if destination.is_symlink() or (
                destination.exists()
                and (not destination.is_file() or destination.stat().st_nlink != 1)
            ):
                raise StepFailed(f"Another file occupies a setup destination at {destination}.")
        recorded = Path(ctx.manifest.python)
        previous = launcher_files(ctx, recorded) if ctx.layout.is_install_root() else {}
        for name, content in files.items():
            command = bin_dir / name
            if name == "launcher.py" or not command.exists():
                continue
            current = command.read_bytes()
            if current == content.encode():
                continue
            if name in previous and (
                current == previous[name].encode()
                or _previous_command(name, current, recorded, bin_dir)
            ):
                continue
            raise StepFailed(f"Another command already uses {command}.")
        record["previous"] = {name: _snapshot(bin_dir / name) for name in touched}
        retiring = retired_commands(ctx)
        if retiring:
            record["retired"] = {
                "python": str(recorded),
                **{name: image.json() for name, (_, image) in retiring.items()},
            }
        ctx.checkpoint()
        for name, content in files.items():
            path = bin_dir / name
            newline = "" if name.endswith(".cmd") else "\n"
            with path.open("w", encoding="utf-8", newline=newline) as handle:
                handle.write(content)
            if not ctx.env.windows and name != "launcher.py":
                path.chmod(0o755)
        if icon_source is not None and icon_name is not None:
            shutil.copyfile(icon_source, bin_dir / icon_name)
        if retiring:
            # A personal edit after the review is no longer ours to remove.
            for name, (path, image) in retired_commands(ctx).items():
                if retiring.get(name) == (path, image):
                    publish(path, image, None)
        ctx.manifest.python = str(python)

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        bin_dir = ctx.layout.bin
        for name, snapshot in dict(record.get("previous", {})).items():
            path = bin_dir / name
            if snapshot is None:
                path.unlink(missing_ok=True)
            elif bin_dir.is_dir():
                path.write_bytes(base64.b64decode(snapshot))
        if saved := record.get("retired"):
            for path, image in retired_commands(ctx, restoring=saved).values():
                if not path.exists() and not path.is_symlink():
                    publish(path, None, image)
        if record.get("icon_existed") is False:
            for name in ("mp3-cleaner.ico", "mp3-cleaner.svg"):
                (bin_dir / name).unlink(missing_ok=True)


class PointerSwitch(Step):
    """Make a version the active one: one atomic replacement of ``current.txt``."""

    kind = "pointer.switch"

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        path = ctx.layout.pointer_path
        # Preserve line endings for an older command restored by the same undo.
        record["before"] = path.read_bytes().decode("utf-8") if path.is_file() else None
        ctx.checkpoint()
        previous = self.params.get("previous")
        ctx.layout.write_pointer(
            Pointer(str(self.params["active"]), str(previous) if previous else None)
        )
        ctx.log.info(f"active version: {self.params['active']}")

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        path = ctx.layout.pointer_path
        if "before" not in record:
            return
        before = record["before"]
        if before is None:
            path.unlink(missing_ok=True)
        else:
            atomic_write_text(path, str(before))


# The database ---------------------------------------------------------------------------------


class DatabaseBackup(Step):
    """A consistent, verified copy of the database (the app's own ``database-backup``)."""

    kind = "database.backup"
    weight = 3

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        if not ctx.env.locations.database_path.is_file():
            record["skipped"] = "no database yet"
            ctx.notes["backup"] = None
            return
        target = Path(str(self.params["target"]))
        ctx.env.guard(target)
        prepare_database_folder(ctx.env.locations)
        app = AppVersion(ctx.env, ctx.layout, str(self.params["version_id"]), ctx.log)
        DatabaseMigrate.check_folder(app, ctx.env.locations.database_path)
        ctx.report(self.title, "copying and checking the database", 0.0)
        result = app.cli("database-backup", "--output", str(target), timeout=7200)
        if not result.ok:
            raise StepFailed(
                f"the database backup failed: {result.summary()}",
                hint="Nothing was changed. Check the free disk space and run it again.",
            )
        details = {
            key.strip(): value.strip()
            for key, _, value in (line.partition(":") for line in result.stdout.splitlines())
        }
        backup = {
            "path": str(target),
            "sha256": details.get("sha256", ""),
            "revision": details.get("schema revision", ""),
            "bytes": details.get("bytes", ""),
            "taken_at": utc_iso(),
            "before": str(self.params.get("label", "")),
            "data_dir": str(ctx.env.locations.app_data_dir),
        }
        record["backup"] = backup
        ctx.notes["backup"] = backup
        ctx.manifest.database_backups.append(backup)

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        return None  # a backup is kept: it is the user's safety net


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(4 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _revision(path: Path) -> str | None:
    """The database's schema revision, read only (``alembic_version``)."""

    import sqlite3

    # The verified restore copy is self-contained. Never open or create sidecars beside it.
    uri = f"{path.resolve().as_uri()}?mode=ro&immutable=1"
    try:
        with contextlib.closing(sqlite3.connect(uri, uri=True)) as connection:
            row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
    except sqlite3.Error:
        return None
    return str(row[0]) if row else None


def _discard_restore_stage(path: Path, created: os.stat_result) -> None:
    """Never clean up a failed exclusive open or a later occupant of this name."""
    if os.name == "nt":
        from beatneat.application.filesystem_safety import remove_verified_file_by_handle

        remove_verified_file_by_handle(path, lambda fd: os.path.samestat(os.fstat(fd), created))
    elif os.path.samestat(path.lstat(), created):
        path.unlink()


def _restore_original_files(aside: Path, moved: dict[Path, list[int]]) -> None:
    # A new database must not be paired with journals from the old one.
    if any(os.path.lexists(path) for path in moved):
        raise StepFailed(f"another file arrived during restore. The original files are in {aside}")
    for path, expected in moved.items():
        held = aside / path.name
        if _database_file_identity(held) != expected:
            raise StepFailed(f"the saved file changed during restore. Check {aside}")
    for path in moved:
        try:
            move_without_replace(aside / path.name, path)
        except OSError as exc:
            raise StepFailed(
                f"could not return {path}. Check the original files in {aside}"
            ) from exc


def restore_database(ctx: Context, backup: dict[str, Any]) -> None:
    """Put a verified backup back in place of the database (nothing may have it open).

    The installer does it itself rather than through the older version's ``restore-apply``:
    that would first back up the current database with the older code, which refuses a schema
    newer than its own, exactly the case after a migration. Check the staged copy's SHA-256
    and revision before setting aside the current database and its SQLite companions.
    Keep those files together if another program takes the database name during restore.
    The note about permissions goes with them: BeatNeat asks again after a restore.
    """

    source = ctx.env.guard(Path(str(backup["path"])))
    expected = str(backup.get("sha256") or "")
    database = ctx.env.locations.database_path
    ctx.env.guard(database)
    if backup.get("data_dir") and Path(backup["data_dir"]) != database.parent:
        raise StepFailed("The backup was made for a different data folder.")
    prepare_database_folder(ctx.env.locations)
    verify_file_location(source)
    if not source.is_file():
        raise StepFailed(f"the database backup {source} is missing")
    if not expected:
        raise StepFailed("the database backup has no recorded SHA-256")
    originals = {
        path: _database_file_identity(ctx.env.guard(path))
        for path in (database, *_database_companions(database), permission_note(database))
    }
    aside = ctx.env.guard(
        ctx.env.locations.token_directory
        / "setup-backups"
        / f"{utc_stamp()}-{uuid4().hex}-replaced-database"
    )
    moved: dict[Path, list[int]] = {}
    temporary = ctx.env.guard(database.with_name(database.name + ".restoring"))
    created = None
    try:
        with source.open("rb") as reader, temporary.open("xb") as writer:
            created = os.fstat(writer.fileno())
            if not created.st_ino:
                raise StepFailed(f"cannot verify the restore copy at {temporary}")
            shutil.copyfileobj(reader, writer, 4 * 1024 * 1024)
            writer.flush()
            os.fsync(writer.fileno())
        verify_file_location(temporary)
        identity = [created.st_dev, created.st_ino]
        if _database_file_identity(temporary) != identity or _sha256(temporary) != expected:
            raise StepFailed("the restored copy does not match the backup's SHA-256")
        revision = _revision(temporary)
        if not revision or (backup.get("revision") and revision != backup["revision"]):
            raise StepFailed("the restore copy does not have the expected schema revision")
        if _database_file_identity(temporary) != identity:
            raise StepFailed(f"the restore copy at {temporary} changed")
        aside.mkdir(parents=True, exist_ok=False)
        ensure_folder_location(aside)
        try:
            for path, original in originals.items():
                if _database_file_identity(path) != original:
                    raise StepFailed(f"the database file at {path} changed during restore")
                if original is not None:
                    move_without_replace(path, aside / path.name)
                    moved[path] = original
            if any(os.path.lexists(path) for path in originals):
                raise StepFailed("another database file arrived during restore")
            if _sha256(temporary) != expected or _database_file_identity(temporary) != identity:
                raise StepFailed(f"the restore copy at {temporary} changed")
            move_without_replace(temporary, database)
        except BaseException:
            _restore_original_files(aside, moved)
            raise
        if _database_file_identity(database) != identity or _sha256(database) != expected:
            raise StepFailed(f"the restored file changed. The original files are in {aside}")
    finally:
        if created is not None and created.st_ino:
            with contextlib.suppress(OSError):
                _discard_restore_stage(temporary, created)
    ctx.notes.setdefault("restored", []).append(str(source))
    ctx.notes.setdefault("replaced_database", []).append(str(aside))
    ctx.log.info(f"database restored from {source} (the replaced files are in {aside})")


def _database_companions(database: Path) -> tuple[Path, ...]:
    return tuple(
        database.with_name(database.name + suffix) for suffix in ("-wal", "-shm", "-journal")
    )


def _database_file_identity(path: Path) -> list[int] | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_ino:
        raise StepFailed(f"cannot verify ownership of {path}")
    return [info.st_dev, info.st_ino]


class DatabaseMigrate(Step):
    """The new version's first start: the database opens and migrates to its newest schema."""

    kind = "database.migrate"
    weight = 2

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        backup = ctx.notes.get("backup")
        record["backup"] = backup if isinstance(backup, dict) else None
        database = ctx.env.guard(ctx.env.locations.database_path)
        app = AppVersion(ctx.env, ctx.layout, str(self.params["version_id"]), ctx.log)
        fresh = not os.path.lexists(database)
        self.check_folder(app, database)
        if fresh:
            self._reserve_new_database(ctx, database, record)
        elif not isinstance(backup, dict) and ctx.journal and ctx.journal.operation == "install":
            raise StepFailed("a database appeared after the setup checked for one; run setup again")
        else:
            prepare_database_folder(ctx.env.locations)

        record["ran"] = True
        ctx.checkpoint()
        ctx.report(self.title, "opening the database (a migration can take a few minutes)", 0.0)
        try:
            result = app.bridge("db-check", {"first_start": fresh}, timeout=7200)
        except BridgeError as exc:
            raise StepFailed(f"the database could not be opened: {exc}") from exc
        finally:
            if fresh:
                files = record["new_database"]["files"]
                if _database_file_identity(database) != files[database.name]:
                    raise StepFailed("the new database was replaced while it was being opened")
                for path in _database_companions(database):
                    identity = _database_file_identity(ctx.env.guard(path))
                    if identity is not None:
                        files[path.name] = identity
                ctx.checkpoint()
        record["revision"] = result.get("revision")
        ctx.notes["database"] = result
        if not result.get("at_head"):
            raise StepFailed(f"the database is at {result.get('revision')}, not the newest schema")

    @staticmethod
    def check_folder(app: AppVersion, database: Path) -> dict[str, Any]:
        status = app.bridge("status", timeout=120)
        folder = status.get("data_dir")
        if not isinstance(folder, str) or Path(folder).resolve() != database.parent.resolve():
            raise StepFailed("the application and setup disagree on the database folder")
        return status

    def _reserve_new_database(self, ctx: Context, database: Path, record: dict[str, Any]) -> None:
        for path in _database_companions(database):
            if os.path.lexists(ctx.env.guard(path)):
                raise StepFailed(f"found an existing database companion at {path}")

        files: dict[str, list[int]] = {}
        record["new_database"] = {
            "directory": str(database.parent.resolve()),
            "folders": missing_parents(database),
            "files": files,
        }
        ctx.checkpoint()
        prepare_database_folder(ctx.env.locations)
        # Reserve this name exclusively and journal its file ID before SQLite first writes.
        # The ID stays valid across the subsequent settings writes and an interrupted setup.
        with database.open("xb") as handle:
            info = os.fstat(handle.fileno())
            files[database.name] = [info.st_dev, info.st_ino]
            ctx.checkpoint()
        verify_file_location(database)

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        database = ctx.env.guard(ctx.env.locations.database_path)
        fresh = record.get("new_database")
        if isinstance(fresh, dict):
            self._remove_new_database(ctx, database, fresh)
            return
        backup = record.get("backup")
        if record.get("ran") and isinstance(backup, dict):
            restore_database(ctx, backup)
        elif (
            record.get("ran")
            and ctx.journal
            and ctx.journal.operation == "install"
            and os.path.lexists(database)
        ):
            raise StepFailed("the earlier setup did not record ownership of the database")

    def _remove_new_database(self, ctx: Context, database: Path, fresh: dict[str, Any]) -> None:
        if str(database.parent.resolve()) != fresh.get("directory"):
            raise StepFailed("the database folder changed; setup left its files in place")
        paths = (*_database_companions(database), database)
        files = fresh.get("files", {})
        present = []
        for path in paths:
            identity = _database_file_identity(ctx.env.guard(path))
            if identity is not None:
                if identity != files.get(path.name):
                    raise StepFailed(f"the file at {path} is not the one created by setup")
                present.append(path)
        if database in present:
            app = AppVersion(ctx.env, ctx.layout, str(self.params["version_id"]), ctx.log)
            if self.check_folder(app, database).get("live_holder"):
                raise StepFailed("the new database is in use; setup left its files in place")
        for path in present:
            if _database_file_identity(path) == files[path.name]:
                path.unlink()
        if any(os.path.lexists(path) for path in paths):
            raise StepFailed("the original database file layout could not be restored")
        folders = fresh.get("folders", [])
        remove_empty(
            [str(ctx.env.guard(path)) for path in database.parents if str(path) in folders]
        )


class DatabaseRestore(Step):
    """Rollback: restore the backup taken before the version being left was installed."""

    kind = "database.restore"
    weight = 2

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        current = ctx.notes.get("backup")
        record["undo_backup"] = current if isinstance(current, dict) else None
        record["ran"] = True
        ctx.checkpoint()
        restore_database(ctx, dict(self.params["backup"]))

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        undo_backup = record.get("undo_backup")
        if record.get("ran") and isinstance(undo_backup, dict):
            restore_database(ctx, undo_backup)


# Settings and credentials ---------------------------------------------------------------------


class SettingsApply(Step):
    """Tool paths, folders and choices saved through the app's own ``settings.update``."""

    kind = "settings.apply"
    weight = 2

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        changes = dict(self.params.get("changes", {}))
        for name, status in dict(ctx.notes.get("tools", {})).items():
            path = getattr(status, "path", None)
            if path and name in TOOLS_BY_NAME:
                changes[TOOLS_BY_NAME[name].setting] = path
        record["version_id"] = str(self.params["version_id"])
        ctx.checkpoint()
        app = AppVersion(ctx.env, ctx.layout, record["version_id"], ctx.log)
        try:
            result = app.bridge(
                "apply-settings",
                {"changes": changes, "add_roots": list(self.params.get("add_roots", []))},
                timeout=1800,
            )
        except BridgeError as exc:
            raise StepFailed(f"the settings could not be saved: {exc}") from exc
        record["previous"] = {key: result["previous"][key] for key in result.get("changed", [])}
        record["added_roots"] = list(result.get("added_roots", []))
        ctx.notes["settings_saved"] = changes
        for warning in result.get("warnings", []):
            ctx.log.warn(f"settings: {warning}")

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        previous = dict(record.get("previous", {}))
        added = list(record.get("added_roots", []))
        version_id = record.get("version_id")
        if not version_id or (not previous and not added):
            return
        app = AppVersion(ctx.env, ctx.layout, str(version_id), ctx.log)
        if not app.exists():
            return
        app.bridge("apply-settings", {"changes": previous, "remove_roots": added}, timeout=1800)


class CredentialsStore(Step):
    """Credentials into the operating system's credential store, through the app's keyring code.

    Its parameters and record hold keyring references only; the secrets come from memory."""

    kind = "credentials.store"

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        app = AppVersion(ctx.env, ctx.layout, str(self.params["version_id"]), ctx.log)
        record["version_id"] = str(self.params["version_id"])
        record["created"] = []
        record["replaced"] = []
        for item in self.params.get("items", []):
            name, reference = str(item["name"]), str(item["reference"])
            secret = ctx.secrets.get(name)
            if not secret:
                continue
            ctx.log.register_secret(secret)
            record.setdefault("storing", []).append(reference)
            ctx.checkpoint()
            try:
                result = app.bridge(
                    "store-credential", {"reference": reference, "secret": secret}, timeout=120
                )
            except BridgeError as exc:
                raise StepFailed(f"the {name} credential could not be stored: {exc}") from exc
            record["replaced" if result.get("existed") else "created"].append(reference)
            ctx.checkpoint()
            ctx.log.info(f"credential stored: {reference}")

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        version_id = record.get("version_id")
        if not version_id:
            return
        app = AppVersion(ctx.env, ctx.layout, str(version_id), ctx.log)
        if not app.exists():
            return
        replaced = set(record.get("replaced", []))
        for reference in record.get("storing", []):
            if reference in replaced:
                ctx.log.warn(f"{reference} replaced an earlier credential, which is not restored")
                continue
            app.bridge("delete-credential", {"reference": reference}, timeout=120)


# Shortcuts, sign-in start, PATH and MCP --------------------------------------------------------


def _snapshot(path: Path) -> str | None:
    return base64.b64encode(path.read_bytes()).decode("ascii") if path.is_file() else None


def _shortcut_snapshot(path: Path) -> dict[str, Any]:
    """A shortcut's bytes and mode, with its description file's.

    A ``.desktop``, ``.command`` or ``.plist`` shortcut is validated through the description kept
    beside it; a ``.lnk`` has none."""

    def saved(item: Path) -> dict[str, Any] | None:
        if not item.is_file():
            return None
        return {
            "bytes": base64.b64encode(item.read_bytes()).decode("ascii"),
            "mode": stat.S_IMODE(item.stat().st_mode),
        }

    return {"file": saved(path), "sidecar": saved(shortcut_sidecar(path))}


def _redirected_shortcut(path: Path) -> bool:
    return (
        shortcut_folder_redirected(path.parent)
        or path.is_symlink()
        or shortcut_sidecar(path).is_symlink()
    )


def _restore_snapshot(path: Path, snapshot: dict[str, Any] | str | None) -> None:
    if _redirected_shortcut(path):
        raise OSError(f"The shortcut destination changed at {path}.")
    if snapshot is None:
        remove_shortcut_file(path)
        return
    if isinstance(snapshot, str):  # a journal written before the description file was kept
        _restore_file(path, {"bytes": snapshot})
        return
    sidecar = shortcut_sidecar(path)
    for item, saved in ((path, snapshot.get("file")), (sidecar, snapshot.get("sidecar"))):
        if saved is None:
            item.unlink(missing_ok=True)
        else:
            _restore_file(item, saved)


def _restore_file(path: Path, saved: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(base64.b64decode(str(saved["bytes"])))
    mode = saved.get("mode")
    if isinstance(mode, int) and os.name != "nt":
        path.chmod(mode)


class ShortcutsCreate(Step):
    kind = "shortcuts.create"

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        specs = [ShortcutSpec.from_json(item) for item in self.params.get("shortcuts", [])]
        for spec in specs:
            path = ctx.env.guard(Path(spec.path))
            if _redirected_shortcut(path):
                raise OSError(f"a system entry occupies a setup destination: {path}")
            # A shortcut that somebody deleted leaves setup's own description file: Repair puts
            # the shortcut back.
            if path.exists():
                current = ctx.system.read_shortcut(path)
                if current is None or (current.target, current.arguments) != (
                    spec.target,
                    spec.arguments,
                ):
                    raise OSError(f"a system entry occupies a setup destination: {path}")
        record["previous"] = {spec.path: _shortcut_snapshot(Path(spec.path)) for spec in specs}
        created: list[str] = []
        for spec in specs:
            created += [f for f in missing_parents(Path(spec.path)) if f not in created]
        record["folders_created"] = created
        ctx.checkpoint()
        for spec in specs:
            if _redirected_shortcut(ctx.env.guard(Path(spec.path))):
                raise OSError(f"The shortcut destination changed at {spec.path}.")
            ctx.system.create_shortcut(spec)
            ctx.log.info(f"shortcut: {spec.path}")

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        for path, snapshot in dict(record.get("previous", {})).items():
            _restore_snapshot(Path(path), snapshot)
        remove_empty(sorted(record.get("folders_created", []), key=len, reverse=True))


class _SignIn(Step):
    """Recompute this user's one login command before trusting a manifest or journal."""

    removing = False

    def _verified_spec(self, ctx: Context) -> ShortcutSpec:
        from beatneat.installer.options import InstallOptions
        from beatneat.installer.planner import shortcut_specs

        (item,) = self.params["shortcuts"]
        spec = ShortcutSpec.from_json(item)
        ctx.env.guard(Path(spec.path))
        args = spec.arguments
        port = int(args[-1]) if args and args[-1].isascii() and args[-1].isdecimal() else 0
        if 1024 <= port <= 65535 and Path(ctx.manifest.root) == ctx.layout.root:
            options = InstallOptions(
                desktop=False,
                start_menu_shortcut=False,
                desktop_shortcut=False,
                server_port=port,
                show_icon_at_sign_in="tray" in args,
                start_server_at_sign_in="server" in args or "--start-server" in args,
            )
            for branded in (True, False):
                _, expected = shortcut_specs(
                    ctx.env, ctx.layout, ctx.system, options, branded=branded
                )
                if expected == spec:
                    return spec
        raise OSError("The sign-in command does not belong to this account and installation.")

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        spec = self._verified_spec(ctx)
        path = Path(spec.path)
        sidecar = shortcut_sidecar(path)
        before = (Image.read(path), Image.read(sidecar))
        if before[0]:
            if not self.removing and not self.params.get("repair"):
                raise OSError("Another entry already occupies the sign-in destination.")
            digest = self.params.get("digest", ctx.manifest.startup_digest)
            existing = ctx.system.read_shortcut(path)
            if (
                not existing
                or (existing.target, existing.arguments) != (spec.target, spec.arguments)
                or (digest and fingerprint(*before) != digest)
                or (not digest and existing.working_dir != spec.working_dir)
                or (before[1] and path.suffix == ".lnk")
            ):
                raise OSError("The sign-in entry changed. Review it before continuing.")
            if not self.removing:
                ctx.manifest.startup_digest = fingerprint(*before)
                return
        elif before[1] and (
            not self.params.get("repair")
            or path.suffix == ".lnk"
            or json.loads(before[1].data) != spec.to_json()
        ):
            raise OSError("Another description occupies the sign-in destination.")
        after: tuple[Image | None, Image | None] = (
            (None, None) if self.removing else prepared(ctx.system, spec, sandbox=ctx.env.sandbox)
        )
        record["before"] = [item.json() if item else None for item in before]
        record["after"] = [item.json() if item else None for item in after]
        record["folders_created"] = missing_parents(path)
        ctx.checkpoint()
        # Never publish a working entry without its description. Remove in reverse order.
        for i in (0, 1) if self.removing else (1, 0):
            publish((path, sidecar)[i], before[i], after[i])
        ctx.manifest.startup_digest = "" if self.removing else fingerprint(*after)

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        if "before" not in record and "previous" not in record:
            return
        path = Path(self._verified_spec(ctx).path)
        if "previous" in record:
            # Interrupted operations created before the two-image journal.
            if str(path) in record["previous"]:
                _restore_snapshot(path, record["previous"][str(path)])
        else:
            for i in (1, 0) if self.removing else (0, 1):
                target = (path, shortcut_sidecar(path))[i]
                original = Image.parse(record["before"][i])
                if Image.read(target) != original:
                    publish(target, Image.parse(record["after"][i]), original)
        remove_empty(sorted(record.get("folders_created", []), key=len, reverse=True))


class StartupCreate(_SignIn):
    kind = "startup.create"


class ShortcutsRemove(Step):
    kind = "shortcuts.remove"

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        specs = [ShortcutSpec.from_json(item) for item in self.params.get("shortcuts", [])]
        record["previous"] = {}
        for spec in specs:
            path = ctx.env.guard(Path(spec.path))
            if _redirected_shortcut(path):
                continue
            current = ctx.system.read_shortcut(path)
            if current is None:
                continue
            if (current.target, current.arguments) != (spec.target, spec.arguments):
                ctx.log.warn(f"left in place (it no longer starts this installation): {path}")
                continue
            record["previous"][spec.path] = _shortcut_snapshot(path)
            ctx.checkpoint()
            if _redirected_shortcut(path):
                raise OSError(f"The shortcut destination changed at {path}.")
            remove_shortcut_file(path)
            if path.parent.name in {"MP3 Cleaner", "BeatNeat"}:
                remove_empty([str(path.parent)])  # the Start Menu folder the setup made

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        for path, snapshot in dict(record.get("previous", {})).items():
            _restore_snapshot(Path(path), snapshot)


class StartupRemove(_SignIn):
    kind = "startup.remove"
    removing = True


class PathAdd(Step):
    kind = "path.add"

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        if not ctx.env.windows:
            ctx.env.fault("system:path")
            change_commands(ctx.env, ctx.layout.bin, True, record, ctx.checkpoint)
            return
        record["adding"] = True
        ctx.checkpoint()
        record["added"] = ctx.system.add_to_path(Path(str(self.params["directory"])))

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        if not ctx.env.windows:
            undo_commands(ctx.env, ctx.layout.bin, record)
            return
        if record.get("added"):
            ctx.system.remove_from_path(Path(str(self.params["directory"])))


class PathRemove(Step):
    kind = "path.remove"

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        if not ctx.env.windows:
            change_commands(ctx.env, ctx.layout.bin, False, record, ctx.checkpoint)
            return
        record["removed"] = ctx.system.remove_from_path(Path(str(self.params["directory"])))

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        if not ctx.env.windows:
            undo_commands(ctx.env, ctx.layout.bin, record)
            return
        if record.get("removed"):
            ctx.system.add_to_path(Path(str(self.params["directory"])))


class PosixConsoleAlias(Step):
    """Publish or retire the additional command without replacing a user's command."""

    kind = "path.beatneat"

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        user_bin = ctx.env.locations.user_bin
        if not ctx.env.windows and user_bin is not None:
            change_command(
                ctx.env.guard(user_bin / "beatneat"),
                ctx.layout.bin,
                bool(self.params["enabled"]),
                record,
                ctx.checkpoint,
            )

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        user_bin = ctx.env.locations.user_bin
        if not ctx.env.windows and user_bin is not None:
            undo_command(ctx.env.guard(user_bin / "beatneat"), ctx.layout.bin, record)


class McpRegister(Step):
    """Only in the journal of a setup before 0.8.67 that was interrupted: what it undoes. That
    setup knew only Claude Code, and the one entry whose name it recorded."""

    kind = "mcp.register"

    def _restore(self, ctx: Context, *, there: bool) -> None:
        name, command = str(self.params["name"]), [str(part) for part in self.params["command"]]
        apps = ctx.system.ai_apps()
        before = apps.entries("claude_code")
        for entries in before.values():
            entries.clear()
            if there:
                entries[name] = {"command": command[0], "args": command[1:]}
        change = apps.restore(
            "claude_code", before, wrote=command, written=dict.fromkeys(before, name)
        )
        by_hand = f"Connect it again in {LATER}."
        if not there:
            by_hand = APP["claude_code"].by_hand.format(entry=name)
        _undo_ai_app(ctx, "claude_code", change, by_hand)

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        raise StepFailed("An older setup planned this step.")

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        if record.get("adding") and not record.get("existed"):
            self._restore(ctx, there=False)


class McpUnregister(McpRegister):
    kind = "mcp.unregister"

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        if record.get("removed"):
            self._restore(ctx, there=True)


def _undo_ai_app(ctx: Context, key: str, change: Change, by_hand: str) -> None:
    """An undo that an app's settings file didn't let happen is reported with what to do."""

    if not change.ok:
        if change.conflict:
            raise StepFailed(change.message)
        raise StepFailed(f"{change.message} {by_hand}")
    if change.message:
        _warn_ai_app(ctx, key, change.message)


def _warn_ai_app(ctx: Context, key: str, message: str) -> None:
    ctx.notes.setdefault("ai_app_warnings", {})[key] = ctx.log.redact(message)
    ctx.log.warn(message)


class AiAppsMayApply(Step):
    """Store whether connected AI apps may apply changes (0.8.67)."""

    kind = "ai_apps.may_apply"

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        record["version_id"] = str(self.params["version_id"])
        choice = {key: self.params[key] for key in ("may_apply", "why")}
        app = AppVersion(ctx.env, ctx.layout, record["version_id"], ctx.log)
        try:
            # What was there is on record before it changes: setup can stop at any moment.
            record["previous"] = app.bridge("ai-apps", {}, timeout=300).get("previous")
            record["saving"] = True
            ctx.checkpoint()
            app.bridge("ai-apps", choice, timeout=300)
        except BridgeError as exc:
            raise StepFailed(f"the choice for connected AI apps could not be saved: {exc}") from exc

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        version_id = record.get("version_id")
        if not version_id or not record.get("saving"):
            return
        app = AppVersion(ctx.env, ctx.layout, str(version_id), ctx.log)
        if app.exists():
            app.bridge("ai-apps", {"restore": record.get("previous")}, timeout=300)


def _remember_ai_app(ctx: Context, record: dict[str, Any]) -> Remember:
    """Save only affected names, separately for each copy of the app's settings."""

    record["before"], record["written"] = {}, {}

    def remember(file: str, before: dict[str, dict[str, Any]], name: str | None) -> None:
        if record["before"].get(file) == before and record["written"].get(file) == name:
            return
        if before or name is not None:
            record["before"][file] = before
        elif file in record["before"]:
            # A retry found the change was no longer needed. Forget the earlier intent.
            del record["before"][file]
        else:
            return
        if name is None:
            record["written"].pop(file, None)
        else:
            record["written"][file] = name
        record["changing"] = bool(record["before"])
        ctx.checkpoint()

    return remember


class AiAppConnect(Step):
    """Connect one AI app. A failure is reported at the end and undoes nothing else."""

    kind = "ai_app.connect"

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        key = str(self.params["app"])
        apps = ctx.system.ai_apps()
        change = apps.connect(
            key,
            [str(part) for part in self.params["command"]],
            only_in=ctx.layout.root if self.params.get("this_installation") else None,
            remember=_remember_ai_app(ctx, record),
        )
        if not change.ok:
            _warn_ai_app(ctx, key, change.message)

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        if record.get("changing"):
            key, command = str(self.params["app"]), [str(part) for part in self.params["command"]]
            written = record.get("written")
            change = ctx.system.ai_apps().restore(
                key, record.get("before", {}), wrote=command, written=written
            )
            names = set((written or {}).values())
            by_hand = (
                APP[key].by_hand.format(entry=next(iter(names), ENTRY_NAME))
                if len(names) <= 1
                else f"Check BeatNeat's entries in {APP[key].name}."
            )
            _undo_ai_app(ctx, key, change, by_hand)


class AiAppDisconnect(Step):
    """Remove BeatNeat from one AI app: every entry of it, or those of this installation."""

    kind = "ai_app.disconnect"

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        key = str(self.params["app"])
        only_in = ctx.layout.root if self.params.get("this_installation") else None
        apps = ctx.system.ai_apps()
        change = apps.disconnect(key, only_in=only_in, remember=_remember_ai_app(ctx, record))
        if not change.ok:
            message = change.message
            if entry := next(iter(apps.names(key, only_in=only_in)), None):
                message += f" {still_lists(key)} " + APP[key].by_hand.format(entry=entry)
            _warn_ai_app(ctx, key, message)

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        if record.get("changing"):
            key = str(self.params["app"])
            change = ctx.system.ai_apps().restore(key, record.get("before", {}))
            _undo_ai_app(ctx, key, change, f"Connect it again in {LATER}.")


# The speech model -----------------------------------------------------------------------------


class SpeechModel(Step):
    """Fetch the Whisper model now, so the speech add-on's first use works offline."""

    kind = "speech.model"
    weight = 4

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        app = AppVersion(ctx.env, ctx.layout, str(self.params["version_id"]), ctx.log)
        model = str(self.params["model"])
        try:
            status = app.bridge("speech-check", {"model": model}, timeout=FIRST_START_SECONDS)
        except BridgeError as exc:
            raise StepFailed(f"the speech add-on does not load: {exc}") from exc
        if status.get("model_cached"):
            record["skipped"] = True
            return
        directory = status.get("cache_directory")
        if not isinstance(directory, str) or not Path(directory).is_absolute():
            raise StepFailed("This version cannot stage the speech model safely in setup.")
        cache = ctx.env.guard(Path(directory).resolve())
        stage = cache / (STAGE_PREFIX + uuid4().hex)
        record.update(speech_cache=str(cache), speech_stage=stage.name)
        ctx.checkpoint()
        cache.mkdir(parents=True, exist_ok=True)
        stage.mkdir()
        (stage / ".owner").write_text(stage.name, encoding="ascii")
        ctx.report(self.title, f"Preparing to download the {model} model", 0.0)
        last: tuple[int, int, float] | None = None

        def keep_running() -> bool:
            nonlocal last
            if ctx.control is not None and ctx.control.stop_requested():
                return False
            sample = read_progress(stage)
            if sample is not None and (
                last is None or (sample[0] > last[0] and sample[1] == last[1])
            ):
                done, total, elapsed = sample
                ctx.report(self.title, describe_progress(model, done, total, elapsed), done / total)
                last = sample
            return True

        try:
            prepared = app.bridge(
                "speech-download",
                {"model": model, "stage": str(stage)},
                timeout=7200,
                log_output=False,
                keep_running=keep_running,
                extra_env={"HF_XET_CACHE": str(stage / "xet")},
            )
            if not keep_running():
                raise StepFailed("Setup was stopped by request.")
            if not publish_model(
                cache, stage, str(prepared["repository"]), str(prepared["revision"])
            ):
                raise StepFailed("Another download occupied this speech model's cache path.")
        except (BridgeError, KeyError, OSError, ValueError) as exc:
            if ctx.control is not None and ctx.control.stop_requested():
                raise StepFailed("Setup was stopped by request.") from exc
            raise StepFailed(
                f"The {model} model could not be downloaded.",
                hint="The add-on downloads the model at its first use instead.",
            ) from exc
        finally:
            self.undo(ctx, record)

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        directory, stage_name = record.get("speech_cache"), record.get("speech_stage")
        if not isinstance(directory, str) or not isinstance(stage_name, str):
            return
        cache = ctx.env.guard(Path(directory))
        stage = checked_stage(cache, cache / stage_name)
        if not stage.is_dir():
            return
        owner = stage / ".owner"
        if (
            not owner.is_file()
            or owner.is_symlink()
            or owner.stat().st_size != len(stage.name)
            or owner.read_text(encoding="ascii") != stage.name
        ):
            raise StepFailed("The speech staging directory changed. Its contents were left alone.")
        remove_tree(ctx, stage, within=cache)


# The manifest ---------------------------------------------------------------------------------


class ManifestWrite(Step):
    kind = "manifest.write"

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        path = ctx.layout.manifest_path
        record["before"] = path.read_text(encoding="utf-8") if path.is_file() else None
        ctx.checkpoint()
        installed = dict(ctx.notes.get("tools_installed", {}))
        for name, status in dict(ctx.notes.get("tools", {})).items():
            tool_path = getattr(status, "path", None)
            if not tool_path:
                continue
            tool = ctx.manifest.tools.get(name) or ToolRecord(name)
            tool.path = str(tool_path)
            tool.version = getattr(status, "version", None)
            if name in installed:
                tool.installed_by_setup = bool(installed[name])
            ctx.manifest.tools[name] = tool
        ctx.manifest.history.append(
            {
                "operation": str(self.params.get("operation", "")),
                "at": utc_iso(),
                "version": ctx.manifest.active,
                "log": str(ctx.log.path or ""),
            }
        )
        ctx.layout.write_manifest(ctx.manifest)

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        if "before" not in record:
            return
        before = record["before"]
        path = ctx.layout.manifest_path
        if before is None:
            path.unlink(missing_ok=True)
        else:
            atomic_write_text(path, str(before))


# Running programs -----------------------------------------------------------------------------


def read_connection(ctx: Context) -> dict[str, Any] | None:
    path = ctx.env.locations.token_directory / SERVER_CONNECTION_FILE
    verify_file_location(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def health(url: str, timeout: float = 3.0) -> dict[str, Any] | None:
    """``GET url/health`` on the loopback address (no token needed); None when nothing answers."""

    if not url.startswith(("http://127.0.0.1:", "http://localhost:", "http://[::1]:")):
        return None
    try:
        with open_server(f"{url}/health", timeout=timeout) as response:
            data = json.loads(response.read(65536))
    except (OSError, ValueError, HTTPException):
        return None
    return data if isinstance(data, dict) else None


class ServerDrain(Step):
    """Drain the running automation server (its runs pause and resume later), then let it exit."""

    kind = "server.drain"
    weight = 2

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        connection = read_connection(ctx)
        url = str(connection.get("url", "")) if connection else ""
        if not url or health(url) is None:
            record["was_running"] = False
            return
        record["was_running"] = True
        record["url"] = url
        record["port"] = connection.get("port") if connection else None
        ctx.notes["server_was_running"] = record["port"]
        ctx.checkpoint()
        app = AppVersion(ctx.env, ctx.layout, str(self.params["version_id"]), ctx.log)
        ctx.report(self.title, "pausing the server's runs; they resume after the update", 0.0)
        result = app.cli(
            "automation",
            "drain",
            "--stop-runs",
            "--wait",
            str(int(self.params.get("wait", 3600))),
            "--reason",
            f"BeatNeat setup: {self.params.get('operation', 'update')}",
            "--url",
            url,
            timeout=float(self.params.get("wait", 3600)) + 120,
        )
        if not result.ok or health(url, 2.0) is not None:
            raise StepFailed(
                f"the background server did not stop: {result.summary()}",
                hint="Stop it yourself (beatneat automation drain) and run the setup again.",
            )

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        if record.get("was_running"):
            start_server(ctx, int(record.get("port") or 8765))


def start_server(ctx: Context, port: int) -> None:
    """Start the automation server through the launcher (the active version) and wait."""

    launcher = ctx.layout.bin / "launcher.py"
    process = ctx.env.spawn([ctx.env.python, launcher, "server", "--port", str(port)])
    process.wait(timeout=60)
    url = f"http://127.0.0.1:{port}"
    for _ in range(120):
        if health(url, 2.0) is not None:
            ctx.log.info(f"background server started on port {port}")
            return
        ctx.env.sleep(1.0)
    raise StepFailed(f"the background server did not start again on port {port}")


def _running_programs(ctx: Context) -> list[ProcessInfo]:
    try:
        processes = ctx.system.processes_under([ctx.layout.versions])
    except ProcessCheckError as exc:
        raise StepFailed(str(exc)) from exc
    return [p for p in processes if p.pid != os.getpid()]


class RepairCheck(Step):
    """Check before validation and again just before changing the active environment."""

    kind = "repair.check"

    @staticmethod
    def ensure_ready(ctx: Context) -> None:
        names = sorted({program_label(p.command_line) for p in _running_programs(ctx)})
        if not names:
            return
        actions = {
            "server": "Stop it",
            "status icon": "Choose Close this icon or Close status",
            "AI helper (MCP)": "Close the AI app using it",
            "command": "Wait for it to finish",
        }
        raise StepFailed(
            " ".join(
                f"BeatNeat's {name} is running. {actions.get(name, 'Close it')}, then repair again."
                for name in names
            )
        )

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        self.ensure_ready(ctx)


class DesktopClose(Step):
    """Ask running BeatNeat windows to close; refuse while any program still runs."""

    kind = "desktop.close"

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        running = _running_programs(ctx)
        record["asked"] = []
        if not running:
            return
        servers = [p for p in running if "automation" in p.command_line]
        windows = [p for p in running if p not in servers]
        try:
            for process in windows:
                if ctx.system.request_close(process.pid):
                    record["asked"].append(process.pid)
        except ProcessCheckError as exc:
            raise StepFailed(str(exc)) from exc
        remaining = running
        for _ in range(max(1, int(self.params.get("wait", 60)) // 2)):
            remaining = _running_programs(ctx)
            if not remaining:
                return
            ctx.env.sleep(2.0)
        names = sorted({program_label(p.command_line) for p in remaining})
        raise StepFailed(
            "BeatNeat is still running: " + ", ".join(names),
            hint="Close the listed programs or wait for them to finish, then try setup again.",
        )


# Uninstall: reversible moves ------------------------------------------------------------------


class FolderHold(Step):
    """Move a folder aside by renaming it (instant and reversible); the commit removes it."""

    kind = "folder.hold"

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        source = Path(str(self.params["source"]))
        hold = Path(str(self.params["hold"]))
        ctx.env.guard(source)
        ctx.env.guard(hold)
        if not source.exists():
            record["absent"] = True
            return
        if self.params.get("program"):
            if source != ctx.layout.root or not ctx.layout.is_install_root():
                raise StepFailed(f"Setup cannot verify the program folder at {source}.")
            tree = check_program_files(source)
            ctx.notes["program_identity"] = program_tree_identity(tree)
        record["moving"] = True
        ctx.checkpoint()
        hold.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.rename(source, hold)
        except OSError as exc:
            raise StepFailed(
                f"{source} could not be moved aside ({exc.strerror or exc})",
                hint="A program may still use it: close BeatNeat and try again.",
            ) from exc
        record["moved"] = True

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        source = Path(str(self.params["source"]))
        hold = Path(str(self.params["hold"]))
        if record.get("moving") and hold.exists() and not source.exists():
            source.parent.mkdir(parents=True, exist_ok=True)
            os.rename(hold, source)


class ValidateWindowsCommand(Step):
    """Check the new name without opening the database or starting a server."""

    kind = "validate.windows-command"

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        from beatneat.installer.validation import ValidationPlan, Validator

        result = Validator(ctx, ValidationPlan.from_json(self.params)).windows_command()
        if result.status != "pass":
            raise StepFailed(result.detail)


class Validate(Step):
    """The validation checklist; a failed required check fails (and rolls back) the operation."""

    kind = "validate"
    weight = 4

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        from beatneat.installer.validation import ValidationPlan, failed, run_validation

        plan = ValidationPlan.from_json(self.params)
        for name, status in dict(ctx.notes.get("tools", {})).items():
            path = getattr(status, "path", None)
            if path:
                plan.tools[name] = str(path)
        results = run_validation(ctx, plan)
        ctx.notes["validation"] = results
        record["results"] = [result.to_json() for result in results]
        problems = failed(results)
        if problems:
            raise StepFailed(
                "validation failed: " + ", ".join(result.title for result in problems),
                hint=problems[0].hint,
            )


__all__ = [
    "BOOTSTRAP_CODE",
    "PTH_NAME",
    "AiAppConnect",
    "AiAppDisconnect",
    "AiAppsMayApply",
    "CredentialsStore",
    "DatabaseBackup",
    "DatabaseMigrate",
    "DatabaseRestore",
    "DesktopClose",
    "FolderHold",
    "LaunchersWrite",
    "LayoutCreate",
    "ManifestWrite",
    "PathAdd",
    "PathRemove",
    "PointerSwitch",
    "PosixConsoleAlias",
    "RepairCheck",
    "ServerDrain",
    "SettingsApply",
    "ShortcutsCreate",
    "ShortcutsRemove",
    "SourceStage",
    "SpeechModel",
    "StartupCreate",
    "StartupRemove",
    "ToolArchive",
    "ToolInstall",
    "ToolUpgrade",
    "Validate",
    "ValidateStaged",
    "ValidateWindowsCommand",
    "VenvCreate",
    "VenvResync",
    "health",
    "launcher_files",
    "read_connection",
    "remove_tree",
    "restore_database",
    "start_server",
]
