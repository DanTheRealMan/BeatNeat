"""Review in a browser's bounded reads (0.8.62, T0913): timing, busy answers, worker reads."""

from __future__ import annotations

import threading
from typing import Any

import anyio
import pytest

from beatneat.application import gui_yield, worker_reads
from beatneat.automation.browser_review import app as app_module
from beatneat.automation.browser_review import projection
from beatneat.automation.browser_review.projection import QueueQuery

from .conftest import Review

pytestmark = pytest.mark.allow_loopback


def test_every_answer_says_where_its_time_went(review: Review) -> None:
    cookie, proof = review.sign_in()
    response = review.get("/review/api/queue?state=decide", cookie, proof)
    timing = response.headers["server-timing"]
    for part in ("queue;dur=", "run;dur=", "sql;dur=", "python;dur=", "total;dur=", "workers;"):
        assert part in timing
    assert "statements" in timing


class _TakenLimiter:
    """A read limiter whose every worker stays taken."""

    borrowed_tokens = 4

    async def acquire(self) -> None:
        await anyio.sleep_forever()

    async def __aenter__(self) -> None:
        await anyio.sleep_forever()

    async def __aexit__(self, *_: object) -> None:  # pragma: no cover - never entered
        raise AssertionError("left a worker it never had")

    def release(self) -> None:  # pragma: no cover - never acquired
        raise AssertionError("released a worker it never had")


def test_a_request_that_cannot_get_a_worker_answers_busy(
    review: Review, monkeypatch: pytest.MonkeyPatch
) -> None:
    cookie, proof = review.sign_in()
    monkeypatch.setattr(app_module, "QUEUE_SECONDS", 0.05)
    monkeypatch.setattr(review.runtime, "read_limiter", _TakenLimiter())
    response = review.get("/review/api/queue?state=decide", cookie, proof)
    assert response.status_code == 503
    assert response.json() == {
        "error": "busy",
        "message": "Review is busy right now. Try again in a moment.",
        "action": "retry",
    }


def test_the_reads_use_read_only_connections(review: Review) -> None:
    from sqlalchemy import text
    from sqlalchemy.exc import OperationalError

    with review.runtime.model.reads() as session:
        assert session.execute(text("PRAGMA query_only")).scalar() == 1
        with pytest.raises(OperationalError):
            session.execute(text("CREATE TABLE refused (x INTEGER)"))


def test_the_worker_reads_answer_as_the_model_does(review: Review) -> None:
    model = review.runtime.model
    database = model._database
    assert database is not None
    query = QueueQuery.parse(state="decide", facets=None, search=None, sort=None, descending=False)
    here = model._database_page_here(query, None, 50, model.revision.current(), False)
    settings = model._settings_json()
    roots = tuple(str(root) for root in model.roots())
    remote = projection._remote_read(
        database,
        settings,
        roots,
        model.revision.current(),
        0,
        "page",
        (query, None, 50, "r", False),
    )
    assert [row["_record_id"] for row in remote.rows] == [row["_record_id"] for row in here.rows]
    assert [row["precondition"] for row in remote.rows] == [
        row["precondition"] for row in here.rows
    ]
    ids = [row["_record_id"] for row in here.rows]
    items = projection._remote_read(database, settings, roots, "r", 0, "items", (ids,))
    assert sorted(items) == sorted(ids)
    rendered = projection._remote_read(database, settings, roots, "r", 0, "rendered", (ids,))
    assert [row["_record_id"] for row in rendered] == ids
    assert projection._remote_read(database, settings, roots, "r", 0, "warm", ()) is None
    with pytest.raises(ValueError):
        projection._remote_read(database, settings, roots, "r", 0, "unknown", ())
    # Rows drawn elsewhere get this process's references.
    assert model._with_refs([dict(rendered[0])])[0]["ref"] == model.refs.row(ids[0])


def test_a_small_library_reads_in_this_process(review: Review) -> None:
    model = review.runtime.model
    assert model._executor() is None
    assert model._offload is False


def test_warming_prepares_the_first_list_of_a_small_library(
    review: Review, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 0.8.65: a list of the automation interfaces reads the queue by statements of its own.
    expected = review.service.list_review()
    calls: list[str] = []

    def listed() -> dict[str, Any]:
        # It gives way to requests while it reads.
        calls.append("gives way" if gui_yield._GIVING_WAY else "holds on")
        return expected

    monkeypatch.setattr(review.service, "list_review", listed)
    review.runtime.warm_lists()
    assert calls == ["gives way"]
    assert not gui_yield._GIVING_WAY
    monkeypatch.setattr(worker_reads, "MINIMUM_ROWS", 0)
    review.runtime.warm_lists()  # a large library is read for a second: not at the start
    assert calls == ["gives way"]

    monkeypatch.undo()
    # Every server prepares it: with Review in a browser by its own warming, without by this one.
    monkeypatch.setattr(review.service, "list_review", listed)
    review.service.start_warming_review().join(30)
    started = threading.Event()
    later = review.service.start_warming_review(after=started)
    later.join(0.1)
    assert later.is_alive()  # an MCP server's, after it answers its client
    started.set()
    later.join(30)
    assert calls == ["gives way"] * 3
    monkeypatch.undo()
    review.runtime.start_warming().join(30)
    assert review.service.list_review() == expected


def test_warming_reads_what_the_first_decision_needs(
    review: Review, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The real reads, on the small library.
    review.service.warm_approval_spellings()
    calls: list[str] = []
    monkeypatch.setattr(
        review.service, "warm_approval_spellings", lambda: calls.append("spellings")
    )
    review.runtime.warm_decisions()
    assert calls == ["spellings"]

    def fails() -> None:
        raise RuntimeError("the library could not be read")

    monkeypatch.setattr(review.service, "warm_approval_spellings", fails)
    review.runtime.warm_decisions()  # a failed warm leaves the first decision to read them
