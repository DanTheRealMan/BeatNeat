"""v0.7.27: a failed tag Undo never leaves its hidden ".undo-stage" copy in the Library.

Example: a tag Undo failed after it staged the backup beside the file and ended
RECOVERED_NOT_PROMOTED, leaving
".Michael Schenker Group - Into the Arena.<operation>.undo-stage.mp3" in the Library: a hidden copy
that Plex never shows and a Library scan inventoried as a track. Apply and artwork Undo already
removed their operation-owned stage; the tag Undo now does too (retrying a brief sharing
violation), and names a stage it still cannot remove in its error. The Undo stays
RECOVERED_NOT_PROMOTED then: RECOVERY_REQUIRED would block every later Undo of the Apply.
"""

from __future__ import annotations

import os
from pathlib import Path, PureWindowsPath
from typing import IO

import pytest
from tests.retry_clock import clock_with_sleep
from tests.unit.application.test_metadata_mutation import (
    _approve_manifest,
    _complete_projection,
    _decision_id,
    _identity,
    _managed_values,
    _write_source,
)

import beatneat.application.metadata_mutation as mutation_module
from beatneat.application import filesystem_safety
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
    MetadataMutationReceipt,
)
from beatneat.application.mutation_plan import MutationAuthorization, build_mutation_manifest
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore

_NAME = "Michael Schenker Group - Into the Arena.mp3"


def _applied(
    tmp_path: Path,
) -> tuple[Path, FileTransactionEventStore, MetadataMutationExecutor, MetadataMutationReceipt]:
    library_root = tmp_path / "library"
    source = library_root / "M-P" / _NAME
    _write_source(source)
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("decision-undo-stage"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("M-P") / _NAME,
        backup_root=(tmp_path / "backups").resolve(),
    )
    _approve_manifest(store, manifest)
    executor = MetadataMutationExecutor(event_store=store)
    receipt = executor.apply(
        manifest=manifest,
        authorization=MutationAuthorization(manifest.manifest_id, True, False, "candidate-1"),
    )
    _complete_projection(store, receipt.operation_id)
    return source, store, executor, receipt


def _fail_undo_promotion(monkeypatch: pytest.MonkeyPatch) -> None:
    """The SMB share refuses the in-place replace, as a file Plex holds open can."""

    real_replace = mutation_module.exact_files.replace

    def refuse(source: Path | str, target: Path | str, **proof) -> None:
        if str(source).endswith(".undo-stage.mp3"):  # the promotion, not the staging copy
            raise PermissionError("synthetic sharing violation")
        real_replace(source, target, **proof)

    monkeypatch.setattr(mutation_module.exact_files, "replace", refuse)


