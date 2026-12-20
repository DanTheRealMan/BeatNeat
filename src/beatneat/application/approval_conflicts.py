"""Two approvals of one file seconds apart (0.7.97, part A).

Example: two approvals of the same file were recorded 0.14 s apart and the write applied the
earlier one. Now:

* :func:`approval_conflict`: the approval just recorded follows another approval of the same
  file within ``approval_conflict_seconds`` (default 5) that named other values; the result says
  so (``approval_conflict``) and the later approval is the approval (the newest one always is).
* :func:`superseded_approvals`: files whose written candidate is an approval that another
  approval within the window superseded: ``library.approved_contradictions.audit`` lists them
  (``superseded_approvals``) for a follow-up write of the later one.

Read-only.
"""

from __future__ import annotations

from datetime import datetime
from itertools import pairwise
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

MAX_LISTED: Final = 200
_FIELDS: Final = ("proposed_title", "proposed_artist", "proposed_album", "proposed_date")


def _when(value: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _values(row: Any) -> dict[str, Any]:
    return {name.removeprefix("proposed_"): row[index + 3] for index, name in enumerate(_FIELDS)}


def approval_conflict(
    session_factory: sessionmaker[Session], decision_id: str, *, seconds: int
) -> dict[str, Any] | None:
    """The previous approval of the same file within ``seconds`` of approval ``decision_id``
    that named other values, or None."""

    try:
        with session_factory() as session:
            current = session.execute(
                text(
                    "SELECT sequence, inventory_record_id, decided_at, proposed_title, "
                    "proposed_artist, proposed_album, proposed_date FROM review_decisions "
                    "WHERE id = :id"
                ),
                {"id": decision_id},
            ).first()
            if current is None:
                return None
            previous = session.execute(
                text(
                    "SELECT id, candidate_id, decided_at, proposed_title, proposed_artist, "
                    "proposed_album, proposed_date FROM review_decisions "
                    "WHERE inventory_record_id = :record AND decision = 'approved' "
                    "AND sequence < :sequence ORDER BY sequence DESC LIMIT 1"
                ),
                {"record": current[1], "sequence": current[0]},
            ).first()
    except (SQLAlchemyError, OSError, ValueError):
        return None
    if previous is None:
        return None
    now, before = _when(current[2]), _when(previous[2])
    if now is None or before is None:
        return None
    apart = abs((now - before).total_seconds())
    later, earlier = _values(current), _values(previous)
    if apart > seconds or later == earlier:
        return None
    return {
        "previous_decision_id": previous[0],
        "seconds_apart": round(apart, 3),
        "previous": earlier,
        "current": later,
        "note": (
            "Another approval of this file was recorded seconds earlier with other values. Your "
            "Two approvals seconds apart setting uses the later approval. The check for "
            "contradicting approvals lists any write that already used the earlier one."
        ),
    }


def superseded_approvals(
    session_factory: sessionmaker[Session], *, seconds: int, limit: int = MAX_LISTED
) -> list[dict[str, Any]]:
    """The files whose applied (written) candidate is an approval another approval of the same
    file superseded within ``seconds``, newest first (at most ``limit``)."""

    try:
        with session_factory() as session:
            rows = session.execute(
                text(
                    "SELECT d.inventory_record_id, d.path, d.id, d.candidate_id, d.decided_at, "
                    "d.proposed_title, d.proposed_artist, d.proposed_album, d.proposed_date, "
                    "d.sequence FROM review_decisions d WHERE d.decision = 'approved' "
                    "AND d.inventory_record_id IN (SELECT c.inventory_record_id FROM "
                    "identification_candidates c WHERE c.status = 'applied') "
                    "ORDER BY d.inventory_record_id, d.sequence"
                )
            ).all()
            applied = {
                str(candidate)
                for (candidate,) in session.execute(
                    text("SELECT id FROM identification_candidates WHERE status = 'applied'")
                ).all()
            }
    except (SQLAlchemyError, OSError, ValueError):
        return []
    found: list[dict[str, Any]] = []
    for earlier, later in pairwise(rows):
        if earlier[0] != later[0] or str(earlier[3]) not in applied:
            continue
        if str(later[3]) in applied:
            continue
        first, second = _when(earlier[4]), _when(later[4])
        if first is None or second is None:
            continue
        apart = (second - first).total_seconds()
        if apart > seconds:
            continue
        found.append(
            {
                "path": later[1],
                "written_decision_id": earlier[2],
                "later_decision_id": later[2],
                "seconds_apart": round(apart, 3),
                "written": {
                    "title": earlier[5],
                    "artist": earlier[6],
                    "album": earlier[7],
                    "date": earlier[8],
                },
                "later": {
                    "title": later[5],
                    "artist": later[6],
                    "album": later[7],
                    "date": later[8],
                },
            }
        )
    found.sort(key=lambda entry: str(entry["path"]))
    return found[:limit]


__all__ = ["MAX_LISTED", "approval_conflict", "superseded_approvals"]
