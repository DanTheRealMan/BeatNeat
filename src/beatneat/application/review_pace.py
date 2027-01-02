"""Read-only pace estimates from the manual Review decisions already stored.

Nothing new is recorded: both figures come from ``review_decisions``. A decision belongs to a
batch (``batch_id``); one Approve or Keep of one row is a batch of one, and a bulk action is a
batch of two or more decisions made by one click (they share one time).

* **One at a time** (``recent_review_pace``): the median gap between consecutive individual
  manual decisions in one sitting, leaving out bulk actions. By default, gaps over 120
  seconds are breaks and the figure needs 50 decisions in the last 30 days.
* **Bulk** (``recent_bulk_review_pace``, 0.8.58): the median gap before each bulk action, measured
  from the manual action before it (an individual decision or another batch) in the same sitting,
  and the median number of decisions per batch. By default it needs 10 measured bulk actions.

Both figures use the saved break and history window. Direct callers without saved settings
use the application defaults.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from statistics import median

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session, aliased

from beatneat.config import UserSettings
from beatneat.db.models import ReviewDecisionModel
from beatneat.domain.identification import INBOX_WRITE_PROVIDER


@dataclass(frozen=True, slots=True)
class ReviewPace:
    """Decisions made one at a time: the median seconds between them in one sitting."""

    seconds_per_decision: float
    qualifying_decisions: int


@dataclass(frozen=True, slots=True)
class BulkReviewPace:
    """Bulk actions: the median seconds before each batch in one sitting, and its usual size."""

    seconds_per_batch: float
    decisions_per_batch: int
    qualifying_batches: int


@dataclass(frozen=True, slots=True)
class ReviewPaces:
    """Both figures; each is None until it has enough recent decisions."""

    single: ReviewPace | None
    bulk: BulkReviewPace | None


def recent_review_pace(
    session: Session, *, now: datetime, settings: UserSettings | None = None
) -> ReviewPace | None:
    """Return the median within-sitting gap once enough recent decisions contribute."""
    selected = UserSettings() if settings is None else settings
    until = now.astimezone(UTC)
    decision = ReviewDecisionModel
    peer = aliased(decision)
    bulk = exists().where(peer.batch_id == decision.batch_id, peer.sequence != decision.sequence)
    query = (
        select(decision.decided_at)
        .where(
            decision.origin == "manual",
            decision.provider != INBOX_WRITE_PROVIDER,
            decision.decided_at >= until - timedelta(days=selected.review_pace_window_days),
            decision.decided_at <= until,
            ~bulk,
        )
        .order_by(decision.decided_at, decision.sequence)
        .execution_options(yield_per=1024)
    )
    counted = 0
    gaps = []
    previous: datetime | None = None
    previous_counted = False
    for when in session.scalars(query):
        elapsed = 0.0 if previous is None else (when - previous).total_seconds()
        in_sitting = 0 < elapsed <= selected.review_pace_break_seconds
        if in_sitting:
            gaps.append(elapsed)
            counted += 1 + int(not previous_counted)
        previous, previous_counted = when, in_sitting
    return (
        ReviewPace(median(gaps), counted) if counted >= selected.review_pace_min_decisions else None
    )


def recent_bulk_review_pace(
    session: Session, *, now: datetime, settings: UserSettings | None = None
) -> BulkReviewPace | None:
    """Return the median gap before a bulk action once enough recent batches contribute."""
    selected = UserSettings() if settings is None else settings
    until = now.astimezone(UTC)
    decision = ReviewDecisionModel
    when = func.min(decision.decided_at)
    # One row per manual action (a batch): its time and how many decisions it made.
    query = (
        select(when, func.count())
        .where(
            decision.origin == "manual",
            decision.provider != INBOX_WRITE_PROVIDER,
            decision.decided_at >= until - timedelta(days=selected.review_pace_window_days),
            decision.decided_at <= until,
        )
        .group_by(decision.batch_id)
        .order_by(when, func.min(decision.sequence))
    )
    gaps: list[float] = []
    sizes: list[int] = []
    previous: datetime | None = None
    for at, size in session.execute(query):
        if size >= 2 and previous is not None:
            elapsed = (at - previous).total_seconds()
            if 0 < elapsed <= selected.review_pace_break_seconds:
                gaps.append(elapsed)
                sizes.append(int(size))
        previous = at
    if len(gaps) < selected.review_pace_min_bulk_actions:
        return None
    return BulkReviewPace(median(gaps), int(median(sizes) + 0.5), len(gaps))


def recent_review_paces(
    session: Session, *, now: datetime, settings: UserSettings | None = None
) -> ReviewPaces:
    """Both figures from the same stored decisions and settings."""
    selected = UserSettings() if settings is None else settings
    return ReviewPaces(
        recent_review_pace(session, now=now, settings=selected),
        recent_bulk_review_pace(session, now=now, settings=selected),
    )
