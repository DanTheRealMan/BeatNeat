"""The install root on disk: the pointer, the manifest and the version folders.

The **pointer** (``current.txt``) is what runs: the launchers read its first line, the active
version folder, and start that folder's own interpreter. Switching versions is one atomic file
replacement (``os.replace``), never an NTFS junction or a symbolic link and never a folder
rename, so a version's environment never moves (a uv environment is not relocatable). The second
line names the previous version, kept for ``rollback`` until the next successful update.

The **manifest** (``install.json``) records what the installer did: the options, each tool's
recorded path and whether the installer installed it, the shortcuts, the sign-in start, the MCP
registration, the credentials' keyring references (never a secret), the database backups and the
history of operations.
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import asdict, dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Any, Final

from beatneat.filesystem.no_replace import move_posix
from beatneat.installer import MANIFEST_SCHEMA, PRODUCT
from beatneat.installer.launcher import source_package

# 0.8.59: the prefix of the Mood models' staging folder in a version's environment (removed
# when a download stops; never the verified model folder).
MOOD_STAGING_PREFIX: Final = ".mood-setup-"
VERSION_ID_PATTERN: Final = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._-]{0,95}$")
ROOT_MARKER: Final = ".mp3-cleaner-install-root"
_VERSION_PATTERN: Final = re.compile(r'^__version__\s*=\s*"([^"]+)"', re.MULTILINE)
_PYPROJECT_VERSION: Final = re.compile(r'^version\s*=\s*"([^"]+)"', re.MULTILINE)


class LayoutError(RuntimeError):
    """The install root, its pointer or its manifest is not what the installer wrote."""


def default_guided_root(preferred: Path) -> Path:
    """Find a managed install at either default root, including one awaiting repair."""
    candidates = [preferred, preferred.with_name("mp3-cleaner")]
    if preferred.name == "beatneat-app":
        candidates.append(preferred.with_name("BeatNeat"))
    for root in candidates:
        if root.is_symlink() or root.is_junction():
            continue
        layout = InstallLayout(root)
        if layout.marker.is_file() or layout.manifest_path.is_file():
            return root
    return preferred


def move_without_replace(staged: Path, destination: Path) -> None:
    """Publish a setup file or directory only while its destination is vacant."""
    if sys.platform == "win32":
        staged.rename(destination)
    else:
        _move_posix(staged, destination, sys.platform)


def _move_posix(staged: Path, destination: Path, platform: str) -> None:
    if platform not in {"linux", "darwin"}:
        raise ValueError("Setup cannot publish this path safely on this platform.")
    move_posix(staged, destination, platform)


def atomic_write_text(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` so a reader sees the old or the new content, never a mix."""

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def valid_version_id(value: str) -> bool:
    return bool(VERSION_ID_PATTERN.fullmatch(value)) and ".." not in value


def new_version_id(version: str, stamp: str) -> str:
    candidate = f"{version}-{stamp}"
    if not valid_version_id(candidate):
        raise LayoutError(f"not a usable version folder name: {candidate!r}")
    return candidate


def read_source_version(source: Path) -> str:
    """The version a source tree would install (``__version__``, checked against pyproject)."""

    init = source_package(source / "src") / "__init__.py"
    pyproject = source / "pyproject.toml"
    if not init.is_file() or not pyproject.is_file() or not (source / "uv.lock").is_file():
        raise LayoutError(
            f"{source} is not a BeatNeat source tree (pyproject.toml, uv.lock and "
            "src/beatneat are needed)"
        )
    match = _VERSION_PATTERN.search(init.read_text(encoding="utf-8"))
    project = _PYPROJECT_VERSION.search(pyproject.read_text(encoding="utf-8"))
    if match is None or project is None:
        raise LayoutError(f"{source} does not state its version")
    if match.group(1) != project.group(1):
        raise LayoutError(
            f"{source} states two versions ({match.group(1)} and {project.group(1)} in "
            "pyproject.toml)"
        )
    return match.group(1)


def version_key(version: str) -> tuple[int, ...]:
    """A sortable form of ``x.y.z`` (other text sorts first)."""

    parts: list[int] = []
    for part in version.split("."):
        digits = re.match(r"\d+", part)
        parts.append(int(digits.group(0)) if digits else -1)
    return tuple(parts)


@dataclass(frozen=True, slots=True)
class Pointer:
    active: str
    previous: str | None = None

    def render(self) -> str:
        # Earlier Windows commands read the first line with SET /P, which can read
        # past a bare LF. The shell launchers on other systems need LF alone.
        return f"{self.active}{os.linesep}previous={self.previous or ''}{os.linesep}"

    @classmethod
    def parse(cls, text: str) -> Pointer:
        lines = [line.strip() for line in text.splitlines()]
        if not lines or not valid_version_id(lines[0]):
            raise LayoutError("current.txt does not name a version folder")
        previous: str | None = None
        for line in lines[1:]:
            if line.startswith("previous="):
                value = line.removeprefix("previous=").strip()
                if value and not valid_version_id(value):
                    raise LayoutError("current.txt names an invalid previous version")
                previous = value or None
        return cls(lines[0], previous)


@dataclass(slots=True)
class ToolRecord:
    name: str
    path: str | None = None
    version: str | None = None
    installed_by_setup: bool = False
    manager: str | None = None
    package: str | None = None
    choice: str = "skip"


