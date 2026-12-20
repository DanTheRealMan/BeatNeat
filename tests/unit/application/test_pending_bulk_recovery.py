"""Interrupted group recovery uses the exact saved members. Fixtures are synthetic."""

from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from tests.unit.application.test_bulk_metadata_mutation import (
    _authorize,
    _complete_projection,
    _setup_plan,
)

from beatneat.application.bulk_file_recovery import recover_bulk_file_transactions
from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationExecutor
from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.application.recovery_attention import _from_bulk
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore


def _interruption(tmp_path, completed, *, swapped=False, terminal=True):
    factory, plan = _setup_plan(tmp_path, count=2)
    groups = BulkFileTransactionEventStore(factory)
    files = FileTransactionEventStore(factory)
    batch = BulkMetadataMutationExecutor(
        event_store=groups,
        file_event_store=files,
        project=lambda op: _complete_projection(files, op),
    )
    parent = batch.apply(plan=plan, authorization=_authorize(plan))
    ids = [uuid4().hex, uuid4().hex]
    group = uuid4().hex
    payload = dict(
        plan_id=plan.plan_id,
        manifest_ids=[member.manifest.manifest_id for member in plan.members],
        member_operation_ids=[member.operation_id for member in parent.member_receipts],
        member_count=2,
        undo_operation_ids=ids[::-1] if swapped else ids,
    )
    kwargs = dict(
        operation_id=group,
        transaction_kind="bulk_file_undo",
        parent_operation_id=parent.operation_id,
        payload=payload,
    )
    head = groups.append(**kwargs, event_type="INTENT_RECORDED")
    for index in reversed(range(2 - completed, 2)):
        MetadataMutationExecutor(event_store=files).undo(
            parent.member_receipts[index], operation_id=ids[index], grouped=True
        )
        _complete_projection(files, ids[index])
    if terminal:
        head = groups.append(**kwargs, event_type="RECOVERY_REQUIRED")
    return groups, files, head, [m.manifest.source.path for m in plan.members]


def _recover(groups, files):
    return recover_bulk_file_transactions(
        event_store=groups,
        file_event_store=files,
        project=lambda op: _complete_projection(files, op),
    )


def _raw_commit(db, head, expression="payload_document"):
    db.exec_driver_sql(
        """INSERT INTO bulk_file_transaction_events (
           operation_id,event_index,parent_operation_id,transaction_kind,event_type,
           payload_document,occurred_at)
           SELECT operation_id,event_index+1,parent_operation_id,transaction_kind,
                  'RECOVERED_COMMITTED',"""
        + expression
        + """,occurred_at
             FROM bulk_file_transaction_events WHERE sequence=?""",
        (head.sequence,),
    )


@pytest.mark.parametrize(("completed", "swapped"), [(1, False), (2, True), (2, False)])
def test_old_bulk_undo_only_closes_matching_members(tmp_path, monkeypatch, completed, swapped):
    groups, files, head, paths = _interruption(tmp_path, completed, swapped=swapped)
    engine = groups.session_factory.kw["bind"]
    try:
        before = [path.read_bytes() for path in paths]
        monkeypatch.setattr(
            MetadataMutationExecutor, "undo", lambda *a, **kw: pytest.fail("redid Undo")
        )
        with engine.begin() as db, pytest.raises(IntegrityError):
            _raw_commit(db, head, "json_set(payload_document,'$.member_index',42)")
        proven = completed == 2 and not swapped
        if not proven:
            with engine.begin() as db, pytest.raises(IntegrityError):
                _raw_commit(db, head)
            with pytest.raises(ValueError):
                groups.append(
                    operation_id=head.operation_id,
                    transaction_kind=head.transaction_kind,
                    parent_operation_id=head.parent_operation_id,
                    payload=head.payload,
                    event_type="RECOVERED_COMMITTED",
                )
        result = _recover(groups, files)
        current = groups.load_transaction(head.operation_id)[-1]
        assert result.settled == int(proven)
        if proven:
            assert current.event_type == "RECOVERED_COMMITTED"
            assert current.payload == head.payload
            assert not groups.list_attention()
        else:
            assert current == head
            if not swapped:
                assert "1 of 2 songs" in _from_bulk(current, files).detail
                assert "1 still" in _from_bulk(current, files).detail
        assert not _recover(groups, files).settled
        assert [path.read_bytes() for path in paths] == before
    finally:
        engine.dispose()


def test_bulk_guard_round_trip(tmp_path):
    from alembic import command
    from alembic.config import Config
    from tests.migration_head import migration_scripts

    groups, _, head, _ = _interruption(tmp_path, 2)
    engine = groups.session_factory.kw["bind"]
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", str(engine.url).replace("%", "%%"))
    engine.dispose()
    try:
        command.downgrade(config, "0176_review_release_projection")
        with engine.begin() as db, pytest.raises(IntegrityError):
            _raw_commit(db, head)
        command.upgrade(config, "head")
        with engine.begin() as db:
            _raw_commit(db, head)
        assert groups.load_transaction(head.operation_id)[-1].event_type == "RECOVERED_COMMITTED"
    finally:
        engine.dispose()


