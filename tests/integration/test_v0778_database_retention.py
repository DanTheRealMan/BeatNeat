"""0.7.78 (part B): database retention never removes what Undo, recovery or a decision needs."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from importlib import resources
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import IntegrityError
from tests.migration_head import HEAD_REVISION

from beatneat.application.database_retention import (
    KEEP_REASONS,
    PHASE_CACHE,
    PHASE_RESEARCH,
    DatabaseRetentionError,
    DatabaseRetentionService,
)
from beatneat.application.release_policy import LIVE_SOURCE_MARKER
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.automation.interface_map import GENERIC_ONLY_OPERATIONS
from beatneat.automation.service import AutomationService
from beatneat.db import sqlite_library
from beatneat.db.engine import (
    create_database,
    create_session_factory,
    register_sqlite_validation_functions,
)
from beatneat.db.reviewed_cover_retry_repository import REVIEWED_COVER_RETRIES_KEY

CLOCK = datetime(2026, 10, 19, tzinfo=UTC)
OLD = "2026-08-01 12:00:00.000000"
OLDER = "2026-07-01 12:00:00.000000"
RECENT = "2026-10-18 12:00:00.000000"
NEWEST = "2026-10-19 00:00:00.000000"


class _Library:
    """Raw research rows for retention tests (the tables have no append-only guards)."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self._next = 0

    def _id(self) -> str:
        self._next += 1
        return str(uuid4())

    def record(self, name: str) -> tuple[int, int]:
        with self.engine.begin() as connection:
            fingerprint = connection.execute(
                text(
                    "INSERT INTO fingerprints (algorithm, algorithm_version, duration_ms, "
                    "fingerprint_payload, fingerprint_digest, generated_at) VALUES "
                    "('chromaprint', '1', 180000, :payload, :digest, :at) RETURNING id"
                ),
                {"payload": f"AQAA{name}", "digest": f"{abs(hash(name)):064x}"[:64], "at": OLDER},
            ).scalar_one()
            path = f"C:/synthetic/{name}.mp3"
            record = connection.execute(
                text(
                    "INSERT INTO inventory_records (path, normalized_path, filename, size_bytes, "
                    "modified_time_ns, status, discovered_at, artwork_count, "
                    "current_fingerprint_id) VALUES (:path, :path, :file, 10, 1, 'ok', :at, 0, "
                    ":fingerprint) RETURNING id"
                ),
                {"path": path, "file": f"{name}.mp3", "at": OLDER, "fingerprint": fingerprint},
            ).scalar_one()
        return int(record), int(fingerprint)

    def run(
        self,
        record: int,
        fingerprint: int,
        *,
        created_at: str = OLD,
        status: str = "completed",
        current: bool = False,
    ) -> str:
        run_id = self._id()
        with self.engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO identification_runs (id, inventory_record_id, fingerprint_id, "
                    "source_size_bytes, source_modified_time_ns, resolver_version, "
                    "scoring_policy_version, status, created_at, started_at, completed_at) "
                    "VALUES (:id, :record, :fingerprint, 10, 1, '30-release-rules', 'deep', "
                    ":status, :at, :at, :completed)"
                ),
                {
                    "id": run_id,
                    "record": record,
                    "fingerprint": fingerprint,
                    "status": status,
                    "at": created_at,
                    "completed": None if status in {"queued", "running"} else created_at,
                },
            )
            if current:
                connection.execute(
                    text(
                        "UPDATE inventory_records SET current_identification_run_id = :run "
                        "WHERE id = :record"
                    ),
                    {"run": run_id, "record": record},
                )
        self.children(run_id, record, fingerprint)
        return run_id

    def children(self, run_id: str, record: int, fingerprint: int) -> None:
        """A proposed candidate with evidence, two provider results and a lookup attempt."""

        self.candidate(run_id, record)
        job = self._id()
        with self.engine.begin() as connection:
            for kind in ("recording_search_hit", "single_release_group_match"):
                connection.execute(
                    text(
                        "INSERT INTO provider_results (id, identification_run_id, provider, "
                        "result_kind, external_id, payload, from_cache, retrieved_at) VALUES "
                        "(:id, :run, 'musicbrainz', :kind, :external, :payload, 0, :at)"
                    ),
                    {
                        "id": self._id(),
                        "run": run_id,
                        "kind": kind,
                        "external": self._id(),
                        "payload": json.dumps({"title": "x" * 200}),
                        "at": OLD,
                    },
                )
            connection.execute(
                text(
                    "INSERT INTO provider_lookup_jobs (id, fingerprint_id, provider, lookup_kind, "
                    "lookup_key, request_summary, status, attempt_count, created_at, updated_at) "
                    "VALUES (:id, :fingerprint, 'musicbrainz', 'recording', :key, 'lookup', "
                    "'succeeded', 1, :at, :at)"
                ),
                {"id": job, "fingerprint": fingerprint, "key": job.replace("-", ""), "at": OLD},
            )
            connection.execute(
                text(
                    "INSERT INTO provider_lookup_attempts (id, identification_run_id, "
                    "provider_lookup_job_id, status, created_at, completed_at) VALUES "
                    "(:id, :run, :job, 'succeeded', :at, :at)"
                ),
                {"id": self._id(), "run": run_id, "job": job, "at": OLD},
            )

    def candidate(
        self,
        run_id: str,
        record: int,
        *,
        status: str = "proposed",
        provider: str = "musicbrainz-deep-research",
        confidence: float = 0.6,
        release_confidence: float = 0.3,
        summary: str = "Deep Research proposal.",
        recording_id: str | None = None,
    ) -> str:
        candidate_id = self._id()
        with self.engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO identification_candidates (id, inventory_record_id, "
                    "identification_run_id, provider, provider_recording_id, title, artist, "
                    "album, confidence_score, recording_confidence_score, "
                    "release_confidence_score, rank, status, query_summary, retrieved_at) VALUES "
                    "(:id, :record, :run, :provider, :recording, 'Song', 'Act', 'Album', "
                    ":confidence, :confidence, :release, 1, :status, :summary, :at)"
                ),
                {
                    "recording": recording_id,
                    "id": candidate_id,
                    "record": record,
                    "run": run_id,
                    "provider": provider,
                    "confidence": confidence,
                    "release": release_confidence,
                    "status": status,
                    "summary": summary,
                    "at": OLD,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO candidate_evidence (candidate_id, source, kind, supports, "
                    "weight, summary, retrieved_at) VALUES (:id, 'musicbrainz', 'title', 1, "
                    "0.5, 'Title agrees.', :at)"
                ),
                {"id": candidate_id, "at": OLD},
            )
        return candidate_id

    def candidates_of(self, run_id: str) -> list[str]:
        with self.engine.connect() as connection:
            return [
                str(row[0])
                for row in connection.execute(
                    text(
                        "SELECT id FROM identification_candidates WHERE identification_run_id = :r"
                    ),
                    {"r": run_id},
                )
            ]

    def result(self, run_id: str, *, provider: str, kind: str, external: str, at: str) -> str:
        row_id = self._id()
        with self.engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO provider_results (id, identification_run_id, provider, "
                    "result_kind, external_id, payload, from_cache, retrieved_at) VALUES "
                    "(:id, :run, :provider, :kind, :external, '{}', 0, :at)"
                ),
                {
                    "id": row_id,
                    "run": run_id,
                    "provider": provider,
                    "kind": kind,
                    "external": external,
                    "at": at,
                },
            )
        return row_id

    def results_of(self, run_id: str) -> set[str]:
        with self.engine.connect() as connection:
            return {
                str(row[0])
                for row in connection.execute(
                    text("SELECT id FROM provider_results WHERE identification_run_id = :r"),
                    {"r": run_id},
                )
            }

    def runs(self) -> set[str]:
        with self.engine.connect() as connection:
            return {
                str(row[0])
                for row in connection.execute(text("SELECT id FROM identification_runs"))
            }

    def count(self, table: str) -> int:
        with self.engine.connect() as connection:
            return int(connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())  # nosec B608


