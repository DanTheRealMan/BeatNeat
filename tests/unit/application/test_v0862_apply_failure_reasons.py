"""0.8.62: a stopped Apply explains itself, end to end, and keeps every approval it put back.

Production, 2026-11-29: a Review Bulk Apply of 32 files stopped at the third file. The journal
said ``error_kind: MetadataMutationError, step: record_intent``, and Activity and Recent jobs said
"Bulk Apply failed and every completed file was restored from its verified backup." The cause
was the file's change: the approval wrote no genre, but the Apply would have written the file's
junk genre "BadMusic". The two files already written were put back, but they lost their
approvals and left the next attempt.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from uuid import NAMESPACE_URL, uuid4, uuid5

import pytest
from sqlalchemy import select
from tests.unit.application.test_bulk_metadata_mutation import (
    _authorize,
    _complete_projection,
    _digest,
    _identity,
    _setup_plan,
    _write_source,
)

from beatneat.application import apply_failure_text as text
from beatneat.application.bulk_metadata_mutation import (
    BulkMetadataMutationError,
    BulkMetadataMutationExecutor,
    BulkMutationMember,
    BulkMutationPlan,
)
from beatneat.application.failure_detail import failure_detail, validate_failure_document
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.genre_policy import review_written_genre
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
)
from beatneat.application.mutation_plan import MutationAuthorization, build_mutation_manifest
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import (
    IdentificationCandidateModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.domain.genre_policy import GenrePolicy
from beatneat.ui.job_surface_controller import _read_recent_activities, transaction_detail

KINDS = (
    text.SOURCE_CHANGED,
    text.SOURCE_MISSING,
    text.DESTINATION_EXISTS,
    text.APPROVAL_CHANGED,
    text.RECOVERY_REQUIRED,
    text.PATH_TOO_LONG,
    text.LINK_IN_PATH,
    text.FILESYSTEM,
    text.VERIFICATION,
    text.PATH_HOLD,
)


@pytest.mark.parametrize("kind", KINDS)
def test_each_refusal_kind_keeps_a_plain_reason_and_a_next_step(kind: str) -> None:
    refusal = MetadataMutationError("Technical words.", kind=kind)

    reason = text.failure_reason(refusal)
    step = text.next_step(refusal)
    document = failure_detail(refusal, step="record_intent")
    sentence = text.file_failure_message(refusal, name="Rock\\a.mp3")

    # 0.8.65: on Linux and macOS a restart can leave a stopped Apply's copy, and the step says so.
    left_copy = text.left_copy_note() if kind == text.RECOVERY_REQUIRED else ""
    assert reason == text._REASONS[kind] and step == text._NEXT_STEPS[kind] + left_copy
    # The journal keeps the error's own words and the plain reason.
    validate_failure_document(document)
    assert (document["message"], document["reason"]) == ("Technical words.", reason)
    # The dialog and Activity say which file, why and what to do.
    assert sentence == (
        f"Nothing was written: Apply stopped at Rock\\a.mp3, because {reason}. {step}"
    )
    assert text.is_plain_failure(sentence)


def test_a_refusal_with_its_own_reason_and_an_unknown_error_keep_their_words() -> None:
    own = MetadataMutationError("x", kind=text.APPROVAL_CHANGED, reason="its approval is gone")
    assert text.failure_reason(own) == "its approval is gone"
    assert text.failure_reason(RuntimeError("Something odd happened.")) == (
        "something odd happened"
    )
    assert text.failure_kind(OSError(5, "Access is denied")) == text.FILESYSTEM


@pytest.mark.parametrize(
    ("message", "clause"),
    [
        # A file named first keeps its capital ("because Synthetic Source.mp3 ...").
        ("Synthetic Source.mp3 was left as it is: the repair could not be recorded.", None),
        ("BeatNeat didn't change Song.mp3: no file is at its name now.", None),
        ("BadMusic is not a genre.", None),
        # A name that starts with a sentence lead keeps it too, read from the write's paths.
        ("The Wall.mp3 was left as it is.", None),
        ("The Wall changed after the preview.", None),
        ("Pink Floyd holds a newer copy.", None),
        # The program's own sentences still read as a clause after "because".
        ("The file changed after the preview.", "the file changed after the preview"),
        ("Nothing at its name could be read.", "nothing at its name could be read"),
        ("Its approval is gone.", "its approval is gone"),
    ],
)
def test_a_reason_lowers_only_its_own_sentence_leads_never_a_name(
    message: str, clause: str | None
) -> None:
    """0.8.64: the clause after "because" lowered every first word but a few, so a reason that
    started with a file's name read "because synthetic Source.mp3 ..."."""

    paths = (Path("C:/Music/Pink Floyd/The Wall.mp3"), Path("C:/Music/Pink Floyd/.The Wall.tmp"))
    expected = message.rstrip(".") if clause is None else clause
    assert text.failure_reason(RuntimeError(message), paths=paths) == expected
    sentence = text.file_failure_message(
        MetadataMutationError("x", reason=message), name="The Wall.mp3", paths=paths
    )
    assert f", because {expected}. " in sentence


