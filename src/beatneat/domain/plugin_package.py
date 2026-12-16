"""The rules a plugin package must follow, and its signed file list (plugins that propose).

A package is one ``.mp3cplugin`` file, a zip holding:

* ``plugin.toml``, the manifest;
* ``plugin.wasm``, the one WebAssembly component (never precompiled native code);
* the component's reviewed source and its documents (``src/``, ``README.md``, ``LICENSE.txt``,
  ``CHANGELOG.md``, an optional ``icon.png``);
* ``FILES``, every other file's SHA-256, size and path, one per line, sorted by path;
* ``signature.json``, the author's key id and Ed25519 signature over the exact bytes of ``FILES``.

:func:`check_entries` applies the package rules to the zip's directory before anything is read:
the file count, the sizes and compression ratio, the allowed kinds of file, and names that are
safe on Windows, macOS and Linux (no absolute paths, ``..``, links, drive letters or alternate
data streams, reserved Windows names, names that differ only in case or Unicode normalization).
Every folder on the way to a file has one spelling too: ``Src/a.py`` and ``src/b.py`` would be
one folder on Windows and macOS and two on Linux, so a package naming both is refused.
Everything here is pure.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final

PACKAGE_SUFFIX: Final = ".mp3cplugin"
MANIFEST_NAME: Final = "plugin.toml"
COMPONENT_NAME: Final = "plugin.wasm"
FILES_NAME: Final = "FILES"
SIGNATURE_NAME: Final = "signature.json"
REQUIRED_NAMES: Final = frozenset({MANIFEST_NAME, COMPONENT_NAME, FILES_NAME, SIGNATURE_NAME})
# The files ``FILES`` does not list (it lists every other file).
UNLISTED_NAMES: Final = frozenset({FILES_NAME, SIGNATURE_NAME})

MAX_FILES: Final = 2_000
# The unpacked size and the package's own size. A Python component carries CPython: measured
# with componentize-py 0.25.1, the smallest is 18.4 MB (6.2 MB compressed), so the unpacked cap
# leaves room for its own modules while the package itself stays at most 20 MB.
MAX_UNPACKED_BYTES: Final = 40 * 1024 * 1024
MAX_PACKAGE_BYTES: Final = 20 * 1024 * 1024
MAX_ICON_BYTES: Final = 64 * 1024
MAX_COMPRESSION_RATIO: Final = 100
# Small files may compress well by nature; the ratio is checked from this size on (the unpacked
# total and the reader's bounded reads cap the rest).
_RATIO_CHECKED_FROM: Final = 64 * 1024
MAX_PATH_LENGTH: Final = 200
MAX_COMPONENT_LENGTH: Final = 80
MAX_DEPTH: Final = 8
# Stored and deflated only.
ALLOWED_METHODS: Final = frozenset({0, 8})
# The kinds of file a package may hold: the component, its reviewed source (Python and Rust,
# the WIT world) and its documents.
ALLOWED_SUFFIXES: Final = frozenset(
    {".py", ".rs", ".wit", ".toml", ".lock", ".json", ".md", ".txt", ".png", ".wasm"}
)
_RESERVED_WINDOWS: Final = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{number}" for number in range(1, 10)}
    | {f"lpt{number}" for number in range(1, 10)}
)
_SHA256: Final = re.compile(r"^[0-9a-f]{64}$")


class PluginPackageError(ValueError):
    """A package this version refuses, in plain words."""


@dataclass(frozen=True, slots=True)
class PackageEntry:
    """One entry of a package's zip directory, as the reader saw it."""

    name: str
    size: int
    compressed_size: int
    is_directory: bool = False
    is_link: bool = False
    encrypted: bool = False
    method: int = 8


@dataclass(frozen=True, slots=True)
class FileRecord:
    """One line of ``FILES``: a file's path, size and SHA-256."""

    path: str
    size: int
    sha256: str

    def line(self) -> str:
        return f"{self.sha256} {self.size} {self.path}"


def check_name(name: str) -> str:
    """A safe package path (POSIX separators), or :class:`PluginPackageError`."""

    if not name or len(name) > MAX_PATH_LENGTH:
        raise PluginPackageError("A file name in the package is empty or too long.")
    if unicodedata.normalize("NFC", name) != name:
        raise PluginPackageError("A file name in the package is not in Unicode normal form C.")
    if any(unicodedata.category(character) in {"Cc", "Cf", "Cs", "Co"} for character in name):
        raise PluginPackageError("A file name in the package holds control characters.")
    if "\\" in name or ":" in name or name.startswith("/"):
        raise PluginPackageError(
            "A file name in the package is absolute, names a drive or a data stream, or uses "
            "backslashes."
        )
    parts = name.split("/")
    if len(parts) > MAX_DEPTH:
        raise PluginPackageError("The package's folders are nested too deeply.")
    for part in parts:
        if part in ("", ".", ".."):
            raise PluginPackageError("A file name in the package leaves its folder.")
        if len(part) > MAX_COMPONENT_LENGTH:
            raise PluginPackageError("A file name in the package is too long.")
        if part.endswith((".", " ")) or part.startswith(" "):
            raise PluginPackageError("A file name in the package ends with a dot or a space.")
        if part.split(".", 1)[0].casefold() in _RESERVED_WINDOWS:
            raise PluginPackageError("A file name in the package is reserved by Windows.")
        if any(character in '<>"|?*' for character in part):
            raise PluginPackageError("A file name in the package holds characters Windows refuses.")
    return name


def _suffix_allowed(name: str) -> bool:
    if name in UNLISTED_NAMES:
        return True
    base = name.rsplit("/", 1)[-1]
    if "." not in base:
        return False
    return "." + base.rsplit(".", 1)[1].casefold() in ALLOWED_SUFFIXES


