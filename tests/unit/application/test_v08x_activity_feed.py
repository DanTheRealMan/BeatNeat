"""0.8.9 (Activity and Tools): Activity's rows, one per thing the user did.

The journals record one Review Apply as many events (nine verified steps per file, the batch's
events and the decisions); Activity groups them by transaction, batch, run and decision group.
Synthetic fixtures only.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from beatneat.application import activity_feed
from beatneat.application.activity_feed import (
    ACTIVITY_FILTERS,
    ActivityEntry,
    _decision_entries,
    _fold_full_auto_runs,
    _Run,
    clear_fact_cache,
    find_entry,
    group_by_day,
    read_activity,
    read_activity_detail,
    short_folder,
)
from beatneat.application.home_overview import recent_changes
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.activity_repository import ActivityRepository, DecisionRow, FileWriteFacts
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.home_overview_repository import JournalHead
from beatneat.db.models import BulkFileTransactionEventModel
from beatneat.db.repositories import ScanJobRepository
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.domain.scope import OperationScope, ScanRoot

NOW = datetime(2026, 11, 9, 15, 0, tzinfo=UTC)


def _decision(
    minutes_ago: float,
    *,
    decision: str = "approved",
    provider: str = "acoustid+musicbrainz",
    origin: str = "manual",
    sequence: int = 1,
    record: int = 1,
) -> DecisionRow:
    return DecisionRow(
        sequence=sequence,
        decision_id=str(uuid4()),
        batch_id=str(uuid4()),
        inventory_record_id=record,
        path=f"M:\\Music\\Neon Atlas\\Afterglow\\{record:02d}.mp3",
        decision=decision,
        provider=provider,
        origin=origin,
        title=f"Song {record}",
        artist="Neon Atlas",
        album="Afterglow",
        decided_at=NOW - timedelta(minutes=minutes_ago),
    )


# Grouping --------------------------------------------------------------------------------------


def test_consecutive_approvals_are_one_row_and_offer_revoke_for_those_still_waiting() -> None:
    rows = [
        _decision(0, sequence=5, record=3),
        _decision(2, sequence=4, record=2),
        _decision(4, sequence=3, record=1),
        # Over ten minutes before the next: a row of its own.
        _decision(40, sequence=2, record=9),
    ]
    waiting = frozenset({rows[0].decision_id, rows[1].decision_id})

    entries = _decision_entries(rows, waiting, {})

    assert [(entry.title, entry.count) for entry in entries] == [
        ("Approved 3 proposals", 3),
        ("Approved 1 proposal", 1),
    ]
    first = entries[0]
    assert first.kind == "decision" and first.filters == ("decisions",)
    assert first.writes_files is False
    assert first.detail.startswith("Decisions only; nothing written")
    assert "2 still waiting to be applied" in first.detail
    assert first.revoke_paths == (rows[0].path, rows[1].path)
    assert entries[1].revoke_paths == ()


def test_tool_and_full_auto_decisions_are_not_rows_and_applied_approvals_fold_into_the_apply() -> (
    None
):
    review = _decision(10, sequence=4, record=1)
    rows = [
        _decision(0, provider="artist-names", sequence=7, record=2),
        _decision(1, origin="full_auto", sequence=6, record=3),
        _decision(3, decision="kept_unresolved", sequence=5, record=4),
        review,
    ]
    # The approval was applied one minute later: "Approve and apply now" is one thing.
    applied = {review.decision_id: review.decided_at + timedelta(minutes=1)}

    entries = _decision_entries(rows, frozenset(), applied)

    assert [entry.title for entry in entries] == ["Kept 1 track unresolved"]


def test_an_approval_applied_much_later_stays_its_own_row() -> None:
    review = _decision(60)
    applied = {review.decision_id: review.decided_at + timedelta(minutes=30)}

    entries = _decision_entries([review], frozenset(), applied)

    assert [entry.title for entry in entries] == ["Approved 1 proposal"]
    assert entries[0].detail == "Decisions only · applied later"


def _head(
    journal: str,
    kind: str,
    *,
    minutes_ago: float,
    sequence: int,
    operation_id: str | None = None,
) -> JournalHead:
    return JournalHead(
        journal=journal,  # type: ignore[arg-type]
        sequence=sequence,
        operation_id=operation_id or uuid4().hex,
        parent_operation_id=None,
        transaction_kind=kind,
        occurred_at=NOW - timedelta(minutes=minutes_ago),
    )


def test_single_writes_of_different_sources_never_fold_into_one_row() -> None:
    heads = [
        _head("file", "file_apply", minutes_ago=0, sequence=4),
        _head("file", "file_apply", minutes_ago=1, sequence=3),
        _head("file", "file_apply", minutes_ago=2, sequence=2),
        _head("file", "file_apply", minutes_ago=3, sequence=1),
    ]
    sources = {
        heads[0].operation_id: "full_auto",
        heads[1].operation_id: "full_auto",
        heads[2].operation_id: "credits",
        heads[3].operation_id: "review",
    }

    rows = recent_changes(heads, {}, limit=10, source_of=lambda head: sources[head.operation_id])

    assert [(row.source, row.count) for row in rows] == [
        ("full_auto", 2),
        ("credits", 1),
        ("review", 1),
    ]
    # Without sources (Home) the four fold into one row, as before.
    assert [row.count for row in recent_changes(heads, {}, limit=10)] == [4]


def _entry(
    key: str, *, minutes_ago: float, source: str = "", journal: str = "file"
) -> ActivityEntry:
    at = NOW - timedelta(minutes=minutes_ago)
    return ActivityEntry(
        key=key,
        kind="write",
        filters=("file_changes",),
        title="Wrote 2 tracks",
        detail="From Full Auto",
        at=at,
        first_at=at,
        journal=journal,
        count=2,
        writes_files=True,
        source=source,
    )


def test_a_full_auto_run_and_the_writes_inside_it_are_one_row() -> None:
    run = _entry("workflow:run", minutes_ago=0, journal="workflow", source="full_auto")
    run = ActivityEntry(**{**_fields(run), "title": "Full Auto finished", "writes_files": False})
    inside = _entry("file:a", minutes_ago=5, source="full_auto")
    outside = _entry("file:b", minutes_ago=120, source="full_auto")
    review = _entry("file:c", minutes_ago=6, source="review")
    runs = [_Run("run", NOW - timedelta(minutes=20), NOW)]

    entries, absorbed = _fold_full_auto_runs([run, inside, outside, review], runs)

    assert [entry.key for entry in entries] == ["workflow:run", "file:b", "file:c"]
    assert [entry.key for entry in absorbed["workflow:run"]] == ["file:a"]
    assert entries[0].title == "Full Auto finished · wrote 2 tracks"
    assert entries[0].writes_files


def _fields(entry: ActivityEntry) -> dict[str, object]:
    return {name: getattr(entry, name) for name in entry.__slots__}  # type: ignore[attr-defined]


def test_rows_group_by_local_day_today_yesterday_then_dates() -> None:
    today = _entry("file:1", minutes_ago=10)
    yesterday = _entry("file:2", minutes_ago=60 * 24)
    older = _entry("file:3", minutes_ago=60 * 24 * 5)

    groups = group_by_day(
        [today, yesterday, older], today=NOW, to_local=lambda moment: moment.astimezone(UTC)
    )

    assert [label for label, _rows in groups][:2] == ["Today", "Yesterday"]
    assert groups[2][0] == "Wednesday 4 November 2026"


def test_short_folder_names_the_album_folder() -> None:
    assert short_folder("M:\\Music\\Neon Atlas\\Afterglow\\01 - Afterglow.mp3") == (
        "Neon Atlas / Afterglow"
    )
    assert short_folder("M:\\loose.mp3") == "M:\\"


def test_the_filter_row_is_the_wireframes() -> None:
    assert [label for _key, label in ACTIVITY_FILTERS] == [
        "Everything",
        "File changes",
        "Decisions",
        "Duplicates",
        "Plex",
        "Tools",
        "Scans",
    ]


# End to end: one Apply is one row ---------------------------------------------------------------


@pytest.fixture
def applied(tmp_path: Path) -> tuple[AutomationService, Path]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-activity-apply")
    service = AutomationService.open(seeded.app_paths)
    service.update_settings({"backup_directory": str(seeded.backup_directory)})
    service.approve(seeded.source_path, seeded.candidate_id)
    preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    service.execute_review_apply(
        seeded.source_path,
        seeded.candidate_id,
        confirmation_id=str(preview["confirmation_id"]),
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
    )
    return service, seeded.source_path


def test_one_apply_is_one_row_with_its_verified_steps(
    applied: tuple[AutomationService, Path],
) -> None:
    service, _source = applied
    try:
        feed = read_activity(service.session_factory)
        writes = [entry for entry in feed.entries if entry.writes_files]
        decisions = [entry for entry in feed.entries if entry.kind == "decision"]
        # The approval the Apply used right after is part of the Apply's row.
        assert decisions == []
        assert len(writes) == 1
        write = writes[0]
        assert write.title == "Wrote 1 track"
        assert write.detail.startswith("From Review · 1 file tagged")
        assert write.detail.endswith("files verified")
        assert write.undo_operation == "review.undo"
        assert write.undo_operation_id == write.operation_ids[0]
        detail = read_activity_detail(service.session_factory, write)
        # Every event of the file's transaction, from intent to committed (seven when the file
        # keeps its path; nine when it moves).
        assert detail.verified_steps == len(detail.steps) >= 7
        assert detail.steps[0].event_type == "INTENT_RECORDED"
        assert detail.steps[-1].event_type == "COMMITTED"
        assert len(detail.tracks) == 1
        # 0.8.37 (part LE): what the write replaced, old -> new, from its journal.
        changes = {change.field: change for change in detail.tracks[0].changes}
        assert changes["title"].before == "Synthetic Source"
        assert changes["title"].after == "Synthetic Verified Title"
        assert detail.tracks[0].detail.startswith(
            "Title: “Synthetic Source” → “Synthetic Verified Title”"
        )
        # The automation operations return the same rows.
        result = service.invoke("history.activity", {"filter": "file_changes"})
        assert [row["title"] for row in result["entries"]] == ["Wrote 1 track"]
        assert result["media_changed"] is False
        detail_result = service.invoke("history.activity.detail", {"key": write.key})
        assert detail_result["verified_steps"] == detail.verified_steps
        assert {
            "field": "title",
            "label": "Title",
            "before": "Synthetic Source",
            "after": "Synthetic Verified Title",
        } in detail_result["tracks"][0]["changes"]
        assert service.invoke("history.activity", {"filter": "decisions"})["entries"] == []
    finally:
        service.close()


def test_an_approval_not_applied_yet_offers_revoke(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-activity-approve")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve(seeded.source_path, seeded.candidate_id)
        feed = read_activity(service.session_factory, activity_filter="decisions")
        assert [entry.title for entry in feed.entries] == ["Approved 1 proposal"]
        assert feed.entries[0].revoke_paths == (str(seeded.source_path),)
        # Withdrawn: nothing waits any more, so nothing to revoke.
        service.invoke("review.unapprove", {"path": str(seeded.source_path)})
        feed = read_activity(service.session_factory, activity_filter="decisions")
        assert feed.entries[0].revoke_paths == ()
    finally:
        service.close()


def test_search_matches_titles_artists_albums_and_folders(
    applied: tuple[AutomationService, Path],
) -> None:
    service, source = applied
    try:
        hits = read_activity(service.session_factory, query="synthetic verified")
        assert [entry.title for entry in hits.entries] == ["Wrote 1 track"]
        assert read_activity(service.session_factory, query="no such words here").entries == ()
        assert read_activity(service.session_factory, query=source.parent.name).entries, (
            "the folder matches"
        )
    finally:
        service.close()


def test_scans_and_workflow_outcomes_are_one_row_each(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "activity.sqlite3")
    factory = create_session_factory(engine)
    media = tmp_path / "media"
    media.mkdir()
    with factory.begin() as session:
        repository = ScanJobRepository(session)
        job = repository.create_queued(OperationScope(roots=(ScanRoot(media, recursive=True),)))
        repository.mark_running(job.id)
        repository.finish(job.id, status="completed")
    store = WorkflowActivityEventStore(factory)
    operation = uuid4().hex
    store.append(
        operation_kind="plex_sync",
        event_type="STARTED",
        source_path="Library",
        message="Plex sync started for 3 tracks.",
        operation_id=operation,
    )
    store.append(
        operation_kind="plex_sync",
        event_type="COMPLETED",
        source_path="Library",
        message="Plex sync completed: 3 tracks updated.",
        operation_id=operation,
    )
    refused = uuid4().hex
    store.append(
        operation_kind="metadata_apply",
        event_type="BLOCKED",
        source_path="M:\\Music\\a.mp3",
        message="Apply refused: the file changed on disk. Review it again.",
        operation_id=refused,
    )

    feed = read_activity(factory)

    titles = {entry.title: entry for entry in feed.entries}
    assert set(titles) == {"Scan finished", "Plex synced", "Apply was refused"}
    assert titles["Plex synced"].filters == ("plex",)
    assert titles["Scan finished"].filters == ("scans",)
    assert titles["Apply was refused"].detail.endswith("nothing written")
    assert read_activity(factory, activity_filter="plex").entries[0].title == "Plex synced"
    # history.activity.detail finds these rows from their own source, unchanged.
    for entry in feed.entries:
        assert find_entry(factory, entry.key) == entry
    assert find_entry(factory, "scan:no-such-job") is None
    engine.dispose()


def test_limits_and_filters_are_checked() -> None:
    with pytest.raises(ValueError, match="limit"):
        read_activity(lambda: None, limit=0)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="filter"):
        read_activity(lambda: None, activity_filter="nope")  # type: ignore[arg-type]


def test_one_batch_apply_of_three_tracks_keeps_its_undo_inside(tmp_path: Path) -> None:
    """A real bulk Apply (the batch's own events, three files' events, three decisions decided
    long before) stays one row, including the Undo that marks it."""

    from tests.unit.application.test_bulk_metadata_mutation import (
        _authorize,
        _complete_projection,
        _setup_plan,
    )

    from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationExecutor
    from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
    from beatneat.db.file_transaction_repository import FileTransactionEventStore

    factory, plan = _setup_plan(tmp_path, count=3)
    file_store = FileTransactionEventStore(factory)  # type: ignore[arg-type]
    executor = BulkMetadataMutationExecutor(
        event_store=BulkFileTransactionEventStore(factory),  # type: ignore[arg-type]
        file_event_store=file_store,
        project=lambda operation_id: _complete_projection(file_store, operation_id),
    )
    receipt = executor.apply(plan=plan, authorization=_authorize(plan))

    feed = read_activity(factory)  # type: ignore[arg-type]
    writes = [entry for entry in feed.entries if entry.writes_files]
    assert [(entry.title, entry.count) for entry in writes] == [("Wrote 3 tracks", 3)]
    write = writes[0]
    assert write.journal == "bulk" and write.operation_ids == (receipt.operation_id,)
    assert write.undo_operation == "review.bulk_undo"
    detail = read_activity_detail(factory, write)  # type: ignore[arg-type]
    # The batch's events and every member's: one row folds them all.
    members = {member.operation_id for member in receipt.member_receipts}
    assert {step.operation_id for step in detail.steps} == members | {receipt.operation_id}
    assert len(detail.tracks) == 3
    # The page's batch rows read their members: the search finds a member's title, and the
    # row found by its key (history.activity.detail) is the listed row.
    title = detail.tracks[-1].title.split(" · ")[0]
    hits = read_activity(factory, query=title)  # type: ignore[arg-type]
    assert write.key in [entry.key for entry in hits.entries]
    assert title.casefold() in write.search_text
    found = find_entry(factory, write.key)  # type: ignore[arg-type]
    assert found is not None
    assert (found.title, found.detail, found.search_text) == (
        write.title,
        write.detail,
        write.search_text,
    )
    # A page without a search reads the members' paths alone: the same paths as their facts.
    ordered = [member.operation_id for member in receipt.member_receipts]
    with factory() as session:  # type: ignore[operator]
        repository = ActivityRepository(session)
        facts = repository.member_facts(ordered)
        assert len(facts) == 3
        assert repository.member_paths(ordered) == {
            operation: (fact.source, fact.target) for operation, fact in facts.items()
        }
        # A search reads every member's paths and parses only the members holding a word.
        word = title.split()[0].casefold()
        paths, found = repository.member_search(ordered, [word])
        assert paths == repository.member_paths(ordered)
        assert found and set(found) <= set(ordered)
        assert all(
            word
            in " ".join(
                value or "" for value in (fact.title, fact.artist, fact.album, fact.target)
            ).casefold()
            for fact in found.values()
        )
        assert repository.member_search(ordered, ["no-such-word"])[1] == {}
    # A search in capitals (folded) and one with a word payload text escapes (read whole).
    assert write.key in [entry.key for entry in read_activity(factory, query=title.upper()).entries]  # type: ignore[arg-type]
    assert read_activity(factory, query=f"{title} öä").entries == ()  # type: ignore[arg-type]
    # The three decisions were made long before the Apply: one decision row of their own.
    decisions = [entry for entry in feed.entries if entry.kind == "decision"]
    assert [entry.title for entry in decisions] == ["Approved 3 proposals"]

    executor.undo(receipt)
    feed = read_activity(factory)  # type: ignore[arg-type]
    titles = [entry.title for entry in feed.entries if entry.writes_files]
    assert titles == ["Wrote 3 tracks"]
    assert next(entry for entry in feed.entries if entry.writes_files).outcome == "undone"


def test_written_values_come_with_the_heads_and_facts_are_read_once(
    applied: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A single-file write's facts come with its head (the same row), so listing reads no write
    again by operation; a row's detail reads its writes' facts once per process (a committed
    write's facts never change)."""

    service, _source = applied
    clear_fact_cache()
    asked: list[int] = []
    original = ActivityRepository.file_write_facts

    def counting(self: ActivityRepository, operation_ids: Iterable[str]) -> dict[str, Any]:
        operations = list(operation_ids)
        asked.append(len(operations))
        return original(self, operations)

    monkeypatch.setattr(ActivityRepository, "file_write_facts", counting)
    try:
        feed = read_activity(service.session_factory)
        write = next(entry for entry in feed.entries if entry.writes_files)
        assert asked == []
        assert write.tracks and write.tracks[0].detail.startswith("tags written")
        first = read_activity_detail(service.session_factory, write)
        assert sum(asked) == 1
        asked.clear()
        assert read_activity_detail(service.session_factory, write) == first
        assert asked == []
        clear_fact_cache()
        read_activity_detail(service.session_factory, write)
        assert sum(asked) == 1
    finally:
        service.close()


