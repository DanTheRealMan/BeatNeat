"""A copy-integrity manifest of the Library and its verification (0.7.98, part B).

Example: a few hundred audio files were 0 bytes in a library and in all of its backups: one
copy left them empty and every later copy copied the empty files, because nothing ever verified
the contents after a copy. Only the bootleg shows' own ``.md5`` and ``.ffp`` lists made exact
restores possible. The remedy: keep a library-wide manifest
(size, SHA-256, the decoded-audio MD5 of lossless files), store it with each backup and verify
the backup (or the Library) against it.

* :func:`export_manifest` walks the Library roots (``library_manifest_scope``: every file, or the
  audio files only; hidden and staging names left out, links never followed) and writes JSON Lines:
  a header, one entry per file (its root, its path relative to the root with ``/``, size,
  modification time, SHA-256, and for a lossless file (``library_manifest_decoded_md5``) the MD5
  of the audio ffmpeg decodes), a summary. It writes ``<output>.partial`` and renames it to the
  output once complete (never over an existing file); a stopped export continues from its partial
  file (the entries of files unchanged since are kept). ``reuse_from`` takes the entries of an
  earlier manifest for files whose size and modification time are unchanged (an incremental
  manifest).
* :func:`verify_manifest` checks every entry against the Library or a backup copy
  (``against_root``: the folder that holds the same relative paths): ``missing``,
  ``zero_length`` (the copy lost its bytes), ``size_mismatch``, ``sha256_mismatch``,
  ``decoded_md5_mismatch`` (``depth`` ``full``), else ``ok``; ``sizes`` checks sizes only. Nothing
  is ever written but the manifest file itself.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess  # nosec B404 # ffmpeg with a fixed argument list, never a shell
import sys
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Final, Literal

from beatneat.audio.media import is_hidden_or_staging_name, is_library_media_path
from beatneat.audio.unsupported_audio import unsupported_audio_format
from beatneat.media_reads import read_slot

MANIFEST_KIND: Final = "mp3-cleaner-library-manifest"
MANIFEST_VERSION: Final = 1
LOSSLESS_SUFFIXES: Final = frozenset(
    {".flac", ".wav", ".wave", ".aif", ".aiff", ".aifc", ".ape", ".shn", ".tta", ".dsf", ".dff"}
)
DECODER: Final = "ffmpeg -map 0:a:0 -f md5 (native sample format)"
MAX_LISTED: Final = 1_000
_CHUNK: Final = 1_048_576
_DECODE_TIMEOUT_SECONDS: Final = 600.0
_MD5: Final = re.compile(r"MD5=([0-9a-f]{32})")
_REPARSE_POINT: Final = 0x400

type ManifestScope = Literal["all_files", "audio_only"]
type VerifyDepth = Literal["full", "sizes"]
type Progress = Callable[[int, int | None, str], None]


@dataclass(frozen=True, slots=True)
class ManifestEntry:
    """One file of a manifest."""

    root: str
    relative: str
    size: int
    mtime_ns: int
    sha256: str | None
    decoded_md5: str | None = None
    decode_error: str | None = None

    def document(self) -> dict[str, Any]:
        document: dict[str, Any] = {
            "kind": "file",
            "root": self.root,
            "relative": self.relative,
            "size": self.size,
            "mtime_ns": self.mtime_ns,
            "sha256": self.sha256,
        }
        if self.decoded_md5 is not None:
            document["decoded_md5"] = self.decoded_md5
        if self.decode_error is not None:
            document["decode_error"] = self.decode_error
        return document

    @classmethod
    def from_document(cls, document: Mapping[str, Any]) -> ManifestEntry | None:
        try:
            return cls(
                root=str(document["root"]),
                relative=str(document["relative"]),
                size=int(document["size"]),
                mtime_ns=int(document["mtime_ns"]),
                sha256=None if document.get("sha256") is None else str(document["sha256"]),
                decoded_md5=(
                    None if document.get("decoded_md5") is None else str(document["decoded_md5"])
                ),
                decode_error=(
                    None if document.get("decode_error") is None else str(document["decode_error"])
                ),
            )
        except (KeyError, TypeError, ValueError):
            return None


@dataclass(slots=True)
class _Tally:
    files: int = 0
    bytes: int = 0
    zero_length: int = 0
    decoded: int = 0
    reused: int = 0
    errors: list[dict[str, Any]] = field(default_factory=list)


def lossless(path: str | Path) -> bool:
    source = Path(path)
    if source.suffix.casefold() == ".wv":
        from beatneat.audio.wavpack_media import wavpack_is_lossless

        return wavpack_is_lossless(source)
    return source.suffix.casefold() in LOSSLESS_SUFFIXES


def _wanted(name: str, scope: ManifestScope) -> bool:
    if is_hidden_or_staging_name(name):
        return False
    if scope == "all_files":
        return True
    return is_library_media_path(name) or unsupported_audio_format(name) is not None


def walk(
    roots: Sequence[Path],
    *,
    scope: ManifestScope,
    is_cancelled: Callable[[], bool] | None = None,
) -> Iterator[tuple[Path, Path]]:
    """(root, file) of every wanted file below the roots, in path order (links not followed)."""

    for root in roots:
        stack = [root]
        while stack:
            if is_cancelled is not None and is_cancelled():
                return
            directory = stack.pop()
            try:
                with os.scandir(directory) as iterator:
                    entries = sorted(iterator, key=lambda entry: entry.name.casefold())
            except OSError:
                continue
            folders: list[Path] = []
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if not is_hidden_or_staging_name(entry.name):
                            folders.append(Path(entry.path))
                    elif entry.is_file(follow_symlinks=False) and _wanted(entry.name, scope):
                        yield root, Path(entry.path)
                except OSError:
                    continue
            stack.extend(reversed(folders))


@read_slot()
def sha256_of(path: Path, *, is_cancelled: Callable[[], bool] | None = None) -> str | None:
    """The file's SHA-256 (None when cancelled part way)."""

    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(_CHUNK):
            digest.update(chunk)
            if is_cancelled is not None and is_cancelled():
                return None
    return digest.hexdigest()


