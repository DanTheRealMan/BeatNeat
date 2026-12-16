"""The external programs BeatNeat starts, and how the installer finds or installs them.

Inventory (``grep`` of ``src`` for ``subprocess``, ``shutil.which`` and the ``*_executable``
settings, 0.8.36):

* **Chromaprint ``fpcalc``** (setting ``fingerprint_executable``, default ``fpcalc``):
  fingerprints, so identification through AcoustID and the duplicate comparison.
* **ffmpeg** (setting ``ffmpeg_executable``, default ``ffmpeg``) and **ffprobe** beside it:
  the duplicates' audio-quality analysis, lossless repairs, WAV and SHN to FLAC, MP2 to MP3,
  APE playback, the manifest's decoded-audio checksums, the error-tolerant fingerprint decode,
  the content and stereo signals.
* Python itself (the SMB probe, the recovery walk and the worker processes start this same
  interpreter) and the Qt runtime: PySide6's wheels carry the Microsoft C++ runtime DLLs
  (``msvcp140.dll``, ``vcruntime140.dll``), so no Visual C++ redistributable is needed.
* The speech add-on's Whisper model (a download of faster-whisper at first use; see
  :data:`SPEECH_MODELS`). The MusicBrainz mirror is an advanced setup the installer only
  points at (``docs/providers.md``) and records the URL of.

A tool's **real path** is recorded, never a link: winget puts ``fpcalc`` and ``ffmpeg`` on
``PATH`` as symbolic links in ``WinGet\\Links``, and starting a program through a link leaks
Windows kernel memory (``filesystem/executables.py``). Off Windows the path is kept as found (a
Homebrew link follows ``brew upgrade``).
"""

from __future__ import annotations

import os
import re
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from beatneat.installer.environment import InstallerEnvironment


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    title: str
    purpose: str
    executable: str
    setting: str
    version_pattern: str
    packages: Mapping[str, str]
    companions: tuple[str, ...] = ()
    version_args: tuple[str, ...] = ("-version",)
    minimum_version: tuple[int, int, int] | None = None


FPCALC: Final = ToolSpec(
    name="fpcalc",
    title="Chromaprint fpcalc",
    purpose="Computes audio fingerprints: identification through AcoustID and duplicate checks.",
    executable="fpcalc",
    minimum_version=(1, 6, 2),
    setting="fingerprint_executable",
    version_pattern=r"fpcalc version\s+(\S+)",
    packages={
        "winget": "AcoustID.Chromaprint",
        "apt": "libchromaprint-tools",
        "dnf": "chromaprint-tools",
        "pacman": "chromaprint",
        "brew": "chromaprint",
    },
)
FFMPEG: Final = ToolSpec(
    name="ffmpeg",
    title="ffmpeg (with ffprobe)",
    purpose=(
        "Audio-quality analysis of duplicates, lossless repairs and conversions (WAV/SHN to "
        "FLAC, MP2 to MP3), APE playback and the error-tolerant fingerprint decode."
    ),
    executable="ffmpeg",
    setting="ffmpeg_executable",
    version_pattern=r"ffmpeg version\s+(\S+)",
    packages={
        "winget": "Gyan.FFmpeg",
        "apt": "ffmpeg",
        "dnf": "ffmpeg-free",
        "pacman": "ffmpeg",
        "brew": "ffmpeg",
    },
    companions=("ffprobe",),
)
TOOLS: Final = (FPCALC, FFMPEG)
TOOLS_BY_NAME: Final = {tool.name: tool for tool in TOOLS}

# faster-whisper models (the size of model.bin and its files, as published on Hugging Face).
SPEECH_MODELS: Final[Mapping[str, str]] = {
    "large-v3": "about 3.1 GB",
    "medium": "about 1.5 GB",
    "small": "about 0.5 GB",
    "base": "about 0.15 GB",
}
APP_SIZE: Final = "about 900 MB"


@dataclass(frozen=True, slots=True)
class ToolStatus:
    """A tool's state on this computer."""

    name: str
    found: bool
    path: str | None = None
    version: str | None = None
    via_link: str | None = None
    problem: str | None = None
    companions: Mapping[str, str | None] = field(default_factory=dict)

    @property
    def usable(self) -> bool:
        return self.found and self.problem is None and all(self.companions.values())


def executable_name(name: str, platform: str) -> str:
    return f"{name}.exe" if platform == "win32" and not name.lower().endswith(".exe") else name