def _interrupted_apply(tmp_path, monkeypatch):
    factory, plan = _setup_plan(tmp_path, count=2)
    groups = BulkFileTransactionEventStore(factory)
    files = FileTransactionEventStore(factory)
    batch = BulkMetadataMutationExecutor(
        event_store=groups,
        file_event_store=files,
        project=lambda op: _complete_projection(files, op),
    )
    append = groups.append

    def interrupt(**kwargs):
        result = append(**kwargs)
        if result.event_type == "MEMBER_COMMITTED":
            raise SystemExit
        return result

    with monkeypatch.context() as cut, pytest.raises(SystemExit):
        cut.setattr(groups, "append", interrupt)
        batch.apply(plan=plan, authorization=_authorize(plan))
    [head] = groups.list_incomplete()
    return groups, files, head, [m.manifest.source.path for m in plan.members]


@pytest.mark.parametrize("undo", [False, True])
@pytest.mark.parametrize("retry", ["startup", "button"])
def test_a_write_never_starts_group_restores(tmp_path, monkeypatch, undo, retry):
    from beatneat.application import volume_reachability
    from beatneat.application.activity_feed import _file_recovery_entries
    from beatneat.application.file_projection import FileProjectionService
    from beatneat.application.pending_file_recovery import guard_file_paths, retry_file_recovery
    from beatneat.db.pending_file_recovery import pending_recoveries

    groups, files, head, paths = (
        _interruption(tmp_path, 1, terminal=False)
        if undo
        else _interrupted_apply(tmp_path, monkeypatch)
    )
    factory = groups.session_factory
    try:
        before = [path.read_bytes() for path in paths]
        with monkeypatch.context() as offline:
            offline.setattr(volume_reachability, "volume_answers", lambda *a, **kw: False)
            summary = _recover(groups, files)
            assert not summary.recovery_required
            [waiting] = pending_recoveries(factory)
            assert waiting.family == "bulk" and waiting.event_sequence == head.sequence
            assert retry_file_recovery(factory, head.operation_id)["outcome"] == "waiting"
        label = "Bulk Undo" if undo else "Bulk Apply"
        [entry] = [
            e for e in _file_recovery_entries(factory) if head.operation_id in e.operation_ids
        ]
        assert label in entry.title and "Try again now" in entry.detail
        assert "next write" not in entry.detail
        with monkeypatch.context() as check:
            check.setattr(
                MetadataMutationExecutor, "undo", lambda *a, **kw: pytest.fail("restored group")
            )
            guard_file_paths(factory, [paths[0].with_name("unrelated.mp3")])
            for path in paths:
                with pytest.raises(ValueError, match=rf"interrupted {label}.*Try again now"):
                    guard_file_paths(factory, [path])
            assert groups.load_transaction(head.operation_id)[-1] == head
            assert [path.read_bytes() for path in paths] == before
        if retry == "button":
            monkeypatch.setattr(
                FileProjectionService, "project", lambda self, op: _complete_projection(files, op)
            )
            assert retry_file_recovery(factory, head.operation_id)["outcome"] == (
                "committed" if undo else "rolled_back"
            )
        else:
            _recover(groups, files)
        assert groups.load_transaction(head.operation_id)[-1].event_type == (
            "RECOVERED_COMMITTED" if undo else "RECOVERED_ROLLED_BACK"
        )
        assert not pending_recoveries(factory)
        assert paths[0].read_bytes() != before[0]
        assert paths[1].read_bytes() == before[1]
        with pytest.raises(ValueError, match="waiting"):
            retry_file_recovery(factory, head.operation_id)
    finally:
        factory.kw["bind"].dispose()


def test_busy_member_after_probe_keeps_group_open(tmp_path, monkeypatch):
    from beatneat.db.pending_file_recovery import pending_recoveries

    groups, files, head, _ = _interruption(tmp_path, 0, terminal=False)
    try:
        with monkeypatch.context() as locked:

            def busy(*args, **kwargs):
                raise PermissionError("locked")

            locked.setattr(MetadataMutationExecutor, "undo", busy)
            assert not _recover(groups, files).recovery_required
        assert groups.load_transaction(head.operation_id)[-1] == head
        assert pending_recoveries(groups.session_factory)[0].family == "bulk"
        assert _recover(groups, files).recovered_committed == 1
    finally:
        groups.session_factory.kw["bind"].dispose()