@dataclass(slots=True)
class VersionRecord:
    id: str
    version: str
    installed_at: str
    source: dict[str, str] = field(default_factory=dict)
    extras: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Manifest:
    root: str
    python: str
    uv: str | None = None
    active: str | None = None
    previous: str | None = None
    versions: dict[str, VersionRecord] = field(default_factory=dict)
    options: dict[str, Any] = field(default_factory=dict)
    tools: dict[str, ToolRecord] = field(default_factory=dict)
    shortcuts: list[dict[str, Any]] = field(default_factory=list)
    startup: dict[str, Any] | None = None
    startup_digest: str = ""
    path_entry: str | None = None
    # Claude Code's registration by a setup before 0.8.67. The apps' own files say it now.
    mcp: dict[str, Any] | None = None
    data_dir: str = ""
    recovery_folder: str | None = None
    credentials: list[str] = field(default_factory=list)
    database_backups: list[dict[str, Any]] = field(default_factory=list)
    history: list[dict[str, Any]] = field(default_factory=list)
    schema: int = MANIFEST_SCHEMA
    product: str = PRODUCT

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Manifest:
        if data.get("product") != PRODUCT:
            raise LayoutError("install.json is not a BeatNeat manifest")
        schema = int(data.get("schema", 0))
        if schema > MANIFEST_SCHEMA:
            raise LayoutError(
                f"install.json was written by a newer installer (schema {schema}); use it"
            )
        versions = {
            key: VersionRecord(**value) for key, value in dict(data.get("versions", {})).items()
        }
        tools = {key: ToolRecord(**value) for key, value in dict(data.get("tools", {})).items()}
        known = {f for f in cls.__dataclass_fields__ if f not in {"versions", "tools"}}
        rest = {key: value for key, value in data.items() if key in known}
        return cls(**rest, versions=versions, tools=tools)

    def copy(self) -> Manifest:
        return Manifest.from_json(json.loads(json.dumps(self.to_json())))


class InstallLayout:
    """The folders and files under one install root."""

    def __init__(self, root: Path) -> None:
        self.root = root

    @property
    def pointer_path(self) -> Path:
        return self.root / "current.txt"

    @property
    def manifest_path(self) -> Path:
        return self.root / "install.json"

    @property
    def marker(self) -> Path:
        return self.root / ROOT_MARKER

    @property
    def versions(self) -> Path:
        return self.root / "versions"

    @property
    def bin(self) -> Path:
        return self.root / "bin"

    @property
    def logs(self) -> Path:
        return self.root / "logs"

    @property
    def backups(self) -> Path:
        return self.root / "backups"

    @property
    def journal_dir(self) -> Path:
        return self.root / "journal"

    @property
    def journal_dirs(self) -> list[Path]:
        """Setup can also keep its journal outside a root being removed."""
        return [self.journal_dir, self.root.parent / ".mp3-cleaner-setup-journal"]

    @property
    def staging(self) -> Path:
        return self.root / "staging"

    @property
    def model_downloads(self) -> Path:
        # Fresh-install rollback removes the install root. Keep the verified transfer prefix
        # beside it, on the same volume, and bind it to the exact normalized install location.
        location = Path(os.path.abspath(self.root))
        key = sha256(os.fsencode(os.path.normcase(location))).hexdigest()[:24]
        return location.parent / f".mp3-cleaner-downloads-{key}"

    def version_dir(self, version_id: str) -> Path:
        if not valid_version_id(version_id):
            raise LayoutError(f"invalid version folder name: {version_id!r}")
        return self.versions / version_id

    def venv(self, version_id: str) -> Path:
        return self.version_dir(version_id) / ".venv"

    def venv_python(self, version_id: str, platform: str, *, windowed: bool = False) -> Path:
        venv = self.venv(version_id)
        if platform == "win32":
            return venv / "Scripts" / ("pythonw.exe" if windowed else "python.exe")
        return venv / "bin" / "python"

    def site_packages(self, version_id: str, platform: str) -> Path | None:
        venv = self.venv(version_id)
        if platform == "win32":
            folder = venv / "Lib" / "site-packages"
            return folder if folder.is_dir() else None
        for candidate in sorted((venv / "lib").glob("python3*/site-packages")):
            return candidate
        return None

    def is_install_root(self) -> bool:
        return self.marker.is_file()

    def require_empty_root(self) -> None:
        """Never mark another program's directory as ours, even with an explicit path."""
        if (
            self.root.is_symlink()
            or self.root.is_junction()
            or (self.root.exists() and (not self.root.is_dir() or any(self.root.iterdir())))
        ):
            raise LayoutError("Choose an empty program folder for guided setup.")

    def read_pointer(self) -> Pointer | None:
        if not self.pointer_path.is_file():
            return None
        return Pointer.parse(self.pointer_path.read_text(encoding="utf-8"))

    def write_pointer(self, pointer: Pointer) -> None:
        atomic_write_text(self.pointer_path, pointer.render())

    def read_manifest(self) -> Manifest | None:
        if not self.manifest_path.is_file():
            return None
        try:
            data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise LayoutError(f"install.json cannot be read: {exc}") from exc
        if not isinstance(data, dict):
            raise LayoutError("install.json is not an object")
        return Manifest.from_json(data)

    def write_manifest(self, manifest: Manifest) -> None:
        atomic_write_text(
            self.manifest_path, json.dumps(manifest.to_json(), indent=2, sort_keys=True) + "\n"
        )

    def installed_versions(self) -> list[str]:
        if not self.versions.is_dir():
            return []
        return sorted(
            entry.name
            for entry in self.versions.iterdir()
            if entry.is_dir() and valid_version_id(entry.name)
        )


__all__ = [
    "MOOD_STAGING_PREFIX",
    "ROOT_MARKER",
    "InstallLayout",
    "LayoutError",
    "Manifest",
    "Pointer",
    "ToolRecord",
    "VersionRecord",
    "atomic_write_text",
    "new_version_id",
    "read_source_version",
    "valid_version_id",
    "version_key",
]