def test_messages_never_keep_a_full_path() -> None:
    message = (
        "The reviewed transaction source is no longer available at "
        r"X:\Music\Collection\Some Artist\03 A Song.mp3. Rescan the Library; "
        r"backup \\nas.example\Share\Recovery\abc\03 A Song.mp3 kept."
    )
    plain = text.plain_message(message)
    assert "X:\\" not in plain and "nas.example" not in plain and "Collection" not in plain
    assert plain.count("03 A Song.mp3") == 2
    known = Path("/library/Rock Band/Album/song name.mp3")
    assert text.plain_message(f"failed at {known} today", paths=[known]) == (
        "failed at song name.mp3 today"
    )


def test_the_batch_sentence_names_the_file_what_was_put_back_and_what_to_do() -> None:
    sentence = text.bulk_failure_message(
        position=3,
        total=32,
        name="Library\\Some Artist\\03 A Song.mp3",
        reason="the file changed after the preview",
        completed=2,
        compensated=True,
        step="Rescan it and approve it again.",
    )
    assert sentence == (
        "Bulk Apply stopped at file 3 of 32, Library\\Some Artist\\03 A Song.mp3: "
        "the file changed after the preview, so nothing was written for it. The 2 files already "
        "written were put back from their verified backups. Their approvals stay, so they can "
        "be applied again. Rescan it and approve it again. To write the other 31 now, leave it "
        "out of the selection and apply again."
    )
    stuck = text.bulk_failure_message(
        position=1, total=2, name="a.mp3", reason="r", completed=1, compensated=False, step="s"
    )
    assert "need recovery" in stuck and "Rescan" not in stuck
    renew = text.bulk_failure_message(
        position=2,
        total=3,
        name="b.mp3",
        reason="r",
        completed=1,
        compensated=True,
        step="s",
        approvals_to_renew=("a.mp3",),
    )
    assert "Approve again before applying: a.mp3." in renew


def test_the_genre_a_review_apply_writes_never_carries_a_junk_genre() -> None:
    policy = GenrePolicy()
    # Production: an approval without a genre for a file tagged "BadMusic" writes none.
    assert review_written_genre(policy, None, "BadMusic", field_policy="propose") is None
    assert review_written_genre(policy, "Rock", "BadMusic", field_policy="propose") == "Rock"
    assert review_written_genre(policy, None, "Rock", field_policy="propose") == "Rock"
    # A genre the field policy keeps is the file's own, exactly (even a junk one).
    assert (
        review_written_genre(policy, "BadMusic", "BadMusic", field_policy="never_change")
        == "BadMusic"
    )


