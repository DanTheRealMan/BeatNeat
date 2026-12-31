"""The recording keeps its Review work across an independent write."""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from tests.integration.test_file_projection import _setup
from tests.unit.automation.test_v08xp2_genre_repair import _copy
from tests.unit.automation.test_v08xp2_genre_repair import library as library
from tests.unit.automation.test_v092_rename_recording import _rename
from tests.unit.automation.test_v092_review_recording import (
    _PRINT,
    _sound,
    _touch,
)
from tests.unit.automation.test_v092_review_recording import approved as approved

from beatneat.application import file_projection
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.db.file_transaction_repository import FileTransactionEvent
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import TRANSACTION_ONLY_PROVIDERS


def _item(factory, song):
    with factory() as session:
        item = IdentificationReviewRepository(session).get_queue_item(song)
        assert item is not None
        return item


@pytest.mark.parametrize("writer", sorted(TRANSACTION_ONLY_PROVIDERS))
def test_independent_writer_does_not_consume_review(tmp_path, writer, monkeypatch):
    # Feed each transaction-only decision through the common projection. No media write.
    setup = _setup(tmp_path, moved=False)
    song = setup.source
    item = _item(setup.session_factory, song)
    now = datetime.now(UTC)
    decision = str(uuid4())
    with setup.session_factory.begin() as session:
        session.add(
            ReviewDecisionModel(
                id=decision,
                batch_id=str(uuid4()),
                inventory_record_id=item.inventory_record_id,
                candidate_id=writer + ":one",
                path=str(song),
                provider=writer,
                decision="approved",
                proposed_title=item.current_title,
                keep_current_filename=True,
                provider_recording_id="1" if writer == "lrclib-lyrics" else None,
                proposed_lyrics="Synthetic text" if writer == "lrclib-lyrics" else None,
                proposed_artist=item.current_artist,
                confidence_score=1.0,
                decided_at=now,
                origin="manual",
            )
        )
    _touch(song)
    receipt = SimpleNamespace(
        source_path=song,
        target_path=song,
        before=setup.manifest.source,
        after=capture_source_identity(song),
        manifest=SimpleNamespace(
            decision_id=decision, managed_values=setup.manifest.managed_values
        ),
    )
    monkeypatch.setattr(file_projection, "receipt_from_event", lambda *args, **kwargs: receipt)
    projection = FileProjectionService(session_factory=setup.session_factory)
    monkeypatch.setattr(projection._event_store, "append_in_session", lambda *args, **kwargs: None)
    projection._project_atomically(
        FileTransactionEvent(
            1, str(uuid4()), 1, None, "file_apply", "FILESYSTEM_COMMITTED", {}, now
        )
    )
    after = _item(setup.session_factory, song)
    assert after.review_state == "approved" and after.top_candidate_id == item.top_candidate_id