def _reviewer_event(engine: Engine, record: int, details: dict[str, object]) -> None:
    decision = str(uuid4())
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO reviewer_decisions (id, inventory_record_id, kind, release_id, "
                "recording_id, document, note, path, source_size_bytes, "
                "source_modified_time_ns, decided_at) VALUES (:id, :record, 'candidate', "
                ":release, NULL, '{}', 'Reviewer chose it.', 'C:/synthetic/x.mp3', 10, 1, :at)"
            ),
            {"id": decision, "record": record, "release": str(uuid4()), "at": OLD},
        )
        connection.execute(
            text(
                "INSERT INTO reviewer_decision_events (decision_id, event, reason, message, "
                "details, occurred_at) VALUES (:decision, 'approved', 'reviewer_choice', "
                "'Approved.', :details, :at)"
            ),
            {"decision": decision, "details": json.dumps(details), "at": OLD},
        )


def _review_decision(engine: Engine, record: int, candidate_id: str) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO review_decisions (id, batch_id, inventory_record_id, candidate_id, "
                "path, decision, reason, provider, provider_recording_id, provider_release_id, "
                "proposed_title, proposed_artist, proposed_album, proposed_date, "
                "confidence_score, decided_at) VALUES (:id, :batch, :record, :candidate, "
                "'C:/synthetic/x.mp3', 'approved', NULL, 'synthetic', NULL, NULL, 'Song', 'Act', "
                "'Album', NULL, 0.9, '2026-08-02 12:00:00.000000')"
            ),
            {
                "id": str(uuid4()),
                "batch": str(uuid4()),
                "record": record,
                "candidate": candidate_id,
            },
        )


