"""Stop immediately after durable writes. All audio and companion files are synthetic."""

from pathlib import Path

import pytest
from tests.unit.automation.test_v0861_repair_on_apply import _second_track, _seeded

from beatneat.application import bulk_undo_recovery, file_recovery
from beatneat.application.recovery_attention import _from_bulk
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.repositories import InventoryRepository


@pytest.fixture
def album(tmp_path, monkeypatch):
    seeded, service = _seeded(
        tmp_path,
        "undo-move",
        path_update_mode="standardized",
        naming_template="Albums/{title}.mp3",
        backup_strategy="database_history",
    )
    try:
        first = seeded.source_path
        second, candidate = _second_track(service, seeded, "Second.mp3", "Track two")
        art = first.with_name("back.png")
        lyrics = second.with_suffix(".lrc")
        art.write_bytes(b"back cover")
        lyrics.write_bytes(b"lyrics")
        original = {path: path.read_bytes() for path in (first, second, art, lyrics)}
        selections = [
            {"path": str(first), "candidate_id": seeded.candidate_id},
            {"path": str(second), "candidate_id": candidate},
        ]
        preview = service.preview_bulk_review_apply(selections)
        assert len(preview["companions"]) == 2
        result = service.execute_bulk_review_apply(
            selections,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
        groups = BulkFileTransactionEventStore(service.session_factory)
        files = FileTransactionEventStore(service.session_factory)
        targets = [Path(m["target_path"]) for m in result["member_receipts"]]

        def cut(checkpoint):
            append = FileTransactionEventStore.append

            def stop(store, **kwargs):
                event = append(store, **kwargs)
                if event.transaction_kind == "file_undo" and event.event_type == checkpoint:
                    raise SystemExit
                return event

            with monkeypatch.context() as interrupted, pytest.raises(SystemExit):
                interrupted.setattr(FileTransactionEventStore, "append", stop)
                service.undo_bulk_review_apply(result["operation_id"])
            [group] = groups.list_incomplete()
            member = files.load_transaction(group.payload["undo_operation_ids"][1])[-1]
            assert member.event_type == checkpoint
            return group, member

        yield cut, groups, files, original, targets, service
    finally:
        service.close()


def _finished(groups, head, original):
    recover_media_transactions(groups.session_factory)
    assert groups.load_transaction(head.operation_id)[-1].event_type == "RECOVERED_COMMITTED"
    media = next(iter(original)).parent
    assert {p: p.read_bytes() for p in media.rglob("*") if p.is_file()} == original


@pytest.mark.parametrize("checkpoint", ["PREPARED", "PROMOTION_INTENT"])
def test_undo_stage_is_not_another_owner_of_the_album(album, checkpoint):
    cut, groups, _, original, _, _ = album
    group, _ = cut(checkpoint)
    _finished(groups, group, original)
    _finished(groups, group, original)


@pytest.mark.parametrize(
    "checkpoint",
    [
        "TARGET_PROMOTED",
        "SOURCE_REMOVAL_INTENT",
        "FILESYSTEM_COMMITTED",
        "PROJECTION_INTENT",
    ],
)
def test_missing_original_never_gets_recreated_or_counted_as_restored(album, checkpoint):
    cut, groups, files, original, targets, _ = album
    group, _ = cut(checkpoint)
    first, second, *_ = original
    renamed = second.with_name("Moved by the listener.mp3")
    second.rename(renamed)
    still_applied = targets[1].exists()
    for _ in range(2):
        recover_media_transactions(groups.session_factory)
        assert not second.exists()
        assert renamed.read_bytes() == original[second]
        assert targets[1].exists() == still_applied
        assert first.read_bytes() == original[first]
        [open_group] = groups.list_incomplete()
        detail = _from_bulk(open_group, files).detail
        assert str(second) in detail and "put" in detail.lower()
        if still_applied:
            assert str(targets[1]) in detail
    renamed.rename(second)
    _finished(groups, group, original)


@pytest.mark.parametrize("checkpoint", ["PREPARED", "TARGET_PROMOTED", "PROJECTION_INTENT"])
def test_other_bytes_at_a_song_name_stay_untouched(album, checkpoint):
    cut, groups, _, original, targets, _ = album
    group, _ = cut(checkpoint)
    first, second, *_ = original
    path = second if second.exists() else targets[1]
    data = path.read_bytes()
    changed = data[:-1] + bytes([data[-1] ^ 1])
    path.write_bytes(changed)
    recover_media_transactions(groups.session_factory)
    assert path.read_bytes() == changed
    assert first.read_bytes() == original[first]
    assert groups.list_incomplete()
    path.write_bytes(data)
    _finished(groups, group, original)


def test_cleanup_lock_does_not_end_the_undo(album, monkeypatch):
    cut, groups, _, original, _, _ = album
    group, event = cut("PREPARED")
    staged = Path(event.payload["staged"])
    remove = file_recovery.remove_verified_file_by_handle

    def busy(path, verifier):
        if path == staged:
            raise PermissionError("scanner")
        return remove(path, verifier)

    with monkeypatch.context() as locked:
        locked.setattr(file_recovery, "remove_verified_file_by_handle", busy)
        recover_media_transactions(groups.session_factory)
        assert staged.is_file() and groups.list_incomplete()
    _finished(groups, group, original)


@pytest.mark.parametrize("same_record", [True, False])
def test_a_later_name_needs_the_same_record_and_original_bytes(album, same_record):
    cut, groups, _, original, targets, service = album
    group, _ = cut("PROJECTION_INTENT")
    first, second, *_ = original
    later = second.with_name("Later name.mp3")
    second.rename(later)
    if same_record:
        with service.session_factory.begin() as session:
            InventoryRepository(session).relocate_discovered_file(
                source_path=targets[1],
                target_path=later,
                size_bytes=later.stat().st_size,
                modified_time_ns=later.stat().st_mtime_ns,
                status="ok",
            )
    else:
        assert service.scan(selected_files=[later])["files_seen"] == 1
    later.write_bytes(b"wrong contents")
    recover_media_transactions(groups.session_factory)
    assert groups.list_incomplete() and later.read_bytes() == b"wrong contents"
    later.write_bytes(original[second])
    recover_media_transactions(groups.session_factory)
    assert later.read_bytes() == original[second] and not second.exists()
    assert first.read_bytes() == original[first]
    closed = groups.load_transaction(group.operation_id)[-1].event_type == "RECOVERED_COMMITTED"
    assert closed is same_record


def _failed_before(cut, groups, files):
    """An Undo that an earlier version gave up in the middle, for the group and its second song."""
    group, member = cut("PREPARED")
    for store, event in ((files, member), (groups, group)):
        store.append(
            operation_id=event.operation_id,
            transaction_kind=event.transaction_kind,
            event_type="RECOVERY_REQUIRED",
            parent_operation_id=event.parent_operation_id,
            payload=event.payload,
        )
    recover_media_transactions(groups.session_factory)
    old = groups.load_transaction(group.operation_id)[-1]
    assert old.event_type == "RECOVERY_REQUIRED"
    return group, old


def test_each_song_of_a_previous_failure_can_be_put_back(album):
    """0.9.10: every Apply has an Undo. The kept tags give the second song back as well. (Judging
    an old failure again repeats no file step, so its hidden temporary copy stays.)"""
    cut, groups, files, original, targets, service = album
    group, _ = _failed_before(cut, groups, files)
    for member in reversed(group.payload["member_operation_ids"]):
        service.undo_review_apply(member)
    assert not any(target.exists() for target in targets)
    recover_media_transactions(groups.session_factory)
    assert groups.load_transaction(group.operation_id)[-1].event_type == "RECOVERED_COMMITTED"
    assert {path: path.read_bytes() for path in original} == original


def test_previous_failure_names_the_unavailable_restore_without_restarting_it(album):
    cut, groups, files, original, targets, service = album
    group, old = _failed_before(cut, groups, files)
    first, second, *_ = original
    assert targets[0].exists() and targets[1].exists()
    changed = targets[1].read_bytes() + b"changed by another program"
    targets[1].write_bytes(changed)
    with pytest.raises((ValueError, RuntimeError)):
        service.undo_review_apply(group.payload["member_operation_ids"][1])
    assert targets[1].read_bytes() == changed
    service.undo_review_apply(group.payload["member_operation_ids"][0])
    assert first.read_bytes() == original[first] and not second.exists()
    detail = _from_bulk(old, files).detail
    assert str(first) in detail and str(targets[1]) in detail
    assert "1 of 2 songs" in detail and "cannot" in detail.lower()


def test_check_and_resolve_identifies_the_interrupted_song_and_verified_copy(album):
    cut, groups, _, original, targets, service = album
    group, _ = cut("TARGET_PROMOTED")
    _, second, *_ = original
    second.rename(second.with_name("Moved by me.mp3"))
    recover_media_transactions(groups.session_factory)
    check = service.check_recovery_attention(group.operation_id)
    assert check["can_mark_resolved"]
    assert "Keep the songs as they are now" in check["summary"]
    assert str(second) in check["summary"] and str(targets[1]) in check["summary"]
    assert "Put the song back" in check["summary"]
    assert "mark the entry" not in check["summary"]


def test_missing_stage_and_original_after_promotion_intent_is_ambiguous(album):
    cut, groups, files, original, targets, _ = album
    group, event = cut("PROMOTION_INTENT")
    first, second, *_ = original
    # Publication used up the stage. The listener moved the result before the next entry.
    later = second.with_name("My file.mp3")
    Path(event.payload["staged"]).rename(later)
    recover_media_transactions(groups.session_factory)
    assert not second.exists() and targets[1].exists()
    assert first.read_bytes() == original[first]
    assert later.read_bytes() == original[second] and groups.list_incomplete()
    [waiting] = groups.list_incomplete()
    assert f'Put the song back at "{second}"' in _from_bulk(waiting, files).detail
    later.rename(second)
    _finished(groups, group, original)


def test_stage_replaced_after_inspection_survives_recovery(album, monkeypatch):
    cut, groups, _, original, targets, _ = album
    _, event = cut("PREPARED")
    staged = Path(event.payload["staged"])
    remove = file_recovery.remove_verified_file_by_handle

    def substitute(path, verifier):
        if path == staged:
            path.rename(path.with_suffix(".saved"))
            path.write_bytes(b"replacement")
        return remove(path, verifier)

    monkeypatch.setattr(file_recovery, "remove_verified_file_by_handle", substitute)
    recover_media_transactions(groups.session_factory)
    assert staged.read_bytes() == b"replacement"
    assert groups.list_incomplete() and targets[1].is_file()
    assert not list(original)[1].exists()


def test_another_song_taking_the_applied_name_during_restart_is_never_removed(album, monkeypatch):
    cut, groups, _, original, targets, _ = album
    group, _ = cut("COMMITTED")
    target = targets[0]
    applied = target.read_bytes()
    append = FileTransactionEventStore.append

    def replace_after_intent(store, **kwargs):
        event = append(store, **kwargs)
        if event.event_type == "SOURCE_REMOVAL_INTENT":
            assert event.payload["target"] == str(target)
            target.rename(target.with_suffix(".saved"))
            target.write_bytes(b"replacement")
        return event

    with monkeypatch.context() as changed:
        changed.setattr(FileTransactionEventStore, "append", replace_after_intent)
        recover_media_transactions(groups.session_factory)
    assert target.read_bytes() == b"replacement"
    assert groups.list_incomplete()
    target.unlink()
    target.with_suffix(".saved").rename(target)
    assert target.read_bytes() == applied
    _finished(groups, group, original)


def test_missing_applied_copy_after_publication_keeps_the_restored_original(album):
    cut, groups, _, original, targets, _ = album
    group, _ = cut("TARGET_PROMOTED")
    target = targets[1]
    renamed = target.with_suffix(".saved")
    applied = target.read_bytes()
    target.rename(renamed)
    recover_media_transactions(groups.session_factory)
    assert renamed.read_bytes() == applied
    assert not target.exists()
    assert not groups.list_incomplete()
    renamed.unlink()
    _finished(groups, group, original)


def test_a_later_rename_does_not_reopen_an_individually_finished_restore(album, monkeypatch):
    cut, groups, files, original, _, service = album
    group, _ = cut("COMMITTED")
    first = next(iter(original))
    groups.append(
        operation_id=group.operation_id,
        transaction_kind=group.transaction_kind,
        event_type="RECOVERY_REQUIRED",
        parent_operation_id=group.parent_operation_id,
        payload=group.payload,
    )
    service.undo_review_apply(group.payload["member_operation_ids"][0])
    later = first.with_name("Elsewhere.mp3")
    first.rename(later)
    stopped = groups.load_transaction(group.operation_id)[-1]
    attempted = []

    def refuse_closure(store, **kwargs):
        attempted.append((kwargs["operation_id"], kwargs["event_type"]))
        raise ValueError("Older journal refused the final batch entry.")

    with monkeypatch.context() as older:
        older.setattr(BulkFileTransactionEventStore, "append", refuse_closure)
        recover_media_transactions(groups.session_factory)
    assert attempted == [(group.operation_id, "RECOVERED_COMMITTED")]
    assert groups.load_transaction(group.operation_id)[-1] == stopped
    item = _from_bulk(stopped, files)
    assert item.severity != "failure" and not item.resolution_options
    detail = item.detail
    assert "2 of 2 songs" in detail and "all songs are back" in detail.lower()
    assert "check" not in detail.lower()
    check = service.check_recovery_attention(group.operation_id)
    assert "nothing" in check["refusal"].lower() and not check["can_mark_resolved"]
    original[later] = original.pop(first)
    _finished(groups, group, original)


@pytest.mark.parametrize("locked", [False, True])
def test_published_stage_link_is_retired_only_from_its_own_name(album, monkeypatch, locked):
    cut, groups, _, original, _, _ = album
    group, event = cut("FILESYSTEM_COMMITTED")
    _, second, *_ = original
    # Publication links before dropping the stage. A scanner can delay the last step.
    stage = Path(event.payload["staged"])
    stage.hardlink_to(second)
    if locked:
        with monkeypatch.context() as held:

            def lock(*args):
                raise PermissionError("scanner")

            held.setattr(bulk_undo_recovery, "remove_verified_file_by_handle", lock)
            recover_media_transactions(groups.session_factory)
            assert stage.samefile(second) and groups.list_incomplete()
    _finished(groups, group, original)
    assert not stage.exists()


def test_recovery_records_where_it_kept_a_stage_if_interrupted_during_cleanup(album, monkeypatch):
    cut, groups, files, original, _, _ = album
    group, event = cut("PROMOTION_INTENT")
    stage = Path(event.payload["staged"])
    remove = bulk_undo_recovery.remove_verified_file_by_handle

    def stop_after_retiring(path, verifier):
        result = remove(path, verifier)
        if path == stage and result:
            raise SystemExit
        return result

    with monkeypatch.context() as power_loss, pytest.raises(SystemExit):
        power_loss.setattr(
            bulk_undo_recovery, "remove_verified_file_by_handle", stop_after_retiring
        )
        recover_media_transactions(groups.session_factory)
    assert not stage.exists()
    _finished(groups, group, original)
    closed = files.load_transaction(event.operation_id)[-1]
    assert closed.event_type == "RECOVERED_NOT_PROMOTED"
    assert closed.payload["interrupted_stage"]["staged"] == str(stage)


def test_resolving_an_open_undo_requires_the_same_missing_original(album):
    cut, groups, _, original, _, service = album
    group, _ = cut("PROJECTION_INTENT")
    _, song, *_ = original
    song.unlink()
    recover_media_transactions(groups.session_factory)
    check = service.check_recovery_attention(group.operation_id)
    song.write_bytes(original[song])
    with pytest.raises((ValueError, RuntimeError), match="changed"):
        service.resolve_recovery_attention(group.operation_id, check["facts_token"])
    _finished(groups, group, original)


def test_a_child_retry_cannot_undo_its_groups_restored_song(album):
    from beatneat.application.pending_file_recovery import retry_file_recovery

    cut, groups, _, original, targets, service = album
    group, member = cut("SOURCE_REMOVAL_INTENT")
    _, song, *_ = original
    saved = song.with_suffix(".saved")
    song.rename(saved)
    recover_media_transactions(groups.session_factory)
    check = service.check_recovery_attention(group.operation_id)
    service.resolve_recovery_attention(group.operation_id, check["facts_token"])
    service.undo_recovery_attention_resolution(group.operation_id)
    saved.rename(song)
    with pytest.raises(ValueError, match="batch"):
        retry_file_recovery(groups.session_factory, member.operation_id)
    assert song.read_bytes() == original[song] and targets[1].exists()
    _finished(groups, group, original)


def test_waiting_list_names_only_songs_that_still_need_a_check(album):
    cut, groups, _, original, _, service = album
    group, _ = cut("PROJECTION_INTENT")
    returned, missing, *_ = original
    missing.unlink()
    recover_media_transactions(groups.session_factory)
    check = service.check_recovery_attention(group.operation_id)
    assert str(missing) in check["summary"]
    assert str(returned) not in check["summary"]
    assert "1 of 2" in check["summary"]
