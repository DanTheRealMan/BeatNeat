"""Durable installer staging for immutable, size- and digest-pinned downloads."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, Protocol
from urllib.parse import urlsplit

from beatneat.audio.essentia_signal import ModelAsset
from beatneat.installer import DEFAULT_DOWNLOAD_RETENTION_DAYS
from beatneat.providers.http import HttpRequest, HttpResponse, ProviderHttpError

if TYPE_CHECKING:
    from _hashlib import HASH

_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_CHECKPOINT_BYTES = 16 * 1024**2
_METADATA_LIMIT = 4096
_HEX_DIGEST = re.compile(r"[0-9a-f]{64}")
_ETAG = re.compile(r'"[a-zA-Z0-9._-]{1,160}"')


class DownloadError(ValueError):
    """A staged download could not safely continue."""


class _RestartDownload(Exception):
    """The origin no longer confirms the saved representation."""


class DownloadTransport(Protocol):
    def download(
        self,
        request: HttpRequest,
        write_chunk: Callable[[bytes], object],
        *,
        check_response: Callable[[int, dict[str, str]], None],
    ) -> HttpResponse: ...


type DownloadProgress = Callable[[int, int, float], None]


@dataclass(frozen=True, slots=True)
class _Checkpoint:
    slot: int
    size: int
    digest: str
    etag: str | None
    updated: int


def _strong_etag(value: str) -> str | None:
    # Only persist short identifiers. Neither arbitrary header text nor a redirect URL
    # belongs in a resumable download's state.
    if _ETAG.fullmatch(value) and "token" not in value.casefold():
        return value
    return None


def _pin(asset: ModelAsset) -> str:
    source = urlsplit(asset.url)
    if (
        source.scheme != "https"
        or not source.hostname
        or source.username is not None
        or source.query
        or source.fragment
        or "?" in asset.url
        or "#" in asset.url
        or asset.size <= 0
        or not _HEX_DIGEST.fullmatch(asset.sha256)
    ):
        raise DownloadError("The download needs an exact model source, size and SHA-256.")
    identity = json.dumps((asset.name, asset.url, asset.size, asset.sha256), ensure_ascii=True)
    return sha256(identity.encode("ascii")).hexdigest()


def _stat(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def _check_dir(folder: Path, *, create: bool = False) -> None:
    for path in (*reversed(folder.parents), folder):
        info = _stat(path)
        if info is None and create and path == folder:
            path.mkdir(mode=0o700, exist_ok=True)
            _sync_directory(path.parent)
            info = path.lstat()
        if (
            info is None
            or not stat.S_ISDIR(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & _REPARSE_POINT
        ):
            raise DownloadError(
                "The download staging folder must be a local directory without links."
            )


def _regular(path: Path) -> os.stat_result | None:
    _check_dir(path.parent)
    info = _stat(path)
    if info is not None and (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or getattr(info, "st_file_attributes", 0) & _REPARSE_POINT
    ):
        raise DownloadError("A staged download must be a regular file with a single name.")
    return info


def _open_file(path: Path, *, create: bool = False, write: bool = False) -> BinaryIO:
    before = _regular(path)
    flags = os.O_RDWR if write else os.O_RDONLY
    if create:
        flags |= os.O_CREAT
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        opened = os.fstat(descriptor)
        after = _regular(path)
        if (
            after is None
            or not os.path.samestat(after, opened)
            or (before is not None and not os.path.samestat(before, opened))
        ):
            raise DownloadError("The staged download changed while it was being opened.")
        return os.fdopen(descriptor, "r+b" if write else "rb")
    except BaseException:
        os.close(descriptor)
        raise


def _sync_directory(folder: Path) -> None:
    if sys.platform != "win32":
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


@dataclass(frozen=True, slots=True)
class DownloadStore:
    folder: Path
    plan: str
    assets: tuple[ModelAsset, ...]


@contextmanager
def _locked_root(root: Path, *, create: bool) -> Iterator[Path]:
    root = Path(os.path.abspath(root))
    _check_dir(root, create=create)
    # Closing the handle releases the lock after normal exit and process interruption.
    # The lock file's name stays in place so concurrent setup processes use the same file.
    with _open_file(root / "lock", write=True, create=create) as lock:
        try:
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise DownloadError("Another setup already owns these model downloads.") from error
        yield root


def _plan_id(pins: Sequence[str]) -> str:
    return sha256("".join(pins).encode("ascii")).hexdigest()


def _plan_pins(assets: Sequence[ModelAsset]) -> tuple[str, ...]:
    pins = tuple(sorted(_pin(asset) for asset in assets))
    if not pins or len(pins) > 96 or len(set(pins)) != len(pins):
        raise DownloadError("The download plan must contain distinct pinned files.")
    return pins


def _write_metadata(path: Path, data: dict[str, object]) -> None:
    temp = path.with_suffix(".next" if path.suffix else ".plan-next")
    with _open_file(temp, write=True, create=True) as output:
        output.write(json.dumps(data, separators=(",", ":")).encode("ascii"))
        output.truncate()
        output.flush()
        os.fsync(output.fileno())
    _regular(temp)
    _regular(path)
    os.replace(temp, path)
    _sync_directory(path.parent)


def _owned_files(folder: Path) -> list[tuple[Path, os.stat_result]]:
    """Prove a plan's exact names before listing or removing any owned file."""
    marker = folder / "plan"
    with _open_file(marker) as file:
        raw = file.read(8_193)
    if len(raw) > 8192:
        raise DownloadError("The saved download plan is unreadable.")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise DownloadError("The saved download plan is unreadable.") from error
    pins = data.get("pins") if isinstance(data, dict) and data.get("version") == 1 else None
    if (
        not isinstance(pins, list)
        or not 0 < len(pins) <= 96
        or not all(isinstance(pin, str) and _HEX_DIGEST.fullmatch(pin) for pin in pins)
        or sorted(set(pins)) != pins
        or _plan_id(pins) != folder.name
    ):
        raise DownloadError("The saved download plan does not match its folder.")
    expected = {"plan", "plan.plan-next"}
    for pin in pins:
        expected.update(f"{pin}{suffix}" for suffix in (".json", ".next", ".0.part", ".1.part"))
    entries = sorted(folder.iterdir())
    if any(entry.name not in expected for entry in entries):
        raise DownloadError("The saved download folder contains unexpected files.")
    return [(path, info) for path in entries if (info := _regular(path)) is not None]