@pytest.fixture
def library(tmp_path: Path) -> _Library:
    return _Library(create_database(tmp_path / "inventory.sqlite3"))


def _service(library: _Library, tmp_path: Path) -> DatabaseRetentionService:
    return DatabaseRetentionService(
        create_session_factory(library.engine),
        database_path=tmp_path / "inventory.sqlite3",
        data_dir=tmp_path / "data",
    )


def test_superseded_runs_are_removed_thinned_or_kept_and_each_rule_holds(
    library: _Library, tmp_path: Path
) -> None:
    record, fingerprint = library.record("song")
    prunable = library.run(record, fingerprint, created_at=OLDER)
    whole: dict[str, str] = {}
    selected = library.run(record, fingerprint)
    library.candidate(selected, record, status="applied")
    whole["selected_or_applied"] = selected
    by_decision = library.run(record, fingerprint)
    _review_decision(library.engine, record, library.candidates_of(by_decision)[0])
    whole["referenced_candidate"] = by_decision
    by_event = library.run(record, fingerprint)
    _reviewer_event(library.engine, record, {"candidate_id": library.candidates_of(by_event)[0]})
    by_event_run = library.run(record, fingerprint)
    _reviewer_event(library.engine, record, {"identification_run_id": by_event_run})
    whole["referenced_run"] = by_event_run
    by_retry = library.run(record, fingerprint)
    with library.engine.begin() as connection:
        connection.execute(
            text("INSERT INTO app_settings (key, value, updated_at) VALUES (:key, :value, :at)"),
            {
                "key": REVIEWED_COVER_RETRIES_KEY,
                "value": json.dumps(
                    {"items": [{"candidate_id": library.candidates_of(by_retry)[0]}]}
                ),
                "at": OLD,
            },
        )
    reusable = library.run(record, fingerprint)
    library.candidate(
        reusable, record, provider="acoustid+musicbrainz", confidence=0.97, release_confidence=0.6
    )
    whole["reusable_evidence"] = reusable
    versioned = library.run(record, fingerprint)
    library.candidate(versioned, record, summary=f"Deep Research; {LIVE_SOURCE_MARKER}.")
    whole["version_marker"] = versioned
    # Kept only for rows: thinned to them.
    protected: dict[str, str] = {}
    acoustid = library.run(record, fingerprint)
    protected[acoustid] = library.result(
        acoustid, provider="acoustid", kind="fingerprint_match", external="fp", at=OLD
    )
    newest = library.run(record, fingerprint)
    protected[newest] = library.result(
        newest, provider="musicbrainz", kind="recording", external="rec-1", at=RECENT
    )
    library.result(prunable, provider="musicbrainz", kind="recording", external="rec-1", at=OLD)
    aliased = library.run(record, fingerprint)
    protected[aliased] = library.result(
        aliased, provider="musicbrainz", kind="recording_search_hit", external="rec-2", at=OLD
    )
    too_recent = library.run(record, fingerprint, created_at=RECENT)
    still_running = library.run(record, fingerprint, status="running", created_at=OLDER)
    current = library.run(record, fingerprint, created_at=NEWEST, current=True)
    library.candidate(current, record, recording_id="rec-2")
    # A file whose newest run is not current (a reset projection) keeps that run.
    other, other_fingerprint = library.record("other")
    lone_old = library.run(other, other_fingerprint, created_at=OLDER)
    lone_newest = library.run(other, other_fingerprint, created_at=OLD)

    preview = _service(library, tmp_path).preview(clock=CLOCK, older_than_days=30)

    assert set(preview.run_ids) == {prunable, lone_old}
    assert set(preview.thin_ids) == set(protected)
    for reason in KEEP_REASONS:
        assert preview.runs_kept[reason] >= 1, reason
    removals = {removal.table: removal for removal in preview.removals}
    assert removals["identification_runs"].rows == 2
    assert removals["identification_candidates"].rows == 2
    assert removals["candidate_evidence"].rows == 2
    # Removed: 2 + 2 + the older rec-1 row; thinned: each run's two unprotected rows.
    assert removals["provider_results"].rows == 5 + 2 * 3
    assert removals["provider_lookup_attempts"].rows == 2 + 3
    assert preview.runs_superseded == 2 + len(whole) + 2 + len(protected)  # by_event, by_retry
    survivors = {*whole.values(), by_event, by_retry, too_recent, still_running, current}
    assert survivors.isdisjoint({*preview.run_ids, *preview.thin_ids})
    assert lone_newest not in preview.run_ids
    document = preview.document()["runs"]
    assert (document["removed"], document["thinned"]) == (2, 3)

    service = _service(library, tmp_path)
    result = service.execute(
        clock=CLOCK,
        older_than_days=30,
        run_ids=preview.run_ids,
        thin_ids=preview.thin_ids,
        plan_id="c" * 64,
    )
    assert (result.runs_removed, result.runs_thinned) == (2, 3)
    for run_id, row_id in protected.items():
        assert library.results_of(run_id) == {row_id}
        assert library.candidates_of(run_id)
    assert {prunable, lone_old}.isdisjoint(library.runs())
    assert survivors <= library.runs()


