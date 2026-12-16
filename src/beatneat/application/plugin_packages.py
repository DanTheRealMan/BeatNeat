"""Reading, checking and unpacking plugin packages, never on the GUI thread (plugins that propose).

:func:`read_package` reads a ``.mp3cplugin`` file once into memory (at most 20 MB), hashes it,
applies the package rules to its zip directory, then reads every file with a bounded read and
checks it against ``FILES``: the same bytes are later unpacked, so what was checked is what is
installed. :func:`read_development_folder` reads an unpacked plugin under the plugin folder's
``development`` folder for developer mode: the same rules, without signatures.

:func:`unpack` writes a checked package into a new staging folder beside its destination,
verifies every file again and renames the folder into place; it never replaces a folder, and
the files are made read-only. :func:`verify_installed` checks an installed folder again (on
Enable): its ``FILES`` must be exactly the signed list it was installed with (its SHA-256, kept
in the plugin's record), and every file it lists a regular file of the listed size and SHA-256,
read with bounded reads.
"""

from __future__ import annotations

import hashlib
import io
import math
import os
import stat
import uuid
import zipfile
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from beatneat.application.plugin_trust import DetachedSignature, parse_signature
from beatneat.domain.plugin_manifest import PluginManifest, PluginManifestError, parse_manifest
from beatneat.domain.plugin_package import (
    COMPONENT_NAME,
    FILES_NAME,
    MANIFEST_NAME,
    MAX_PACKAGE_BYTES,
    MAX_UNPACKED_BYTES,
    PACKAGE_SUFFIX,
    SIGNATURE_NAME,
    FileRecord,
    PackageEntry,
    PluginPackageError,
    check_entries,
    check_listing,
    check_name,
    parse_files,
    render_files,
)

_ZIP_LINK = 0o120000


@dataclass(frozen=True, slots=True)
class PluginPackage:
    """A checked plugin package: its bytes' identity, manifest, file list and signature."""

    origin: Literal["reviewed", "development"]
    source: Path
    sha256: str
    size: int
    manifest: PluginManifest
    files_text: str
    files: tuple[FileRecord, ...]
    component_sha256: str
    signature: DetachedSignature | None
    # The checked bytes of every file, by package path (FILES and signature.json included).
    contents: Mapping[str, bytes]

    @property
    def files_bytes(self) -> bytes:
        return self.files_text.encode("utf-8")


def _regular_file(path: Path) -> os.stat_result:
    try:
        status = path.lstat()
    except OSError as exc:
        raise PluginPackageError("The package file cannot be read.") from exc
    attributes = getattr(status, "st_file_attributes", 0)
    if not stat.S_ISREG(status.st_mode) or attributes & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
        raise PluginPackageError("The package is not a regular file (links are never followed).")
    return status


def read_package(path: Path) -> PluginPackage:
    """A ``.mp3cplugin`` file, read and checked; :class:`PluginPackageError` in plain words."""

    if path.suffix.casefold() != PACKAGE_SUFFIX:
        raise PluginPackageError("A plugin package is a .mp3cplugin file.")
    status = _regular_file(path)
    if status.st_size > MAX_PACKAGE_BYTES:
        raise PluginPackageError("The package is larger than 20 MB.")
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_PACKAGE_BYTES + 1)
    except OSError as exc:
        raise PluginPackageError("The package file cannot be read.") from exc
    if len(data) > MAX_PACKAGE_BYTES:
        raise PluginPackageError("The package is larger than 20 MB.")
    return package_from_bytes(data, source=path)


def package_from_bytes(data: bytes, *, source: Path) -> PluginPackage:
    """A package from its bytes (the checks of :func:`read_package`)."""

    digest = hashlib.sha256(data).hexdigest()
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError) as exc:
        raise PluginPackageError("The package is not a valid zip file.") from exc
    with archive:
        infos = archive.infolist()
        entries = check_entries(
            tuple(
                PackageEntry(
                    name=info.filename,
                    size=info.file_size,
                    compressed_size=info.compress_size,
                    is_directory=info.is_dir(),
                    is_link=(info.external_attr >> 16) & 0o170000 == _ZIP_LINK,
                    encrypted=bool(info.flag_bits & 0x1),
                    method=info.compress_type,
                )
                for info in infos
            )
        )
        by_name = {info.filename: info for info in infos if not info.is_dir()}
        contents: dict[str, bytes] = {}
        total = 0
        for entry in entries:
            info = by_name[entry.name]
            try:
                with archive.open(info) as member:
                    body = member.read(entry.size + 1)
            except (zipfile.BadZipFile, OSError, RuntimeError, ValueError) as exc:
                raise PluginPackageError("A file in the package cannot be read.") from exc
            if len(body) != entry.size:
                raise PluginPackageError(
                    "A file in the package is not the size its directory says."
                )
            total += len(body)
            if total > MAX_UNPACKED_BYTES:
                raise PluginPackageError("The package unpacks to more than 40 MB.")
            contents[entry.name] = body
    return _checked(contents, origin="reviewed", source=source, sha256=digest, size=len(data))


