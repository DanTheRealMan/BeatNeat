"""A conversion receipt owns one output and no later Review decision."""

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from tests.integration.test_file_projection import _candidate
from tests.unit.application.test_format_conversion_transactions import _OPTIONS, FakeCodec, _setup
from tests.unit.application.test_v0910_restored_measurements import _measured, _record, _scan

from beatneat.application.format_conversion_preview import ConversionLocation
from beatneat.automation.format_conversion_operations import FormatConversionOperations
from beatneat.automation.service import AutomationService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_carry import PRIOR_EVIDENCE
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import IdentificationRunModel, InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ReviewDecisionTarget,
    ReviewDecisionValues,
)


def _execute(transaction, item, root, codec):
    entry = transaction.execute(
        item,
        options=_OPTIONS,
        recovery_root=root,
        run_id="a" * 32,
        codec=codec,
        apply_tags=lambda *_: None,
    )
    assert entry.state == "COMMITTED"
    return entry


@pytest.mark.parametrize("case", ["replay", "different row", "own output"])
def test_only_the_removed_copy_leaves_the_library(tmp_path, case):
    codec = FakeCodec()
    factory, root, item, transaction = _setup(
        tmp_path, "Song.wav", codec, location=ConversionLocation.BESIDE
    )
    entry = _execute(transaction, item, root, codec)
    assert entry.started["enter_library"] and not entry.started["retire_source"]
    service = MagicMock(session_factory=factory)
    service._retire_converted_file.side_effect = lambda path, reason: (
        AutomationService._retire_converted_file(service, path, reason)
    )
    operations = FormatConversionOperations(service)
    if case == "replay":
        assert operations.undo(entry.entry_id)["state"] == "UNDONE"
        item.target.write_bytes(b"another song")
        service.reset_mock()
    _scan(factory, tmp_path)
    if case == "different row":
        with factory.begin() as session:
            InventoryRepository(session).upsert_discovered_file(
                path=item.target, status="ok", size_bytes=987, modified_time_ns=1234
            )
    _measured(factory, item.target)
    with factory.begin() as session:
        review = IdentificationReviewRepository(session)
        (candidate,) = review.replace_candidates(item.target, (_candidate(),))
        review.approve_candidate(item.target, candidate.id)
    before = _record(factory, item.target)
    assert operations.undo(entry.entry_id)["state"] == "UNDONE"
    after = _record(factory, item.target)
    if case == "own output":
        assert after.status == "unavailable"
    else:
        assert after == before
        if case == "replay":
            service._plex_playlists.assert_not_called()


_OLD = (2000, 1234567)
_NEW = (1500, 2345678)
_NEXT = (1370, 3456789)


@pytest.fixture(scope="module")
def sessions(tmp_path_factory):
    return create_session_factory(
        create_database(tmp_path_factory.mktemp("review") / "test.sqlite")
    )


def _identify(session, song):
    work = IdentificationWorkRepository(session)
    now = datetime.now(UTC)
    run = work.begin_identification_run(
        inventory_record_id=song.id, resolver_version="1", scoring_policy_version="1", now=now
    )
    work.finish_identification_run(
        run.id, status="completed", final_disposition="identified", summary="Synthetic", now=now
    )
    return run.id


def _seed(session, path):
    inventory = InventoryRepository(session)
    row = inventory.upsert_discovered_file(
        path=path, size_bytes=_OLD[0], modified_time_ns=_OLD[1], status="ok"
    )
    song = session.get(InventoryRecordModel, row.id)
    song.title, song.artist = "Old", "Artist"
    IdentificationWorkRepository(session).attach_fingerprint(
        inventory_record_id=song.id,
        fingerprint_payload="original",
        duration_seconds=10,
        generated_at=datetime.now(UTC),
    )
    candidates = IdentificationReviewRepository(session).replace_candidates(
        path,
        (_candidate(), replace(_candidate(), rank=2, title="Another", provider_recording_id="two")),
        identification_run_id=_identify(session, song),
    )
    return song, candidates


def _convert(inventory, path, target=_NEW):
    evidence = inventory.identification_evidence(path)
    facts = dict(path=path, size_bytes=target[0], modified_time_ns=target[1])
    inventory.project_verified_scan_identity(**facts, in_place_before=evidence)
    inventory.upsert_discovered_file(**facts, status="ok")
    return evidence