@pytest.mark.parametrize("state", ["required", "approved", "rejected"])
def test_real_genre_repair_and_undo(library, state):
    seeded, service = library
    factory = service.session_factory
    song = _copy(service, seeded, "Songs", "Rock Music", identify=True)
    original = _item(factory, song)
    with factory.begin() as session:
        review = IdentificationReviewRepository(session)
        if state == "approved":
            review.approve_candidate(song, original.top_candidate_id)
        elif state == "rejected":
            review.keep_unresolved(song, original.top_candidate_id, reason="Keep this one")
    plan = service.plan_genre_repair()
    preview = service.preview_genre_repair(plan_id=plan["plan_id"], paths=[song])
    result = service.execute_genre_repair(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    assert result["written"] == 1
    if state == "rejected":
        with factory() as session:
            assert InventoryRepository(session).get_by_path(song).review_state == state
    else:
        item = _item(factory, song)
        assert item.current_genre == "Rock"
        assert item.top_candidate_id == original.top_candidate_id
        assert item.review_state == "required"
        if state == "approved":
            assert "changed" in item.reason
            from beatneat.db.review_repository import ReviewDecisionTarget

            with factory() as session, pytest.raises(ValueError, match="Now changed"):
                IdentificationReviewRepository(session).approve_candidates(
                    (ReviewDecisionTarget(song, original.top_candidate_id),), origin="full_auto"
                )
            with factory() as session:
                assert (
                    IdentificationReviewRepository(session).get_approved_decision(
                        song, original.top_candidate_id
                    )
                    is None
                )
    assert service.undo_genre_repair(result["batches"][0]["undo_operation_id"])["restored"]
    with factory() as session:
        assert InventoryRepository(session).get_by_path(song).review_state == state
    if state != "rejected":
        restored = _item(factory, song)
        assert restored.top_candidate_id == original.top_candidate_id
        assert restored.current_genre == original.current_genre


def test_library_delete_counts_proposals(approved):
    seeded, service = approved
    service.update_settings({"local_removal_destination": "managed_recovery"})
    paths = [seeded.source_path]
    preview = service.preview_library_delete(paths)
    assert preview["proposals_removed"] == 1
    result = service.execute_library_delete(paths, confirmation_id=preview["confirmation_id"])
    assert result["completed_count"] == result["proposals_removed"] == 1


def test_rename_and_undo_keep_unchanged_approval(approved):
    seeded, service = approved
    target, operation = _rename(service, seeded.source_path)
    assert _item(service.session_factory, target).review_state == "approved"
    service.undo_filename_rename(operation)
    assert _item(service.session_factory, seeded.source_path).review_state == "approved"


@pytest.mark.parametrize("sound", [_PRINT, None], ids=["same", "unknown"])
def test_scan_rechecks_only_the_changed_recording(approved, sound, monkeypatch):
    seeded, service = approved
    song = seeded.source_path
    _touch(song)
    reads = _sound(monkeypatch, sound)
    service.scan(selected_files=[song])
    item = _item(service.session_factory, song)
    assert reads == [song]
    assert item.review_state == ("approved" if sound else "required")
    if not sound:
        assert item.recording_check_pending and "Being looked up again" in item.reason


def test_in_place_conversion_keeps_review_without_reusing_measurements(tmp_path):
    from tests.integration.test_file_projection import _candidate
    from tests.unit.application.test_format_conversion_transactions import (
        _OPTIONS,
        FakeCodec,
    )
    from tests.unit.application.test_format_conversion_transactions import _setup as conversion
    from tests.unit.application.test_v0910_restored_measurements import _measured, _scan

    codec = FakeCodec()
    factory, root, item, transaction = conversion(tmp_path, "Song.flac", codec)
    _scan(factory, tmp_path)
    _measured(factory, item.source)
    with factory.begin() as session:
        IdentificationReviewRepository(session).replace_candidates(item.source, (_candidate(),))
    before = _item(factory, item.source)
    outcome = transaction.execute(
        item,
        options=_OPTIONS,
        recovery_root=root,
        run_id="a" * 32,
        codec=codec,
        apply_tags=lambda *_: None,
    )
    assert outcome.state == "COMMITTED"
    assert _item(factory, item.source).top_candidate_id == before.top_candidate_id
    _scan(factory, tmp_path)
    assert _item(factory, item.source).top_candidate_id == before.top_candidate_id
    assert transaction.undo(outcome.entry_id).state == "UNDONE"
    assert _item(factory, item.source).top_candidate_id == before.top_candidate_id


@pytest.mark.parametrize("name", ["conversion", "leveling"])
def test_outside_change_stops_conversion_with_an_explanation(name):
    from beatneat.application.format_conversion_transactions import _Now

    snapshot = SimpleNamespace(
        change=name, paths=SimpleNamespace(source="Song.flac"), _copies=lambda **_waits: ""
    )
    assert f"the {name} was not done" in _Now.not_done(snapshot)


def test_already_so_stays_visible_and_is_no_longer_a_decision(tmp_path):
    from beatneat.application.review_rows import review_state_word_pair
    from beatneat.db.models import InventoryRecordModel

    setup = _setup(tmp_path, moved=False)
    song = setup.source
    with setup.session_factory.begin() as session:
        assert IdentificationReviewRepository(session).withdraw_approval(song)
    item = _item(setup.session_factory, song)
    with setup.session_factory.begin() as session:
        row = session.get(InventoryRecordModel, item.inventory_record_id)
        row.artist = item.proposed_artist
        row.title = item.proposed_title
        row.album = item.proposed_album
        row.album_artist = item.proposed_album_artist
    partial = _item(setup.session_factory, song)
    assert partial.effective_change_state == "metadata_changes"
    with setup.session_factory.begin() as session:
        row = session.get(InventoryRecordModel, item.inventory_record_id)
        row.date = item.proposed_date
    matched = _item(setup.session_factory, song)
    assert matched.effective_change_state == "no_changes"
    assert (
        review_state_word_pair(matched, has_metadata_changes=False, artwork_updated=False)[0]
        == "Already so"
    )
    assert matched.review_state != "required"


@pytest.mark.parametrize("success", [True, False])
def test_pending_proposal_survives_fingerprint_retry(approved, monkeypatch, success):
    from beatneat.db.identification_repository import IdentificationWorkRepository

    seeded, service = approved
    song = seeded.source_path
    _touch(song)
    _sound(monkeypatch, None)
    service.scan(selected_files=[song])
    with service.session_factory.begin() as session:
        library = InventoryRepository(session)
        row = library.mark_fingerprint_running(song)
        if success:
            IdentificationWorkRepository(session).attach_fingerprint(
                inventory_record_id=row.id,
                fingerprint_payload=_PRINT,
                duration_seconds=52,
                generated_at=datetime.now(UTC),
                expected_size_bytes=row.size_bytes,
                expected_modified_time_ns=row.modified_time_ns,
            )
        else:
            library.mark_fingerprint_failed(song, reason="Unavailable")
    item = _item(service.session_factory, song)
    assert item.recording_check_pending and item.review_state == "required"
    if success:
        from beatneat.application.review_recording import full_auto_recording_hold

        _sound(monkeypatch, _PRINT)
        with service.session_factory() as session:
            current = InventoryRepository(session).get_by_path(song)
        assert full_auto_recording_hold(service.session_factory, service._settings(), current)