def _remove_owned(folder: Path, files: list[tuple[Path, os.stat_result]]) -> int:
    for path, expected in files:
        current = _regular(path)
        if current is None or not os.path.samestat(expected, current):
            raise DownloadError("The saved download changed. Check its size again before discard.")
    # Remove the plan marker last. A failed cleanup remains identifiable on the next run.
    for path, _info in sorted(files, key=lambda item: item[0].name == "plan"):
        path.unlink()
    folder.rmdir()
    _sync_directory(folder.parent)
    return sum(info.st_size for _path, info in files)


def _last_activity(files: list[tuple[Path, os.stat_result]]) -> float:
    return max(
        (info.st_mtime for path, info in files if path.name == "plan" or path.suffix == ".json"),
        default=0.0,
    )


def _prune(root: Path, plan: str, retention_days: int | None, *, now: float) -> None:
    for folder in root.iterdir():
        if not _HEX_DIGEST.fullmatch(folder.name):
            continue
        try:
            files = _owned_files(folder)
            if folder.name != plan or (
                retention_days is not None
                and _last_activity(files) <= now - retention_days * 86_400
            ):
                _remove_owned(folder, files)
        except (OSError, DownloadError):
            # An unrecognized directory or an open file is never removed recursively.
            continue


@contextmanager
def download_store(
    root: Path,
    assets: Sequence[ModelAsset],
    *,
    retention_days: int | None = DEFAULT_DOWNLOAD_RETENTION_DAYS,
) -> Iterator[DownloadStore]:
    """Hold a process-owned lock through checkpoint reads and publication."""
    pins = _plan_pins(assets)
    plan = _plan_id(pins)
    with _locked_root(root, create=True) as storage:
        _prune(storage, plan, retention_days, now=time.time())
        folder = storage / plan
        _check_dir(folder, create=True)
        marker = folder / "plan"
        if _regular(marker) is None:
            unexpected = set(file.name for file in folder.iterdir()) - {"plan.plan-next"}
            if unexpected:
                raise DownloadError("The saved download folder does not have an ownership record.")
            _write_metadata(marker, {"version": 1, "pins": pins})
        _owned_files(folder)
        yield DownloadStore(folder, plan, tuple(assets))