def test_execute_handles_the_plan_rechecks_every_rule_and_leaves_decisions_alone(
    library: _Library, tmp_path: Path
) -> None:
    record, fingerprint = library.record("song")
    first = library.run(record, fingerprint, created_at=OLDER)
    second = library.run(record, fingerprint, created_at=OLDER)
    referenced = library.run(record, fingerprint)
    _review_decision(library.engine, record, library.candidates_of(referenced)[0])
    library.run(record, fingerprint, created_at=NEWEST, current=True)
    service = _service(library, tmp_path)
    preview = service.preview(clock=CLOCK, older_than_days=30)
    assert set(preview.run_ids) == {first, second}
    service.save_plan(preview, "a" * 64)
    # After the preview a reviewer decision names the second run: execute keeps it.
    _reviewer_event(library.engine, record, {"identification_run_id": second})
    decisions = library.count("review_decisions")
    events = library.count("reviewer_decision_events")
    jobs = library.count("provider_lookup_jobs")

    clock, days, run_ids, thin_ids = service.load_plan("a" * 64, now=CLOCK + timedelta(hours=3))
    progress: list[tuple[int, int, str]] = []
    result = service.execute(
        clock=clock,
        older_than_days=days,
        run_ids=run_ids,
        thin_ids=thin_ids,
        plan_id="a" * 64,
        progress=lambda *step: progress.append(step),
    )

    assert result.runs_removed == 1
    assert result.runs_kept_since_preview == 1
    assert library.runs() >= {second, referenced}
    assert first not in library.runs()
    # 0.7.81: each phase reports its start and each transaction (no expired cache here).
    assert progress == [
        (0, 2, PHASE_RESEARCH),
        (2, 2, PHASE_RESEARCH),
        (0, 0, PHASE_CACHE),
    ]
    removed = {removal.table: removal.rows for removal in result.removals}
    assert removed == {
        "identification_runs": 1,
        "identification_candidates": 1,
        "candidate_evidence": 1,
        "provider_results": 2,
        "provider_lookup_attempts": 1,
        "provider_cache_entries": 0,
    }
    assert library.count("review_decisions") == decisions
    assert library.count("reviewer_decision_events") == events
    assert library.count("provider_lookup_jobs") == jobs
    assert library.candidates_of(referenced)


