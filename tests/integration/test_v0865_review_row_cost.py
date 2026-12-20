"""0.8.65 (T0865-ROWS): the Review queue's work per row, counted rather than timed."""

from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import ORMExecuteState, Session
from tests.integration.test_rv6_verify_queue_documents import _library
from tests.unit.test_v0864_startup_light_imports import child_environment

from beatneat.application import release_album_credit
from beatneat.application.parallel_work import WORKER_ENVIRONMENT
from beatneat.db import review_repository, sqlite_mapping
from beatneat.db.engine import create_session_factory
from beatneat.db.models import (
    IdentificationCandidateModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)
from beatneat.db.review_queue_values import QueueApprovalValues
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionTarget
from beatneat.domain import artist_credit, artist_names, curation_rules_0791, various_artists
from beatneat.domain.identification import ReviewQueueItem

_WIDTH = (
    len(review_repository._QUEUE_INVENTORY_COLUMNS)
    + len(review_repository._QUEUE_CANDIDATE_COLUMNS)
    + 1
)


def _whole_queue(engine: sa.Engine) -> list[ReviewQueueItem]:
    with create_session_factory(engine)() as session:
        return IdentificationReviewRepository(session).list_full_queue(processes=1)


@contextmanager
def _entity_loads() -> Iterator[Counter[str]]:
    loads: Counter[str] = Counter()

    def loaded(target: object, _context: object) -> None:
        loads[type(target).__name__] += 1

    models = (ReviewDecisionModel, InventoryRecordModel, IdentificationCandidateModel)
    for model in models:
        sa.event.listen(model, "load", loaded)
    try:
        yield loads
    finally:
        for model in models:
            sa.event.remove(model, "load", loaded)


def test_whole_queue_reads_its_approvals_and_rows_without_orm_entities(tmp_path: Path) -> None:
    engine = _library(tmp_path)
    factory = create_session_factory(engine)
    with factory.begin() as session:
        chosen = session.execute(
            sa.select(InventoryRecordModel.path, IdentificationCandidateModel.id)
            .join(
                IdentificationCandidateModel,
                IdentificationCandidateModel.inventory_record_id == InventoryRecordModel.id,
            )
            .order_by(InventoryRecordModel.id)
            .limit(5)
        ).all()
        approved = IdentificationReviewRepository(session).approve_candidates(
            tuple(ReviewDecisionTarget(Path(path), candidate) for path, candidate in chosen)
        )
    assert approved == len(chosen) == 5

    with _entity_loads() as loads:
        queue = _whole_queue(engine)

    # The approvals' values, not one ReviewDecisionModel per approved row (and no entity for the
    # queue's own rows either).
    assert loads == Counter()
    by_path = {item.path: item for item in queue}
    assert {by_path[path].approval_origin for path, _candidate in chosen} == {"manual"}
    assert len(queue) == 65


def test_whole_queue_values_skip_the_orm_row_loading(tmp_path: Path) -> None:
    engine = _library(tmp_path)
    orm_widths: list[int] = []
    core_widths: list[int] = []

    def orm(state: ORMExecuteState) -> None:
        if state.is_select:
            orm_widths.append(len(getattr(state.statement, "selected_columns", ())))

    def core(_connection: Any, clause: Any, *_args: Any) -> None:
        if isinstance(clause, sa.Select):
            core_widths.append(len(clause.selected_columns))

    sa.event.listen(Session, "do_orm_execute", orm)
    sa.event.listen(engine, "before_execute", core)
    try:
        queue = _whole_queue(engine)
    finally:
        sa.event.remove(engine, "before_execute", core)
        sa.event.remove(Session, "do_orm_execute", orm)

    assert len(queue) == 65
    # One statement selects the queue's values, on the session's connection.
    assert core_widths.count(_WIDTH) == 1
    assert _WIDTH not in orm_widths


_HELPERS: tuple[Callable[..., Any], ...] = (
    various_artists._folded,
    release_album_credit.credit_names,
    curation_rules_0791.split_accompaniment,
    artist_credit.primary_artist_credit,
    artist_names.repair_lookalikes,
)


def _misses() -> dict[str, int]:
    return {helper.__name__: helper.cache_info().misses for helper in _HELPERS}  # type: ignore[attr-defined]


def test_the_queue_parses_each_distinct_credit_once(tmp_path: Path) -> None:
    engine = _library(tmp_path)
    with engine.begin() as connection:
        # Every track of every album credits the same act with its orchestra.
        connection.exec_driver_sql(
            "UPDATE identification_candidates "
            "SET artist = 'Neil Sedaka with Stan Applebaum and His Orchestra', album_artist = NULL"
        )
        connection.exec_driver_sql(
            "UPDATE inventory_records SET artist = 'Neil Sedaka', album_artist = 'Neil Sedaka'"
        )
    for helper in _HELPERS:
        helper.cache_clear()  # type: ignore[attr-defined]

    queue = _whole_queue(engine)
    first = _misses()
    again = _whole_queue(engine)

    assert len(queue) == len(again) == 65
    assert again == queue
    # The credit helpers parse a handful of distinct credits, never one per row; titles and
    # paths differ per row, so only the look-alike repair sees per-row values.
    for name in ("_folded", "credit_names", "split_accompaniment", "primary_artist_credit"):
        assert first[name] <= 8, (name, first)
    # A second read parses nothing it has already parsed.
    assert _misses() == first