@dataclass(frozen=True, slots=True)
class _Entry:
    store: DownloadStore
    asset: ModelAsset
    pin: str

    @property
    def metadata(self) -> Path:
        return self.store.folder / f"{self.pin}.json"

    def part(self, slot: int) -> Path:
        return self.store.folder / f"{self.pin}.{slot}.part"

    def load(self) -> _Checkpoint | None:
        try:
            with _open_file(self.metadata) as file:
                contents = file.read(_METADATA_LIMIT + 1)
        except FileNotFoundError:
            return None
        if len(contents) > _METADATA_LIMIT:
            return None
        try:
            data = json.loads(contents)
        except (ValueError, RecursionError):
            return None
        if (
            not isinstance(data, dict)
            or data.get("version") != 1
            or data.get("plan") != self.store.plan
            or data.get("asset") != self.pin
            or data.get("size") != self.asset.size
            or data.get("sha256") != self.asset.sha256
        ):
            return None
        slot, size, digest, etag, updated = (
            data.get(key) for key in ("slot", "saved", "digest", "etag", "updated")
        )
        if (
            type(slot) is not int
            or slot not in (0, 1)
            or type(size) is not int
            or not 0 < size <= self.asset.size
            or not isinstance(digest, str)
            or not _HEX_DIGEST.fullmatch(digest)
            or type(updated) is not int
        ):
            return None
        if etag is not None and (not isinstance(etag, str) or _strong_etag(etag) is None):
            return None
        if size == self.asset.size:
            if digest != self.asset.sha256:
                return None
        elif etag is None:
            return None
        return _Checkpoint(slot, size, digest, etag, updated)

    def save(self, file: BinaryIO, state: _Checkpoint) -> None:
        file.flush()
        os.fsync(file.fileno())
        data = {
            "version": 1,
            "plan": self.store.plan,
            "asset": self.pin,
            "size": self.asset.size,
            "sha256": self.asset.sha256,
            "slot": state.slot,
            "saved": state.size,
            "digest": state.digest,
            "etag": state.etag,
            "updated": state.updated,
        }
        _write_metadata(self.metadata, data)

    def remove(self, path: Path) -> None:
        if _regular(path) is not None:
            path.unlink()


def acquire_asset(
    store: DownloadStore,
    asset: ModelAsset,
    transport: DownloadTransport,
    *,
    is_cancelled: Callable[[], bool] | None = None,
    progress: DownloadProgress | None = None,
) -> Path:
    """Return a staged file only after rechecking its complete pinned bytes."""
    if asset not in store.assets:
        raise DownloadError("The file is outside this download plan.")
    entry = _Entry(store, asset, _pin(asset))
    saved = entry.load()
    try:
        return _transfer(entry, saved, saved, transport, is_cancelled, progress)
    except _RestartDownload:
        return _transfer(entry, saved, None, transport, is_cancelled, progress)


def discard_plan(store: DownloadStore) -> int:
    """Discard managed staging for the exact plan under its download lock."""
    return _remove_owned(store.folder, _owned_files(store.folder))


@dataclass(frozen=True, slots=True)
class DownloadPreview:
    saved: int
    total: int
    staged: int
    signature: tuple[tuple[str, int, int, int], ...] = ()


