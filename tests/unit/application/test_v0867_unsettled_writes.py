"""A failed startup check protects only the files its interrupted change names."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.unit.application import test_artwork_mutation as art
from tests.unit.application import test_pending_artwork_recovery as covers
from tests.unit.application import test_pending_file_recovery as songs
from tests.unit.application.test_album_cover_plan import saved_album
from tests.unit.application.test_v0760_bounded_staging import _approve, _manifest
from tests.unit.automation.test_kodi_album_cover_files import _execute, _preview
from tests.unit.automation.test_review_album_cover_recovery import OLD, _cut, _save

from beatneat import cli
from beatneat.application import artwork_recovery, file_recovery, volume_reachability
from beatneat.application import pending_file_recovery as guard
from beatneat.application.album_cover_transactions import AlbumCoverTransactions
from beatneat.application.artwork_mutation import ArtworkMutationError
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
)
from beatneat.application.recovery_check import RecoveryCheckService


def _fail(*args: object, **kwargs: object) -> None:
    raise RuntimeError("synthetic recovery failure")


def test_an_individual_song_failure_refuses_new_reviewed_tags_until_settled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, head, path = songs._cut(tmp_path, monkeypatch, undo=False)
    factory = store.session_factory
    lease = None
    try:
        original = path.read_bytes()
        with monkeypatch.context() as patch:
            patch.setattr(file_recovery, "settle_open_file", _fail)
            service = SimpleNamespace(
                engine=factory.kw["bind"], session_factory=factory, paths=None, activity=None
            )
            lease = cli._start_writer_lease(service, "automation API server", "test")
        assert lease.held
        report = service.writer_readiness.document()["recovery"]["summary"]
        (failed,) = report["transactions"]["file_failures"]
        assert failed["operation_id"] == head.operation_id
        manifest = _manifest(tmp_path, path.name, label="fresh review")
        approval = _approve(factory, manifest, "another", 2)
        executor = MetadataMutationExecutor(event_store=store)
        with pytest.raises(MetadataMutationError, match=r"tag change.*open"):
            executor.apply(manifest=manifest, authorization=approval)
        guard.guard_file_paths(factory, [path.with_name("Other.mp3")])
        assert path.read_bytes() == original
        assert store.list_incomplete() == (head,)
        file_recovery.recover_file_transactions(store)
        executor.apply(manifest=manifest, authorization=approval)
        assert path.read_bytes() != original
    finally:
        if lease is not None:
            lease.stop()
        factory.kw["bind"].dispose()


def test_a_failed_recheck_holds_only_its_unresolved_file_until_a_later_proof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, head, path = songs._cut(tmp_path, monkeypatch, undo=False)
    factory = store.session_factory
    try:
        aside = path.with_suffix(".aside")
        path.rename(aside)
        file_recovery.recover_file_transactions(store)
        assert store.load_transaction(head.operation_id)[-1].event_type == "RECOVERY_REQUIRED"
        with monkeypatch.context() as patch:
            patch.setattr(file_recovery, "_recheck_required", _fail)
            run = file_recovery.recover_file_transactions(store)
        assert [f.operation_id for f in run.failed] == [head.operation_id]
        guard.remember_unsettled_changes(factory, (f.operation_id for f in run.failed))
        aside.rename(path)
        with pytest.raises(ValueError, match=r"tag change.*open"):
            guard.guard_file_paths(factory, [path])
        guard.guard_file_paths(factory, [path.with_name("Other.mp3")])
        file_recovery.recover_file_transactions(store)
        assert store.load_transaction(head.operation_id)[-1].event_type == "RECOVERED_NOT_PROMOTED"
        guard.guard_file_paths(factory, [path])
    finally:
        factory.kw["bind"].dispose()


def test_a_mark_releases_the_hold_and_undo_restores_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, head, path = songs._cut(tmp_path, monkeypatch, undo=False)
    factory = store.session_factory
    try:
        monkeypatch.setattr(volume_reachability, "volume_answers", lambda *_a, **_kw: False)
        file_recovery.recover_file_transactions(store)
        guard.remember_unsettled_changes(factory, ())
        checks = RecoveryCheckService(factory)
        with pytest.raises(ValueError, match="waiting"):
            guard.guard_file_paths(factory, [path])
        checks.mark_resolved(head.operation_id, checks.check(head.operation_id).facts_token)
        guard.guard_file_paths(factory, [path])
        checks.undo(head.operation_id)
        with pytest.raises(ValueError, match="waiting"):
            guard.guard_file_paths(factory, [path])
    finally:
        factory.kw["bind"].dispose()


@pytest.mark.parametrize("index_failure", [False, True])
def test_an_open_picture_change_prevents_a_second_embedding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, index_failure: bool
) -> None:
    store, event, path = covers._cut(tmp_path, monkeypatch, False, "INTENT_RECORDED")
    factory = store.session_factory
    try:
        if index_failure:
            with monkeypatch.context() as patch, pytest.raises(RuntimeError):
                patch.setattr(guard, "pending_recoveries", _fail)
                guard.remember_unsettled_changes(factory, ())
        else:
            guard.remember_unsettled_changes(factory, ())
        original = path.read_bytes()
        provenance = art.ArtworkProvenance(
            **{**event.payload["artwork_provenance"], "context_id": "another-review"}
        )
        executor, proof, auth, _ = art._authorized_executor(
            tmp_path, path, store=store, provenance=provenance
        )

        def embed() -> None:
            executor.apply(
                source=path,
                artwork=art.EmbeddedArtwork(art._PNG, "image/png"),
                backup_directory=tmp_path / "backups",
                provenance=proof,
                authorization=auth,
            )

        with pytest.raises(ArtworkMutationError, match=r"cover change.*open"):
            embed()
        guard.guard_file_paths(factory, [path.with_name("Other.mp3")])
        assert path.read_bytes() == original
        assert store.list_events(event.operation_id)[-1] == event
        artwork_recovery.recover_artwork_transactions(store)
        embed()
        assert path.read_bytes() != original
    finally:
        factory.kw["bind"].dispose()


def test_an_open_folder_file_prevents_replacement_until_its_journal_settles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, path, device, data = saved_album(tmp_path)
    with closing(service):
        target = path.parent / "folder.jpg"
        target.write_bytes(OLD)
        receipt = _preview(service, path, device, True)["confirmation_id"]
        _cut(service, monkeypatch, "staged", _execute, receipt)
        factory = service.session_factory
        guard.remember_unsettled_changes(factory, ())
        with pytest.raises(ValueError, match=r"album cover.*open"):
            _save(service, path, device)
        guard.guard_file_paths(factory, [target.with_name("Other.jpg")])
        assert target.read_bytes() == OLD
        AlbumCoverTransactions(factory).recover_pending()
        _save(service, path, device)
        assert target.read_bytes() == data