def test_a_plan_is_bound_to_its_confirmation_and_its_day(library: _Library, tmp_path: Path) -> None:
    service = _service(library, tmp_path)
    preview = service.preview(clock=CLOCK)
    path = service.save_plan(preview, "b" * 64)
    with pytest.raises(DatabaseRetentionError, match="No saved retention plan"):
        service.load_plan("c" * 64, now=CLOCK)
    with pytest.raises(DatabaseRetentionError, match="out of date"):
        service.load_plan("b" * 64, now=CLOCK + timedelta(days=3))
    document = json.loads(path.read_text(encoding="utf-8"))
    document["run_ids"] = ["forged"]
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(DatabaseRetentionError, match="invalid"):
        service.load_plan("b" * 64, now=CLOCK)
    with pytest.raises(DatabaseRetentionError, match="64 lowercase hex"):
        service.load_plan("../escape", now=CLOCK)


def test_expired_cache_entries_go_and_live_ones_stay(library: _Library, tmp_path: Path) -> None:
    with library.engine.begin() as connection:
        for index, expires in enumerate(("2026-10-01 00:00:00", "2026-11-30 00:00:00", None)):
            connection.execute(
                text(
                    "INSERT INTO provider_cache_entries (provider, cache_key, payload, "
                    "retrieved_at, expires_at) VALUES ('musicbrainz', :key, :payload, :at, "
                    ":expires)"
                ),
                {"key": f"recording:{index}", "payload": "{}", "at": OLD, "expires": expires},
            )
    service = _service(library, tmp_path)
    preview = service.preview(clock=CLOCK)
    assert preview.cache_entries_expired == 1
    result = service.execute(clock=CLOCK, older_than_days=30, run_ids=(), plan_id="e" * 64)
    assert result.cache_entries_removed == 1
    with library.engine.connect() as connection:
        keys = {
            row[0]
            for row in connection.execute(text("SELECT cache_key FROM provider_cache_entries"))
        }
    assert keys == {"recording:1", "recording:2"}