def test_a_large_activity_read_does_not_outgrow_the_caches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(activity_feed, "FACT_CACHE_LIMIT", 2)
    members = ("first", "second", "third")
    paths = {member: (f"{member}.mp3", f"{member}-fixed.mp3") for member in members}
    facts = {
        member: FileWriteFacts(member, source, target, None, None, None, None)
        for member, (source, target) in paths.items()
    }
    monkeypatch.setattr(ActivityRepository, "member_facts", lambda _repository, _members: facts)
    monkeypatch.setattr(ActivityRepository, "member_paths", lambda _repository, _members: paths)
    engine = create_database(tmp_path / "activity.sqlite3")
    try:
        with create_session_factory(engine)() as session:
            repository = ActivityRepository(session)
            assert activity_feed._cached_member_facts(session, repository, members) == facts
            assert activity_feed._cached_member_paths(session, repository, members) == paths
            assert len(activity_feed._FACT_CACHE[engine]) <= 2
            assert len(activity_feed._PATH_CACHE[engine]) <= 2
    finally:
        engine.dispose()


def test_a_row_found_by_key_reads_the_full_auto_runs_only_for_full_auto_writes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    """history.activity.detail reads a write's Full Auto runs only when Full Auto wrote it; a
    write a run folds in is not a row (the list does not show it either), and the run's row
    counts it."""

    auto = _head("file", "file_apply", minutes_ago=5, sequence=2, operation_id="a" * 32)
    review = _head("file", "file_apply", minutes_ago=30, sequence=1, operation_id="b" * 32)
    changes = recent_changes(
        [auto, review],
        {},
        limit=10,
        source_of=lambda head: "full_auto" if head is auto else "review",
    )
    run = _Run("run", NOW - timedelta(minutes=20), NOW)
    run_row = ActivityEntry(
        **{
            **_fields(
                _entry("workflow:run", minutes_ago=0, journal="workflow", source="full_auto")
            ),
            "title": "Full Auto finished",
            "first_at": NOW - timedelta(minutes=20),
        }
    )
    read_parts: list[frozenset[str]] = []
    runs_read: list[int] = []

    def collect(*_args: Any, parts: frozenset[str], **_kwargs: Any) -> activity_feed._Collected:
        read_parts.append(parts)
        return activity_feed._Collected(
            batch_of={},
            batch_rows={},
            batch_ids=(),
            members={},
            facts={},
            batch_sources={},
            changes=changes,
            targets={},
            unify={},
            others=(run_row,) if "workflow" in parts else (),
            runs=(run,) if "workflow" in parts else (),
        )

    def workflow(_factory: Any) -> tuple[list[ActivityEntry], list[_Run], bool]:
        runs_read.append(1)
        return [run_row], [run], False

    monkeypatch.setattr(activity_feed, "_collect", collect)
    monkeypatch.setattr(activity_feed, "_workflow_entries", workflow)
    engine = create_database(tmp_path / "activity.sqlite3")
    request.addfinalizer(engine.dispose)
    factory = create_session_factory(engine)

    # A Review write: neither the runs nor the unifications are read.
    found = find_entry(factory, f"file:{'b' * 32}")
    assert found is not None and found.source == "review"
    assert read_parts == [frozenset({"targets"})] and runs_read == []
    # A Full Auto write inside a run: the runs are read, and the run folds it in.
    assert find_entry(factory, f"file:{'a' * 32}") is None
    assert runs_read == [1]
    # The run's row (a Full Auto run is not read from its own source alone) counts the write.
    found = find_entry(factory, "workflow:run")
    assert found is not None and found.title == "Full Auto finished · wrote 1 track"