def test_a_member_whose_change_no_longer_matches_its_approval_refuses_the_batch_first(
    tmp_path: Path,
) -> None:
    # Two approvals record no genre while their changes write "Test" (the production shape:
    # an approval without a genre, the file's genre in the change).
    session_factory, plan = _approved_plan(tmp_path, count=4, no_genre=(1, 3))
    originals = {
        member.manifest.source.path: _digest(member.manifest.source.path) for member in plan.members
    }
    file_store = FileTransactionEventStore(session_factory)
    executor = BulkMetadataMutationExecutor(
        event_store=BulkFileTransactionEventStore(session_factory),
        file_event_store=file_store,
        project=lambda operation_id: _complete_projection(file_store, operation_id),
    )

    with pytest.raises(BulkMetadataMutationError) as raised:
        executor.apply(plan=plan, authorization=_authorize(plan))

    error = raised.value
    assert error.compensated is None and error.refused_member_indexes == (1, 3)
    assert error.refusal_kind == text.APPROVAL_CHANGED
    assert str(error).startswith(
        "Nothing was written: Bulk Apply refused file 2 of 4, song-1.mp3, because its change "
        "no longer matches its approval (its approval writes no genre, but this Apply would "
        'write "Test" as the genre).'
    )
    assert "Also refused: file 4, song-3.mp3." in str(error)
    assert "To write the other 2 now, leave them out of the selection" in str(error)
    assert error.refused_member_reasons[3].startswith("its change no longer matches")
    # Nothing was recorded or written.
    with session_factory() as session:
        assert session.scalar(select(ReviewDecisionModel).limit(1)) is not None
    assert not BulkFileTransactionEventStore(session_factory).list_recent(limit=5)
    assert all(_digest(path) == digest for path, digest in originals.items())


def test_the_executor_names_an_approval_mismatch_in_plain_words(tmp_path: Path) -> None:
    session_factory, plan = _approved_plan(tmp_path, count=2, no_genre=(0,))
    member = plan.members[0]

    with pytest.raises(MetadataMutationError) as raised:
        MetadataMutationExecutor(event_store=FileTransactionEventStore(session_factory)).apply(
            manifest=member.manifest,
            authorization=MutationAuthorization(
                member.manifest.manifest_id, True, False, member.review_candidate_id
            ),
        )

    error = raised.value
    assert error.kind == text.APPROVAL_CHANGED
    assert error.reason == (
        "its change no longer matches its approval (its approval writes no genre, but this "
        'Apply would write "Test" as the genre)'
    )
    assert "immutable Review execution snapshot" in str(error)
    assert error.detail is not None and error.detail["step"] == "record_intent"
    assert error.detail["reason"] == error.reason


def test_a_changed_file_and_a_taken_name_name_their_kind(tmp_path: Path) -> None:
    session_factory, plan = _setup_plan(tmp_path, count=2)
    member = plan.members[0]
    source = member.manifest.source.path
    source.write_bytes(source.read_bytes() + b"changed")
    executor = MetadataMutationExecutor(event_store=FileTransactionEventStore(session_factory))
    authorization = MutationAuthorization(
        member.manifest.manifest_id, True, False, member.review_candidate_id
    )
    with pytest.raises(MetadataMutationError) as changed:
        executor.apply(manifest=member.manifest, authorization=authorization)
    assert changed.value.kind == text.SOURCE_CHANGED
    assert text.failure_reason(changed.value) == "the file changed after the preview"

    library = tmp_path / "moving"
    library.mkdir()
    moving = library / "old.mp3"
    _write_source(moving, title="Old")
    (library / "new.mp3").write_bytes(b"occupied")
    manifest = build_mutation_manifest(
        decision_id=str(uuid4()),
        source=_identity(moving),
        managed_values=member.manifest.managed_values,
        library_root=library.resolve(),
        target_relative_path=PureWindowsPath("new.mp3"),
        backup_root=(tmp_path / "backups").resolve(),
    )
    with pytest.raises(MetadataMutationError) as taken:
        executor.apply(
            manifest=manifest,
            authorization=MutationAuthorization(manifest.manifest_id, True, True, "candidate"),
        )
    assert taken.value.kind == text.DESTINATION_EXISTS
    assert text.next_step(taken.value).startswith("Rename or move the file")