def resolve_real_path(
    path: str,
    *,
    platform: str,
    realpath: Callable[[str], str] = os.path.realpath,
    is_file: Callable[[str], bool] = os.path.isfile,
) -> str:
    """The real file behind ``path`` on Windows (links and junctions followed), else ``path``.

    The rules of ``filesystem.executables.real_executable`` (a mapped drive is never turned
    into its share; a missing target keeps ``path``), without its process-wide cache.
    """

    if platform != "win32":
        return path
    try:
        target = realpath(path)
    except (OSError, ValueError):
        return path
    if target.startswith("\\\\?\\") and not target.startswith("\\\\?\\UNC\\"):
        target = target[4:]
    if os.path.normcase(target) == os.path.normcase(path):
        return path
    if target.startswith(("\\\\", "//")) and not path.startswith(("\\\\", "//")):
        return path
    return target if is_file(target) else path


def is_winget_link(path: str, env: InstallerEnvironment) -> bool:
    links = env.locations.winget_links
    if links is None:
        return False
    return os.path.normcase(str(Path(path).parent)) == os.path.normcase(str(links))


def search_winget_packages(spec: ToolSpec, env: InstallerEnvironment) -> str | None:
    """The tool inside winget's package folder (where the ``Links`` entry points)."""

    packages = env.locations.winget_packages
    package = spec.packages.get("winget")
    if packages is None or package is None or not packages.is_dir():
        return None
    exe = executable_name(spec.executable, env.platform)
    for folder in sorted(packages.glob(f"{package}_*")):
        for candidate in sorted(folder.rglob(exe)):
            if candidate.is_file():
                return str(candidate)
    return None


def probe_version(
    path: str, spec: ToolSpec, env: InstallerEnvironment
) -> tuple[str | None, str | None]:
    """``(version, problem)`` from running the tool at ``path`` with ``-version``."""

    result = env.run([path, *spec.version_args], timeout=30)
    text = f"{result.stdout}\n{result.stderr}"
    match = re.search(spec.version_pattern, text)
    if result.ok and match:
        return match.group(1), None
    if match:
        return match.group(1), None
    return (
        None,
        f"{Path(path).name} did not answer {' '.join(spec.version_args)}: {result.summary()}",
    )


def find_tool(
    spec: ToolSpec,
    env: InstallerEnvironment,
    *,
    explicit: str | None = None,
    realpath: Callable[[str], str] = os.path.realpath,
    is_file: Callable[[str], bool] = os.path.isfile,
) -> ToolStatus:
    """Find ``spec`` (a path the user gave, then PATH, then winget's package folder), resolve
    its real path and run it once to read its version."""

    exe = executable_name(spec.executable, env.platform)
    found: str | None = None
    if explicit:
        candidate = Path(explicit)
        if candidate.is_dir():
            candidate = candidate / exe
        found = str(candidate) if is_file(str(candidate)) else None
        if found is None:
            return ToolStatus(spec.name, False, problem=f"{explicit} is not {exe}")
    else:
        search = (
            env.tool_search_path
            if env.tool_search_path is not None
            else env.base_environ.get("PATH", os.environ.get("PATH", ""))
        )
        found = shutil.which(exe, path=search)
        if found is None and env.windows:
            found = search_winget_packages(spec, env)
    if found is None:
        return ToolStatus(spec.name, False)
    real = resolve_real_path(found, platform=env.platform, realpath=realpath, is_file=is_file)
    via_link = found if os.path.normcase(real) != os.path.normcase(found) else None
    if env.windows and is_winget_link(real, env):
        # The link could not be followed: look in winget's package folder instead.
        packaged = search_winget_packages(spec, env)
        if packaged is None:
            return ToolStatus(
                spec.name,
                True,
                path=None,
                via_link=found,
                problem="found only as a winget link, whose target could not be resolved",
            )
        via_link, real = found, packaged
    version, problem = probe_version(real, spec, env)
    if problem is None and spec.minimum_version is not None:
        match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:\+[0-9A-Za-z.-]+)?", version or "")
        if match is None or tuple(map(int, match.groups())) < spec.minimum_version:
            minimum = ".".join(map(str, spec.minimum_version))
            problem = f"Version {minimum} or newer is needed (found {version or 'unknown'})."
    companions: dict[str, str | None] = {}
    for companion in spec.companions:
        beside = Path(real).with_name(executable_name(companion, env.platform))
        companions[companion] = str(beside) if is_file(str(beside)) else None
    if problem is None and not all(companions.values()):
        missing = ", ".join(name for name, path in companions.items() if path is None)
        problem = f"{missing} is not beside {Path(real).name}"
    return ToolStatus(
        spec.name,
        True,
        path=real,
        version=version,
        via_link=via_link,
        problem=problem,
        companions=companions,
    )


__all__ = [
    "APP_SIZE",
    "FFMPEG",
    "FPCALC",
    "SPEECH_MODELS",
    "TOOLS",
    "TOOLS_BY_NAME",
    "ToolSpec",
    "ToolStatus",
    "executable_name",
    "find_tool",
    "is_winget_link",
    "probe_version",
    "resolve_real_path",
    "search_winget_packages",
]