def read_development_folder(folder: Path) -> PluginPackage:
    """An unpacked plugin in development: the package rules over its files, no signature.

    ``FILES`` is optional there: the host lists the folder itself. The package digest is the
    SHA-256 of that listing, so any change to a file changes it."""

    try:
        status = folder.lstat()
    except OSError as exc:
        raise PluginPackageError("The development folder cannot be read.") from exc
    if not stat.S_ISDIR(status.st_mode) or getattr(status, "st_file_attributes", 0) & 0x400:
        raise PluginPackageError("A plugin in development is a folder (links are never followed).")
    contents: dict[str, bytes] = {}
    total = 0
    pending = [folder]
    while pending:
        current = pending.pop()
        try:
            children = sorted(os.scandir(current), key=lambda item: item.name)
        except OSError as exc:
            raise PluginPackageError("The development folder cannot be read.") from exc
        for child in children:
            child_path = Path(child.path)
            relative = child_path.relative_to(folder).as_posix()
            check_name(relative)
            if (
                child.is_symlink()
                or getattr(child.stat(follow_symlinks=False), "st_file_attributes", 0) & 0x400
            ):
                raise PluginPackageError("The development folder holds a link.")
            if child.is_dir(follow_symlinks=False):
                pending.append(child_path)
                continue
            if relative in (FILES_NAME, SIGNATURE_NAME):
                continue
            size = child.stat(follow_symlinks=False).st_size
            total += size
            if total > MAX_UNPACKED_BYTES or len(contents) >= 2000:
                raise PluginPackageError("The development folder holds too much for a plugin.")
            with child_path.open("rb") as handle:
                body = handle.read(size + 1)
            if len(body) != size:
                raise PluginPackageError("A file in the development folder changed while read.")
            contents[relative] = body
    records = [
        FileRecord(name, len(body), hashlib.sha256(body).hexdigest())
        for name, body in contents.items()
    ]
    files_text = render_files(records)
    contents[FILES_NAME] = files_text.encode("utf-8")
    check_entries(
        (
            *(
                PackageEntry(name, len(body), len(body), method=0)
                for name, body in contents.items()
            ),
            PackageEntry(SIGNATURE_NAME, 0, 0, method=0),
        )
    )
    return _checked(
        contents,
        origin="development",
        source=folder,
        sha256=hashlib.sha256(contents[FILES_NAME]).hexdigest(),
        size=total,
    )


def _checked(
    contents: Mapping[str, bytes],
    *,
    origin: Literal["reviewed", "development"],
    source: Path,
    sha256: str,
    size: int,
) -> PluginPackage:
    try:
        files_text = contents[FILES_NAME].decode("utf-8")
        manifest_text = contents[MANIFEST_NAME].decode("utf-8")
    except (KeyError, UnicodeDecodeError) as exc:
        raise PluginPackageError("The package's manifest or FILES is not UTF-8 text.") from exc
    records = parse_files(files_text)
    check_listing(
        records,
        tuple(PackageEntry(name, len(body), len(body)) for name, body in contents.items()),
    )
    for record in records:
        if hashlib.sha256(contents[record.path]).hexdigest() != record.sha256:
            raise PluginPackageError(f"{record.path} does not match the SHA-256 FILES records.")
    try:
        manifest = parse_manifest(manifest_text)
    except PluginManifestError as exc:
        raise PluginPackageError(f"The manifest is refused: {exc}") from exc
    signature = parse_signature(contents[SIGNATURE_NAME]) if origin == "reviewed" else None
    component = next(record for record in records if record.path == COMPONENT_NAME)
    return PluginPackage(
        origin=origin,
        source=source,
        sha256=sha256,
        size=size,
        manifest=manifest,
        files_text=files_text,
        files=records,
        component_sha256=component.sha256,
        signature=signature,
        contents=dict(contents),
    )


_MIB = 1024 * 1024