def test_projection_lock_retries_the_record_without_restoring_twice(tmp_path, monkeypatch):
    from beatneat.application.file_projection import FileProjectionService
    from beatneat.application.pending_file_recovery import retry_file_recovery

    groups, files, head, paths = _interruption(tmp_path, 1, terminal=False)
    try:

        def locked(op):
            raise PermissionError("projection read locked")

        result = recover_bulk_file_transactions(
            event_store=groups, file_event_store=files, project=locked
        )
        assert not result.recovery_required
        [first, _] = head.payload["undo_operation_ids"]
        assert files.load_transaction(first)[-1].event_type == "FILESYSTEM_COMMITTED"
        original = paths[0].stat().st_ino
        monkeypatch.setattr(
            MetadataMutationExecutor, "undo", lambda *a, **kw: pytest.fail("second Undo")
        )
        monkeypatch.setattr(
            FileProjectionService, "project", lambda self, op: _complete_projection(files, op)
        )
        assert (
            retry_file_recovery(groups.session_factory, head.operation_id)["outcome"] == "committed"
        )
        assert files.load_transaction(first)[-1].event_type == "COMMITTED"
        assert paths[0].stat().st_ino == original
    finally:
        groups.session_factory.kw["bind"].dispose()


def test_direct_settlement_refuses_a_closed_group_even_if_the_sequence_matches(
    tmp_path, monkeypatch
):
    from beatneat.application.bulk_file_recovery import settle_open_bulk

    groups, files, head, _ = _interruption(tmp_path, 1)
    try:
        monkeypatch.setattr(
            MetadataMutationExecutor, "undo", lambda *a, **kw: pytest.fail("closed group")
        )
        with pytest.raises(ValueError, match="group"):
            settle_open_bulk(
                head, groups, files, lambda op: pytest.fail("closed group"), retry=True
            )
    finally:
        groups.session_factory.kw["bind"].dispose()


def test_open_undo_retries_when_it_could_not_read_the_file_list(tmp_path, monkeypatch):
    from beatneat.application import bulk_file_recovery

    groups, files, head, paths = _interruption(tmp_path, 1, terminal=False)
    try:
        before = [path.read_bytes() for path in paths]

        def unavailable(*_args):
            raise OSError("Temporary read failure")

        with monkeypatch.context() as interrupted:
            interrupted.setattr(bulk_file_recovery, "bulk_paths", unavailable)
            assert _recover(groups, files).recovery_required == 1
        assert groups.load_transaction(head.operation_id)[-1] == head
        assert [path.read_bytes() for path in paths] == before
        assert _recover(groups, files).recovered_committed == 1
    finally:
        groups.session_factory.kw["bind"].dispose()


def test_open_undo_with_wrong_parent_never_resumes(tmp_path, monkeypatch):
    groups, files, head, _ = _interruption(tmp_path, 1, swapped=True, terminal=False)
    try:
        monkeypatch.setattr(
            MetadataMutationExecutor, "undo", lambda *a, **kw: pytest.fail("wrong parent")
        )
        assert _recover(groups, files).recovery_required == 1
        assert groups.load_transaction(head.operation_id)[-1].event_type == "RECOVERY_REQUIRED"
    finally:
        groups.session_factory.kw["bind"].dispose()


def test_stop_between_compensations_then_reconnect(tmp_path, monkeypatch):
    from beatneat.application import volume_reachability
    from beatneat.db.pending_file_recovery import pending_recoveries

    factory, plan = _setup_plan(tmp_path, count=3)
    groups = BulkFileTransactionEventStore(factory)
    files = FileTransactionEventStore(factory)
    batch = BulkMetadataMutationExecutor(
        event_store=groups,
        file_event_store=files,
        project=lambda op: _complete_projection(files, op),
    )
    paths = [member.manifest.source.path for member in plan.members]
    original = [p.read_bytes() for p in paths]
    append, apply = groups.append, MetadataMutationExecutor.apply

    def fail_third(executor, **kwargs):
        if kwargs["manifest"].source.path == paths[2]:
            raise OSError("third member refused")
        return apply(executor, **kwargs)

    def interrupt(**kwargs):
        event = append(**kwargs)
        if event.event_type == "MEMBER_ROLLED_BACK":
            raise SystemExit
        return event

    try:
        with monkeypatch.context() as cut, pytest.raises(SystemExit):
            cut.setattr(MetadataMutationExecutor, "apply", fail_third)
            cut.setattr(groups, "append", interrupt)
            batch.apply(plan=plan, authorization=_authorize(plan))
        [head] = groups.list_incomplete()
        assert head.event_type == "MEMBER_ROLLED_BACK"
        saved = paths[1].stat().st_ino
        with monkeypatch.context() as offline:
            offline.setattr(volume_reachability, "volume_answers", lambda *a, **kw: False)
            assert not _recover(groups, files).recovery_required
            assert pending_recoveries(factory)[0].event_sequence == head.sequence
        assert _recover(groups, files).recovered_rolled_back == 1
        assert paths[1].stat().st_ino == saved
        assert [p.read_bytes() for p in paths] == original
    finally:
        factory.kw["bind"].dispose()
