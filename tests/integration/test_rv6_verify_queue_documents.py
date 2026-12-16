"""Check that Review reads compact release evidence even when each recording document differs."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.engine import Connection, Result, Row
from sqlalchemy.orm import ORMExecuteState, Session
from tests.integration.test_review_repository import _candidate, _inspected_file

from beatneat.application import release_identity, review_index_maintenance
from beatneat.application.album_spelling import ReleaseGroupSpellings
from beatneat.application.review_index_maintenance import (
    ReviewIndexMaintenance,
    verify_review_spelling_indexes,
)
from beatneat.db import review_release_projection, review_repository, sqlite_library
from beatneat.db.compressed_text import encode, is_compressed
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import ProviderResultModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_release_projection import (
    release_projection_differences,
    repair_release_projections,
)
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.review_spelling_index import SPELLING_INDEXES

_NOW = datetime(2026, 1, 2, tzinfo=UTC)
_TRACKS = 64
_ALBUMS = 8
_RELEASE = "22222222-2222-4222-a222-222222222222"
_RECORDING = "11111111-1111-4111-a111-111111111111"


@pytest.mark.parametrize("statistics", ["absent", "fresh", "stale"])
def test_release_projection_uses_keyed_queries_with_any_statistics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, statistics: str
) -> None:
    import sys

    from alembic import command
    from alembic.config import Config
    from tests.migration_head import migration_scripts

    monkeypatch.setattr(sys.modules[__name__], "_TRACKS", 24)
    engine = _library(tmp_path)
    config = Config()
    scripts = migration_scripts()
    config.set_main_option("script_location", str(scripts.dir))
    config.set_main_option(
        "sqlalchemy.url", f"sqlite:///{(tmp_path / 'inventory.sqlite3').as_posix()}"
    )
    projection = scripts.get_revision("0176_review_release_projection")
    assert projection is not None and isinstance(projection.down_revision, str)
    plans: dict[str, list[str]] = {}

    def record_backfill(connection, _cursor, sql, parameters, _context, _many):
        if sql.lstrip().startswith("INSERT INTO review_release_projections"):
            plans["backfill batch"] = _plan(connection, sql, parameters)
        elif sql.lstrip().startswith("SELECT DISTINCT") and "release_id" in sql:
            plans["backfill scope"] = _plan(connection, sql, parameters)

    try:
        engine.dispose()
        command.downgrade(config, projection.down_revision)
        with engine.begin() as connection:
            connection.exec_driver_sql("UPDATE identification_candidates SET status = 'applied'")
            if statistics != "absent":
                connection.exec_driver_sql("ANALYZE")
                if statistics == "stale":
                    connection.exec_driver_sql("UPDATE sqlite_stat1 SET stat = '2 1'")
        engine.dispose()
        sa.event.listen(sa.Engine, "before_cursor_execute", record_backfill)
        try:
            command.upgrade(config, projection.revision)
        finally:
            sa.event.remove(sa.Engine, "before_cursor_execute", record_backfill)
        assert {"backfill batch", "backfill scope"} <= plans.keys()

        with engine.connect() as connection:
            triggers = connection.exec_driver_sql(
                "SELECT name, sql FROM sqlite_schema WHERE type = 'trigger' "
                "AND name GLOB 'trg_review_release_projection_*' ORDER BY name"
            ).all()
            assert len(triggers) == 5
            for name, definition in triggers:
                body = re.split(r"\sBEGIN\s", definition, maxsplit=1)[1].removesuffix("END")
                for ordinal, sql in enumerate(body.split(";")):
                    if sql.strip():
                        # Explain the installed trigger body with its OLD/NEW fields as bindings.
                        bound, count = re.subn(r"\b(?:OLD|NEW)\.[a-z_]+", "?", sql)
                        plans[f"{name} [{ordinal}]"] = _plan(connection, bound, ("key",) * count)
            for statement in (
                release_identity._OWN_RECORDINGS,
                release_identity._LATEST_RECORDINGS,
                release_identity._REFRESH_PROJECTION,
            ):
                plans[str(statement)] = _plan(
                    connection,
                    statement.text,
                    {
                        "keys": '[[null,"recording","release"]]',
                        "trust_cache": True,
                        "release_id": "release",
                        "id": "result",
                        "digest": b"0" * 32,
                        "document": None,
                    },
                )
            for index in SPELLING_INDEXES:
                plans[index.name] = _plan(connection, index.grouped_sql(), {"key": "example"})
                batch = _plan(connection, index.grouped_keys_sql(), {"keys": '["example"]'})
                assert any(
                    row.startswith(f"SEARCH item USING INDEX {index.name}") for row in batch
                ), batch

            def record_spelling(conn, _cursor, sql, parameters, _context, _many):
                if sql.startswith("SELECT c.release_group_id"):
                    plans["release group spellings"] = _plan(conn, sql, parameters)

            sa.event.listen(connection, "before_cursor_execute", record_spelling)
            with Session(bind=connection) as session:
                ReleaseGroupSpellings.read(session, {"example"})
            assert "release group spellings" in plans
    finally:
        engine.dispose()

    scan = re.compile(
        r"SCAN (?:TABLE )?(?:p|c|i|latest|provider_results|"
        r"identification_candidates|inventory_records)\b"
    )
    scans = {name: plan for name, plan in plans.items() if any(map(scan.match, plan))}
    assert not scans, "\n".join(f"{name}: {plan}" for name, plan in scans.items())


def _plan(connection: Connection, sql: str, parameters) -> list[str]:
    return [
        detail
        for _, _, _, detail in connection.exec_driver_sql("EXPLAIN QUERY PLAN " + sql, parameters)
    ]


def test_selected_review_facts_seek_the_requested_keys(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    tables = ("candidate_evidence", "review_decisions", "review_decision_clears")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("ANALYZE")
            connection.exec_driver_sql(
                "INSERT INTO sqlite_stat1 (tbl, idx, stat) "
                "SELECT tbl_name, name, '2 1' FROM sqlite_schema "
                "WHERE type = 'index' AND tbl_name IN (?, ?, ?)",
                tables,
            )
        engine.dispose()
        plans: dict[str, list[str]] = {}

        def record(connection, _cursor, sql, parameters, _context, _many):
            if sql.lstrip().startswith("SELECT") and "json_each" in sql:
                for table in tables:
                    if table in sql:
                        plans[table] = _plan(connection, sql, parameters)

        sa.event.listen(engine, "before_cursor_execute", record)
        with create_session_factory(engine)() as session:
            repo = IdentificationReviewRepository(session)
            assert repo._candidate_date_evidence(["synthetic"]) == {}
            assert (
                session.execute(
                    review_repository._approval_values_of_candidates(),
                    {"candidate_ids": '["synthetic"]'},
                ).all()
                == []
            )
            assert review_repository.decision_clears_for(session, ["synthetic"]) == {}
        assert plans.keys() == set(tables)
        assert all(
            any(step.startswith("SEARCH ") and "id=?" in step for step in plan)
            for plan in plans.values()
        ), plans
    finally:
        engine.dispose()


def _recording(track: int) -> str:
    return f"{track:08x}-0000-4000-8000-{track:012x}" if track else _RECORDING


def _document(track: int = 0) -> str:
    """A small recording document: the track's own title and id, its album's eight releases."""

    album = f" {track % _ALBUMS}" if track else ""
    return json.dumps(
        {
            "recording_id": _recording(track),
            "title": f"A synthetic recording {track}" if track else "A synthetic recording",
            "artist_credit": "Synthetic Act",
            "artist_identities": [{"id": str(uuid4()), "name": "Synthetic Act"}],
            "releases": [
                {
                    "release_id": _RELEASE
                    if index == 4
                    else f"33333333-3333-4333-a333-{index:012d}",
                    "primary_type": "Album",
                    "secondary_types": [],
                    "artist_credit": "Synthetic Act",
                    "title": f"A synthetic album{album}, edition {index}",
                    "date": f"19{70 + index}-0{1 + index}-1{index}",
                    "country": "XW",
                    "status": "Official",
                    "track_count": 12,
                    "media": [{"format": "CD", "position": 1, "track_count": 12}],
                    "label": f"Synthetic Label {index}",
                    "catalog_number": f"SYN-{index:05d}",
                }
                for index in range(8)
            ],
        }
    )


def _compilation_document(track: int) -> str:
    changed = json.loads(_document(track))
    changed["releases"][4].update(artist_credit="Various Artists", secondary_types=["Compilation"])
    return json.dumps(changed)


def _library(tmp_path: Path) -> sa.Engine:
    """``_TRACKS`` tracks waiting in Review, every one with the same stored document."""

    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    template = tmp_path / "template.mp3"
    _inspected_file(factory, template)
    with factory.begin() as session:
        inventory = InventoryRepository(session).get_by_path(template)
        assert inventory is not None
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="synthetic",
            duration_seconds=180,
            generated_at=_NOW,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="test",
            scoring_policy_version="test",
            now=_NOW,
        )
        session.add(
            ProviderResultModel(
                id=str(uuid4()),
                identification_run_id=run.id,
                provider="musicbrainz",
                result_kind="recording",
                external_id=_RECORDING,
                payload=_document(),
                from_cache=False,
                retrieved_at=_NOW,
            )
        )
        session.flush()
        candidate = IdentificationReviewRepository(session).replace_candidates(
            template,
            (
                replace(
                    _candidate(),
                    provider_recording_id=_RECORDING,
                    provider_release_id=_RELEASE,
                    title="Song 0",
                    artist="Artist 0",
                    album="Album 0",
                    album_artist=None,
                    release_confidence_score=0.90,
                ),
            ),
            identification_run_id=run.id,
        )[0]
        work.finish_identification_run(
            run.id, status="completed", final_disposition="review", summary="Synthetic.", now=_NOW
        )
        run_id, candidate_id = str(run.id), str(candidate.id)
    series = "WITH RECURSIVE seq(n) AS (SELECT 2 UNION ALL SELECT n + 1 FROM seq WHERE n <= :rows) "
    recording = "printf('%08x-0000-4000-8000-%012x', seq.n, seq.n)"

    def copied(table: str, changes: dict[str, str]) -> tuple[str, str]:
        names = [column["name"] for column in sa.inspect(engine).get_columns(table)]
        return ", ".join(names), ", ".join(changes.get(name, f"t.{name}") for name in names)

    with engine.begin() as connection:
        for table, where, changes in (
            (
                "inventory_records",
                "t.id = 1",
                {
                    "id": "seq.n",
                    "path": "replace(t.path, 'template.mp3', 'track-' || seq.n || '.mp3')",
                    "normalized_path": (
                        "replace(t.normalized_path, 'template.mp3', 'track-' || seq.n || '.mp3')"
                    ),
                    "filename": "'track-' || seq.n || '.mp3'",
                    "title": "'Old song ' || seq.n",
                    "artist": "'Artist ' || (seq.n % 300)",
                    "album_artist": "'Artist ' || (seq.n % 300)",
                    "album": f"'Old album ' || (seq.n % {_ALBUMS})",
                    "current_identification_run_id": "NULL",
                },
            ),
            (
                "identification_runs",
                f"t.id = '{run_id}'",
                {"id": "'run-' || seq.n", "inventory_record_id": "seq.n"},
            ),
            (
                "identification_candidates",
                f"t.id = '{candidate_id}'",
                {
                    "id": "'cand-' || seq.n",
                    "inventory_record_id": "seq.n",
                    "identification_run_id": "'run-' || seq.n",
                    "provider_recording_id": recording,
                    "title": "'Song ' || seq.n",
                    "artist": "'Artist ' || (seq.n % 300)",
                    "album": f"'Album ' || (seq.n % {_ALBUMS})",
                },
            ),
            (
                "provider_results",
                f"t.identification_run_id = '{run_id}'",
                {
                    "id": "'result-' || seq.n",
                    "identification_run_id": "'run-' || seq.n",
                    "external_id": recording,
                },
            ),
        ):
            names, values = copied(table, changes)
            connection.execute(
                sa.text(
                    f"{series}INSERT INTO {table} ({names}) SELECT {values} "
                    f"FROM {table} AS t, seq WHERE {where}"
                ),
                {"rows": _TRACKS},
            )
        connection.exec_driver_sql(
            "UPDATE inventory_records SET current_identification_run_id = 'run-' || id WHERE id > 1"
        )
    return engine


def _give_each_track_its_own_document(engine: sa.Engine) -> None:
    change = (
        sa.update(ProviderResultModel)
        .where(ProviderResultModel.id == sa.bindparam("row"))
        .values(payload=sa.bindparam("document"))
    )
    with engine.begin() as connection:
        connection.execute(
            change,
            [
                {"row": f"result-{track}", "document": _document(track)}
                for track in range(2, _TRACKS + 2)
            ],
        )


@dataclass
class _QueueRead:
    queries: int = 0
    evidence_queries: int = 0
    batched_evidence_queries: int = 0
    evidence_rows: int = 0
    raw_payload_rows: int = 0
    decode_fallbacks: int = 0


def _read_queue(
    engine: sa.Engine, monkeypatch: pytest.MonkeyPatch
) -> tuple[tuple[int, ...], _QueueRead]:
    observed = _QueueRead()
    project = release_identity.recording_projection

    def count_query(_connection: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        if statement.lstrip().upper().startswith(("SELECT ", "WITH ", "SELECT\n", "WITH\n")):
            observed.queries += 1

    class EvidenceRows:
        def __init__(self, result: Result[Any]) -> None:
            self.result = result

        def yield_per(self, size: int) -> EvidenceRows:
            observed.batched_evidence_queries += 1
            self.result = self.result.yield_per(size)
            return self

        def __iter__(self) -> Iterator[Row[Any]]:
            for row in self.result:
                observed.evidence_rows += 1
                observed.raw_payload_rows += int(row[-1] is not None)
                yield row

    def count_evidence(state: ORMExecuteState) -> Any:
        result = state.invoke_statement()
        if state.statement is release_identity._OWN_RECORDINGS or (
            state.statement is release_identity._LATEST_RECORDINGS
        ):
            observed.evidence_queries += 1
            return EvidenceRows(result)
        return result

    def count_fallback(payload: str | bytes, release_id: str) -> str | None:
        observed.decode_fallbacks += 1
        return project(payload, release_id)

    with monkeypatch.context() as patch, create_session_factory(engine)() as session:
        patch.setattr(release_identity, "recording_projection", count_fallback)
        sa.event.listen(engine, "before_cursor_execute", count_query)
        sa.event.listen(session, "do_orm_execute", count_evidence, retval=True)
        try:
            started = time.perf_counter()
            rows = IdentificationReviewRepository(session).list_full_queue(processes=1)
            print(f"Read {len(rows)} Review rows in {time.perf_counter() - started:.3f} s")
        finally:
            sa.event.remove(session, "do_orm_execute", count_evidence)
            sa.event.remove(engine, "before_cursor_execute", count_query)
    return tuple(row.inventory_record_id for row in rows), observed


def test_the_queue_batches_compact_evidence_with_distinct_recording_documents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = _library(tmp_path)
    try:
        shared_order, shared = _read_queue(engine, monkeypatch)
        _give_each_track_its_own_document(engine)
        verify_review_spelling_indexes(create_session_factory(engine))
        distinct_order, distinct = _read_queue(engine, monkeypatch)
    finally:
        engine.dispose()

    assert len(shared_order) == _TRACKS + 1
    assert distinct_order == shared_order
    for label, observed in (("shared", shared), ("distinct", distinct)):
        assert observed.evidence_queries == 1, (
            f"{label}: {observed.evidence_queries} evidence queries"
        )
        assert observed.batched_evidence_queries == 1, (label, observed)
        assert observed.evidence_rows == len(shared_order), (label, observed)
        assert observed.raw_payload_rows == 0, (label, observed)
        assert observed.decode_fallbacks == 0, (label, observed)
        # Shared settings and spelling caches can elide some setup queries on repeat reads.
        assert observed.queries < len(shared_order), (label, observed)


@pytest.mark.parametrize("latest", [False, True])
def test_warm_recording_queries_use_covering_metadata_without_processing_payloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, latest: bool
) -> None:
    import sys

    monkeypatch.setattr(sys.modules[__name__], "_TRACKS", 20)
    engine = _library(tmp_path)
    try:
        with engine.connect() as connection:
            recordings = connection.exec_driver_sql("""
                SELECT identification_run_id, external_id
                FROM provider_results ORDER BY rowid DESC
                """).all()
            keys = [(None if latest else row[0], row[1], _RELEASE) for row in recordings]
            selected: list[str | bytes] = []

            def digest(payload: str | bytes) -> bytes:
                selected.append(payload)
                return release_identity.payload_digest(payload)

            connection.connection.driver_connection.create_function(
                "mp3_cleaner_review_payload_digest", 1, digest, deterministic=True
            )
            statement = (
                release_identity._LATEST_RECORDINGS if latest else release_identity._OWN_RECORDINGS
            )
            params = {"keys": json.dumps(keys), "trust_cache": True}
            evidence = connection.execute(statement, params).all()
            plan = _plan(connection, statement.text, params)
        assert len(evidence) == len(keys) == 21
        assert all(row[4] and row[5] is None for row in evidence)
        assert selected == []
        assert any("USING COVERING INDEX ix_review_recording_evidence" in step for step in plan)
    finally:
        engine.dispose()


def test_whole_queue_spelling_counts_read_the_covering_indexes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    from beatneat.application.album_spelling import LibraryAlbumSpellings
    from beatneat.application.credit_spelling import LibraryArtistSpellings
    from beatneat.application.review_spellings import review_spelling_sources

    monkeypatch.setattr(sys.modules[__name__], "_TRACKS", 20)
    engine = _library(tmp_path)
    plans: list[str] = []

    def record_grouping(connection, _cursor, sql, parameters, _context, _many):
        if sql.startswith("SELECT") and "count(*)" in sql.casefold() and "GROUP BY" in sql:
            plans.append(sql)

    try:
        with create_session_factory(engine)() as session:
            expected_artists = LibraryArtistSpellings.read_session(session)
            expected_albums = LibraryAlbumSpellings.read_session(session)
            sa.event.listen(engine, "before_cursor_execute", record_grouping)
            try:
                artists, albums = review_spelling_sources(session)
                assert artists.get() == expected_artists
                assert albums.get() == expected_albums
            finally:
                sa.event.remove(engine, "before_cursor_execute", record_grouping)
        for name in (
            "ix_review_spelling_artist",
            "ix_review_spelling_album_artist",
            "ix_review_spelling_album",
        ):
            assert any(f"INDEXED BY {name} " in row for row in plans), plans
    finally:
        engine.dispose()


def test_review_page_groups_its_spelling_keys_without_one_statement_per_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    monkeypatch.setattr(sys.modules[__name__], "_TRACKS", 20)
    engine = _library(tmp_path)
    grouped: list[str] = []

    def count_grouped(_conn, _cursor, sql, _parameters, _context, _many):
        if "INDEXED BY ix_review_spelling" in sql and "COUNT(*)" in sql:
            grouped.append(sql)

    try:
        with create_session_factory(engine)() as session:
            repository = IdentificationReviewRepository(session)
            expected = repository.list_full_queue(processes=1)
            sa.event.listen(engine, "before_cursor_execute", count_grouped)
            try:
                assert repository.list_queue_page(limit=len(expected)) == expected
            finally:
                sa.event.remove(engine, "before_cursor_execute", count_grouped)
        assert len(grouped) <= 5
        assert any("json_each" in sql for sql in grouped)
    finally:
        engine.dispose()


def test_queue_reuses_the_same_genre_policy_work_for_repeated_genres(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    from beatneat.domain.genre_policy import GenrePolicy

    monkeypatch.setattr(sys.modules[__name__], "_TRACKS", 20)
    engine = _library(tmp_path)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("UPDATE inventory_records SET genre = 'Rock'")
            connection.exec_driver_sql("UPDATE identification_candidates SET genre = 'Rock'")
        shown = GenrePolicy.shown
        written = GenrePolicy.written
        seen_shown: list[str | None] = []
        seen_written: list[str | None] = []

        def count_shown(policy: GenrePolicy, value: str | None) -> str | None:
            seen_shown.append(value)
            return shown(policy, value)

        def count_written(policy: GenrePolicy, value: str | None) -> str | None:
            seen_written.append(value)
            return written(policy, value)

        monkeypatch.setattr(GenrePolicy, "shown", count_shown)
        monkeypatch.setattr(GenrePolicy, "written", count_written)
        with create_session_factory(engine)() as session:
            rows = IdentificationReviewRepository(session).list_full_queue(processes=1)
        assert len(rows) == 21
        assert all(row.current_genre == row.proposed_genre == "Rock" for row in rows)
        assert seen_shown == seen_written == ["Rock"]
    finally:
        engine.dispose()


def test_queue_does_not_read_release_documents_for_already_applied_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    monkeypatch.setattr(sys.modules[__name__], "_TRACKS", 2)
    engine = _library(tmp_path)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("UPDATE identification_candidates SET status = 'applied'")
            connection.exec_driver_sql("UPDATE inventory_records SET review_state = 'not_ready'")
        order, observed = _read_queue(engine, monkeypatch)
        assert len(order) == 3
        assert observed.evidence_queries == 0
        assert observed.decode_fallbacks == 0
    finally:
        engine.dispose()


def test_projection_keeps_only_current_candidates_and_their_exact_releases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    monkeypatch.setattr(sys.modules[__name__], "_TRACKS", 2)
    engine = _library(tmp_path)
    try:
        with engine.begin() as connection:
            before = connection.exec_driver_sql(
                "SELECT document FROM review_release_projections "
                "WHERE provider_result_id = 'result-2'"
            ).scalar_one()
            assert "edition 4" in before and "edition 0" not in before
            connection.exec_driver_sql(
                "UPDATE inventory_records SET current_identification_run_id = NULL WHERE id = 2"
            )
            assert (
                connection.exec_driver_sql(
                    "SELECT count(*) FROM review_release_projections "
                    "WHERE provider_result_id = 'result-2'"
                ).scalar_one()
                == 0
            )
            assert (
                connection.exec_driver_sql(
                    "SELECT count(*) FROM provider_results WHERE id = 'result-2'"
                ).scalar_one()
                == 1
            )
    finally:
        engine.dispose()


def test_warm_queue_never_hashes_a_provider_payload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    monkeypatch.setattr(sys.modules[__name__], "_TRACKS", 6)
    engine = _library(tmp_path)
    factory = create_session_factory(engine)
    examined: list[int] = []

    def digest(payload: str | bytes) -> bytes:
        examined.append(len(payload.encode() if isinstance(payload, str) else payload))
        return release_identity.payload_digest(payload)

    try:
        engine.dispose()

        @sa.event.listens_for(engine, "connect")
        def register_digest(driver, _record):
            driver.create_function(
                "mp3_cleaner_review_payload_digest", 1, digest, deterministic=True
            )

        for _ in range(2):
            with factory() as session:
                queue = IdentificationReviewRepository(session).list_full_queue(processes=1)
                assert len(queue) == 7
        assert (len(examined), sum(examined)) == (0, 0)
    finally:
        engine.dispose()


@pytest.mark.parametrize("mutation", ["payload", "compress", "identity", "delete", "replace"])
def test_provider_writes_discard_the_projection_before_review_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mutation: str
) -> None:
    import sys

    from beatneat.application.database_compression import DatabaseCompressionService
    from beatneat.db.writer_lease import WriterLease

    monkeypatch.setattr(sys.modules[__name__], "_TRACKS", 3)
    engine = _library(tmp_path)
    factory = create_session_factory(engine)
    lease = WriterLease(engine, kind="test review writer", heartbeat_seconds=3600)
    assert lease.start()
    try:
        if mutation == "compress":
            with engine.begin() as connection:
                connection.exec_driver_sql(
                    "UPDATE provider_results SET payload = mp3_cleaner_document(payload)"
                )
            verify_review_spelling_indexes(factory)
        with factory() as session:
            before = IdentificationReviewRepository(session).list_full_queue(processes=1)
        changed = _compilation_document(2)
        if mutation == "compress":
            service = DatabaseCompressionService(factory, database_path=None)
            assert service.execute(tables=["provider_results"]).results[0].rows_converted == 4
        else:
            with engine.begin() as connection:
                if mutation == "payload":
                    connection.execute(
                        sa.update(ProviderResultModel)
                        .where(ProviderResultModel.id == "result-2")
                        .values(payload=changed)
                    )
                elif mutation == "identity":
                    connection.exec_driver_sql(
                        "UPDATE provider_results SET result_kind = 'other' WHERE id = 'result-2'"
                    )
                elif mutation == "delete":
                    # The app's retention guard independently authorizes deletion. Isolate
                    # projection invalidation from that policy in this synthetic database.
                    connection.exec_driver_sql("DROP TRIGGER protect_provider_result_history")
                    connection.exec_driver_sql("DELETE FROM provider_results WHERE id = 'result-2'")
                else:
                    # SQLite can skip delete triggers for REPLACE. Foreign keys must still cascade.
                    assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
                    connection.exec_driver_sql("PRAGMA recursive_triggers = OFF")
                    connection.exec_driver_sql(
                        "INSERT OR REPLACE INTO provider_results "
                        "(id, identification_run_id, provider, result_kind, external_id, "
                        "payload, from_cache, retrieved_at) "
                        "SELECT id, identification_run_id, provider, result_kind, external_id, "
                        "?, from_cache, retrieved_at FROM provider_results WHERE id = 'result-2'",
                        (changed,),
                    )
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql(
                    "SELECT count(*) FROM review_release_projections "
                    "WHERE provider_result_id = 'result-2'"
                ).scalar_one()
                == 0
            )
        with factory() as session:
            repository = IdentificationReviewRepository(session)
            queue = repository.list_full_queue(processes=1)
            page = repository.list_queue_page(limit=len(queue))
            assert {row.path: row.proposed_album_artist for row in queue} == {
                row.path: row.proposed_album_artist for row in page
            }
            for row in queue:
                exact = repository.get_queue_item(Path(row.path))
                assert exact is not None
                assert exact.proposed_album_artist == row.proposed_album_artist
            if mutation == "compress":
                assert queue == before
            elif mutation in {"payload", "replace"}:
                changed_row = next(row for row in queue if row.inventory_record_id == 2)
                assert changed_row.proposed_album_artist == "Various Artists"
    finally:
        lease.stop()
        engine.dispose()


@pytest.mark.parametrize("reason", ["missing", "rules"])
def test_only_a_stale_projection_decodes_its_source_and_the_writer_repairs_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    import sys

    from beatneat.application import release_identity
    from beatneat.db.writer_lease import WriterLease

    monkeypatch.setattr(sys.modules[__name__], "_TRACKS", 6)
    engine = _library(tmp_path)
    lease = WriterLease(engine, kind="test review writer", heartbeat_seconds=3600)
    assert lease.start()
    try:
        decoded = _document(2)
        payload = encode(decoded, enabled=True)
        assert is_compressed(payload)
        latest_key = {"keys": json.dumps([(None, _recording(2), _RELEASE)])}
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "UPDATE provider_results SET payload = ? WHERE id = 'result-2'", (payload,)
            )
            stored_type = connection.exec_driver_sql(
                "SELECT typeof(payload) FROM provider_results WHERE id = 'result-2'"
            ).scalar_one()
            assert stored_type == "blob"
            missing = connection.execute(release_identity._LATEST_RECORDINGS, latest_key).one()
            assert missing[3] == "result-2" and missing[4] is None and missing[5] == payload
            # Equal decoded text has a different digest from the exact on-disk representation.
            connection.execute(
                release_identity._REFRESH_PROJECTION,
                {
                    "id": "result-2",
                    "release_id": _RELEASE,
                    "digest": release_identity.payload_digest(decoded),
                    "document": "[]",
                },
            )
            assert (
                connection.execute(release_identity._LATEST_RECORDINGS, latest_key).one() == missing
            )

        factory = create_session_factory(engine)
        with factory() as session:
            before = IdentificationReviewRepository(session).list_full_queue(processes=1)

        project = release_identity.recording_projection
        calls = []

        def observed(payload: str | bytes, release_id: str) -> str | None:
            calls.append(payload)
            return project(payload, release_id)

        monkeypatch.setattr(release_identity, "recording_projection", observed)
        with factory() as session:
            assert IdentificationReviewRepository(session).list_full_queue(processes=1) == before
        assert calls == []
        with factory.begin() as session:
            stale_rules = (
                "UPDATE review_release_projections SET rules_version = rules_version + 1, "
                "document = '[]' "
                "WHERE provider_result_id = 'result-2'"
            )
            missing_projection = (
                "DELETE FROM review_release_projections WHERE provider_result_id = 'result-2'"
            )
            session.execute(sa.text(missing_projection if reason == "missing" else stale_rules))
            latest = session.execute(release_identity._LATEST_RECORDINGS, latest_key).one()
            assert latest[4] is None and latest[5] == payload
        with factory() as session:
            after = IdentificationReviewRepository(session).list_full_queue(processes=1)
        assert before == after
        assert calls == [payload]
        with factory() as session:
            repository = IdentificationReviewRepository(session)
            assert repository.list_full_queue(processes=1) == before
            page = repository.list_queue_page(limit=len(before))
            assert {row.path: row.proposed_album_artist for row in page} == {
                row.path: row.proposed_album_artist for row in before
            }
            for row in page:
                directly_read = repository.get_queue_item(Path(row.path))
                assert directly_read is not None
                assert directly_read.proposed_album_artist == row.proposed_album_artist
        assert len(calls) == 1
    finally:
        lease.stop()
        engine.dispose()


def test_deferred_review_check_repairs_a_bounded_slice_and_resumes_next_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    monkeypatch.setattr(sys.modules[__name__], "_TRACKS", 5)
    monkeypatch.setattr(review_release_projection, "_RECORDINGS_PER_CHECK", 2, raising=False)
    database = tmp_path / "inventory.sqlite3"
    engine = _library(tmp_path)
    factory = create_session_factory(engine)
    reports: list[tuple[tuple[str, ...], str | None]] = []

    def start() -> ReviewIndexMaintenance:
        return ReviewIndexMaintenance(
            factory,
            database,
            tmp_path,
            ready=lambda: True,
            may_write=lambda: True,
            report=lambda repaired, error: reports.append((repaired, error)),
        )

    def projections():
        with engine.connect() as connection:
            return {
                row[0]: tuple(row[1:])
                for row in connection.exec_driver_sql(
                    "SELECT provider_result_id, rules_version, payload_digest, document "
                    "FROM review_release_projections"
                )
            }

    try:
        original = projections()
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "UPDATE review_release_projections SET document = '[]' "
                "WHERE provider_result_id = 'result-2'"
            )
            connection.exec_driver_sql(
                "DELETE FROM review_release_projections WHERE provider_result_id = 'result-4'"
            )
            connection.exec_driver_sql(
                "UPDATE review_release_projections SET rules_version = rules_version + 1, "
                "payload_digest = zeroblob(32) WHERE provider_result_id = 'result-5'"
            )

        first = start()
        assert first._check()
        assert projections()["result-2"] == original["result-2"]
        assert "result-4" not in projections()
        assert first._check()  # A routine spelling recheck does not consume the next slice.
        assert "result-4" not in projections()

        assert start()._check()
        assert projections()["result-4"] == original["result-4"]
        assert projections()["result-5"] != original["result-5"]
        assert start()._check()
        assert projections() == original
        assert len(reports) == 3 and all(repaired and error is None for repaired, error in reports)
    finally:
        engine.dispose()


def test_interrupted_projection_verification_keeps_the_rows_and_checkpoint_atomic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    monkeypatch.setattr(sys.modules[__name__], "_TRACKS", 3)
    monkeypatch.setattr(review_release_projection, "_RECORDINGS_PER_CHECK", 2)
    database = tmp_path / "inventory.sqlite3"
    certificate = tmp_path / "spelling.json"
    checkpoint = tmp_path / review_index_maintenance.RELEASE_CHECK_NAME
    engine = _library(tmp_path)
    factory = create_session_factory(engine)
    repair = review_release_projection.repair_release_projections
    interrupted = False

    def interrupt_after_writes(connection: Connection, recordings: Sequence[str]) -> int:
        nonlocal interrupted
        assert recordings == ("result-2",)
        repaired = repair(connection, recordings)
        assert repaired == 1
        interrupted = True
        return repaired

    def missing() -> bool:
        with engine.connect() as connection:
            return (
                connection.exec_driver_sql(
                    "SELECT document FROM review_release_projections WHERE provider_result_id = ?",
                    ("result-2",),
                ).scalar_one_or_none()
                is None
            )

    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "DELETE FROM review_release_projections WHERE provider_result_id = 'result-2'"
            )
        with monkeypatch.context() as patch:
            patch.setattr(
                review_index_maintenance, "repair_release_projections", interrupt_after_writes
            )
            assert (
                verify_review_spelling_indexes(
                    factory,
                    database=database,
                    certificate=certificate,
                    cancelled=lambda: interrupted,
                )
                == ()
            )
        assert missing()
        assert not checkpoint.exists()

        assert verify_review_spelling_indexes(
            factory, database=database, certificate=certificate
        ) == ("review_release_projections",)
        assert not missing()
        assert json.loads(checkpoint.read_text(encoding="utf-8"))["after"] == 2
        with engine.connect() as observer:
            before = observer.exec_driver_sql("PRAGMA data_version").scalar_one()
            assert (
                verify_review_spelling_indexes(factory, database=database, certificate=certificate)
                == ()
            )
            assert observer.exec_driver_sql("PRAGMA data_version").scalar_one() == before
        assert json.loads(checkpoint.read_text(encoding="utf-8"))["after"] == 0
    finally:
        engine.dispose()


def test_a_backup_keeps_its_own_projection_and_review_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys
    from contextlib import closing

    monkeypatch.setattr(sys.modules[__name__], "_TRACKS", 3)
    engine = _library(tmp_path)
    restore = tmp_path / "restore.sqlite3"
    factory = create_session_factory(engine)

    def queue(session: Session):
        return IdentificationReviewRepository(session).list_full_queue(processes=1)

    try:
        with factory() as session:
            before = queue(session)
        with engine.connect() as connection, closing(sqlite_library.connect(restore)) as target:
            connection.connection.driver_connection.backup(target)
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "UPDATE provider_results SET payload = ? WHERE id = 'result-2'",
                (_compilation_document(2),),
            )
            assert (
                connection.exec_driver_sql(
                    "SELECT count(*) FROM review_release_projections "
                    "WHERE provider_result_id = 'result-2'"
                ).scalar_one()
                == 0
            )
        with factory() as session:
            assert queue(session) != before

        restored = create_database(restore)
        try:
            with create_session_factory(restored)() as session:
                repository = IdentificationReviewRepository(session)
                assert queue(session) == before
                assert repository.list_queue_page(limit=len(before)) == before
                for row in before:
                    assert repository.get_queue_item(Path(row.path)) == row
        finally:
            restored.dispose()
    finally:
        engine.dispose()


@pytest.mark.migration_round_trip
def test_release_projection_round_trips_without_changing_provider_evidence(
    tmp_path: Path, monkeypatch
) -> None:
    import sys

    from alembic import command
    from alembic.config import Config
    from tests.migration_head import migration_scripts

    monkeypatch.setattr(sys.modules[__name__], "_TRACKS", 20)
    engine = _library(tmp_path)
    _give_each_track_its_own_document(engine)
    verify_review_spelling_indexes(create_session_factory(engine))
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option(
        "sqlalchemy.url", f"sqlite:///{(tmp_path / 'inventory.sqlite3').as_posix()}"
    )
    progress: list[str] = []
    config.attributes["startup_migration_detail"] = progress.append
    projection = migration_scripts().get_revision("0176_review_release_projection")
    assert projection is not None and isinstance(projection.down_revision, str)
    observed: list[int] = []
    project = review_release_projection.recording_projection

    def recording_by_rowid(payload: str | bytes, release_id: str) -> str | None:
        observed.append(payload_rows[payload])
        return project(payload, release_id)

    try:
        with engine.connect() as connection:
            before = connection.exec_driver_sql(
                "SELECT provider_result_id, payload_digest, document "
                "FROM review_release_projections ORDER BY provider_result_id"
            ).all()
            payload_rows = {
                row[1]: row[0]
                for row in connection.exec_driver_sql("SELECT rowid, payload FROM provider_results")
            }
        assert len(before) == len(payload_rows) == 21
        monkeypatch.setattr(review_release_projection, "recording_projection", recording_by_rowid)
        engine.dispose()
        command.downgrade(config, projection.down_revision)
        with engine.connect() as connection:
            assert not sa.inspect(connection).has_table("review_release_projections")
            assert (
                connection.exec_driver_sql("SELECT count(*) FROM provider_results").scalar_one()
                == 21
            )
        engine.dispose()
        command.upgrade(config, projection.revision)
        assert progress == ["Preparing Review: 0 of 21", "Preparing Review: 21 of 21"]
        assert observed == sorted(payload_rows.values())
        observed.clear()
        with engine.begin() as connection:
            connection.exec_driver_sql("UPDATE review_release_projections SET rules_version=123")
            recordings, position = release_projection_differences(connection)
            assert len(recordings) == 21
            assert position == 0
            assert observed == sorted(payload_rows.values())
            observed.clear()
            assert repair_release_projections(connection, recordings) == 21
            after = connection.exec_driver_sql(
                "SELECT provider_result_id, payload_digest, document "
                "FROM review_release_projections ORDER BY provider_result_id"
            ).all()
        assert before == after
        assert observed == sorted(payload_rows.values())
    finally:
        engine.dispose()


def test_startup_repairs_only_missing_release_trigger_and_discards_its_cache(
    tmp_path: Path,
) -> None:
    from beatneat.application.diagnostics import inspect_application_database
    from beatneat.db.trigger_health import startup_missing_triggers

    database = tmp_path / "inventory.sqlite3"
    original = _library(tmp_path)
    trigger = "trg_review_release_projection_update"
    authority = "review_decisions_delete_guard"
    with original.begin() as connection:
        before = connection.exec_driver_sql(
            "SELECT sql FROM sqlite_schema WHERE name = ?", (trigger,)
        ).scalar_one()
        assert connection.exec_driver_sql(
            "SELECT count(*) FROM review_release_projections"
        ).scalar()
        source = connection.exec_driver_sql(
            "SELECT id, payload FROM provider_results ORDER BY id"
        ).all()
        approvals = connection.exec_driver_sql("SELECT * FROM review_decisions").all()
        connection.exec_driver_sql("DROP TRIGGER trg_review_release_projection_update")
        connection.exec_driver_sql("DROP TRIGGER review_decisions_delete_guard")
    original.dispose()

    checked = create_database(database)
    try:
        assert startup_missing_triggers(checked) == (authority,)
        assert inspect_application_database(database).missing_database_triggers == (authority,)
        with checked.connect() as connection:
            after = connection.exec_driver_sql(
                "SELECT sql FROM sqlite_schema WHERE name = ?", (trigger,)
            ).scalar_one()
            assert after.split() == before.split()
            assert (
                connection.exec_driver_sql(
                    "SELECT count(*) FROM review_release_projections"
                ).scalar()
                == 0
            )
            assert (
                connection.exec_driver_sql(
                    "SELECT id, payload FROM provider_results ORDER BY id"
                ).all()
                == source
            )
            assert connection.exec_driver_sql("SELECT * FROM review_decisions").all() == approvals
            assert (
                connection.exec_driver_sql(
                    "SELECT sql FROM sqlite_schema WHERE name = ?", (authority,)
                ).scalar()
                is None
            )
    finally:
        checked.dispose()


def test_failed_release_trigger_repair_disables_the_projection_reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.db import trigger_health

    database = tmp_path / "inventory.sqlite3"
    original = _library(tmp_path)
    with original.begin() as connection:
        cached = connection.exec_driver_sql(
            "SELECT provider_result_id, release_id, rules_version, payload_digest, document "
            "FROM review_release_projections WHERE provider_result_id = 'result-2'"
        ).one()
        connection.exec_driver_sql("DROP TRIGGER trg_review_release_projection_update")
    original.dispose()
    monkeypatch.setattr(
        trigger_health,
        "_projection_trigger_sql",
        lambda: {"trg_review_release_projection_update": "CREATE TRIGGER invalid syntax"},
    )

    reopened = create_database(database)
    try:
        assert not trigger_health.release_projections_trusted(reopened)
        with reopened.begin() as connection:
            assert (
                connection.exec_driver_sql(
                    "SELECT count(*) FROM review_release_projections"
                ).scalar()
                == 0
            )
            # A stale compact value could be left even if another process still has the database
            # open. It must not be used after the startup check fails.
            connection.exec_driver_sql(
                "INSERT INTO review_release_projections VALUES (?, ?, ?, ?, ?)",
                (*tuple(cached)[:4], "[]"),
            )
        factory = create_session_factory(reopened)
        with factory() as session:
            assert IdentificationReviewRepository(session).list_full_queue(processes=1)
        # An attempt to unpack the invalid compact value would raise before returning the queue.
    finally:
        reopened.dispose()