def _restore(inventory, path, evidence):
    facts = dict(
        path=path, size_bytes=evidence["size_bytes"], modified_time_ns=evidence["modified_time_ns"]
    )
    inventory.project_restored_file(**facts, evidence=evidence)
    inventory.upsert_discovered_file(**facts, status="ok")


def _edit(inventory, path, song, size, title, undo=None):
    payload = {PRIOR_EVIDENCE: inventory.sound_evidence(path)}
    assert inventory.project_review_write(
        path=path,
        previous=(song.size_bytes, song.modified_time_ns),
        size_bytes=size[0],
        modified_time_ns=size[1],
        inspection=SimpleNamespace(to_record=lambda: {"title": title}),
        payload=payload,
        undo=undo,
    )
    song.title = title
    return payload[PRIOR_EVIDENCE]


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize(
    "choice", ["approve", "withdraw", "pick", "keep", "edit", "convert", "apply"]
)
def test_decisions_across_conversion_undo(sessions, tmp_path, choice, when):
    path = tmp_path / "Song.flac"
    with sessions() as session:
        inventory = InventoryRepository(session)
        review = IdentificationReviewRepository(session)
        song, (first, second) = _seed(session, path)
        original_print = song.current_fingerprint_id
        run = session.get(IdentificationRunModel, song.current_identification_run_id)
        if choice in ("withdraw", "pick", "edit", "convert", "apply"):
            review.approve_candidate(path, first.id)
        if when == "after":
            evidence = _convert(inventory, path)
        if choice == "approve":
            review.approve_candidate(path, first.id)
        elif choice in ("withdraw", "pick"):
            assert review.withdraw_approval(path)
            if choice == "pick":
                review.approve_candidate(path, second.id)
        elif choice == "keep":
            values = ReviewDecisionValues(
                "Old",
                first.artist,
                first.album,
                None,
                None,
                None,
                None,
                None,
                keep_current_text_fields=frozenset({"title"}),
            )
            review.approve_candidates(
                (ReviewDecisionTarget(path, first.id),), values_by_candidate={first.id: values}
            )
        elif choice == "edit":
            proof = _edit(inventory, path, song, _NEXT, "Edited")
            assert song.review_state == "required"
        elif choice == "convert":
            nested = _convert(inventory, path, _NEXT)
        else:
            decision = review.get_approved_decision(path, first.id)
            assert review.mark_decision_applied(path, decision_id=decision.id)
            inventory.project_committed_file(
                source_path=path,
                target_path=path,
                size_bytes=_NEXT[0],
                modified_time_ns=_NEXT[1],
                status="ok",
                verified_previous=(song.size_bytes, song.modified_time_ns),
            )
        if when == "before":
            evidence = _convert(inventory, path)
            _restore(inventory, path, evidence)
        if choice == "edit":
            _edit(inventory, path, song, _OLD if when == "before" else _NEW, "Old", proof)
        elif choice == "convert":
            _restore(inventory, path, nested)
        elif choice == "apply":
            _edit(inventory, path, song, _OLD if when == "before" else _NEW, "Old")
        if when == "after":
            _restore(inventory, path, evidence)
        session.flush()
        session.expire_all()
        assert song.current_fingerprint_id == original_print
        assert song.current_identification_run_id == run.id
        assert (run.source_size_bytes, run.source_modified_time_ns) == _OLD
        item = review.get_queue_item(path)
        branch = {"apply": "applied", "withdraw": "decide"}.get(choice, "approved")
        assert item is not None
        assert review.list_queue_page(limit=1, state=branch, record_ids=[song.id]) == [item]
        if choice == "apply":
            assert song.review_state == "not_ready"
            assert not review.withdraw_approval(path)
            return
        assert item is not None
        if choice == "withdraw":
            assert item.review_state == "required" and not review.withdraw_approval(path)
            return
        selected = second if choice == "pick" else first
        assert item.review_state == "approved" and item.top_candidate_id == selected.id
        decision = review.get_approved_decision(path, selected.id)
        if choice == "keep":
            assert decision.keep_current_text_fields == frozenset({"title"})
        assert review.withdraw_approval(path, approval_id=decision.id)
        assert review.get_queue_item(path).review_state == "required"