@contextmanager
def _mapping_statements(engine: sa.Engine) -> Iterator[list[str]]:
    seen: list[str] = []

    def record(_connection: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        if statement.startswith("PRAGMA mmap_size"):
            seen.append(statement)

    sa.event.listen(engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        sa.event.remove(engine, "before_cursor_execute", record)


def test_the_window_and_the_server_never_map_the_database_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A page the disk cannot read ends a process that has the file mapped."""

    monkeypatch.setattr(sqlite_mapping, "local_database", lambda _connection, **_kw: True)
    monkeypatch.delenv(WORKER_ENVIRONMENT, raising=False)
    engine = _library(tmp_path)
    with create_session_factory(engine)() as session, _mapping_statements(engine) as seen:
        repository = IdentificationReviewRepository(session)
        whole = repository.list_full_queue(processes=1)
        page = repository.list_queue_page(limit=10)
        assert repository.get_queue_item(Path(whole[0].path)) == whole[0]
    assert seen == []
    assert len(whole) == 65 and page == whole[:10]


def test_a_workers_queue_read_maps_a_local_file_and_restores_the_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Whatever drive the test runs on, the database counts as local.
    monkeypatch.setattr(sqlite_mapping, "local_database", lambda _connection, **_kw: True)
    monkeypatch.setenv(WORKER_ENVIRONMENT, "1")
    engine = _library(tmp_path)
    mapped = f"PRAGMA mmap_size={sqlite_mapping.MMAP_LIMIT_BYTES}"
    with create_session_factory(engine)() as session:
        before = session.connection().exec_driver_sql("PRAGMA mmap_size").scalar_one()
        repository = IdentificationReviewRepository(session)
        with _mapping_statements(engine) as seen:
            whole = repository.list_full_queue(processes=1)
        # The connection's setting, the mapping, the setting back.
        assert seen == ["PRAGMA mmap_size", mapped, f"PRAGMA mmap_size={before}"]
        assert session.connection().exec_driver_sql("PRAGMA mmap_size").scalar_one() == before

        # An exact path reads the file as it is (Apply asks one path at a time).
        with _mapping_statements(engine) as seen:
            assert repository.get_queue_item(Path(whole[0].path)) == whole[0]
        assert seen == []

    assert len(whole) == 65


def test_a_session_with_an_uncommitted_write_reads_the_queue_unmapped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sqlite_mapping, "local_database", lambda _connection, **_kw: True)
    monkeypatch.setenv(WORKER_ENVIRONMENT, "1")
    engine = _library(tmp_path)
    with create_session_factory(engine)() as session, _mapping_statements(engine) as seen:
        record = session.get(InventoryRecordModel, 2)
        assert record is not None
        record.title = "Edited, not committed"
        queue = IdentificationReviewRepository(session).list_full_queue(processes=1)
        session.rollback()
    assert seen == []
    assert len(queue) == 65


def test_the_approval_statement_selects_the_values_in_their_order(tmp_path: Path) -> None:
    engine = _library(tmp_path)
    with create_session_factory(engine)() as session:
        result = session.execute(
            review_repository._approval_values_of_candidates(), {"candidate_ids": "[]"}
        )
        assert tuple(result.keys()) == QueueApprovalValues._fields


_FIRST_READ = """
import json, sys
from pathlib import Path
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.review_repository import IdentificationReviewRepository

engine = create_database(Path(sys.argv[1]))
before = set(sys.modules)
with create_session_factory(engine)() as session:
    repository = IdentificationReviewRepository(session)
    read = {
        "whole queue": lambda: repository.list_full_queue(processes=1),
        "first page": lambda: repository.list_queue_page(limit=50),
    }[sys.argv[2]]
    rows = len(read())
engine.dispose()
print(json.dumps([rows, sorted(set(sys.modules) - before)]))
"""


@pytest.mark.parametrize("read", ["whole queue", "first page"])
def test_the_first_queue_read_of_a_process_imports_only_what_it_uses(
    tmp_path: Path, read: str
) -> None:
    """It imported ``application/saved_covers`` for two small reads of the journal, and with it
    135 modules: the cover and tag writers, the audio checks, the console and logging
    libraries. A new server paid that on its first Review page, a worker on its first range."""

    _library(tmp_path).dispose()
    output = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            "-c",
            _FIRST_READ,
            str(tmp_path / "inventory.sqlite3"),
            read,
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
        env=child_environment(),
    ).stdout
    rows, imported = json.loads(output.splitlines()[-1])
    assert rows > 0
    assert "beatneat.application.saved_covers" not in imported
    assert len(imported) <= 10, imported
