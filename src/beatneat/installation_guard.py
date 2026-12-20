"""Keep a running process bound to the Python code present at launch."""

from __future__ import annotations

import atexit
import base64
import hashlib
import os
import re
import stat
import subprocess  # nosec B404 - local Git plumbing, used only for editable installations
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from functools import lru_cache
from importlib.abc import MetaPathFinder
from importlib.machinery import ModuleSpec, PathFinder, SourceFileLoader, SourcelessFileLoader
from importlib.metadata import Distribution, PackageNotFoundError, distribution
from pathlib import Path
from threading import Event, Lock, Thread
from types import CodeType, ModuleType
from typing import Any, Final

from beatneat.installation_stamp import (
    STAMP_NAME,
    InstallationStamp,
    content_stamp,
    file_list_stamp,
    read_installation_stamp,
)
from beatneat.installation_stamp import write_installation_stamp as write_installation_stamp

INSTALLATION_CHANGED_MESSAGE: Final = (
    "BeatNeat changed on disk. Restart BeatNeat before starting new work."
)

_VERSION_LINE = re.compile(rb"""(?m)^__version__\s*=\s*["']([^"']+)["']\s*$""")
_SOURCE_CHECK_SECONDS: Final = 5.0


class InstallationChangedError(RuntimeError):
    """The process can finish with its original code, but cannot start new work."""

    code = "installation_changed"

    def __init__(self) -> None:
        super().__init__(INSTALLATION_CHANGED_MESSAGE)


@dataclass(frozen=True, slots=True)
class _FileStamp:
    device: int
    inode: int
    size: int
    modified: int
    changed: int

    @classmethod
    def from_stat(cls, result: os.stat_result) -> _FileStamp:
        if not stat.S_ISREG(result.st_mode):
            raise OSError("An installed code file is not a regular file.")
        return cls(
            result.st_dev, result.st_ino, result.st_size, result.st_mtime_ns, result.st_ctime_ns
        )

    def same_open_file(self, other: _FileStamp) -> bool:
        # Windows can report different creation times through a path and an open handle.
        return (self.device, self.inode, self.size, self.modified) == (
            other.device,
            other.inode,
            other.size,
            other.modified,
        )


@dataclass(frozen=True, slots=True)
class _WorkerInstallation:
    root: Path | None
    initializer: _FileStamp | None
    publication: _FileStamp | None
    stamp: InstallationStamp | None
    executable: Path | None
    executable_stamp: _FileStamp | None
    files: dict[Path, _FileStamp] | None = None


def _walk_error(error: OSError) -> None:
    raise error


def _source_stamps(root: Path) -> dict[Path, _FileStamp]:
    return {
        path: _FileStamp.from_stat(path.lstat())
        for folder, _, filenames in root.walk(on_error=_walk_error)
        for name in filenames
        if name.endswith(".py")
        for path in (folder / name,)
    }


def _stamp_of(path: Path) -> _FileStamp:
    return _FileStamp.from_stat(path.lstat())


def _publication_stamp(root: Path) -> _FileStamp | None:
    try:
        return _stamp_of(root / STAMP_NAME)
    except FileNotFoundError:
        return None


def _file_list_identity(root: Path, files: dict[Path, _FileStamp]) -> str:
    return file_list_stamp(
        {
            path.relative_to(root).as_posix(): (stamp.size, stamp.modified)
            for path, stamp in files.items()
        }
    )


def _read_source(
    path: Path, *, observed_stamp: _FileStamp | None = None
) -> tuple[_FileStamp, bytes]:
    # The capture loop already has an observed path stamp and will sweep the
    # tree again before it publishes a manifest. A lazy import checks its own path.
    expected = observed_stamp or _FileStamp.from_stat(path.lstat())
    with path.open("rb") as source:
        opened = _FileStamp.from_stat(os.fstat(source.fileno()))
        if not expected.same_open_file(opened):
            raise OSError("An installed code file changed while it opened.")
        data = source.read(opened.size + 1)
        if len(data) != opened.size or _FileStamp.from_stat(os.fstat(source.fileno())) != opened:
            raise OSError("An installed code file changed while it was read.")
    if observed_stamp is None and _FileStamp.from_stat(path.lstat()) != expected:
        raise OSError("An installed code file changed before its read completed.")
    return expected, data


def _wheel_records(dist: Distribution, root: Path) -> dict[Path, str]:
    records: dict[Path, str] = {}
    for entry in dist.files or ():
        location = dist.locate_file(entry)
        if not isinstance(location, Path):
            continue
        path = Path(os.path.abspath(location))
        if path.suffix != ".py" or not path.is_relative_to(root):
            continue
        digest = entry.hash
        records[path] = digest.value if digest is not None and digest.mode == "sha256" else ""
    return records


