"""Only existing single manual Review decisions contribute to the pace estimate.

0.8.58: bulk actions (one batch of two or more decisions) get their own figure from the same
stored decisions; the one-at-a-time figure keeps its result.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from sqlalchemy.orm import Session

from beatneat.application import review_pace
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import ReviewDecisionModel

NOW = datetime(2026, 11, 26, 4, tzinfo=UTC)


def _add(
    session: Session,
    when: datetime,
    *,
    batch: str | None = None,
    origin: str = "manual",
    decision: str = "approved",
) -> None:
    identifier = str(uuid4())
    session.add(
        ReviewDecisionModel(
            id=identifier,
            batch_id=batch or str(uuid4()),
            inventory_record_id=1,
            candidate_id=identifier,
            path="E:/synthetic/song.mp3",
            decision=decision,
            reason="Kept as is" if decision == "kept_unresolved" else None,
            provider="manual",
            proposed_title="Synthetic song",
            proposed_artist="Synthetic artist",
            confidence_score=0.99,
            decided_at=when,
            origin=origin,
        )
    )


def _add_batch(session: Session, when: datetime, size: int, *, origin: str = "manual") -> None:
    batch = str(uuid4())
    for _ in range(size):
        _add(session, when, batch=batch, origin=origin)


@contextmanager
def _session(tmp_path: Path) -> Iterator[Session]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    try:
        with factory.begin() as session:
            yield session
    finally:
        engine.dispose()


def test_pace_needs_fifty_recent_single_decisions_in_sittings(tmp_path: Path) -> None:
    now = NOW
    with _session(tmp_path) as session:
        for sitting in range(2):
            first = now - timedelta(hours=2 - sitting)
            for index in range(25 if sitting == 0 else 24):
                _add(session, first + timedelta(seconds=6 * index))
        bulk = str(uuid4())
        _add(session, now - timedelta(hours=1) + timedelta(seconds=1), batch=bulk)
        _add(session, now - timedelta(days=31), batch=bulk)
        _add(session, now - timedelta(hours=2) + timedelta(seconds=2), origin="full_auto")
        _add(session, now - timedelta(days=1))  # An isolated decision is outside either sitting.
        _add(session, now + timedelta(seconds=1))
        session.flush()

        assert review_pace.recent_review_pace(session, now=now) is None

        _add(session, now - timedelta(hours=1) + timedelta(seconds=24 * 6))
        session.flush()
        measured = review_pace.recent_review_pace(session, now=now)
        assert measured is not None
        assert measured.seconds_per_decision == 6
        assert measured.qualifying_decisions == 50


def test_bulk_pace_needs_ten_recent_bulk_actions_in_sittings(tmp_path: Path) -> None:
    with _session(tmp_path) as session:
        start = NOW - timedelta(hours=3)
        # A sitting: an individual decision, then a bulk action of 25 every 40 s.
        _add(session, start)
        for index in range(9):
            _add_batch(session, start + timedelta(seconds=40 * (index + 1)), 25)
        # Left out: the first action of a sitting (nothing before it), a batch after a break,
        # an automatic batch, a batch older than 30 days and one in the future.
        _add_batch(session, NOW - timedelta(hours=1), 4)
        _add_batch(session, NOW - timedelta(hours=1) + timedelta(minutes=5), 4)
        _add_batch(session, start + timedelta(seconds=20), 8, origin="full_auto")
        _add(session, NOW - timedelta(days=31))
        _add_batch(session, NOW - timedelta(days=31) + timedelta(seconds=30), 6)
        _add_batch(session, NOW + timedelta(seconds=30), 6)
        session.flush()

        assert review_pace.recent_bulk_review_pace(session, now=NOW) is None

        # The tenth measured batch: 30 s after the ninth, with 30 decisions.
        _add_batch(session, start + timedelta(seconds=40 * 9 + 30), 30)
        session.flush()
        bulk = review_pace.recent_bulk_review_pace(session, now=NOW)
        assert bulk == review_pace.BulkReviewPace(40, 25, 10)


def test_the_split_keeps_the_single_figure_and_measures_bulk_apart(tmp_path: Path) -> None:
    with _session(tmp_path) as session:
        start = NOW - timedelta(hours=2)
        for index in range(50):
            _add(session, start + timedelta(seconds=5 * index))
        bulk_start = NOW - timedelta(hours=1)
        _add(session, bulk_start, decision="kept_unresolved")
        for index in range(12):
            _add_batch(session, bulk_start + timedelta(seconds=60 * (index + 1)), 3 + index % 2)
        session.flush()

        paces = review_pace.recent_review_paces(session, now=NOW)
        assert paces.single == review_pace.recent_review_pace(session, now=NOW)
        assert paces.single == review_pace.ReviewPace(5, 50)
        assert paces.bulk == review_pace.BulkReviewPace(60, 4, 12)


def test_saved_pace_thresholds_apply_to_both_measures(tmp_path: Path) -> None:
    settings = UserSettings(
        review_pace_min_decisions=2,
        review_pace_min_bulk_actions=1,
        review_pace_break_seconds=40,
        review_pace_window_days=3,
    )
    with _session(tmp_path) as session:
        start = NOW - timedelta(days=2)
        _add(session, start)
        _add(session, start + timedelta(seconds=40))
        _add_batch(session, start + timedelta(seconds=80), 3)
        session.flush()

        result = review_pace.recent_review_paces(session, now=NOW, settings=settings)
        assert result.single == review_pace.ReviewPace(40, 2)
        assert result.bulk == review_pace.BulkReviewPace(40, 3, 1)

        for field, value, expected in (
            ("review_pace_min_decisions", 3, review_pace.ReviewPaces(None, result.bulk)),
            ("review_pace_min_bulk_actions", 2, review_pace.ReviewPaces(result.single, None)),
            ("review_pace_break_seconds", 39, review_pace.ReviewPaces(None, None)),
            ("review_pace_window_days", 1, review_pace.ReviewPaces(None, None)),
        ):
            updated = settings.model_copy(update={field: value})
            assert review_pace.recent_review_paces(session, now=NOW, settings=updated) == expected


def test_neither_figure_appears_without_enough_history(tmp_path: Path) -> None:
    with _session(tmp_path) as session:
        _add(session, NOW - timedelta(minutes=2))
        _add_batch(session, NOW - timedelta(minutes=1), 10)
        session.flush()

        assert review_pace.recent_review_paces(session, now=NOW) == review_pace.ReviewPaces(
            None, None
        )
