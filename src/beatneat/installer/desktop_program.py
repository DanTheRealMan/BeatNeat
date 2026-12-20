"""Run the guided installer's archive step for a locally confirmed Windows tool.

Only the desktop's existing data directory is involved. A fresh private folder
holds the work until verification and the version probe both succeed. Save or
Finish records the returned path through the ordinary settings form.
"""

from __future__ import annotations

import errno
import hashlib
import os
import platform
import stat
import sys
import tarfile
import zipfile
from collections.abc import Collection, Iterator, Sequence
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from beatneat.application.filesystem_safety import discard_created_file, open_denying_changes
from beatneat.application.recovery_limit import recovery_volume_kind
from beatneat.file_locations import DataFolderStartupError, _verify_open
from beatneat.filesystem.no_replace import move_posix
from beatneat.installer.environment import (
    CommandResult,
    InstallerEnvironment,
    Locations,
    run_command,
)
from beatneat.installer.program_archive import (
    BinaryProof,
    fetch_program_archive,
    stage_program_binaries,
)
from beatneat.installer.programs import ProgramArchive, program_archive
from beatneat.installer.progress import InstallControl
from beatneat.installer.tools import TOOLS_BY_NAME, executable_name, find_tool
from beatneat.installer.transaction import StepFailed

type ProgramName = Literal["fpcalc", "ffmpeg"]
_PLATFORM = sys.platform
_CHANGED = "The program files changed during the check. Try again."
_UNSAFE = "BeatNeat needs a local data folder without links to get this program."


class ProgramDownloadError(RuntimeError):
    """A short message for the desktop, without paths or raw process output."""


class ProgramDownloadCancelled(ProgramDownloadError):
    """Cancellation was accepted before publication."""


def available_program(name: ProgramName) -> ProgramArchive | None:
    if _PLATFORM != "win32" or name not in TOOLS_BY_NAME:
        return None
    return program_archive(name, _PLATFORM, platform.machine())


def prepare_download() -> InstallControl:
    control = InstallControl()
    control.prepare([("Download", 8), ("Verify and unpack", 1), ("Try the program", 1)])
    return control


def _check(control: InstallControl) -> None:
    if control.stop_requested():
        raise ProgramDownloadCancelled("Download cancelled.")