class _HeldStage:
    """Another program holds the staged copy open, so nobody can delete it.

    Windows: a real open handle (it does not share deletion). Elsewhere an open file can always be
    deleted, so the refusal is synthetic there.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, refusals: int | None = None) -> None:
        self.attempts: list[str] = []
        self._refusals = refusals
        self._handle: IO[bytes] | None = None
        remove, unlink = filesystem_safety._open_shared_delete_descriptor, Path.unlink

        def by_handle(path: Path) -> int:
            self._attempted(path)
            return remove(path)

        def by_name(path: Path, missing_ok: bool = False) -> None:
            if self._attempted(path):
                raise PermissionError("synthetic lock on the stage")
            unlink(path, missing_ok=missing_ok)

        if os.name == "nt":
            monkeypatch.setattr(filesystem_safety, "_open_shared_delete_descriptor", by_handle)
        else:
            monkeypatch.setattr(Path, "unlink", by_name)

    def _attempted(self, path: Path) -> bool:
        if not path.name.endswith(".undo-stage.mp3"):
            return False
        if len(self.attempts) == self._refusals:
            self.release()
            return False
        if self._handle is None:
            self._handle = path.open("rb")
        self.attempts.append(path.name)
        return True

    def release(self) -> None:
        if self._handle is not None:
            self._handle.close()
            self._handle = None


def _hidden(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.iterdir() if path.name.startswith("."))


def test_a_failed_undo_removes_its_stage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source, store, executor, receipt = _applied(tmp_path)
    applied = source.read_bytes()
    _fail_undo_promotion(monkeypatch)

    with pytest.raises(MetadataMutationError, match="Undo failed safely"):
        executor.undo(receipt)

    assert source.read_bytes() == applied
    assert _hidden(source.parent) == []
    latest = store.list_recent(limit=1)[0]
    assert latest.transaction_kind == "file_undo"
    events = [event.event_type for event in store.load_transaction(latest.operation_id)]
    assert events == [
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "RECOVERY_INTENT",
        "RECOVERED_NOT_PROMOTED",
    ]
    assert Path(str(latest.payload["staged"])).name.endswith(".undo-stage.mp3")


def test_a_stage_that_cannot_be_removed_is_named_and_undo_stays_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, store, executor, receipt = _applied(tmp_path)
    applied = source.read_bytes()
    _fail_undo_promotion(monkeypatch)
    monkeypatch.setattr(mutation_module, "time", clock_with_sleep())
    held = _HeldStage(monkeypatch)

    with pytest.raises(MetadataMutationError, match="could not be removed") as raised:
        executor.undo(receipt)

    stage = _hidden(source.parent)
    assert len(stage) == 1 and stage[0] in str(raised.value)
    assert "can be deleted" in str(raised.value)
    # A reader can hold the stage through five retries. The five sleeps total 1.55 s.
    assert len(held.attempts) == 6
    held.release()
    assert source.read_bytes() == applied
    latest = store.list_recent(limit=1)[0]
    assert latest.event_type == "RECOVERED_NOT_PROMOTED"
    monkeypatch.undo()

    # The Apply can still be undone.
    executor.undo(receipt)
    assert source.read_bytes() != applied


def test_a_brief_sharing_violation_on_the_stage_is_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, _store, executor, receipt = _applied(tmp_path)
    _fail_undo_promotion(monkeypatch)
    monkeypatch.setattr(mutation_module, "time", clock_with_sleep())
    held = _HeldStage(monkeypatch, refusals=1)

    with pytest.raises(MetadataMutationError, match="Undo failed safely"):
        executor.undo(receipt)

    assert len(held.attempts) == 1 and _hidden(source.parent) == []


def test_another_file_at_the_name_of_the_stage_is_kept_and_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.67: only our own copy is deleted. The person is told to look at any other file."""

    source, _store, executor, receipt = _applied(tmp_path)

    def replaced(stage: Path | str, target: Path | str, **proof) -> None:
        if str(stage).endswith(".undo-stage.mp3"):
            Path(stage).rename(tmp_path / "ours.mp3")
            Path(stage).write_bytes(b"another program's file")
            raise PermissionError("synthetic sharing violation")
        real_replace(stage, target, **proof)

    real_replace = mutation_module.exact_files.replace
    monkeypatch.setattr(mutation_module.exact_files, "replace", replaced)
    monkeypatch.setattr(mutation_module, "time", clock_with_sleep())

    with pytest.raises(MetadataMutationError, match="could not be removed") as raised:
        executor.undo(receipt)

    (stage,) = _hidden(source.parent)
    assert (source.parent / stage).read_bytes() == b"another program's file"
    assert stage in str(raised.value) and "Check that file" in str(raised.value)


def test_a_replacement_at_the_stage_name_survives_cleanup_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, _store, executor, receipt = _applied(tmp_path)
    _fail_undo_promotion(monkeypatch)
    held = _HeldStage(monkeypatch, refusals=1)
    replacement = tmp_path / "unrelated.mp3"
    replacement.write_bytes(b"another program's file")

    def swap_stage(_delay: float) -> None:
        if held.attempts and replacement.exists():
            held.release()
            replacement.replace(source.parent / held.attempts[0])

    monkeypatch.setattr(mutation_module, "time", clock_with_sleep(swap_stage))
    with pytest.raises(MetadataMutationError, match="could not be removed"):
        executor.undo(receipt)
    (stage,) = _hidden(source.parent)
    assert (source.parent / stage).read_bytes() == b"another program's file"