def test_undo_keeps_a_new_run_but_restores_the_original_sound(tmp_path):
    codec = FakeCodec()
    factory, root, item, transaction = _setup(tmp_path, "Song.flac", codec)
    path = item.source
    _scan(factory, tmp_path)
    original = _measured(factory, path)
    entry = _execute(transaction, item, root, codec)
    _scan(factory, tmp_path)
    converted = _measured(factory, path, sound="converted")
    with factory.begin() as session:
        song = session.get(InventoryRecordModel, _record(factory, path).id)
        run = _identify(session, song)
        review = IdentificationReviewRepository(session)
        (candidate,) = review.replace_candidates(path, (_candidate(),), identification_run_id=run)
        review.approve_candidate(path, candidate.id)
    assert transaction.undo(entry.entry_id).state == "UNDONE"
    _scan(factory, tmp_path)
    with factory.begin() as session:
        song = session.get(InventoryRecordModel, _record(factory, path).id)
        assert song.current_identification_run_id == run
        assert song.current_fingerprint_id == original["current_fingerprint_id"]
        assert (
            session.get(IdentificationRunModel, run).fingerprint_id
            == converted["current_fingerprint_id"]
        )
        review = IdentificationReviewRepository(session)
        assert review.get_queue_item(path).review_state == "approved"
        assert review.withdraw_approval(path)


@pytest.mark.parametrize("writer", ["conversion", "tags"])
@pytest.mark.parametrize("problem", ["no tool", "read", "decode", "inspection"])
def test_measurement_has_its_own_failure_and_retry(sessions, tmp_path, writer, problem):
    from beatneat.application.fingerprint_service import FingerprintService
    from beatneat.audio.fingerprint import (
        FingerprintAvailability,
        FingerprintDecodeError,
        FingerprintGenerationError,
        FingerprintResult,
    )

    path = tmp_path / "Song.flac"
    path.write_bytes(b"synthetic audio")
    current = (path.stat().st_size, path.stat().st_mtime_ns)
    with sessions.begin() as session:
        inventory = InventoryRepository(session)
        song, (candidate, _) = _seed(session, path)
        if writer == "conversion":
            _convert(inventory, path, current)
        else:
            _edit(inventory, path, song, current, "Edited")
        review = IdentificationReviewRepository(session)
        review.approve_candidate(path, candidate.id)
        decision = review.get_approved_decision(path, candidate.id)
        run = song.current_identification_run_id
        song.duration_seconds = 10
        song.metadata_state = "failed" if problem == "inspection" else "read"

    def fail(_path):
        if problem == "decode":
            raise FingerprintDecodeError("No frames")
        raise FingerprintGenerationError("Unavailable")

    adapter = SimpleNamespace(
        availability=lambda: FingerprintAvailability(problem != "no tool", None, "Unavailable"),
        fingerprint=fail,
    )
    service = FingerprintService(
        sessions, adapter, classifier=lambda *_: SimpleNamespace(kind="not_audio", decoded_share=0)
    )
    failed = service.fingerprint_file(path)
    assert failed.fingerprint_state == (
        "blocked" if problem in {"no tool", "inspection"} else "failed"
    )
    if problem == "decode":
        assert failed.fingerprint_failure_kind == "not_audio"
    with sessions.begin() as session:
        review = IdentificationReviewRepository(session)
        assert review.get_queue_item(path).review_state == "approved"
        song = session.get(InventoryRecordModel, failed.id)
        assert (
            song.current_identification_run_id == run and song.identification_state == "identified"
        )
        song.metadata_state = "read"
    adapter.availability = lambda: FingerprintAvailability(True, "fpcalc", "Available")
    adapter.fingerprint = lambda _: FingerprintResult("retry", 10)
    retried = service.fingerprint_file(path)
    assert retried.fingerprint_state == "ready" and retried.fingerprint_failure_kind is None
    with sessions.begin() as session:
        review = IdentificationReviewRepository(session)
        assert review.get_queue_item(path).review_state == "approved"
        assert review.withdraw_approval(path, approval_id=decision.id)


def test_missing_tool_does_not_block_the_newer_snapshot(sessions, tmp_path):
    from beatneat.application.fingerprint_service import FingerprintService
    from beatneat.audio.fingerprint import FingerprintAvailability

    path = tmp_path / "Song.flac"
    with sessions.begin() as session:
        _seed(session, path)

    def availability():
        with sessions.begin() as session:
            _convert(InventoryRepository(session), path)
        return FingerprintAvailability(False, None, "Unavailable")

    result = FingerprintService(
        sessions, SimpleNamespace(availability=availability)
    ).fingerprint_file(path)
    assert result.fingerprint_state == "not_started"