def test_activity_resolves_only_the_batches_on_each_unfiltered_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "activity.sqlite3"))
    heads = tuple(
        _head(
            "bulk",
            "bulk_file_apply",
            minutes_ago=index * 30,
            sequence=600 - index,
            operation_id=f"{index + 1:032x}",
        )
        for index in range(600)
    )
    monkeypatch.setattr(
        activity_feed.HomeOverviewRepository, "journal_heads", lambda *_args, **_kwargs: heads
    )
    with factory.begin() as session:
        session.add_all(
            BulkFileTransactionEventModel(
                operation_id=head.operation_id,
                event_index=1,
                transaction_kind="bulk_file_apply",
                event_type="INTENT_RECORDED",
                payload_document=json.dumps(
                    {
                        "plan_id": f"{head.sequence:064x}",
                        "manifest_ids": [
                            f"{2 * head.sequence + member:064x}" for member in range(2)
                        ],
                        "member_operation_ids": [
                            f"{1000 + 2 * head.sequence + member:032x}" for member in range(2)
                        ],
                        "member_count": 2,
                    }
                ),
                occurred_at=head.occurred_at,
            )
            for head in heads
        )
    read_intents: list[str] = []
    bulk_members = ActivityRepository.bulk_members

    def members(repository: ActivityRepository, ids: Iterable[str]) -> dict[str, tuple[str, ...]]:
        result = bulk_members(repository, ids)
        read_intents.extend(result)
        return result

    monkeypatch.setattr(ActivityRepository, "bulk_members", members)
    for offset, activity_filter in [(0, "everything"), (25, "file_changes")]:
        read_intents.clear()
        profile: dict[str, float] = {}
        started = activity_feed.time.perf_counter()
        page = read_activity(
            factory, limit=25, offset=offset, activity_filter=activity_filter, profile=profile
        )
        elapsed_ms = (activity_feed.time.perf_counter() - started) * 1000
        print(
            f"offset={offset}: {len(page.entries)} rows, {profile.get('count.batch_sources')} "
            f"sources, {len(read_intents)} intents, {elapsed_ms:.1f} ms"
        )

        groups = [head.operation_id for head in heads[offset : offset + 25]]
        assert page.total == 600 and page.offset == offset
        assert [entry.operation_ids[0] for entry in page.entries] == groups
        assert profile["count.batch_sources"] == 25
        assert sorted(read_intents) == sorted(groups)
