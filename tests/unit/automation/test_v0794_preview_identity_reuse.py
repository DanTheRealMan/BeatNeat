"""0.7.94 (part A, F4): hash and preview each file once per write round.

Each written file was read in full 6-8 times over the NAS (the freeze, the plan's preview, the
batch's confirmation preview, the transaction). With ``full_auto_preview_identity_reuse``
``size_mtime_memo`` a preview takes the SHA-256 (and the write rehearsal) an earlier step
computed for exactly the file's size and modification time; the transaction still verifies the
bytes before it promotes a write.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0782_tranche_jobs import Library

from beatneat.application.written_twin import (
    remember_source_sha256,
    remembered_source_sha256,
)
from beatneat.automation import service as service_module


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Library]:
    opened = Library(tmp_path, monkeypatch, "reuse")
    try:
        yield opened
    finally:
        opened.close()


def _count_reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    reads: list[str] = []
    original = service_module._capture_full_auto_preview_identity

    def counting(source: Path, **kwargs: Any) -> Any:
        reads.append(str(source))
        return original(source, **kwargs)

    monkeypatch.setattr(service_module, "_capture_full_auto_preview_identity", counting)
    return reads


def test_the_confirmation_preview_takes_the_plans_hashes(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _count_reads(monkeypatch)
    service = library.service
    plan = service.preview_full_auto_batches(library.paths[:2])
    planned_reads = len(reads)
    (batch,) = plan["batches"]
    confirmation = service.preview_full_auto([Path(path) for path in batch["paths"]])
    assert len(reads) == planned_reads  # nothing read again
    assert confirmation["preview_id"] == batch["confirmation_id"]
    for source in confirmation["preview"]["sources"]:
        assert source["sha256"] == hashlib.sha256(Path(source["path"]).read_bytes()).hexdigest()


def test_a_changed_modification_time_is_hashed_again(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _count_reads(monkeypatch)
    service = library.service
    service.preview_full_auto(library.paths[:1])
    before = len(reads)
    stat = library.paths[0].stat()
    os.utime(library.paths[0], ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    service.preview_full_auto(library.paths[:1])
    assert len(reads) == before + 1


def test_rehash_reads_every_file_again(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    library.service.update_settings({"full_auto_preview_identity_reuse": "rehash"})
    reads = _count_reads(monkeypatch)
    library.service.preview_full_auto(library.paths[:2])
    library.service.preview_full_auto(library.paths[:2])
    assert len(reads) == 4


def test_the_write_rehearsal_is_remembered_per_snapshot(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    rehearsed: list[str] = []
    original = service_module.identity_write_refusal

    def counting(path: Path) -> Any:
        rehearsed.append(str(path))
        return original(path)

    monkeypatch.setattr(service_module, "identity_write_refusal", counting)
    library.service.preview_full_auto(library.paths[:2])
    first = len(rehearsed)
    library.service.preview_full_auto(library.paths[:2])
    assert len(rehearsed) == first


def test_the_memo_binds_the_preview_and_rehash_reads_the_file(library: Library) -> None:
    """The memo is what binds a reused preview (a SHA-256 remembered for exactly the file's size
    and modification time); with rehash the file's own bytes do. The write itself always hashes
    the bytes it reads (its transaction's source identity) and verifies them before promotion."""

    service = library.service
    target = library.paths[0]
    stat = target.stat()
    actual = hashlib.sha256(target.read_bytes()).hexdigest()
    remember_source_sha256(
        target, size_bytes=stat.st_size, modified_time_ns=stat.st_mtime_ns, sha256="0" * 64
    )
    assert remembered_source_sha256(
        target, size_bytes=stat.st_size, modified_time_ns=stat.st_mtime_ns
    ) == ("0" * 64)
    assert service.preview_full_auto([target])["preview"]["sources"][0]["sha256"] == "0" * 64
    service.update_settings({"full_auto_preview_identity_reuse": "rehash"})
    assert service.preview_full_auto([target])["preview"]["sources"][0]["sha256"] == actual
    # The rehash remembered the file's own SHA-256 again.
    assert (
        remembered_source_sha256(target, size_bytes=stat.st_size, modified_time_ns=stat.st_mtime_ns)
        == actual
    )