@pytest.mark.parametrize("failing", [0, 1, 2])
def test_a_bulk_failure_at_member_k_names_member_k_on_every_compensation_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: int
) -> None:
    session_factory, plan = _setup_plan(tmp_path, count=3)
    file_store = FileTransactionEventStore(session_factory)
    original_apply = MetadataMutationExecutor.apply
    calls = 0

    def fail_member(self: MetadataMutationExecutor, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        if calls == failing + 1:
            raise MetadataMutationError(
                "The source changed after authorization; Apply was refused.",
                kind=text.SOURCE_CHANGED,
            )
        return original_apply(self, **kwargs)

    monkeypatch.setattr(MetadataMutationExecutor, "apply", fail_member)
    executor = BulkMetadataMutationExecutor(
        event_store=BulkFileTransactionEventStore(session_factory),
        file_event_store=file_store,
        project=lambda operation_id: _complete_projection(file_store, operation_id),
    )

    with pytest.raises(BulkMetadataMutationError) as raised:
        executor.apply(plan=plan, authorization=_authorize(plan))

    error = raised.value
    name = f"song-{failing}.mp3"
    assert error.failed_member_index == failing and error.failed_member_name == name
    assert str(error).startswith(
        f"Nothing was written: Bulk Apply stopped at file 1 of 3, {name}, because the file "
        "changed after the preview."
        if failing == 0
        else f"Bulk Apply stopped at file {failing + 1} of 3, {name}: the file changed after "
        "the preview, so nothing was written for it."
    )
    assert error.next_step == "Rescan it and approve it again."
    events = BulkFileTransactionEventStore(session_factory).load_transaction(error.operation_id)
    compensation = [
        event for event in events if event.event_type in {"COMPENSATION_INTENT", "ROLLED_BACK"}
    ]
    assert [event.event_type for event in compensation] == ["COMPENSATION_INTENT", "ROLLED_BACK"]
    for event in compensation:
        assert event.payload["failed_member_name"] == name
        assert event.payload["failed_member_position"] == failing + 1
        assert event.payload["error_reason"] == "the file changed after the preview"
        assert name in str(event.payload["error_message"])
        detail = event.payload["error_detail"]
        assert isinstance(detail, dict) and detail["reason"] == event.payload["error_reason"]
    assert compensation[-1].payload["error_message"] == str(error)
    # Recent jobs shows the batch's reason.
    assert transaction_detail(compensation[-1].payload) == str(error)


def test_the_reason_survives_a_compensation_that_needs_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, plan = _setup_plan(tmp_path, count=3)
    file_store = FileTransactionEventStore(session_factory)
    original_apply = MetadataMutationExecutor.apply
    calls = 0

    def fail_third(self: MetadataMutationExecutor, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        if calls == 3:
            raise OSError(28, "No space left on device")
        return original_apply(self, **kwargs)

    def broken_undo(self: MetadataMutationExecutor, *_args: object, **_kwargs: object) -> None:
        raise OSError("injected restore failure")

    monkeypatch.setattr(MetadataMutationExecutor, "apply", fail_third)
    monkeypatch.setattr(MetadataMutationExecutor, "undo", broken_undo)
    executor = BulkMetadataMutationExecutor(
        event_store=BulkFileTransactionEventStore(session_factory),
        file_event_store=file_store,
        project=lambda operation_id: _complete_projection(file_store, operation_id),
    )

    with pytest.raises(BulkMetadataMutationError) as raised:
        executor.apply(plan=plan, authorization=_authorize(plan))

    error = raised.value
    assert error.compensated is False
    assert str(error).startswith(
        "Bulk Apply stopped at file 3 of 3, song-2.mp3: the file system refused a step of the "
        "write. The files already written could not all be put back; they need recovery"
    )
    terminal = BulkFileTransactionEventStore(session_factory).load_transaction(
        str(error.operation_id)
    )[-1]
    assert terminal.event_type == "RECOVERY_REQUIRED"
    assert terminal.payload["error_message"] == str(error)
    assert terminal.payload["error_reason"] == "the file system refused a step of the write"
    detail = terminal.payload["error_detail"]
    assert isinstance(detail, dict) and detail["message"] == "[Errno 28] No space left on device"


def test_a_file_put_back_by_a_failed_batch_keeps_its_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Production: the two files written before the refused third were put back exactly, but
    their approvals were consumed and the next Bulk Apply left them out."""

    session_factory, plan = _approved_plan(tmp_path, count=3)
    projection = FileProjectionService(session_factory=session_factory)
    original_apply = MetadataMutationExecutor.apply
    calls = 0

    def fail_third(self: MetadataMutationExecutor, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        if calls == 3:
            raise MetadataMutationError("Refused.", kind=text.APPROVAL_CHANGED)
        return original_apply(self, **kwargs)

    monkeypatch.setattr(MetadataMutationExecutor, "apply", fail_third)
    executor = BulkMetadataMutationExecutor(
        event_store=BulkFileTransactionEventStore(session_factory),
        file_event_store=FileTransactionEventStore(session_factory),
        project=projection.project,
    )

    with pytest.raises(BulkMetadataMutationError) as raised:
        executor.apply(plan=plan, authorization=_authorize(plan))

    error = raised.value
    assert error.compensated is True and error.completed_members == 2
    assert error.approvals_to_renew == ()
    assert "Their approvals stay, so they can be applied again." in str(error)
    with session_factory() as session:
        repository = IdentificationReviewRepository(session)
        for member in plan.members:
            path = member.manifest.source.path
            record = session.scalar(
                select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
            )
            assert record is not None and record.review_state == "approved"
            current = repository.list_current_candidates(path, limit=5)
            assert [candidate.status for candidate in current] == ["selected"]
            assert current[0].id == member.review_candidate_id
    events = BulkFileTransactionEventStore(session_factory).load_transaction(
        str(error.operation_id)
    )
    rolled_back = [event for event in events if event.event_type == "MEMBER_ROLLED_BACK"]
    assert [event.payload["approval_kept"] for event in rolled_back] == [True, True]


def test_recent_jobs_and_activity_show_a_failed_apply_s_reason(tmp_path: Path) -> None:
    from beatneat.application.activity_feed import read_activity

    factory = create_session_factory(create_database(tmp_path / "activity.sqlite3"))
    store = WorkflowActivityEventStore(factory)
    operation = uuid4().hex
    message = text.bulk_failure_message(
        position=3,
        total=32,
        name="Library\\Some Artist\\03 A Song.mp3",
        reason="its change no longer matches its approval (its approval writes no genre, but "
        'this Apply would write "BadMusic" as the genre)',
        completed=2,
        compensated=True,
        step="Approve it again in Review.",
    )
    store.append(
        operation_kind="bulk_apply",
        event_type="STARTED",
        source_path="32 selected Review files",
        message="Preparing one exact Bulk Apply for 32 approved files.",
        operation_id=operation,
    )
    store.append(
        operation_kind="bulk_apply",
        event_type="FAILED",
        source_path="32 selected Review files",
        message=message,
        operation_id=operation,
    )

    (job,) = [item for item in _read_recent_activities(factory) if operation[:8] in item.label]
    assert job.errors == 1 and job.detail == message
    (entry,) = read_activity(factory).entries
    assert entry.title == "Batch Apply failed" and entry.detail == message
    assert "BadMusic" in entry.detail and "To write the other 31 now" in entry.detail
    assert transaction_detail({"failure": {"reason": "the file changed after the preview"}}) == (
        "The file changed after the preview."
    )


def _approved_plan(
    tmp_path: Path, *, count: int, no_genre: tuple[int, ...] = ()
) -> tuple[object, BulkMutationPlan]:
    """Members with real inventory records, selected candidates and approved decisions;
    the approvals of ``no_genre`` record no genre while their changes write "Test"."""

    library = (tmp_path / "library").resolve()
    backup = (tmp_path / "backups").resolve()
    library.mkdir()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    now = datetime(2026, 11, 29, tzinfo=UTC)
    members: list[BulkMutationMember] = []
    for index in range(count):
        source = library / f"song-{index}.mp3"
        _write_source(source, title=f"Old title {index}")
        identity = _identity(source)
        decision_id = str(uuid5(NAMESPACE_URL, f"approved-decision:{tmp_path}:{index}"))
        candidate_id = str(uuid5(NAMESPACE_URL, f"approved-candidate:{tmp_path}:{index}"))
        values = ManagedID3Values(
            title="Reviewed title",
            artist="Reviewed artist",
            album_artist="Reviewed artist",
            album="Reviewed album",
            track_number=index + 1,
            track_total=count,
            disc_number=1,
            disc_total=1,
            date="2026",
            genre="Test",
        )
        manifest = build_mutation_manifest(
            decision_id=decision_id,
            source=identity,
            managed_values=values,
            library_root=library,
            target_relative_path=PureWindowsPath(source.name),
            backup_root=backup,
        )
        with session_factory.begin() as session:
            record = InventoryRecordModel(
                path=str(source),
                normalized_path=_normalized(source),
                filename=source.name,
                size_bytes=identity.size_bytes,
                modified_time_ns=identity.modified_time_ns,
                status="ok",
                discovered_at=now,
                title=f"Old title {index}",
                artist="Old artist",
                artwork_count=0,
                identification_state="identified",
                review_state="approved",
                candidate_count=1,
                confidence_score=0.99,
            )
            session.add(record)
            session.flush()
            session.add(
                IdentificationCandidateModel(
                    id=candidate_id,
                    inventory_record_id=record.id,
                    provider="manual-values",
                    title="Reviewed title",
                    artist="Reviewed artist",
                    album="Reviewed album",
                    genre="Test",
                    confidence_score=1.0,
                    rank=1,
                    status="selected",
                    query_summary=json.dumps({"synthetic": True}),
                    retrieved_at=now,
                )
            )
            session.add(
                ReviewDecisionModel(
                    id=decision_id,
                    batch_id=str(uuid5(NAMESPACE_URL, f"approved-batch:{decision_id}")),
                    inventory_record_id=record.id,
                    candidate_id=candidate_id,
                    path=str(source),
                    decision="approved",
                    reason=None,
                    provider="manual-values",
                    proposed_title=values.title,
                    proposed_artist=values.artist,
                    proposed_album=values.album,
                    proposed_date=values.date,
                    proposed_genre=None if index in no_genre else values.genre,
                    confidence_score=1.0,
                    decided_at=now,
                    origin="manual",
                )
            )
            session.flush()
            ReviewExecutionSnapshotRepository(session).bind(
                manifest, MutationAuthorization(manifest.manifest_id, True, False, candidate_id)
            )
        members.append(BulkMutationMember(manifest, candidate_id))
    return session_factory, BulkMutationPlan.build(members)


def _normalized(path: Path) -> str:
    from beatneat.db.inventory_scope import normalize_path

    return normalize_path(path)


def test_review_s_preview_finds_a_change_that_no_longer_matches_its_approval(
    tmp_path: Path,
) -> None:
    from beatneat.ui.review_apply_controller import failed_member_paths

    session_factory, plan = _approved_plan(tmp_path, count=3, no_genre=(2,))
    store = FileTransactionEventStore(session_factory)
    members = [(member.manifest, member.review_candidate_id, False) for member in plan.members]

    # The preview asks before the confirmation binds a snapshot (Review leaves the file out).
    assert store.review_authority_problems(members, require_snapshot=False) == {
        2: 'its approval writes no genre, but this Apply would write "Test" as the genre'
    }
    # The banner's Show in Review selects exactly the files a refusal names.
    refused = BulkMetadataMutationError("x", refused_member_indexes=(2,), failed_member_index=2)
    assert failed_member_paths(plan, refused) == (plan.members[2].manifest.source.path,)
    stopped = BulkMetadataMutationError(
        "x", failed_member_index=1, approvals_to_renew=("song-0.mp3",)
    )
    assert failed_member_paths(plan, stopped) == (
        plan.members[1].manifest.source.path,
        plan.members[0].manifest.source.path,
    )
