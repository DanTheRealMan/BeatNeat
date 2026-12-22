"""Dated evidence for a read-only file check, separate from any mutation authority."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from sqlite3 import Connection
from typing import TYPE_CHECKING, Any

from beatneat.application import library_manifest as manifest
from beatneat.application.file_checks import check_version
from beatneat.application.manifest_check import KEEP_MANIFESTS, check_folder, complete_manifests
from beatneat.db import sqlite_library
from beatneat.db.engine import SessionFactory
from beatneat.db.file_comparisons import File, path_key
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.written_twin_repository import WrittenTwinRepository

if TYPE_CHECKING:
    from beatneat.application.comparison_history import History


def timestamp(value: object) -> int:
    try:
        moment = datetime.fromisoformat(str(value))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        stamp = int(moment.timestamp() * 1e9)
    except (ValueError, OSError, OverflowError):
        return 0
    return stamp if 0 < stamp < 2**63 else 0


def _digest(value: object) -> bytes | None:
    if isinstance(value, str) and re.fullmatch("[A-Fa-f0-9]{64}", value):
        return bytes.fromhex(value)
    return None


@dataclass(frozen=True, slots=True)
class Evidence:
    size: int | None = None
    mtime: int | None = None
    whole: bytes | None = None
    source: str | None = None
    at: int | None = None
    audio: bytes | None = None
    version: int | None = None
    audio_at: int | None = None
    conflict: bool = False

    @classmethod
    def saved(cls, row: Mapping[str, Any]) -> Evidence:
        return cls(
            row.get("size_bytes"),
            row.get("modified_time_ns"),
            row.get("sha256"),
            row.get("source"),
            row.get("recorded_at_ns"),
            row.get("audio_sha256"),
            row.get("audio_version"),
            row.get("audio_at_ns"),
            conflict=row.get("outcome") == "conflict",
        )

    def for_save(self) -> dict[str, Any]:
        return dict(
            size_bytes=self.size,
            modified_time_ns=self.mtime,
            sha256=self.whole,
            source=self.source,
            recorded_at_ns=self.at,
            audio_sha256=self.audio,
            audio_version=self.version,
            audio_at_ns=self.audio_at,
        )


def _stage(db: Connection, path: Path, poll: Callable[[], None]) -> None:
    """Only publish a whole local check after seeing a matching, complete trailer.

    A manifest entry can supply evidence. It can never nominate a file to open.
    """
    with path.open("rb") as stream, db:
        count = 0
        line = stream.readline(262145)
        if len(line) > 262144:
            raise ValueError
        header = json.loads(line)
        if (
            not isinstance(header, dict)
            or header.get("kind") != manifest.MANIFEST_KIND
            or header.get("version") != manifest.MANIFEST_VERSION
        ):
            raise ValueError
        at = timestamp(header.get("created_at"))
        roots = header.get("roots")
        if not at or not isinstance(roots, list):
            raise ValueError
        while True:
            if count % 128 == 0:
                poll()
            line = stream.readline(262145)
            if not line or len(line) > 262144:
                raise ValueError
            item = json.loads(line)
            if not isinstance(item, dict):
                raise ValueError
            if item.get("kind") == "summary":
                if item.get("complete") is not True or item.get("files") != count or stream.read(1):
                    raise ValueError
                return
            if item.get("kind") != "file":
                raise ValueError
            count += 1
            entry = manifest.ManifestEntry.from_document(item)
            if entry is None or entry.root not in roots or not Path(entry.root).is_absolute():
                continue
            relative = PurePosixPath(entry.relative)
            digest = _digest(entry.sha256)
            if (
                digest is None
                or ".." in relative.parts
                or relative.is_absolute()
                or "\\" in entry.relative
                or ":" in entry.relative
                or "\x00" in entry.relative
                or type(item.get("size")) is not int
                or type(item.get("mtime_ns")) is not int
            ):
                continue
            key = normalize_path(Path(entry.root).joinpath(*relative.parts))
            db.execute(
                "INSERT INTO earlier VALUES (?,?,?,?,?)",
                (path_key(key), entry.size, entry.mtime_ns, digest, at),
            )


@contextmanager
def manifests(data_dir: Path, poll: Callable[[], None]) -> Iterator[Connection | None]:
    """Bound memory with a private temporary index. SQLite removes it on close."""
    paths = complete_manifests(check_folder(data_dir))[-KEEP_MANIFESTS:]
    if not paths:
        yield None
        return
    with closing(sqlite_library.connect("")) as db:
        db.execute("CREATE TABLE earlier (key BLOB,size INTEGER,mtime INTEGER,sha BLOB,at INTEGER)")
        db.execute("CREATE INDEX by_file ON earlier(key,size,mtime)")
        for path in paths:
            try:
                if not path.is_symlink():
                    _stage(db, path, poll)
            except (ValueError, OSError, OverflowError, RecursionError):
                continue
        yield db


def _duplicates(file: File, audio: bool) -> tuple[bytes | None, int | None]:
    kind = "audio_payload" if audio else "file_sha256"
    row = file.checks.get(kind)
    if (
        not row
        or row["size_bytes"] != file.size
        or row["modified_time_ns"] != file.mtime
        or row["check_version"] != check_version(kind, file.key)
    ):
        return None, None
    at = timestamp(row["checked_at"])
    try:
        value = json.loads(row["result"])
    except (ValueError, TypeError, RecursionError):
        return None, None
    if not at or not isinstance(value, dict):
        return None, None
    digest = _digest(value.get("digest" if audio else "whole"))
    return digest, at if digest else None


def earlier(file: File, db: Connection | None) -> Evidence:
    kept = Evidence.saved(file.saved)
    if kept.whole or kept.audio or kept.conflict:
        return kept
    whole, at = _duplicates(file, False)
    source = "duplicates" if whole else None
    if db is not None:
        for sha, stamp in db.execute(
            "SELECT sha,at FROM earlier WHERE key=? AND size=? AND mtime=? ORDER BY at",
            (path_key(file.key), file.size, file.mtime),
        ):
            if whole and sha != whole:
                return Evidence(conflict=True)
            if at is None or stamp < at:
                whole, at, source = sha, stamp, "manifest"
    if whole:
        return Evidence(file.size, file.mtime, whole, source, at)
    audio, stamp = _duplicates(file, True)
    if audio:
        return Evidence(
            file.size,
            file.mtime,
            audio=audio,
            version=check_version("audio_payload", file.key),
            audio_at=stamp,
        )
    return Evidence()


def journal_proves(
    factory: SessionFactory, file: File, record: Evidence, size: int, digest: bytes, proven: History
) -> bool:
    """Walk exact, committed, not undone writes and verified moves of this track."""
    if record.whole is None or record.size is None or not record.at:
        return False
    before = (record.size, record.whole.hex())
    stamp = record.at
    with factory() as session:
        history = WrittenTwinRepository(session)
        for _ in range(32):
            steps: list[tuple[int, str, int]] = []
            for event in history.events_from(*before):
                at = timestamp(event.occurred_at)
                path = normalize_path(event.before.path)
                if (
                    event.inventory_record_id != file.id
                    or normalize_path(event.after.path) != path
                    or at < stamp
                ):
                    continue
                if path != file.key:
                    moved = proven.moved(path, file.key, *event.after.key, at)
                    if moved is None:
                        continue
                    at = moved
                steps.append((*event.after.key, at))
            steps.extend(proven.steps(file.key, *before, stamp))
            if len(steps) != 1:
                return False
            length, sha, stamp = steps[0]
            before = (length, sha)
            if before == (size, digest.hex()):
                return True
    return False


def agreement(file: File) -> str | None:
    """An explicit agreement names exactly one displayed save and its earlier evidence."""
    if not file.saved.get("observed_sha256") or file.saved.get("last_problem"):
        return None
    row = file.saved
    values = [
        file.id,
        file.key,
        row["checked_at_ns"],
        row["outcome"],
        row["observed_size"],
        row["observed_mtime_ns"],
        row["observed_sha256"].hex(),
        (row["sha256"] or b"").hex(),
        (row["audio_sha256"] or b"").hex(),
    ]
    # Generation zero is an untouched pre-upgrade row. Preserve its existing single-file token.
    if row["generation"]:
        values.append(row["generation"])
    return str(file.id) + "-" + hashlib.sha256(json.dumps(values).encode()).hexdigest()