def memory_needs(component: bytes, memory_mb: int) -> dict[str, Any]:
    """What ``component`` needs of Memory per plugin to start, counted from its binary (each of
    its memories gets an equal part, so it needs as many parts as it has memories, each as large
    as its largest memory starts), and a warning in plain words when ``memory_mb`` is too
    little or the need cannot be counted."""

    from beatneat.plugin_host.component import ComponentFormatError, resources

    try:
        counted = resources(component)
    except ComponentFormatError:
        counted = None
    needed = None if counted is None else counted.memory_needed_bytes()
    document: dict[str, Any] = {
        "setting_mb": memory_mb,
        "memories": None if counted is None else counted.memories,
        "start_mb": None if needed is None else max(1, math.ceil(needed / _MIB)),
        "fits": None if needed is None else needed <= memory_mb * _MIB,
        "warning": None,
    }
    if needed is None:
        document["warning"] = (
            "How much memory this plugin needs to start cannot be counted from its component; "
            "it gets the smallest share of Memory per plugin."
        )
    elif needed > memory_mb * _MIB:
        memories = int(document["memories"] or 1)
        each = "its memory needs" if memories == 1 else f"each of its {memories} memories needs"
        document["warning"] = (
            f"This plugin needs at least {document['start_mb']} MB of Memory per plugin to start "
            f"({each} {math.ceil(needed / memories / _MIB)} MB), and Memory per plugin is "
            f"{memory_mb} MB. Raise Memory per plugin in Settings > Plugins, or it will not start."
        )
    return document


def install_folder(plugin_folder: Path, plugin_id: str, version: str) -> Path:
    """Where a reviewed plugin version is unpacked."""

    return plugin_folder / "installed" / plugin_id / version


def unpack(package: PluginPackage, destination: Path) -> Path:
    """Unpack the checked ``package`` into ``destination``, which must not exist yet."""

    if package.origin != "reviewed":
        raise PluginPackageError(
            "Only a signed package is unpacked; development plugins run in place."
        )
    if destination.exists():
        raise PluginPackageError(
            "This plugin version's folder already exists; nothing replaces it."
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = destination.parent / f".staging-{uuid.uuid4().hex}"
    staging.mkdir()
    try:
        for name, body in sorted(package.contents.items()):
            target = staging.joinpath(*name.split("/"))
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as handle:
                handle.write(body)
                handle.flush()
                os.fsync(handle.fileno())
        for name, body in package.contents.items():
            written = staging.joinpath(*name.split("/")).read_bytes()
            if written != body:
                raise PluginPackageError("A file of the plugin was not written exactly.")
        for name in package.contents:
            target = staging.joinpath(*name.split("/"))
            target.chmod(stat.S_IREAD)
        os.rename(staging, destination)
    except BaseException:
        _abandon(staging)
        raise
    return destination


def _abandon(staging: Path) -> None:
    """Leave a failed staging folder as it is, named so it is recognisable; nothing is deleted."""

    with suppress(OSError):
        staging.rename(staging.with_name(staging.name.replace(".staging-", ".failed-")))


# The largest FILES an installed plugin may have (2,000 lines of a digest, a size and a path).
MAX_FILES_BYTES = 2_000 * (64 + 1 + 12 + 1 + 200 + 1)


def _bounded_read(path: Path, size: int, what: str) -> bytes:
    """``path``'s bytes, a regular file (no link or reparse point) of at most ``size`` bytes."""

    try:
        status = path.lstat()
    except OSError as exc:
        raise PluginPackageError(f"The installed file {what} is missing.") from exc
    if not stat.S_ISREG(status.st_mode) or getattr(status, "st_file_attributes", 0) & 0x400:
        raise PluginPackageError(f"The installed file {what} is not a regular file.")
    if status.st_size > size:
        raise PluginPackageError(f"The installed file {what} changed.")
    try:
        with path.open("rb") as handle:
            return handle.read(size + 1)
    except OSError as exc:
        raise PluginPackageError(f"The installed file {what} cannot be read.") from exc


def verify_installed(
    folder: Path, package_sha256: str, *, files_sha256: str | None = None
) -> tuple[FileRecord, ...]:
    """The installed files still match their ``FILES``, and ``FILES`` is still the signed list
    the plugin was installed with (``files_sha256``, kept in its record);
    :class:`PluginPackageError` otherwise."""

    del package_sha256  # the zip's digest; the installed folder is checked by its FILES
    files_bytes = _bounded_read(folder / FILES_NAME, MAX_FILES_BYTES, FILES_NAME)
    if files_sha256 is not None and hashlib.sha256(files_bytes).hexdigest() != files_sha256:
        raise PluginPackageError(
            "The installed plugin's file list is not the signed list it was installed with."
        )
    try:
        records = parse_files(files_bytes.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise PluginPackageError("The installed plugin's FILES is not UTF-8 text.") from exc
    for record in records:
        path = folder.joinpath(*record.path.split("/"))
        body = _bounded_read(path, record.size, record.path)
        if len(body) != record.size or hashlib.sha256(body).hexdigest() != record.sha256:
            raise PluginPackageError(f"The installed file {record.path} changed.")
    return records


__all__ = [
    "PluginPackage",
    "install_folder",
    "memory_needs",
    "package_from_bytes",
    "read_development_folder",
    "read_package",
    "unpack",
    "verify_installed",
]