def test_compact_writes_a_verified_smaller_copy_and_refuses_without_room(
    library: _Library, tmp_path: Path
) -> None:
    record, fingerprint = library.record("song")
    for _ in range(40):
        library.run(record, fingerprint, created_at=OLDER)
    library.run(record, fingerprint, created_at=NEWEST, current=True)
    service = _service(library, tmp_path)
    preview = service.preview(clock=CLOCK)
    service.execute(
        clock=CLOCK,
        older_than_days=30,
        run_ids=preview.run_ids,
        thin_ids=preview.thin_ids,
        plan_id="f" * 64,
    )
    with library.engine.begin() as connection:
        connection.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
    live = tmp_path / "inventory.sqlite3"
    target = tmp_path / "copies" / "compact.sqlite3"
    target.parent.mkdir()

    with pytest.raises(DatabaseRetentionError, match="bytes free"):
        service.compact(target, disk_usage=lambda _path: SimpleNamespace(free=4096))
    assert list(target.parent.iterdir()) == []
    with pytest.raises(DatabaseRetentionError, match="live database"):
        service.compact(live)
    receipt = service.compact(target)
    assert receipt.size_bytes == target.stat().st_size < live.stat().st_size
    assert receipt.schema_revision == HEAD_REVISION
    connection = sqlite_library.connect(target)
    register_sqlite_validation_functions(connection)
    try:
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
        assert connection.execute("PRAGMA freelist_count").fetchone() == (0,)
    finally:
        connection.close()
    with pytest.raises(DatabaseRetentionError, match="already exists"):
        service.compact(target)
    assert service.compact(target, replace=True).sha256 == receipt.sha256


