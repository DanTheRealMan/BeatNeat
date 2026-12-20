"""Download and stage exact, reviewed external program archives."""

from __future__ import annotations

import hashlib
import os
import stat
import tarfile
import zipfile
from collections.abc import Callable, Iterable
from pathlib import Path, PurePosixPath
from typing import IO
from urllib.parse import urlsplit

from beatneat.application.filesystem_safety import discard_created_file
from beatneat.github_release import RELEASE_ASSET_HOST
from beatneat.installer.environment import InstallerEnvironment
from beatneat.installer.programs import ProgramArchive
from beatneat.installer.transaction import StepFailed
from beatneat.providers.http import (
    HttpRequest,
    ProviderHttpError,
    ProviderResponseError,
    RedirectPolicy,
    RedirectRule,
    UrllibTransport,
)

_GITHUB_RELEASE_ASSETS = frozenset({RELEASE_ASSET_HOST})
_MAX_BINARY_BYTES = 320 * 1024**2
_READ_BYTES = 65_536

type Created = Callable[[Path, os.stat_result], None]
type BinaryProof = tuple[int, str]


def fetch_program_archive(
    pin: ProgramArchive,
    target: Path,
    env: InstallerEnvironment,
    progress: Callable[[int], None],
    *,
    cancelled: Callable[[], bool] | None = None,
    created: Created | None = None,
) -> None:
    """A bounded download to staging. Verify the exact length and digest before extraction."""
    if env.offline or env.sandbox is not None:
        raise StepFailed(
            "This setup cannot download the verified archive in offline mode.",
            hint="Point at a copy already on this computer.",
        )
    policy = (
        RedirectPolicy(
            allowed_hosts=frozenset(),
            rules=(
                RedirectRule(
                    hosts=frozenset({"github.com"}), exact_paths=(urlsplit(pin.url).path,)
                ),
                RedirectRule(
                    hosts=_GITHUB_RELEASE_ASSETS, exact_paths=(pin.signed_path,), allow_query=True
                ),
            ),
            maximum_redirects=1,
            maximum_resolved_addresses=32,
        )
        if pin.signed_path
        else None
    )
    transport = UrllibTransport(maximum_body_bytes=pin.size, redirect_policy=policy)
    request = HttpRequest(
        method="GET",
        url=pin.url,
        headers={"Accept": "application/octet-stream", "User-Agent": "BeatNeat setup"},
        body=None,
        timeout=30.0,
        maximum_response_bytes=pin.size,
        deadline_seconds=900.0,
        is_cancelled=cancelled,
    )
    digest = hashlib.sha256()
    received = 0
    valid = False
    identity = None
    try:
        with target.open("xb") as stream:
            identity = os.fstat(stream.fileno())
            if created is not None:
                created(target, identity)

            def write_chunk(data: bytes) -> None:
                nonlocal received
                stream.write(data)
                digest.update(data)
                received += len(data)
                progress(received)

            response = transport.download(request, write_chunk)
        valid = response.status == 200 and received == pin.size and digest.hexdigest() == pin.sha256
        if not valid:
            raise StepFailed(
                "The program archive did not match its verified size and SHA-256.",
                hint="Point at a copy or open the official download page.",
            )
    except (OSError, ProviderHttpError, ProviderResponseError) as exc:
        raise StepFailed(
            f"Could not download the verified {pin.distributor} archive.",
            hint="Point at a copy or open the official download page.",
        ) from exc
    finally:
        if identity is not None and not valid:
            discard_created_file(target, identity)


def _member_name(name: str) -> str:
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or "\\" in name or ":" in name:
        raise StepFailed("The verified archive contains an unsafe file path.")
    return path.name


def _check_cancelled(cancelled: Callable[[], bool] | None) -> None:
    if cancelled is not None and cancelled():
        raise StepFailed("The program download was cancelled.")


def _copy_binary(
    source: IO[bytes],
    target: Path,
    size: int,
    cancelled: Callable[[], bool] | None,
    created: Created | None,
) -> BinaryProof:
    if not 0 < size <= _MAX_BINARY_BYTES:
        raise StepFailed("The verified archive contains a program of unexpected size.")
    remaining = size
    digest = hashlib.sha256()
    with source, target.open("xb") as output:
        identity = os.fstat(output.fileno())
        if created is not None:
            created(target, identity)
        while remaining:
            _check_cancelled(cancelled)
            chunk = source.read(min(remaining, _READ_BYTES))
            if not chunk:
                raise StepFailed("The program ended before its recorded size.")
            output.write(chunk)
            digest.update(chunk)
            remaining -= len(chunk)
        if source.read(1):
            raise StepFailed("The program exceeded its recorded size.")
        output.flush()
        os.fsync(output.fileno())
    if not os.path.samestat(identity, target.lstat()):
        raise StepFailed("The staged program was replaced.")
    target.chmod(0o755)
    return size, digest.hexdigest()


def stage_program_binaries(
    archive: Path,
    target: Path,
    names: Iterable[str],
    *,
    cancelled: Callable[[], bool] | None = None,
    created: Created | None = None,
) -> dict[str, BinaryProof]:
    """Copy only the named regular files; never extract paths or links from the archive."""
    expected = set(names)
    copied: dict[str, BinaryProof] = {}
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as bundle:
            for entry in bundle.infolist():
                _check_cancelled(cancelled)
                name = _member_name(entry.filename)
                if name not in expected:
                    continue
                mode = (entry.external_attr >> 16) & 0o170000
                if name in copied or entry.is_dir() or mode not in {0, stat.S_IFREG}:
                    raise StepFailed("The verified archive contains an unexpected program entry.")
                copied[name] = _copy_binary(
                    bundle.open(entry), target / name, entry.file_size, cancelled, created
                )
    else:
        with tarfile.open(archive, mode="r|*") as bundle:
            for member in bundle:
                _check_cancelled(cancelled)
                name = _member_name(member.name)
                if name not in expected:
                    continue
                if name in copied or not member.isfile():
                    raise StepFailed("The verified archive contains an unexpected program entry.")
                source = bundle.extractfile(member)
                if source is None:
                    raise StepFailed("The verified archive is missing program data.")
                copied[name] = _copy_binary(source, target / name, member.size, cancelled, created)
    if copied.keys() != expected:
        raise StepFailed("The verified archive did not contain the complete program.")
    return copied