def decoded_md5(ffmpeg: str, path: Path) -> tuple[str | None, str | None]:
    """The MD5 of the audio ffmpeg decodes from the file (its first audio stream, in its native
    sample format), or the error."""

    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        completed = subprocess.run(  # nosec B603 # fixed argument list, no shell
            [ffmpeg, "-nostdin", "-v", "error", "-i", str(path), "-map", "0:a:0", "-f", "md5", "-"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=_DECODE_TIMEOUT_SECONDS,
            check=False,
            creationflags=creation_flags,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return None, f"{type(error).__name__}: {error}"[:300]
    found = _MD5.search(completed.stdout.decode("ascii", "replace"))
    if completed.returncode != 0 or found is None:
        message = completed.stderr.decode("utf-8", "replace").strip().splitlines()
        return None, (message[-1] if message else f"ffmpeg exited {completed.returncode}")[:300]
    return found.group(1), None


def _relative(root: Path, path: Path) -> str:
    return str(PurePosixPath(*path.relative_to(root).parts))


def _identity_key(root: str, relative: str) -> str:
    return os.path.normcase(root) + "\0" + relative.casefold()


def read_manifest(path: Path) -> tuple[dict[str, Any], list[ManifestEntry], dict[str, Any] | None]:
    """A manifest's header, entries and summary (None when it has none: an unfinished export)."""

    header: dict[str, Any] | None = None
    summary: dict[str, Any] | None = None
    entries: list[ManifestEntry] = []
    with path.open("r", encoding="utf-8") as stream:
        for line in stream:
            text = line.strip()
            if not text:
                continue
            try:
                document = json.loads(text)
            except ValueError:
                continue
            if not isinstance(document, dict):
                continue
            kind = document.get("kind")
            if kind == MANIFEST_KIND:
                header = document
            elif kind == "file":
                entry = ManifestEntry.from_document(document)
                if entry is not None:
                    entries.append(entry)
            elif kind == "summary":
                summary = document
    if header is None or header.get("version") != MANIFEST_VERSION:
        raise ValueError(f"{path} is not a BeatNeat library manifest (version 1).")
    return header, entries, summary


def export_manifest(
    roots: Sequence[Path],
    output: Path,
    *,
    scope: ManifestScope,
    decode_lossless: bool,
    ffmpeg: str | None,
    reuse_from: Path | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Progress | None = None,
    hash_files: bool = True,
    count_first: bool = False,
) -> dict[str, Any]:
    """Write the manifest of ``roots`` to ``output`` (see the module).

    0.8.37 part QX (the scheduled check): ``hash_files`` False records a new or changed file's
    size and modification time only (``sha256`` null; an unchanged file keeps its earlier
    entry); ``count_first`` lists every file before the first is read, so the progress names
    the share of the whole scope."""

    if output.exists():
        raise ValueError(f"{output} exists; a manifest never replaces a file.")
    partial = output.with_name(output.name + ".partial")
    started = time.monotonic()
    known: dict[str, ManifestEntry] = {}
    resumed = False
    if partial.exists():
        _header, entries, _summary = read_manifest(partial)
        known.update((_identity_key(entry.root, entry.relative), entry) for entry in entries)
        resumed = True
    reused_from: dict[str, ManifestEntry] = {}
    if reuse_from is not None:
        _header, entries, _summary = read_manifest(reuse_from)
        reused_from.update((_identity_key(entry.root, entry.relative), entry) for entry in entries)
    decode = decode_lossless and ffmpeg is not None and hash_files
    header = {
        "kind": MANIFEST_KIND,
        "version": MANIFEST_VERSION,
        "created_at": datetime.now(UTC).isoformat(),
        "roots": [str(root) for root in roots],
        "scope": scope,
        "decoded_md5": DECODER if decode else None,
        "decoded_md5_skipped": (
            "ffmpeg was not found" if decode_lossless and ffmpeg is None else None
        ),
    }
    tally = _Tally()
    cancelled = False
    total: int | None = None
    # 0.8.37 part QX: a stop is remembered once seen, so a walk that ended early on it is never
    # taken for the whole Library (the manifest would be "complete" without the files after it).
    stop_seen = False

    def stopping() -> bool:
        nonlocal stop_seen
        if not stop_seen and is_cancelled is not None and is_cancelled():
            stop_seen = True
        return stop_seen

    listed: Iterable[tuple[Path, Path]] = walk(roots, scope=scope, is_cancelled=stopping)
    if count_first:
        if progress is not None:
            progress(0, None, "Manifest: counting the files")
        files = list(listed)
        total = len(files)
        listed = [] if stop_seen else files
    temporary = output.with_name(output.name + ".writing")
    # The ".writing" file is this export's own scratch output (a crashed export's is rewritten).
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(header, sort_keys=True) + "\n")
        for root, path in listed:
            if stopping():
                break
            try:
                found = path.stat(follow_symlinks=False)
            except OSError as error:
                tally.errors.append({"path": str(path), "error": str(error)[:300]})
                continue
            if not stat.S_ISREG(found.st_mode) or (
                getattr(found, "st_file_attributes", 0) & _REPARSE_POINT
            ):
                continue
            relative = _relative(root, path)
            key = _identity_key(str(root), relative)
            entry = known.get(key) or reused_from.get(key)
            if entry is not None and (
                entry.size != found.st_size
                or entry.mtime_ns != found.st_mtime_ns
                # A sizes-only entry is hashed once a manifest records hashes.
                or (hash_files and entry.sha256 is None and found.st_size > 0)
            ):
                entry = None
            if entry is not None and key not in known:
                tally.reused += 1
            if entry is None:
                digest: str | None = None
                if hash_files:
                    try:
                        digest = sha256_of(path, is_cancelled=stopping)
                    except OSError as error:
                        tally.errors.append({"path": str(path), "error": str(error)[:300]})
                        continue
                    if digest is None:
                        break
                md5: str | None = None
                problem: str | None = None
                if decode and found.st_size > 0 and lossless(path):
                    md5, problem = decoded_md5(str(ffmpeg), path)
                entry = ManifestEntry(
                    root=str(root),
                    relative=relative,
                    size=found.st_size,
                    mtime_ns=found.st_mtime_ns,
                    sha256=digest,
                    decoded_md5=md5,
                    decode_error=problem,
                )
            stream.write(json.dumps(entry.document(), sort_keys=True) + "\n")
            tally.files += 1
            tally.bytes += entry.size
            tally.zero_length += entry.size == 0
            tally.decoded += entry.decoded_md5 is not None
            if progress is not None and tally.files % 50 == 0:
                progress(tally.files, total, f"Manifest: {tally.files:,} files")
        cancelled = stop_seen
        summary = {
            "kind": "summary",
            "complete": not cancelled,
            "files": tally.files,
            "bytes": tally.bytes,
            "zero_length": tally.zero_length,
            "decoded_md5": tally.decoded,
            "reused_entries": tally.reused,
            "errors": tally.errors[:MAX_LISTED],
            "error_count": len(tally.errors),
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }
        stream.write(json.dumps(summary, sort_keys=True) + "\n")
    if cancelled:
        # The partial file keeps what was hashed; the next export of the same output goes on.
        os.replace(temporary, partial)
        where = partial
    else:
        try:
            os.link(temporary, output)
        except OSError:
            if output.exists():
                raise ValueError(f"{output} appeared while the manifest was written.") from None
            os.replace(temporary, output)
        else:
            temporary.unlink()
        if partial.exists():
            partial.unlink()
        where = output
    return {
        **summary,
        "path": str(where),
        "resumed": resumed,
        "cancelled": cancelled,
        "scope": scope,
        "roots": header["roots"],
        "decoded_md5_method": header["decoded_md5"],
        "decoded_md5_skipped": header["decoded_md5_skipped"],
    }


def verify_manifest(
    manifest: Path,
    *,
    against_root: Path | None = None,
    depth: VerifyDepth = "full",
    ffmpeg: str | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Progress | None = None,
) -> dict[str, Any]:
    """Check every entry of ``manifest`` against its root or ``against_root`` (read-only)."""

    started = time.monotonic()
    header, entries, summary = read_manifest(manifest)
    counts: dict[str, int] = {}
    problems: list[dict[str, Any]] = []
    checked_bytes = 0
    cancelled = False
    total = len(entries)
    for index, entry in enumerate(entries, start=1):
        if is_cancelled is not None and is_cancelled():
            cancelled = True
            break
        base = against_root if against_root is not None else Path(entry.root)
        target = base.joinpath(*PurePosixPath(entry.relative).parts)
        status, detail = _check(entry, target, depth=depth, ffmpeg=ffmpeg)
        counts[status] = counts.get(status, 0) + 1
        if status != "ok" and len(problems) < MAX_LISTED:
            problems.append(
                {"path": str(target), "relative": entry.relative, "status": status, **detail}
            )
        if status not in {"missing"}:
            checked_bytes += entry.size
        if progress is not None and index % 50 == 0:
            progress(index, total, f"Verified {index:,} of {total:,}")
    return {
        "manifest": str(manifest),
        "manifest_created_at": header.get("created_at"),
        "manifest_complete": None if summary is None else summary.get("complete"),
        "against_root": None if against_root is None else str(against_root),
        "depth": depth,
        "entries": total,
        "checked": sum(counts.values()),
        "counts": dict(sorted(counts.items())),
        "ok": counts.get("ok", 0) == total and not cancelled,
        "problems": problems,
        "problem_count": sum(value for key, value in counts.items() if key != "ok"),
        "bytes_checked": checked_bytes,
        "cancelled": cancelled,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "read_only": True,
    }


def _check(
    entry: ManifestEntry, target: Path, *, depth: VerifyDepth, ffmpeg: str | None
) -> tuple[str, dict[str, Any]]:
    try:
        found = target.stat()
    except OSError:
        return "missing", {}
    if found.st_size == 0 and entry.size > 0:
        return "zero_length", {"expected_size": entry.size}
    if found.st_size != entry.size:
        return "size_mismatch", {"expected_size": entry.size, "size": found.st_size}
    if depth == "sizes":
        return "ok", {}
    try:
        digest = sha256_of(target)
    except OSError as error:
        return "unreadable", {"error": str(error)[:300]}
    if entry.sha256 is not None and digest != entry.sha256:
        detail: dict[str, Any] = {"expected_sha256": entry.sha256, "sha256": digest}
        if entry.decoded_md5 is not None and ffmpeg is not None:
            md5, problem = decoded_md5(ffmpeg, target)
            if md5 == entry.decoded_md5:
                # The bytes differ (tags) but the decoded audio is the same.
                return "tags_differ_audio_same", detail
            detail.update(decoded_md5=md5, decode_error=problem)
            return "decoded_md5_mismatch", detail
        return "sha256_mismatch", detail
    return "ok", {}


__all__ = [
    "DECODER",
    "LOSSLESS_SUFFIXES",
    "MANIFEST_KIND",
    "MANIFEST_VERSION",
    "ManifestEntry",
    "decoded_md5",
    "export_manifest",
    "lossless",
    "read_manifest",
    "sha256_of",
    "verify_manifest",
    "walk",
]