def _git_blobs(root: Path) -> dict[Path, bytes]:
    # Git does not update the index for ls-tree. Strip repository redirects and
    # replacement objects so verification refers to this checkout's own HEAD.
    environment = {
        key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")
    }
    result = subprocess.run(  # nosec B603 B607 - fixed local Git command, no shell
        ["git", "--no-replace-objects", "-C", str(root), "ls-tree", "-rz", "HEAD", "--", "."],
        env=environment,
        capture_output=True,
        check=True,
        timeout=5,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    blobs: dict[Path, bytes] = {}
    for entry in result.stdout.split(b"\0"):
        if not entry:
            continue
        metadata, name = entry.split(b"\t", maxsplit=1)
        mode, _, identity = metadata.split(b" ")
        path = root / os.fsdecode(name)
        if path.suffix == ".py":
            if mode not in {b"100644", b"100755"}:
                raise ValueError("Installed Python source is not a Git blob.")
            blobs[path] = identity
    return blobs


def _git_blob_matches(data: bytes, expected: bytes) -> bool:
    # Git for Windows commonly materializes LF source as CRLF.
    algorithm = "sha1" if len(expected) == 40 else "sha256"
    for body in (data, data.replace(b"\r\n", b"\n")):
        blob = f"blob {len(body)}\0".encode() + body
        if hashlib.new(algorithm, blob, usedforsecurity=False).hexdigest().encode() == expected:
            return True
    return False


class InstallationGuard:
    """The installation generation a running process may use.

    Startup reads the small publication and the version entrypoint. The watcher
    caches the per-file metadata off the calling thread. Normal imports reuse
    Python's bytecode cache and verify the generation before loading a module.
    """

    def __init__(self, launch: _WorkerInstallation) -> None:
        self.root = launch.root
        self._package_name = "" if launch.root is None else launch.root.name
        self._package_prefix = f"{self._package_name}."
        self._launch = launch
        self._files = launch.files
        self._changed = Event()
        self._check_lock = Lock()
        self._last_check = time.monotonic()

    @classmethod
    def capture(
        cls, root: Path | None, *, version: str, executable: Path | None = None
    ) -> InstallationGuard:
        """Read the launch identity without walking the package."""
        root = None if root is None else Path(os.path.abspath(root))
        entry = None if executable is None else executable.absolute()
        try:
            entry_stamp = None if entry is None else _FileStamp.from_stat(entry.stat())
            if root is None:
                return cls(_WorkerInstallation(None, None, None, None, entry, entry_stamp))

            initializer = root / "__init__.py"
            initializer_stamp = _stamp_of(initializer)
            publication = _publication_stamp(root)
            published = read_installation_stamp(root) if publication is not None else None
            if publication is None:
                _, version_source = _read_source(initializer, observed_stamp=initializer_stamp)
                match = _VERSION_LINE.search(version_source)
                if match is None or match[1] != version.encode("utf-8"):
                    raise InstallationChangedError()
            elif published is None or published.version != version:
                raise InstallationChangedError()
            if (
                _publication_stamp(root) != publication
                or _stamp_of(initializer) != initializer_stamp
            ):
                raise InstallationChangedError()
            return cls(
                _WorkerInstallation(
                    root, initializer_stamp, publication, published, entry, entry_stamp
                )
            )
        except (OSError, ValueError) as exc:
            raise InstallationChangedError() from exc

    def _refuse(self) -> InstallationChangedError:
        self._changed.set()
        return InstallationChangedError()

    def worker_snapshot(self) -> _WorkerInstallation:
        return replace(self._launch, files=self._files)

    @classmethod
    def from_parent(cls, snapshot: _WorkerInstallation) -> InstallationGuard:
        guard = cls(snapshot)
        guard.check_entrypoint(force=True)
        return guard

    @property
    def changed(self) -> bool:
        return self._changed.is_set()

    def check_entrypoint(self, *, force: bool = False) -> None:
        """Refuse a changed publication with at most one routine check per second."""
        if self.changed:
            raise InstallationChangedError()
        now = time.monotonic()
        if not force and now - self._last_check < 1.0:
            return
        with self._check_lock:
            if self.changed:
                raise InstallationChangedError()
            if not force and now - self._last_check < 1.0:
                return
            try:
                launch = self._launch
                if self.root is not None and (
                    _stamp_of(self.root / "__init__.py") != launch.initializer
                    or _publication_stamp(self.root) != launch.publication
                ):
                    raise self._refuse()
                if launch.executable is not None and (
                    _FileStamp.from_stat(launch.executable.stat()) != launch.executable_stamp
                ):
                    raise self._refuse()
            except OSError as exc:
                raise self._refuse() from exc
            self._last_check = now

    def check(self, *, force: bool = True) -> None:
        """Check the whole file list, on the watcher or an explicit proof boundary."""
        self.check_entrypoint(force=force)
        root = self.root
        if root is None:
            return
        try:
            files = _source_stamps(root)
            if self._files is None:
                published = self._launch.stamp
                if (
                    published is not None
                    and _file_list_identity(root, files) != published.source_stamp
                ):
                    raise self._refuse()
                self._files = files
            elif files != self._files:
                raise self._refuse()
            self.check_entrypoint(force=force)
        except OSError as exc:
            raise self._refuse() from exc

    def check_source_stat(self, path: Path, observed: _FileStamp) -> None:
        """Reject a newly resolved module whose source metadata changed."""
        files = self._files
        if files is not None and observed != files.get(path):
            raise self._refuse()

    def finish_import(self, path: Path) -> None:
        """Keep a path replacement during the ordinary loader from executing."""
        self.check_entrypoint()
        if self._files is not None:
            try:
                self.check_source_stat(path, _stamp_of(path))
            except OSError as exc:
                raise self._refuse() from exc

    def check_published(self, *, version: str) -> None:
        """Reject a stable but partial install before clearing an upgrade wait."""
        self.check()
        root = self.root
        if root is None:
            # Frozen applications import from an archive in the captured executable.
            return
        files = self._files
        if files is None:
            raise self._refuse()
        try:
            try:
                dist = distribution("beatneat")
            except PackageNotFoundError:
                dist = None
            if dist is not None and dist.version != version:
                raise self._refuse()
            wheel = {} if dist is None else _wheel_records(dist, root)
            published = self._launch.stamp
            if wheel:
                self._verify_wheel(files, wheel)
            elif published is not None and published.source_digest is not None:
                if published.version != version or self._source_digest(root, files) != (
                    published.source_digest
                ):
                    raise self._refuse()
            elif dist is not None:
                self._verify_editable(root, files)
            else:
                raise self._refuse()
            self.check()
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise self._refuse() from exc

    def _verify_wheel(self, files: dict[Path, _FileStamp], wheel: dict[Path, str]) -> None:
        if wheel.keys() != files.keys():
            raise self._refuse()
        for path, expected in wheel.items():
            _, data = _read_source(path, observed_stamp=files[path])
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            if digest != expected:
                raise self._refuse()

    def _verify_editable(self, root: Path, files: dict[Path, _FileStamp]) -> None:
        blobs = _git_blobs(root)
        if blobs.keys() != files.keys():
            raise self._refuse()
        for path, expected in blobs.items():
            _, data = _read_source(path, observed_stamp=files[path])
            if not _git_blob_matches(data, expected):
                raise self._refuse()
        if _git_blobs(root) != blobs:
            raise self._refuse()

    @staticmethod
    def _source_digest(root: Path, files: dict[Path, _FileStamp]) -> str:
        digests: dict[str, str] = {}
        for path, expected in files.items():
            _, data = _read_source(path, observed_stamp=expected)
            digests[path.relative_to(root).as_posix()] = hashlib.sha256(data).hexdigest()
        return content_stamp(digests)

    def _protects_name(self, fullname: str) -> bool:
        return self.root is not None and (
            fullname == self._package_name or fullname.startswith(self._package_prefix)
        )

    def wait_for_change(self, stopping: Event, *, interval: float = 1.0) -> bool:
        """Check the publication and source metadata on a worker."""
        try:
            self.check(force=False)
            # A legacy or development install may have no publisher. It keeps
            # the fallback observation in memory rather than writing a stamp
            # that could be mistaken for installer provenance.
            next_tree_check = time.monotonic() + _SOURCE_CHECK_SECONDS
            while not stopping.wait(interval):
                if time.monotonic() >= next_tree_check:
                    self.check(force=False)
                    next_tree_check = time.monotonic() + _SOURCE_CHECK_SECONDS
                else:
                    self.check_entrypoint()
        except InstallationChangedError:
            return True
        return False


_active: InstallationGuard | None = None


def current_installation() -> InstallationGuard | None:
    return _active


def check_current_installation() -> None:
    if _active is not None:
        _active.check_entrypoint(force=True)


def check_published_installation() -> None:
    if _active is not None:
        from beatneat import __version__

        _active.check_published(version=__version__)


def check_installation_admission() -> None:
    """Refuse work without scanning the package on the UI or request thread."""
    if _active is not None:
        _active.check_entrypoint()


def installation_changed() -> bool:
    """The watcher's sticky invalidation result, with no filesystem access."""
    return _active is not None and _active.changed


def worker_installation() -> _WorkerInstallation | None:
    """Send the parent's immutable expectations to process-pool children."""
    return None if _active is None else _active.worker_snapshot()


def initialize_package_worker(snapshot: _WorkerInstallation | None, below_normal: bool) -> None:
    """Fence the spawned process before it imports the workload or unpickles work."""
    if snapshot is not None:
        guard = InstallationGuard.from_parent(snapshot)
        protection = ExitStack()
        protection.enter_context(installed_code_protected(guard))
        atexit.register(protection.close)
    from beatneat.application.parallel_work import _start_worker

    _start_worker(below_normal)


@contextmanager
def monitor_installation(
    *, scan: bool = False, on_change: Callable[[], None] | None = None
) -> Iterator[None]:
    """Scan from a worker or listen for its invalidation during a transport's lifetime."""
    guard = current_installation()
    if guard is None:
        yield
        return

    stopped = Event()

    def monitor() -> None:
        if scan:
            guard.wait_for_change(stopped)
        else:
            while not guard.changed and not stopped.wait(0.1):
                pass
        if guard.changed and not stopped.is_set() and on_change is not None:
            on_change()

    worker = Thread(target=monitor, name="mp3-cleaner-installation-watch", daemon=True)
    worker.start()
    try:
        yield
    finally:
        stopped.set()
        worker.join(timeout=1)


@contextmanager
def installed_code_protected(guard: InstallationGuard) -> Iterator[None]:
    """Protect normal and direct file imports, including Alembic's revision loader.

    The stock loader verifies and uses its usual bytecode cache. The wrapper
    checks our generation and source path before it passes control to that loader.
    """
    global _active

    previous = _active
    original = SourceFileLoader.get_code
    original_path_stats = SourceFileLoader.path_stats
    original_sourceless = SourcelessFileLoader.get_code
    root_prefix = None if guard.root is None else os.path.normcase(str(guard.root)) + os.sep

    def protected_path(raw_path: str, fullname: str) -> Path | None:
        # The finder, loader and metadata hook share this classification. A
        # relative origin is made absolute before caching so a changed cwd
        # cannot reuse its old decision. File metadata is checked separately.
        path = raw_path if os.path.isabs(raw_path) else os.path.abspath(raw_path)
        return classify_absolute(path, fullname)

    @lru_cache(maxsize=2048)
    def classify_absolute(path: str, fullname: str) -> Path | None:
        if root_prefix is None:
            return None
        normalized = os.path.normpath(path)
        if os.path.normcase(normalized).startswith(root_prefix):
            return Path(normalized)
        if guard._protects_name(fullname):
            raise guard._refuse()
        return None

    class ProtectedPackageFinder(MetaPathFinder):
        def find_spec(
            self,
            fullname: str,
            path: Sequence[str] | None = None,
            target: ModuleType | None = None,
        ) -> ModuleSpec | None:
            if not guard._protects_name(fullname):
                return None
            guard.check_entrypoint()
            spec = PathFinder.find_spec(fullname, path, target)
            if spec is None:
                # Do not try another finder for a name in this package.
                raise ModuleNotFoundError(f"No module named {fullname!r}", name=fullname)
            if spec.origin is not None:
                protected_path(spec.origin, fullname)
                if not isinstance(spec.loader, (SourceFileLoader, SourcelessFileLoader)):
                    raise guard._refuse()
            else:
                for directory in spec.submodule_search_locations or []:
                    protected_path(directory, fullname)
            return spec

    def get_code(loader: SourceFileLoader, fullname: str) -> CodeType | None:
        path = protected_path(loader.path, fullname)
        if path is None:
            return original(loader, fullname)
        guard.check_entrypoint()
        try:
            return original(loader, fullname)
        finally:
            guard.finish_import(path)

    def path_stats(loader: SourceFileLoader, path: str) -> Mapping[str, Any]:
        location = protected_path(path, loader.name)
        if location is None:
            return original_path_stats(loader, path)
        try:
            info = location.lstat()
            guard.check_source_stat(location, _FileStamp.from_stat(info))
        except OSError as exc:
            raise guard._refuse() from exc
        return {"mtime": info.st_mtime, "size": info.st_size}

    def get_sourceless_code(loader: SourcelessFileLoader, fullname: str) -> CodeType | None:
        if protected_path(loader.path, fullname) is not None:
            raise guard._refuse()
        return original_sourceless(loader, fullname)

    finder = ProtectedPackageFinder()
    _active = guard
    if guard.root is not None:
        sys.meta_path.insert(0, finder)
        SourceFileLoader.get_code = get_code  # type: ignore[method-assign,assignment]
        SourceFileLoader.path_stats = path_stats  # type: ignore[method-assign,assignment]
        SourcelessFileLoader.get_code = get_sourceless_code  # type: ignore[method-assign,assignment]
    try:
        yield
    finally:
        if guard.root is not None:
            sys.meta_path.remove(finder)
            SourceFileLoader.get_code = original  # type: ignore[method-assign]
            SourceFileLoader.path_stats = original_path_stats  # type: ignore[method-assign]
            SourcelessFileLoader.get_code = original_sourceless  # type: ignore[method-assign]
        _active = previous