def check_entries(entries: Sequence[PackageEntry]) -> tuple[PackageEntry, ...]:
    """The package's file entries (folders left out) after every package rule, or the first
    rule it breaks as :class:`PluginPackageError`."""

    files = [entry for entry in entries if not entry.is_directory]
    if len(entries) > MAX_FILES * 2 or len(files) > MAX_FILES:
        raise PluginPackageError("The package holds more than 2,000 files.")
    seen: dict[str, str] = {}
    total = 0
    components = 0
    for entry in entries:
        if entry.is_link:
            raise PluginPackageError("The package holds a link; links are never followed.")
        if entry.encrypted:
            raise PluginPackageError("The package holds an encrypted file.")
        name = entry.name.removesuffix("/") if entry.is_directory else entry.name
        check_name(name)
        if entry.is_directory:
            continue
        if entry.method not in ALLOWED_METHODS:
            raise PluginPackageError("The package uses a compression this version does not read.")
        if entry.size < 0 or entry.compressed_size < 0:
            raise PluginPackageError("The package's directory is damaged.")
        if not _suffix_allowed(name):
            raise PluginPackageError(
                "The package holds a kind of file plugins may not contain (only the component, "
                "its source and its documents)."
            )
        folded = name.casefold()
        if folded in seen:
            raise PluginPackageError("Two file names in the package differ only in case.")
        seen[folded] = name
        if name.endswith(".wasm"):
            components += 1
            if name != COMPONENT_NAME:
                raise PluginPackageError("The one component is plugin.wasm at the package's top.")
        if name == "icon.png" and entry.size > MAX_ICON_BYTES:
            raise PluginPackageError("The icon is larger than 64 KB.")
        if (
            entry.size > _RATIO_CHECKED_FROM
            and entry.compressed_size * MAX_COMPRESSION_RATIO < entry.size
        ):
            raise PluginPackageError("A file in the package is compressed suspiciously well.")
        total += entry.size
        if total > MAX_UNPACKED_BYTES:
            raise PluginPackageError("The package unpacks to more than 40 MB.")
    check_spellings(
        entry.name.removesuffix("/") if entry.is_directory else entry.name for entry in entries
    )
    if components != 1:
        raise PluginPackageError("A package holds exactly one component, plugin.wasm.")
    missing = sorted(REQUIRED_NAMES - set(seen.values()))
    if missing:
        raise PluginPackageError(f"The package lacks {', '.join(missing)}.")
    return tuple(files)


def check_spellings(names: Iterable[str]) -> None:
    """Every path, and every folder on the way to it, has one spelling: two names that are the
    same ignoring case (and Unicode normalization) but spelled differently are refused, whole
    paths and their folders alike."""

    spellings: dict[str, str] = {}
    for name in names:
        parts = name.split("/")
        for depth in range(1, len(parts) + 1):
            prefix = "/".join(parts[:depth])
            folded = unicodedata.normalize("NFC", prefix).casefold()
            known = spellings.setdefault(folded, prefix)
            if known != prefix:
                raise PluginPackageError(
                    "Two names in the package are spelled differently but are the same on "
                    "Windows and macOS (a folder or a file differs only in case)."
                )


def render_files(records: Iterable[FileRecord]) -> str:
    """``FILES`` for ``records``: one line per file, sorted by path, ending in a newline."""

    ordered = sorted(records, key=lambda record: record.path)
    return "".join(f"{record.line()}\n" for record in ordered)


def parse_files(text: str) -> tuple[FileRecord, ...]:
    """The records of ``FILES``, checked: sorted, unique, well formed, LF line endings."""

    if not text.endswith("\n") or "\r" in text:
        raise PluginPackageError("FILES has one line per file, each ending in a line feed.")
    records: list[FileRecord] = []
    for line in text[:-1].split("\n"):
        parts = line.split(" ", 2)
        if len(parts) != 3 or _SHA256.fullmatch(parts[0]) is None or not parts[1].isdigit():
            raise PluginPackageError("A line of FILES is not a SHA-256, a size and a path.")
        size = int(parts[1])
        if str(size) != parts[1]:
            raise PluginPackageError("A line of FILES is not a SHA-256, a size and a path.")
        records.append(FileRecord(check_name(parts[2]), size, parts[0]))
    paths = [record.path for record in records]
    if paths != sorted(paths) or len(set(paths)) != len(paths):
        raise PluginPackageError("FILES is not sorted by path, or names a file twice.")
    return tuple(records)


def check_listing(records: Sequence[FileRecord], entries: Sequence[PackageEntry]) -> None:
    """``FILES`` names exactly the package's other files, with their sizes."""

    listed = {record.path: record.size for record in records}
    present = {entry.name: entry.size for entry in entries if entry.name not in UNLISTED_NAMES}
    if set(listed) != set(present):
        raise PluginPackageError("FILES does not list exactly the files in the package.")
    if any(listed[name] != size for name, size in present.items()):
        raise PluginPackageError("A file's size differs from the size FILES records.")


__all__ = [
    "ALLOWED_SUFFIXES",
    "COMPONENT_NAME",
    "FILES_NAME",
    "MANIFEST_NAME",
    "MAX_FILES",
    "MAX_PACKAGE_BYTES",
    "MAX_UNPACKED_BYTES",
    "PACKAGE_SUFFIX",
    "SIGNATURE_NAME",
    "FileRecord",
    "PackageEntry",
    "PluginPackageError",
    "check_entries",
    "check_listing",
    "check_name",
    "check_spellings",
    "parse_files",
    "render_files",
]
