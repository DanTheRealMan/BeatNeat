"""Publish a lightweight identity after installation or editable source sync."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Final, TypeGuard
from uuid import uuid4

STAMP_NAME: Final = "_installation_stamp.json"
STAMP_SCHEMA: Final = "mp3-cleaner-installation-v1"
_STAMP_LIMIT: Final = 4096


@dataclass(frozen=True, slots=True)
class InstallationStamp:
    version: str
    commit: str | None
    source_stamp: str
    generation: str
    source_digest: str | None


def file_list_stamp(files: dict[str, tuple[int, int]]) -> str:
    """Hash the relative Python paths and their size and modification time."""
    manifest = json.dumps(sorted(files.items()), ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(manifest.encode("ascii")).hexdigest()


def content_stamp(files: dict[str, str]) -> str:
    """Hash the list of source files and their exact SHA-256 digests."""
    manifest = json.dumps(sorted(files.items()), ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(manifest.encode("ascii")).hexdigest()


def _walk_error(error: OSError) -> None:
    raise error


def _source_files(root: Path) -> dict[str, tuple[int, int]]:
    files: dict[str, tuple[int, int]] = {}
    for folder, _, names in root.walk(on_error=_walk_error):
        for name in names:
            if not name.endswith(".py"):
                continue
            path = folder / name
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise OSError(f"Installed Python code is not a regular file: {name}")
            files[path.relative_to(root).as_posix()] = (info.st_size, info.st_mtime_ns)
    return files


def write_installation_stamp(root: Path, *, version: str, commit: str | None = None) -> Path:
    """Atomically publish a new package generation after install or sync succeeds."""
    if not (root / "__init__.py").is_file() or not version:
        raise ValueError("The installation stamp needs a package directory and version.")
    if commit is not None and not (_is_hex(commit, 40) or _is_hex(commit, 64)):
        raise ValueError("The installation stamp needs a full Git commit ID.")
    files = _source_files(root)
    digests: dict[str, str] = {}
    for relative, (size, _) in files.items():
        with (root / relative).open("rb") as source:
            data = source.read(size + 1)
        if len(data) != size:
            raise OSError("The source files changed while the installation stamp was generated.")
        digests[relative] = hashlib.sha256(data).hexdigest()
    document = {
        "schema": STAMP_SCHEMA,
        "version": version,
        "commit": commit,
        "source_stamp": file_list_stamp(files),
        "generation": uuid4().hex,
        "source_digest": content_stamp(digests),
    }
    payload = json.dumps(document, ensure_ascii=True, sort_keys=True).encode("ascii") + b"\n"
    if len(payload) > _STAMP_LIMIT:
        raise ValueError("The installation stamp is too large.")
    target = root / STAMP_NAME
    descriptor, name = tempfile.mkstemp(prefix=".installation-stamp-", dir=root)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
        if _source_files(root) != files:
            raise OSError("The source files changed while the installation stamp was generated.")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def read_installation_stamp(root: Path) -> InstallationStamp | None:
    """Read the bounded generation record. A partial record cannot authorize startup."""
    try:
        with (root / STAMP_NAME).open("rb") as source:
            payload = source.read(_STAMP_LIMIT + 1)
    except FileNotFoundError:
        return None
    if len(payload) > _STAMP_LIMIT:
        raise ValueError("The installation stamp is too large.")
    document = json.loads(payload)
    if not isinstance(document, dict) or document.get("schema") != STAMP_SCHEMA:
        raise ValueError("The installation stamp is invalid.")
    version = document.get("version")
    commit = document.get("commit")
    source_stamp = document.get("source_stamp")
    generation = document.get("generation")
    content = document.get("source_digest")
    if (
        not isinstance(version, str)
        or not version
        or (commit is not None and not (_is_hex(commit, 40) or _is_hex(commit, 64)))
        or not _is_hex(source_stamp, 64)
        or not _is_hex(generation, 32)
        or (content is not None and not _is_hex(content, 64))
    ):
        raise ValueError("The installation stamp is invalid.")
    return InstallationStamp(version, commit, source_stamp, generation, content)


def _is_hex(value: object, size: int) -> TypeGuard[str]:
    return (
        isinstance(value, str)
        and len(value) == size
        and all(character in "0123456789abcdef" for character in value)
    )


def main() -> int:
    """Publish the installed copy's identity from the environment that will run it."""
    from beatneat import __version__

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", help="full Git commit ID when the installed source is known")
    arguments = parser.parse_args()
    if arguments.commit is not None and not any(
        _is_hex(arguments.commit, size) for size in (40, 64)
    ):
        parser.error("--commit must be a full lowercase Git commit ID")
    write_installation_stamp(Path(__file__).parent, version=__version__, commit=arguments.commit)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
