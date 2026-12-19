"""0.8.69 (T0869-ACTIVITY-FRESH): the cheap question whether Activity's rows can have changed."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event, text
from tests.unit.automation.test_v0863_rolled_back_approvals import _library
from tests.unit.automation.test_v0867_activity_group_undo import apply_one

from beatneat.application.activity_changes import (
    FOLLOWING_TABLES,
    OTHER_TABLES,
    journals,
    newest_numbers,
    still_waiting,
)
from beatneat.application.activity_feed import read_activity
from beatneat.automation.service import AutomationService
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore

_SQLITE_READ = 20
_SQLITE_OK = 0


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, list[dict[str, str]]]]:
    service, items = _library(tmp_path, "changes", 3)
    try:
        yield service, items
    finally:
        service.close()


def _numbers(service: AutomationService) -> tuple[object, ...]:
    with service.session_factory() as session:
        return newest_numbers(session)


def _tables_read(service: AutomationService) -> set[str]:
    """Every table that the statements behind the rows read, as SQLite names them."""

    engine = service.session_factory.kw["bind"]
    read: set[str] = set()

    def allow(action: int, table: str | None, *_rest: object) -> int:
        if action == _SQLITE_READ and table and not table.startswith("sqlite_"):
            read.add(table)
        return _SQLITE_OK

    def watch(connection: Any, _record: object) -> None:
        connection.set_authorizer(allow)

    engine.dispose()  # new connections, so every statement is prepared again
    event.listen(engine, "connect", watch)
    try:
        assert read_activity(service.session_factory, offset=0).entries
    finally:
        event.remove(engine, "connect", watch)
        engine.dispose()
    return read


def test_every_table_behind_the_rows_is_watched(library: Any) -> None:
    """A new source of rows fails here until ``activity_changes`` watches it."""

    service, items = library
    operation = apply_one(service, items[0])
    service.invoke("review.undo", {"operation_id": operation})

    read = _tables_read(service)

    with service.session_factory() as session:
        watched = {*journals(session), *OTHER_TABLES, *FOLLOWING_TABLES}
    assert {"file_transaction_events", "review_decisions", "scan_jobs"} <= read
    assert read - watched == set()


def test_the_journals_behind_the_rows_only_grow(library: Any) -> None:
    """The newest number tells everything only where no row is ever changed or removed."""

    service, _items = library
    read = _tables_read(service)
    with service.session_factory() as session:
        for name in sorted(read.intersection(journals(session))):
            refused = {
                kind
                for (sql,) in session.execute(
                    text(
                        "SELECT upper(sql) FROM sqlite_master WHERE type = 'trigger' "
                        "AND tbl_name = :name AND sql LIKE '%RAISE%'"
                    ),
                    {"name": name},
                )
                for kind in ("UPDATE", "DELETE")
                if f"BEFORE {kind}" in " ".join(sql.split())
            }
            assert refused == {"UPDATE", "DELETE"}, name


def test_nothing_new_gives_the_same_answer(library: Any) -> None:
    service, _items = library
    assert _numbers(service) == _numbers(service)


def test_every_change_gives_another_answer(library: Any, tmp_path: Path) -> None:
    service, items = library
    seen = [_numbers(service)]

    def changed() -> None:
        seen.append(_numbers(service))
        assert seen[-1] not in seen[:-1]

    operation = apply_one(service, items[0])
    changed()
    service.invoke("review.undo", {"operation_id": operation})
    changed()
    WorkflowActivityEventStore(service.session_factory).append(
        operation_kind="research",
        event_type="COMPLETED",
        source_path="song.mp3",
        message="Synthetic",
        operation_id="b" * 32,
    )
    changed()
    with service.session_factory.begin() as session:
        session.execute(
            text("UPDATE scan_jobs SET files_completed = 0, updated_at = '2031-01-01 00:00:00'")
        )
    changed()


def test_only_approvals_that_still_wait_are_named(library: Any) -> None:
    service, items = library
    paths = [str(Path(item["path"])) for item in items]
    with service.session_factory() as session:
        assert still_waiting(session, paths) == set(paths)
        assert still_waiting(session, ()) == frozenset()
        assert still_waiting(session, [*paths, "Z:\\gone\\song.mp3"]) == set(paths)

    service.unapprove(Path(paths[0]))
    apply_one(service, items[1])

    with service.session_factory() as session:
        assert still_waiting(session, paths) == {paths[2]}