def test_the_operations_are_in_the_catalog_and_declared_generic_only(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-retention-catalog")
    service = AutomationService.open(seeded.app_paths)
    try:
        operations = {item["name"]: item for item in service.capabilities()["operations"]}
        assert operations["maintenance.database.prune"]["confirmation"] == "preview_id"
        assert operations["maintenance.database.prune"]["mutates_database"] is True
        assert operations["maintenance.database.preview_prune"]["mutates_database"] is False
        for name in (
            "maintenance.database.preview_prune",
            "maintenance.database.prune",
            "maintenance.database.compact",
        ):
            assert name in GENERIC_ONLY_OPERATIONS
        preview = service.invoke("maintenance.database.preview_prune", {"older_than_days": 30})
        assert preview["preview"]["older_than_days"] == 30
        with pytest.raises(ValueError, match="No saved retention plan"):
            service.invoke("maintenance.database.prune", {"confirmation_id": "d" * 64})
        result = service.invoke(
            "maintenance.database.prune", {"confirmation_id": preview["confirmation_id"]}
        )
        assert result["runs_removed"] == 0
        with pytest.raises(ValueError, match="No saved retention plan"):
            service.invoke(
                "maintenance.database.prune", {"confirmation_id": preview["confirmation_id"]}
            )
        copy = service.invoke(
            "maintenance.database.compact", {"destination": str(tmp_path / "compact.sqlite3")}
        )
        assert Path(copy["path"]).is_file()
        assert "Preview and confirm restoring this copy" in copy["next_step"]
    finally:
        service.close()


def test_a_written_track_keeps_its_research_and_still_undoes_after_a_prune(
    tmp_path: Path,
) -> None:
    """Re-research supersedes the run of an applied candidate; the prune keeps that run (its
    decision, execution snapshot and journal name the candidate), removes an unreferenced older
    run, and Undo, History and the path history work as before."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-retention")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        receipt = service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
        )
        library = _Library(service.engine)
        with service.engine.connect() as connection:
            record, fingerprint, written_run = connection.execute(
                text(
                    "SELECT run.inventory_record_id, run.fingerprint_id, run.id "
                    "FROM identification_candidates AS candidate JOIN identification_runs AS run "
                    "ON run.id = candidate.identification_run_id WHERE candidate.id = :candidate"
                ),
                {"candidate": seeded.candidate_id},
            ).one()
            # The seeded run is dated today; date it into the past like any older research.
            path_history = connection.execute(
                text("SELECT count(*) FROM inventory_path_history")
            ).scalar_one()
        with service.engine.begin() as connection:
            connection.execute(
                text("UPDATE identification_runs SET created_at = :at WHERE id = :run"),
                {"at": OLD, "run": written_run},
            )
        stale = library.run(int(record), int(fingerprint), created_at=OLDER)
        library.run(int(record), int(fingerprint), created_at=NEWEST, current=True)
        retention = DatabaseRetentionService(
            service.session_factory,
            database_path=seeded.app_paths.database_path,
            data_dir=seeded.app_paths.data_dir,
        )
        clock = datetime.now(UTC) + timedelta(days=1)
        plan = retention.preview(clock=clock, older_than_days=1)
        assert plan.run_ids == (stale,)
        assert plan.runs_kept["referenced_candidate"] >= 1
        assert plan.runs_kept["selected_or_applied"] >= 1
        retention.execute(
            clock=clock,
            older_than_days=1,
            run_ids=plan.run_ids,
            thin_ids=plan.thin_ids,
            plan_id="1" * 64,
        )

        assert stale not in library.runs()
        assert written_run in library.runs()
        assert seeded.candidate_id in library.candidates_of(written_run)
        history = service.history()
        assert history["file_transactions"]
        with service.engine.connect() as connection:
            assert (
                connection.execute(text("SELECT count(*) FROM inventory_path_history")).scalar_one()
                == path_history
            )
        undo = service.undo_review_apply(str(receipt["operation_id"]))
        assert undo["parent_receipt"]["operation_id"] == receipt["operation_id"]
        assert inspect_mp3(seeded.source_path).metadata.title == "Synthetic Source"
    finally:
        service.close()


def _log(engine: Engine, run_id: str, action: str = "removed") -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO research_retention_log (run_id, action, inventory_record_id, "
                "run_created_at, plan_id, pruned_at) SELECT id, :action, inventory_record_id, "
                "created_at, :plan, :at FROM identification_runs WHERE id = :run"
            ),
            {"run": run_id, "action": action, "plan": "9" * 64, "at": NEWEST},
        )


def test_the_database_itself_refuses_to_remove_protected_or_unlogged_research(
    library: _Library,
) -> None:
    record, fingerprint = library.record("song")
    prunable = library.run(record, fingerprint, created_at=OLDER)
    running = library.run(record, fingerprint, status="running")
    applied = library.run(record, fingerprint)
    library.candidate(applied, record, status="applied")
    decided = library.run(record, fingerprint)
    _review_decision(library.engine, record, library.candidates_of(decided)[0])
    matched = library.run(record, fingerprint)
    library.result(matched, provider="acoustid", kind="fingerprint_match", external="fp", at=OLD)
    current = library.run(record, fingerprint, created_at=RECENT, current=True)
    newest = library.run(record, fingerprint, created_at=NEWEST)
    refusals = {
        running: "unfinished run",
        applied: "selected or applied candidate",
        decided: "candidate a decision names",
        matched: "AcoustID fingerprint matches",
        current: "current run",
        newest: "newest run",
    }
    for run_id, message in refusals.items():
        with pytest.raises(IntegrityError, match=message):
            _log(library.engine, run_id)
    for statement in (
        "DELETE FROM provider_results WHERE identification_run_id = :run",
        "DELETE FROM provider_lookup_attempts WHERE identification_run_id = :run",
        "DELETE FROM candidate_evidence WHERE candidate_id IN (SELECT id FROM "
        "identification_candidates WHERE identification_run_id = :run)",
        "DELETE FROM identification_candidates WHERE identification_run_id = :run",
        "DELETE FROM identification_runs WHERE id = :run",
    ):
        with (
            pytest.raises(IntegrityError, match="history prevents deletion"),
            library.engine.begin() as connection,
        ):
            connection.execute(text(statement), {"run": prunable})

    _log(library.engine, prunable)
    with library.engine.begin() as connection:
        connection.execute(
            text(
                "DELETE FROM candidate_evidence WHERE candidate_id IN (SELECT id FROM "
                "identification_candidates WHERE identification_run_id = :run)"
            ),
            {"run": prunable},
        )
        for table in ("identification_candidates", "provider_results", "provider_lookup_attempts"):
            connection.execute(
                text(f"DELETE FROM {table} WHERE identification_run_id = :run"),  # nosec B608
                {"run": prunable},
            )
        connection.execute(
            text("DELETE FROM identification_runs WHERE id = :run"), {"run": prunable}
        )
    assert prunable not in library.runs()
    for statement in (
        "UPDATE research_retention_log SET plan_id = :plan",
        "DELETE FROM research_retention_log",
    ):
        with (
            pytest.raises(IntegrityError, match="append-only"),
            library.engine.begin() as connection,
        ):
            connection.execute(text(statement), {"plan": "8" * 64})


@pytest.mark.migration_round_trip
def test_the_retention_log_migration_round_trips_and_restores_the_guards(tmp_path: Path) -> None:
    database_path = tmp_path / "round-trip.sqlite3"
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    command.upgrade(config, "0068_compact_bulk_file_events")
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    library = _Library(engine)
    record, fingerprint = library.record("song")
    old = library.run(record, fingerprint, created_at=OLDER)
    library.run(record, fingerprint, created_at=NEWEST, current=True)
    with pytest.raises(IntegrityError, match="history prevents deletion"), engine.begin() as c:
        c.execute(text("DELETE FROM provider_results WHERE identification_run_id = :r"), {"r": old})
    engine.dispose()

    command.upgrade(config, "0069_research_retention_log")
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    _log(engine, old)
    with engine.begin() as connection:
        connection.execute(
            text("DELETE FROM provider_results WHERE identification_run_id = :r"), {"r": old}
        )
    engine.dispose()

    command.downgrade(config, "0068_compact_bulk_file_events")
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    with engine.connect() as connection:
        tables = {
            row[0]
            for row in connection.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))
        }
    assert "research_retention_log" not in tables
    with pytest.raises(IntegrityError, match="history prevents deletion"), engine.begin() as c:
        c.execute(
            text("DELETE FROM provider_lookup_attempts WHERE identification_run_id = :r"),
            {"r": old},
        )
    engine.dispose()
    command.upgrade(config, "0069_research_retention_log")


def test_a_thinned_run_keeps_its_run_row_candidates_and_acoustid_matches(
    library: _Library,
) -> None:
    record, fingerprint = library.record("song")
    thinned = library.run(record, fingerprint, created_at=OLDER)
    match = library.result(
        thinned, provider="acoustid", kind="fingerprint_match", external="fp", at=OLD
    )
    library.run(record, fingerprint, created_at=NEWEST, current=True)
    with pytest.raises(IntegrityError, match="AcoustID fingerprint matches"):
        _log(library.engine, thinned, "removed")
    _log(library.engine, thinned, "thinned")
    with library.engine.begin() as connection:
        connection.execute(
            text(
                "DELETE FROM provider_results WHERE identification_run_id = :run AND id != :match"
            ),
            {"run": thinned, "match": match},
        )
        connection.execute(
            text("DELETE FROM provider_lookup_attempts WHERE identification_run_id = :run"),
            {"run": thinned},
        )
    assert library.results_of(thinned) == {match}
    for statement in (
        "DELETE FROM provider_results WHERE identification_run_id = :run",
        "DELETE FROM candidate_evidence WHERE candidate_id IN (SELECT id FROM "
        "identification_candidates WHERE identification_run_id = :run)",
        "DELETE FROM identification_candidates WHERE identification_run_id = :run",
        "DELETE FROM identification_runs WHERE id = :run",
    ):
        with (
            pytest.raises(IntegrityError, match="history prevents deletion"),
            library.engine.begin() as connection,
        ):
            connection.execute(text(statement), {"run": thinned})
    # The same run cannot be logged twice for one action.
    with pytest.raises(IntegrityError):
        _log(library.engine, thinned, "thinned")