@pytest.mark.parametrize("case", ["translated", "legacy", "unknown", "newer", "check"])
def test_approval_restore_uses_the_write_receipt(sessions, tmp_path, case):
    from beatneat.db.proposal_continuity import PRIOR_REVIEW
    from beatneat.domain.pipeline import RECORDING_CHECK_PENDING

    path = tmp_path / "Song.flac"
    with sessions() as session:
        inventory = InventoryRepository(session)
        review = IdentificationReviewRepository(session)
        song, (candidate, _) = _seed(session, path)
        review.approve_candidate(path, candidate.id)
        proof = _edit(inventory, path, song, _NEW, "Edited")
        if case == "translated":
            song.unresolved_reason = "Los valores actuales cambiaron."
        if case == "legacy":
            from beatneat.db.proposal_continuity import NOW_CHANGED

            proof[PRIOR_REVIEW].pop("cause", None)
            proof[PRIOR_REVIEW].pop("run", None)
            song.unresolved_reason = NOW_CHANGED
        if case == "unknown":
            proof[PRIOR_REVIEW]["cause"] = "other"
        if case == "newer":
            review.approve_candidate(path, candidate.id)
            assert review.withdraw_approval(path)
        if case == "check":
            song.unresolved_reason = RECORDING_CHECK_PENDING
        _edit(inventory, path, song, _OLD, "Old", proof)
        item = review.get_queue_item(path)
        assert item.review_state == ("approved" if case in {"translated", "legacy"} else "required")


@pytest.mark.parametrize("same", [True, False])
def test_recheck_after_a_tag_write_keeps_only_an_identical_approval(sessions, tmp_path, same):
    from beatneat.db.proposal_continuity import finish_recheck, pending_approval

    path = tmp_path / "Song.flac"
    with sessions() as session:
        inventory = InventoryRepository(session)
        review = IdentificationReviewRepository(session)
        song, (candidate, _) = _seed(session, path)
        prior = song.current_identification_run_id
        review.approve_candidate(path, candidate.id)
        _edit(inventory, path, song, _NEW, "Old")
        pending = pending_approval(session, inventory.get_by_path(path))
        assert pending is not None
        run = _identify(session, song)
        lead = _candidate() if same else replace(_candidate(), title="Different")
        review.replace_candidates(path, (lead,), identification_run_id=run)
        finish_recheck(session, song.id, run, pending)
        item = review.get_queue_item(path)
        assert song.current_identification_run_id == (prior if same else run)
        assert item.review_state == ("approved" if same else "required")
        assert review.withdraw_approval(path) == same


def test_continue_ignores_the_wording_of_the_original_file_note(tmp_path, monkeypatch):
    from beatneat.application import format_conversion_transactions as conversions

    codec = FakeCodec()
    _, root, item, transaction = _setup(
        tmp_path, "Song.wav", codec, location=ConversionLocation.BESIDE
    )
    work = transaction.begin(item, recovery_root=root, run_id="f" * 32)
    entry = transaction.journal.entry(work.operation_id)
    monkeypatch.setattr(conversions._Now, "deleted", lambda _: "Extra note.")
    settled = transaction.settle(entry)
    assert settled.state == "FAILED"
    assert conversions.was_interrupted(settled)


@pytest.mark.parametrize("stale", [False, True])
def test_cover_then_independent_tags_and_undo_keep_only_current_proposal(sessions, tmp_path, stale):
    path = tmp_path / "Song.m4a"
    with sessions.begin() as session:
        song, _ = _seed(session, path)
        inventory = InventoryRepository(session)
        run_id = song.current_identification_run_id
        fingerprint = song.current_fingerprint_id
        run = session.get(IdentificationRunModel, run_id)
        if stale:
            run.source_modified_time_ns -= 1
        inventory.project_artwork_source_identity(
            path=path,
            size_bytes=_NEW[0],
            modified_time_ns=_NEW[1],
            status="ok",
            previous=_OLD,
            hashes=("a" * 64, "b" * 64),
        )
        before = _edit(inventory, path, song, (3456, 123456), song.title)
        _edit(inventory, path, song, _NEW, song.title, undo=before)
        session.flush()
        session.expire_all()
        assert song.current_fingerprint_id == fingerprint
        if stale:
            assert song.current_identification_run_id is None
            assert run.source_modified_time_ns == _OLD[1] - 1
        else:
            assert song.current_identification_run_id == run_id
            assert song.review_state == "required" and song.candidate_count == 2
            assert (run.source_size_bytes, run.source_modified_time_ns) == _NEW