def _download_preview(
    store: DownloadStore, files: list[tuple[Path, os.stat_result]]
) -> DownloadPreview:
    saved = 0
    for asset in store.assets:
        entry = _Entry(store, asset, _pin(asset))
        data = entry.load()
        if data is None:
            continue
        try:
            with _open_file(entry.part(data.slot)) as file:
                if _verified_prefix(file, data, None) is not None:
                    saved += data.size
        except FileNotFoundError:
            continue
    return DownloadPreview(
        saved,
        sum(asset.size for asset in store.assets),
        sum(info.st_size for _path, info in files),
        tuple((path.name, info.st_size, info.st_mtime_ns, info.st_ino) for path, info in files),
    )


def inspect_saved_download(
    root: Path,
    assets: Sequence[ModelAsset],
    *,
    retention_days: int | None = DEFAULT_DOWNLOAD_RETENTION_DAYS,
    now: float | None = None,
) -> DownloadPreview:
    """Find and verify a matching saved download without renewing its age."""
    empty = DownloadPreview(0, sum(asset.size for asset in assets), 0)
    if _stat(root) is None:
        return empty
    plan = _plan_id(_plan_pins(assets))
    with _locked_root(root, create=False) as storage:
        folder = storage / plan
        if _stat(folder / "plan") is None:
            return empty
        files = _owned_files(folder)
        current = time.time() if now is None else now
        if (
            retention_days is not None
            and _last_activity(files) <= current - retention_days * 86_400
        ):
            _remove_owned(folder, files)
            return empty
        return _download_preview(DownloadStore(folder, plan, tuple(assets)), files)


def discard_saved_download(
    root: Path, assets: Sequence[ModelAsset], expected: DownloadPreview
) -> int:
    """Discard only the plan and bytes from the most recent preview."""
    plan = _plan_id(_plan_pins(assets))
    with _locked_root(root, create=False) as storage:
        folder = storage / plan
        files = _owned_files(folder)
        if _download_preview(DownloadStore(folder, plan, tuple(assets)), files) != expected:
            raise DownloadError("The saved download changed. Check its size again before discard.")
        return _remove_owned(folder, files)


def _verified_prefix(
    reader: BinaryIO, candidate: _Checkpoint, is_cancelled: Callable[[], bool] | None
) -> HASH | None:
    digest = sha256()
    remaining = candidate.size
    while remaining:
        if is_cancelled is not None and is_cancelled():
            raise ProviderHttpError(
                "Provider download was cancelled.",
                status=None,
                retryable=False,
                failure_kind="cancelled",
            )
        block = reader.read(min(remaining, 1024**2))
        if not block:
            return None
        digest.update(block)
        remaining -= len(block)
    return digest if digest.hexdigest() == candidate.digest else None