def _folder(path: Path, expected: os.stat_result | None = None) -> os.stat_result:
    if not path.is_absolute() or ".." in path.parts or str(path).startswith(("\\", "//")):
        raise ProgramDownloadError(_UNSAFE)
    volume = recovery_volume_kind(path)
    if volume == "network" or (os.name == "nt" and volume != "local"):
        raise ProgramDownloadError(_UNSAFE)
    for parent in (*reversed(path.parents), path):
        current = parent.lstat()
        if not stat.S_ISDIR(current.st_mode) or (
            getattr(current, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ProgramDownloadError(_UNSAFE)
    if not current.st_ino or (expected is not None and not os.path.samestat(expected, current)):
        raise ProgramDownloadError(_CHANGED)
    return current


@contextmanager
def _held(
    path: Path, proof: BinaryProof, control: InstallControl, created: os.stat_result | None
) -> Iterator[None]:
    """Bind the checked bytes to a Windows handle until extraction or the probe finishes."""
    before = path.lstat()
    size, expected = proof
    if (
        not stat.S_ISREG(before.st_mode)
        or before.st_nlink != 1
        or before.st_size != size
        or getattr(before, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or (created is not None and not os.path.samestat(before, created))
    ):
        raise ProgramDownloadError(_CHANGED)
    with os.fdopen(open_denying_changes(path), "rb") as stream:
        _verify_open(stream.fileno(), path)
        if not os.path.samestat(before, os.fstat(stream.fileno())):
            raise ProgramDownloadError(_CHANGED)
        remaining = size
        digest = hashlib.sha256()
        while remaining:
            _check(control)
            part = stream.read(min(remaining, 1024 * 1024))
            if not part:
                raise ProgramDownloadError(_CHANGED)
            digest.update(part)
            remaining -= len(part)
        if stream.read(1) or digest.hexdigest() != expected:
            raise ProgramDownloadError(_CHANGED)
        yield
        if not os.path.samestat(before, path.lstat()):
            raise ProgramDownloadError(_CHANGED)


def _environment(
    data: Path, stage: Path, identity: os.stat_result, names: list[str], control: InstallControl
) -> InstallerEnvironment:
    """No lookup on PATH, package manager, inherited provider settings or terminal."""

    def run(argv: Sequence[str], **kwargs: Any) -> CommandResult:
        # The installer's finder resolves paths. Reject any change before its
        # version check, while the verified program handles are still held.
        if not argv or argv[0] != str(stage / names[0]):
            raise ProgramDownloadError(_CHANGED)
        _folder(stage, identity)
        _contents(stage, names)
        _check(control)
        kwargs["cwd"] = stage
        return run_command(argv, keep_running=lambda: not control.stop_requested(), **kwargs)

    return InstallerEnvironment(
        _PLATFORM,
        Locations(_PLATFORM, data, stage, data, data, (data,)),
        Path(sys.executable),
        base_environ={"SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\Windows")},
        runner=run,
    )


def _contents(folder: Path, names: Collection[str]) -> None:
    # In particular, never run a program alongside an unexpected DLL.
    expected = set(names)
    for path in folder.iterdir():
        if path.name not in expected:
            raise ProgramDownloadError(_CHANGED)
        expected.remove(path.name)
    if expected:
        raise ProgramDownloadError(_CHANGED)


@contextmanager
def _verified(
    folder: Path,
    proofs: dict[str, BinaryProof],
    control: InstallControl,
    created: dict[Path, os.stat_result] | None = None,
) -> Iterator[None]:
    with ExitStack() as held:
        for binary, proof in proofs.items():
            path = folder / binary
            identity = created[path] if created is not None else None
            held.enter_context(_held(path, proof, control, identity))
        _contents(folder, proofs)
        yield


def _get(
    name: ProgramName,
    pin: ProgramArchive,
    data: Path,
    stage: Path,
    identity: os.stat_result,
    created: dict[Path, os.stat_result],
    control: InstallControl,
) -> dict[str, BinaryProof]:
    spec = TOOLS_BY_NAME[name]
    names = [executable_name(binary, _PLATFORM) for binary in (spec.executable, *spec.companions)]
    env = _environment(data, stage, identity, names, control)
    archive = stage / "verified-download"
    if not control.begin(0):
        _check(control)

    def progress(count: int) -> None:
        control.partial(count / pin.size, f"{count / 1024**2:.1f} of {pin.size / 1024**2:.1f} MiB")
        _check(control)

    with control.download():
        fetch_program_archive(
            pin,
            archive,
            env,
            progress,
            cancelled=control.stop_requested,
            created=created.__setitem__,
        )
    control.complete_step()
    if not control.begin(1):
        _check(control)
    _folder(stage, identity)
    with _held(archive, (pin.size, pin.sha256), control, created[archive]):
        proofs = stage_program_binaries(
            archive, stage, names, cancelled=control.stop_requested, created=created.__setitem__
        )
    if not discard_created_file(archive, created[archive]):
        raise ProgramDownloadError(_CHANGED)
    del created[archive]
    control.complete_step()
    if not control.begin(2):
        _check(control)
    _folder(stage, identity)
    with _verified(stage, proofs, control, created):
        _check(control)
        program = stage / names[0]
        result = find_tool(spec, env, explicit=str(program))
        _check(control)
        if not result.usable or result.path != str(program):
            raise ProgramDownloadError("The verified program did not pass its version check.")
    control.complete_step()
    return proofs


def _clean(stage: Path, identity: os.stat_result, files: dict[Path, os.stat_result]) -> None:
    """Forget only files this request created. Never recursively delete a folder."""
    with suppress(OSError, ProgramDownloadError):
        _folder(stage, identity)
        for path, created in files.items():
            with suppress(OSError):
                discard_created_file(stage / path.name, created)
        stage.rmdir()


def _install(name: ProgramName, pin: ProgramArchive, data: Path, control: InstallControl) -> Path:
    _folder(data)
    programs = data / "programs"
    made_parent = False
    try:
        programs.mkdir(mode=0o700)
        made_parent = True
    except FileExistsError:
        pass
    parent = _folder(programs)
    try:
        stage = programs / f".getting-{uuid4().hex}"
        stage.mkdir(mode=0o700)
        identity = _folder(stage)
        files: dict[Path, os.stat_result] = {}
        try:
            proofs = _get(name, pin, data, stage, identity, files, control)
            final = programs / f"{name}-{pin.sha256[:16]}"
            _folder(programs, parent)
            _folder(stage, identity)
            _contents(stage, proofs)
            result = final / executable_name(TOOLS_BY_NAME[name].executable, _PLATFORM)
            if os.path.lexists(final):
                # A repeated request may reuse exactly the same verified bytes.
                _folder(final)
                with _verified(final, proofs, control):
                    if not control.begin_commit():
                        _check(control)
                    return result
            if not control.begin_commit():
                _check(control)
            if os.name == "nt":
                os.rename(stage, final)  # Windows refuses an existing destination.
            else:
                move_posix(stage, final, sys.platform)
            # The probe's handles had to close for the directory move. Check both
            # identity and bytes again before giving the path to Settings.
            try:
                _folder(final, identity)
                published = {final / path.name: info for path, info in files.items()}
                with _verified(final, proofs, control, published):
                    return result
            except BaseException:
                _clean(final, identity, files)
                raise
        finally:
            _clean(stage, identity, files)
    finally:
        if made_parent:
            with suppress(OSError, ProgramDownloadError):
                _folder(programs, parent)
                programs.rmdir()


def install_program(
    name: ProgramName, approved: ProgramArchive, data_dir: Path, control: InstallControl
) -> Path:
    """Accept only the built-in archive just described to this person on this computer."""
    pin = available_program(name)
    if pin is None or approved != pin:
        raise ProgramDownloadError("The reviewed download is no longer available.")
    _check(control)
    try:
        return _install(name, pin, data_dir, control)
    except (
        OSError,
        DataFolderStartupError,
        StepFailed,
        tarfile.TarError,
        zipfile.BadZipFile,
    ) as exc:
        _check(control)
        if any(isinstance(e, OSError) and e.errno == errno.ENOSPC for e in (exc, exc.__cause__)):
            raise ProgramDownloadError(
                "There is not enough free space. Make room and try again."
            ) from exc
        raise ProgramDownloadError(
            "BeatNeat could not download or verify this program. "
            "Check your connection and free space, or choose a copy you already have."
        ) from exc
