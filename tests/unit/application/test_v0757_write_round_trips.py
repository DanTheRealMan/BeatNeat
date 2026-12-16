"""0.7.57: a metadata Apply asks the file system less, with every check kept.

On a NAS share every round trip costs: an open about 9.5 ms, an attribute query 1.4 ms
(a read-only measurement). The reparse-point check asked ``exists()``,
``is_symlink()`` and ``lstat()`` for every component of five paths at the start of each Apply and
again before every identity read; the staged write read the backup's tags a second time for the
preservation invariant right after the journal had read them for the before-state.
"""

from __future__ import annotations

import os
from pathlib import Path, PureWindowsPath

import pytest
from tests.unit.application.test_metadata_mutation import (
    _approve_manifest,
    _complete_projection,
    _decision_id,
    _identity,
    _managed_values,
    _write_source,
)

import beatneat.application.metadata_mutation as mutation_module
import beatneat.audio.tag_preservation as preservation_module
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
    _assert_no_reparse_components,
)
from beatneat.application.mutation_plan import MutationAuthorization, build_mutation_manifest
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore


def test_the_reparse_check_asks_one_lstat_per_component(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "a" / "b" / "missing" / "file.mp3"
    (tmp_path / "a" / "b").mkdir(parents=True)
    calls: list[str] = []
    original = os.stat

    def counted(path: object, *args: object, **kwargs: object) -> os.stat_result:
        # Path.lstat() is os.stat(..., follow_symlinks=False); a following stat is exists().
        assert kwargs.get("follow_symlinks") is False, "only lstat is asked"
        calls.append(str(path))
        return original(path, *args, **kwargs)  # type: ignore[arg-type]

    def forbidden(*_args: object, **_kwargs: object) -> bool:
        raise AssertionError("exists()/is_symlink() are extra round trips")

    with monkeypatch.context() as patch:
        patch.setattr(os, "stat", counted)
        patch.setattr(Path, "exists", forbidden)
        patch.setattr(Path, "is_symlink", forbidden)
        _assert_no_reparse_components(target)

    # The file, its missing folder (skipped) and every existing parent: one call each.
    assert len(calls) == len(target.parents) + 1


@pytest.mark.skipif(os.name != "nt", reason="Junctions are NTFS reparse points (Windows only).")
def test_the_reparse_check_still_refuses_a_junction_and_skips_missing_parts(
    tmp_path: Path,
) -> None:
    import _winapi

    outside = tmp_path / "outside"
    outside.mkdir()
    linked = tmp_path / "library" / "linked"
    linked.parent.mkdir()
    _winapi.CreateJunction(str(outside), str(linked))  # type: ignore[attr-defined]

    with pytest.raises(MetadataMutationError, match="reparse-point"):
        _assert_no_reparse_components(linked / "file.mp3")
    with pytest.raises(MetadataMutationError, match="reparse-point"):
        _assert_no_reparse_components(linked)
    _assert_no_reparse_components(tmp_path / "library" / "not-yet" / "file.mp3")


def test_an_apply_reads_the_backup_tags_once_for_the_journal_and_the_invariant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library_root = tmp_path / "library"
    source = library_root / "source.mp3"
    _write_source(source)
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("v0757-one-capture"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("source.mp3"),
        backup_root=(tmp_path / "backups").resolve(),
    )
    _approve_manifest(store, manifest)
    captured: list[str] = []
    original = preservation_module.capture

    def counted(path: object, suffix: str | None = None) -> preservation_module.TagSnapshot:
        captured.append(Path(str(path)).name)
        return original(path, suffix)  # type: ignore[arg-type]

    monkeypatch.setattr(preservation_module, "capture", counted)

    receipt = MetadataMutationExecutor(event_store=store).apply(
        manifest=manifest,
        authorization=MutationAuthorization(manifest.manifest_id, True, False, "candidate-1"),
    )
    _complete_projection(store, receipt.operation_id)

    # The backup once (journal before-state and preservation invariant), the staged copy once.
    assert captured.count("source.mp3") == 1
    assert len(captured) == 2
    prepared = store.load_transaction(receipt.operation_id)[1]
    assert prepared.event_type == "PREPARED"
    assert "tag_before_state" in prepared.payload
    assert str(receipt.after.sha256_hex) != str(receipt.before.sha256_hex)


def test_without_the_journal_before_state_the_staged_write_reads_the_tags_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library_root = tmp_path / "library"
    source = library_root / "source.mp3"
    _write_source(source)
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("v0757-no-journal"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("source.mp3"),
        backup_root=(tmp_path / "backups").resolve(),
    )
    _approve_manifest(store, manifest)
    monkeypatch.setattr(mutation_module, "journal_tag_before_state_enabled", lambda _s: False)
    captured: list[str] = []
    original = preservation_module.capture

    def counted(path: object, suffix: str | None = None) -> preservation_module.TagSnapshot:
        captured.append(Path(str(path)).name)
        return original(path, suffix)  # type: ignore[arg-type]

    monkeypatch.setattr(preservation_module, "capture", counted)

    receipt = MetadataMutationExecutor(event_store=store).apply(
        manifest=manifest,
        authorization=MutationAuthorization(manifest.manifest_id, True, False, "candidate-1"),
    )

    assert captured.count("source.mp3") == 1
    assert "tag_before_state" not in store.load_transaction(receipt.operation_id)[1].payload
