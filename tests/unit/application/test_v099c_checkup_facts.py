"""0.9.9: what the check-up's page says about the deep check, and the tools used last."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text

from beatneat.application.deep_check_facts import (
    DeepCheckFacts,
    UnfinishedCheckup,
    read_deep_check_facts,
    reading_seconds,
    unfinished_checkups,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.ui_state_repository import (
    MAX_RECENT_TOOLS,
    RECENT_TOOLS_KEY,
    RecentToolsRepository,
)


@pytest.fixture
def factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "facts.sqlite3"))


def _run(factory: SessionFactory, arguments: dict[str, object], finished: str | None) -> None:
    """A check-up run; it ends completed at ``finished``, or still waits."""

    row = {"r": uuid.uuid4().hex, "a": json.dumps(arguments), "at": "2026-12-01T03:00:00+00:00"}
    with factory.begin() as session:
        session.execute(
            text(
                "INSERT INTO operation_runs (run_id, operation, status, transport, "
                "arguments_document, progress_document, segments_document, segment, item_count, "
                "submitted_at, updated_at) VALUES (:r, 'library.checkup.run', 'queued', 'http', "
                ":a, '{}', '[]', 1, 0, :at, :at)"
            ),
            row,
        )
        if finished is None:
            return
        session.execute(
            text("UPDATE operation_runs SET status = 'running' WHERE run_id = :r"), {"r": row["r"]}
        )
        session.execute(
            text(
                "UPDATE operation_runs SET status = 'completed', finished_at = :f WHERE run_id = :r"
            ),
            {"r": row["r"], "f": finished},
        )


def test_the_last_deep_check_is_the_newest_completed_one(factory: SessionFactory) -> None:
    assert read_deep_check_facts(factory) == DeepCheckFacts("off", None)
    _run(factory, {"deep": True}, "2026-12-06T09:30:00+00:00")
    _run(factory, {"deep": True}, "2026-12-13T09:45:00+00:00")
    # An ordinary check-up and a deep one that has not ended say nothing about it.
    _run(factory, {}, "2026-12-20T09:00:00+00:00")
    _run(factory, {"checks": ["credits"]}, "2026-12-20T10:00:00+00:00")
    _run(factory, {"deep": True}, None)
    facts = read_deep_check_facts(factory)
    assert facts.finished_at == datetime(2026, 12, 13, 9, 45, tzinfo=UTC)


def _id(name: str) -> str:
    return name.encode().hex().ljust(32, "0")


def _name(run_id: str) -> str:
    return bytes.fromhex(run_id).rstrip(b"\0").decode()


def _insert(
    factory: SessionFactory,
    name: str,
    status: str,
    *,
    deep: bool = True,
    day: int = 1,
    progress: dict[str, object] | None = None,
    read: int | None = None,
    seconds: float | None = None,
) -> None:
    """A saved run in ``status``: a deep check that read ``read`` tracks in ``seconds``."""

    result = {
        "items": [{"tool": "decode_verify", "status": "current"}],
        "checkpoint": {"done": {"decode_verify": read}},
    }
    if progress is not None:
        progress = {"resumed_from": _id(str(progress["resumed_from"]))}
    with factory.begin() as session:
        session.execute(
            text(
                "INSERT INTO operation_runs (run_id, operation, status, transport, "
                "arguments_document, progress_document, segments_document, result_document, "
                "segment, item_count, submitted_at, updated_at, finished_at) VALUES (:r, "
                "'library.checkup.run', 'queued', 'http', :a, :p, :s, :d, 1, 0, :at, :at, NULL)"
            ),
            {
                "r": _id(name),
                "a": json.dumps({"deep": True} if deep else {}),
                "p": json.dumps(progress or {}),
                "s": json.dumps([{"run_active_seconds": seconds}]),
                "d": json.dumps(result),
                "at": f"2026-12-{day:02}T03:00:00+00:00",
            },
        )
        if status == "queued":
            return
        session.execute(
            text("UPDATE operation_runs SET status = 'running' WHERE run_id = :r"), {"r": _id(name)}
        )
        if status != "running":
            ended = None if status == "paused" else f"2026-12-{day:02}T09:00:00+00:00"
            session.execute(
                text("UPDATE operation_runs SET status = :s, finished_at = :f WHERE run_id = :r"),
                {"r": _id(name), "s": status, "f": ended},
            )


def test_the_check_ups_that_did_not_end_are_known(factory: SessionFactory) -> None:
    def found() -> list[str]:
        with factory() as session:
            return [_name(run.run_id) for run in unfinished_checkups(session)]

    assert found() == []
    _insert(factory, "done", "completed", day=1)
    _insert(factory, "paused", "paused", day=2)
    _insert(factory, "quick", "paused", deep=False, day=3)
    assert found() == ["paused", "quick"]
    # The one that runs comes first, also when it is no deep check.
    _insert(factory, "runs", "running", deep=False, day=4)
    assert found() == ["runs", "paused", "quick"]
    unfinished = read_deep_check_facts(factory).unfinished
    assert unfinished == UnfinishedCheckup(_id("runs"), "running", False) and unfinished.active


def test_an_interrupted_deep_check_waits_until_it_is_continued(factory: SessionFactory) -> None:
    _insert(factory, "old", "interrupted", day=1)
    _insert(factory, "cut", "interrupted", day=2)
    unfinished = read_deep_check_facts(factory).unfinished
    assert unfinished == UnfinishedCheckup(_id("cut"), "interrupted", True)
    assert not unfinished.active
    # Its Continue, and its Cancel, is a run of its own that names it.
    _insert(factory, "on", "cancelled", deep=False, day=3, progress={"resumed_from": "cut"})
    assert read_deep_check_facts(factory).unfinished is None


def test_the_time_comes_only_from_a_run_that_tells_it(factory: SessionFactory) -> None:
    def seconds(tracks: int) -> float | None:
        with factory() as session:
            return reading_seconds(session, tracks)

    assert seconds(1000) is None
    _insert(factory, "large", "completed", day=1, read=1000, seconds=3600.0)
    _insert(factory, "small", "completed", day=8, read=3, seconds=900.0)
    # The newest read three tracks: its time was other work.
    assert seconds(2000) == pytest.approx(7200.0)
    assert seconds(0) is None and seconds(40_000) is None
    _insert(factory, "broken", "completed", day=15, read=500, seconds=None)
    assert seconds(2000) == pytest.approx(7200.0)


def test_the_tools_used_last_keep_their_order_and_their_limit(factory: SessionFactory) -> None:
    keys = tuple(f"tool_{number}" for number in range(MAX_RECENT_TOOLS + 3))
    with factory.begin() as session:
        RecentToolsRepository(session).save(("credits", "genres", "credits", *keys))
    with factory() as session:
        saved = RecentToolsRepository(session).load()
    assert saved == ("credits", "genres", *keys)[:MAX_RECENT_TOOLS]


@pytest.mark.parametrize("value", ["", "[]", "{}", '{"tools": 3}', '{"tools": [4, "", null]}'])
def test_a_document_that_cannot_be_read_is_an_empty_list(
    factory: SessionFactory, value: str
) -> None:
    with factory.begin() as session:
        RecentToolsRepository(session).save(("credits",))
        session.execute(
            text("UPDATE app_settings SET value = :v WHERE key = :k"),
            {"v": value, "k": RECENT_TOOLS_KEY},
        )
    with factory() as session:
        assert RecentToolsRepository(session).load() == ()