def _transfer(
    entry: _Entry,
    last_saved: _Checkpoint | None,
    candidate: _Checkpoint | None,
    transport: DownloadTransport,
    is_cancelled: Callable[[], bool] | None,
    progress: DownloadProgress | None,
) -> Path:
    asset = entry.asset
    digest = sha256()
    prefix: BinaryIO | None = None
    offset = 0
    with ExitStack() as files:
        if candidate is not None:
            try:
                reader = files.enter_context(_open_file(entry.part(candidate.slot), write=True))
            except FileNotFoundError:
                reader = None
            if reader is not None:
                verified = _verified_prefix(reader, candidate, is_cancelled)
                if verified is not None:
                    digest = verified
                    prefix = reader
                    offset = candidate.size
                    if os.fstat(reader.fileno()).st_size != offset:
                        reader.truncate(offset)
                    if offset == asset.size:
                        if progress is not None:
                            progress(offset, 0, 0)
                        return entry.part(candidate.slot)

        headers = {
            "Accept": "application/octet-stream",
            "Accept-Encoding": "identity",
            "User-Agent": "BeatNeat",
        }
        if prefix is not None and candidate is not None and candidate.etag is not None:
            headers.update(Range=f"bytes={offset}-", **{"If-Range": candidate.etag})
        request = HttpRequest(
            "GET",
            asset.url,
            headers,
            None,
            30.0,
            maximum_response_bytes=asset.size,
            deadline_seconds=900.0,
            is_cancelled=is_cancelled,
        )
        started = time.monotonic()
        received = offset
        initial = offset
        committed = offset
        etag: str | None = None
        target: BinaryIO | None = None
        slot = -1

        def report() -> None:
            if progress is not None:
                progress(received, received - initial, time.monotonic() - started)

        def check_response(status: int, headers: dict[str, str]) -> None:
            nonlocal target, slot, etag, digest, received, committed, initial
            etag = _strong_etag(headers.get("etag", ""))
            _check_range(asset, offset, status, headers)
            if status == 206:
                if prefix is None or candidate is None or etag is None or etag != candidate.etag:
                    raise _RestartDownload
                slot, target = candidate.slot, prefix
            required = asset.size - (offset if status == 206 else 0)
            if shutil.disk_usage(entry.store.folder).free < required:
                raise DownloadError("There is not enough space to stage this model download.")
            if status == 200:
                slot = 1 - last_saved.slot if last_saved is not None else 0
                target = files.enter_context(_open_file(entry.part(slot), write=True, create=True))
                target.truncate(0)
                digest = sha256()
                received = committed = initial = 0
                report()
            elif target is not None and candidate is not None:
                entry.save(
                    target, _Checkpoint(slot, offset, candidate.digest, etag, int(time.time()))
                )

        def checkpoint() -> None:
            nonlocal committed
            if target is not None:
                state = _Checkpoint(slot, received, digest.hexdigest(), etag, int(time.time()))
                entry.save(target, state)
                committed = received

        def write_chunk(data: bytes) -> None:
            nonlocal received
            if target is None or received + len(data) > asset.size:
                raise DownloadError("The model download exceeded its pinned size.")
            target.write(data)
            digest.update(data)
            received += len(data)
            if (
                etag is not None
                and received < asset.size
                and received - committed >= _CHECKPOINT_BYTES
            ):
                checkpoint()
            report()

        report()
        try:
            response = transport.download(request, write_chunk, check_response=check_response)
        except ProviderHttpError as error:
            if error.failure_kind == "cancelled" and (
                (etag is not None and committed < received < asset.size)
                or (received == asset.size and digest.hexdigest() == asset.sha256)
            ):
                checkpoint()
            raise
        if target is None or response.status not in {200, 206}:
            raise DownloadError(f"The official model source answered HTTP {response.status}.")
        if received != asset.size:
            raise DownloadError("The model download did not match its pinned size and SHA-256.")
        if digest.hexdigest() != asset.sha256:
            # A bad full body also invalidates any new prefix committed during this request.
            if committed > (last_saved.size if last_saved and last_saved.slot == slot else 0):
                entry.remove(entry.metadata)
                _sync_directory(entry.store.folder)
            raise DownloadError("The model download did not match its pinned size and SHA-256.")
        checkpoint()

    entry.remove(entry.part(1 - slot))
    return entry.part(slot)


def _check_range(asset: ModelAsset, offset: int, status: int, headers: dict[str, str]) -> None:
    if headers.get("content-encoding", "identity").strip().lower() != "identity" or headers.get(
        "content-type", ""
    ).strip().lower().startswith("multipart/"):
        raise DownloadError("The model source returned an unsupported download encoding.")
    expected = asset.size
    if status == 206:
        expected -= offset
        wanted = f"bytes {offset}-{asset.size - 1}/{asset.size}"
        if offset == 0 or headers.get("content-range", "").strip().lower() != wanted:
            raise DownloadError("The model source returned the wrong byte range.")
    elif "content-range" in headers:
        raise DownloadError("The model source returned an unexpected byte range.")
    length = headers.get("content-length")
    if length is not None and (
        not re.fullmatch(r"[0-9]{1,20}", length.strip()) or int(length) != expected
    ):
        raise DownloadError("The model source returned the wrong download length.")
