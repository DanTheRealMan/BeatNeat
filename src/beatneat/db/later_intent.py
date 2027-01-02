"""What was decided or done about one file after an approval (0.8.63).

Giving an approval back (``db/rolled_back_approvals``) must never bring back one the owner, or an
agent on the owner's behalf, has since overruled. Example: a failed Apply put a file back and
cleared its current research. The owner then chose Keep. A file without current research has no
Review row to close, so Keep recorded a standing decision and no Review decision, and a check of
the Review decisions alone did not see it.

:func:`later_intent` asks every place an intent about a file is kept:

* ``review_decisions`` by any provider: an approval, the reviewer's own values, a keep-unresolved or
  a rejection in Review (the desktop, the browser, the HTTP API, MCP, the command line, Full Auto, a
  tranche), and the approvals of tag edits, credits, genres, lyrics and other tag writes;
* ``reviewer_decisions`` and ``reviewer_decision_events``: the standing decisions (keep, hold,
  own values, a chosen candidate, a rejected release, a cover), made in Review or by an agent, and
  their later life (revoked, stale, closed, superseded);
* ``identification_runs`` and ``identification_candidates``: research, a plugin's proposal, another
  proposal selected;
* ``review_execution_snapshots``, ``mutation_journal`` and ``browser_apply_consents``: an Apply
  confirmed again, in the desktop or the browser, or a planned one cancelled;
* ``file_transaction_events``: any write, or start of a write, of the file's tags;
* ``artwork_authorizations``: an approved cover;
* ``tranche_job_items``: a planned batch that decided about the file;
* ``duplicate_recovery_events`` and ``inventory_path_history``: the file was removed, restored,
  moved or renamed.

Kept elsewhere, and no decision about a file's tags: Review's Skip (the window's memory, never
stored), duplicate exclusions, mood picks, AcoustID contributions, evidence (AI, plugin and
recognition), covers to retry, and the measurements of a file's bytes. A write of the bytes that
has a journal of its own (a cover, a conversion, a repair, a leveling) shows as other bytes.

A **cover decision** counts only after the Apply: it chooses a picture, not tags, and the Apply that
was put back was confirmed with it. Every other intent counts from the approval on.

:func:`authority_stamp` is how far each of those places had got for one file: the journal of a
give-back keeps it, and Undo requires it unchanged. Nothing here writes.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Literal

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import (
    IdentificationCandidateModel,
    IdentificationRunModel,
    ReviewDecisionModel,
)
from beatneat.db.moved_places import earlier_places
from beatneat.db.reviewer_decision_repository import (
    INTENT_KINDS,
    ReviewerDecision,
    ReviewerDecisionRepository,
)
from beatneat.domain.identification import (
    INBOX_WRITE_PROVIDER,
    MANUAL_VALUES_PROVIDER,
    TRANSACTION_ONLY_PROVIDERS,
)

LaterReason = Literal["newer_decision", "written_since", "researched_since", "moved"]

_STANDING_WORDS: Final[Mapping[str, str]] = {
    "keep": "its current tags were kept as reviewed",
    "hold": "it was held, never to be written automatically",
    "values": "the reviewer's own values were recorded for it",
    "candidate": "another proposal was chosen for it",
    "reject": "a release was rejected for it",
    "cover": "a cover was chosen for it",
}
_EVENT_WORDS: Final[Mapping[str, str]] = {
    "revoked": "a standing decision about it was withdrawn",
    "stale": "a standing decision about it waits for the reviewer",
    "closed": "a standing decision closed its Review row",
    "superseded": "a standing decision about it was replaced",
    "approved": "a standing decision about it was approved",
}
# The events that change a decision's standing (the others record what it led to).
_STANDING_EVENTS: Final = frozenset({"revoked", "stale", "closed"})
_REMOVAL_KINDS: Final = ("duplicate_remove", "duplicate_restore", "library_delete")
_REMOVAL_EVENTS: Final = ("STARTED", "COMPLETED", "FAILED", "CANCELLED", "BLOCKED")
_CHUNK: Final = 400


@dataclass(frozen=True, slots=True)
class LaterIntent:
    """Why an earlier approval must not come back, in plain words."""

    reason: LaterReason
    detail: str = ""


@dataclass(frozen=True, slots=True)
class ApprovalMoment:
    """One approval and the Apply that used it: what counts as later."""

    record_id: int
    path: str
    normalized_path: str
    decision_id: str
    decision_sequence: int
    decided_at: datetime
    candidate_id: str
    identification_run_id: str | None
    # The Apply's confirmation and start: the owner's last act on the approval.
    applied_at: datetime
    # The end of the write's put-back, and its place in the file journal.
    put_back_at: datetime
    put_back_sequence: int


def utc(value: object) -> datetime:
    """A stored time as UTC (the epoch when there is none)."""

    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime):
        return datetime.fromtimestamp(0, UTC)
    return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _names(prefix: str, values: Iterable[str]) -> tuple[str, dict[str, str]]:
    bound = {f"{prefix}{index}": value for index, value in enumerate(values)}
    return ", ".join(f":{name}" for name in bound), bound


def _decision_ids(session: Session, record_id: int) -> list[str]:
    return [
        str(value)
        for value in session.scalars(
            select(ReviewDecisionModel.id).where(
                ReviewDecisionModel.inventory_record_id == record_id
            )
        )
    ]


def _last_write_event(session: Session, record_id: int) -> tuple[int, str] | None:
    """The newest file journal event of any decision about the record: an Apply or its Undo."""

    newest: tuple[int, str] | None = None
    ids = _decision_ids(session, record_id)
    for start in range(0, len(ids), _CHUNK):
        names, bound = _names("d", ids[start : start + _CHUNK])
        row = session.execute(
            text(
                "WITH operations AS (SELECT DISTINCT operation_id FROM file_transaction_events "  # nosec B608 # bound values
                "INDEXED BY ix_file_event_apply_decision_id "
                f"WHERE transaction_kind = 'file_apply' AND manifest_decision_id IN ({names})) "
                "SELECT sequence, event_type FROM file_transaction_events "
                "WHERE operation_id IN (SELECT operation_id FROM operations) "
                "UNION ALL SELECT sequence, event_type FROM file_transaction_events "
                "INDEXED BY ix_file_event_undo_parent WHERE transaction_kind = 'file_undo' "
                "AND parent_operation_id IN (SELECT operation_id FROM operations) "
                "ORDER BY 1 DESC LIMIT 1"
            ),
            bound,
        ).first()
        if row is not None and (newest is None or int(row[0]) > newest[0]):
            newest = (int(row[0]), str(row[1]))
    return newest


def _review_words(decision: ReviewDecisionModel) -> str:
    when = utc(decision.decided_at).strftime("%Y-%m-%d at %H:%M UTC")
    if decision.provider in TRANSACTION_ONLY_PROVIDERS:
        what = "a tag change was approved for it"
    elif decision.decision != "approved":
        what = "it was kept as it is in Review"
    elif decision.provider == MANUAL_VALUES_PROVIDER:
        what = "the reviewer's own values were approved for it"
    else:
        what = "a proposal was approved for it"
    return f"{what} on {when}"


def _standing(
    decisions: Iterable[ReviewerDecision], moment: ApprovalMoment, release_id: str | None
) -> str | None:
    """What the standing decisions say against the approval (None: nothing)."""

    for item in decisions:
        when = item.decided_at.strftime("%Y-%m-%d at %H:%M UTC")
        # The standing decision this approval itself materialized.
        materialized = any(
            event.details.get("review_decision_id") == moment.decision_id
            for event in item.approvals
        )
        since = moment.applied_at if item.kind == "cover" else moment.decided_at
        if not materialized and item.decided_at >= since:
            return f"{_STANDING_WORDS.get(item.kind, 'a decision was made about it')} on {when}"
        for event in item.events:
            later = event.occurred_at > moment.applied_at or (
                event.event in _STANDING_EVENTS
                and item.kind != "cover"
                and event.occurred_at > moment.decided_at
            )
            if later:
                return _EVENT_WORDS.get(event.event, "a standing decision about it changed")
        if item.status not in {"active", "stale"}:
            continue
        # Whenever it was made, a standing decision that governs the file now and says otherwise.
        if item.kind in INTENT_KINDS:
            agrees = item.status == "active" and (
                materialized
                or any(
                    event.details.get("candidate_id") == moment.candidate_id
                    for event in item.approvals
                )
                or (
                    item.kind == "candidate"
                    and item.release_id is not None
                    and item.release_id == release_id
                )
            )
            if not agrees:
                return f"a standing decision governs it: {_STANDING_WORDS[item.kind]}"
        elif item.kind == "reject" and item.release_id and item.release_id == release_id:
            return "its release is rejected by a standing decision"
    return None


def later_intent(session: Session, moment: ApprovalMoment) -> LaterIntent | None:
    """The first intent about the file that is later than the approval (None: there is none)."""

    write = _last_write_event(session, moment.record_id)
    if write is not None and write[0] > moment.put_back_sequence:
        return LaterIntent("written_since")
    newer = session.scalar(
        select(ReviewDecisionModel)
        .where(
            ReviewDecisionModel.inventory_record_id == moment.record_id,
            ReviewDecisionModel.sequence > moment.decision_sequence,
            # An Inbox intent is no later decision by the person. Any actual write
            # still blocks restoration through _last_write_event above.
            ReviewDecisionModel.provider != INBOX_WRITE_PROVIDER,
        )
        .order_by(ReviewDecisionModel.sequence.desc())
        .limit(1)
    )
    if newer is not None:
        return LaterIntent("newer_decision", _review_words(newer))
    candidates = session.execute(
        select(
            IdentificationCandidateModel.id,
            IdentificationCandidateModel.status,
            IdentificationCandidateModel.retrieved_at,
            IdentificationCandidateModel.provider_release_id,
            IdentificationCandidateModel.identification_run_id,
        ).where(IdentificationCandidateModel.inventory_record_id == moment.record_id)
    ).all()
    release = next(
        (str(row[3]).lower() for row in candidates if row[0] == moment.candidate_id and row[3]),
        None,
    )
    standing = _standing(
        ReviewerDecisionRepository(session).for_inventory(moment.record_id), moment, release
    )
    if standing is not None:
        return LaterIntent("newer_decision", standing)
    earlier_runs: set[str] = set()
    for run_id, created_at in session.execute(
        select(IdentificationRunModel.id, IdentificationRunModel.created_at).where(
            IdentificationRunModel.inventory_record_id == moment.record_id
        )
    ):
        if run_id == moment.identification_run_id:
            continue
        if utc(created_at) >= moment.decided_at:
            return LaterIntent("researched_since")
        earlier_runs.add(str(run_id))
    for candidate_id, status, retrieved_at, _release, candidate_run in candidates:
        # Research that replaced an earlier run leaves that run's approved proposal selected:
        # history, not a choice. (A choice records a Review decision too, seen above.)
        if status == "selected" and candidate_run not in earlier_runs:
            return LaterIntent("newer_decision", "another proposal is approved for it")
        if candidate_id != moment.candidate_id and utc(retrieved_at) > moment.applied_at:
            return LaterIntent("researched_since")
    confirmed = session.execute(
        text(
            "SELECT created_at FROM review_execution_snapshots WHERE decision_id = :decision "
            "UNION ALL SELECT updated_at FROM mutation_journal WHERE decision_id = :decision"
        ),
        {"decision": moment.decision_id},
    )
    if any(utc(row[0]) > moment.applied_at for row in confirmed):
        return LaterIntent("newer_decision", "its Apply was confirmed, or cancelled, again")
    if _consented(session, moment):
        return LaterIntent("newer_decision", "an Apply of it was confirmed in the browser")
    names, bound = _names("c", [str(row[0]) for row in candidates])
    covers = session.execute(
        text(
            "SELECT authorized_at FROM artwork_authorizations "  # nosec B608 # bound values
            f"WHERE candidate_id IN ({names})"
        ),
        bound,
    )
    if any(utc(row[0]) > moment.applied_at for row in covers):
        return LaterIntent("newer_decision", "a cover was approved for it")
    planned = session.execute(
        text("SELECT updated_at FROM tranche_job_items WHERE inventory_record_id = :record"),
        {"record": moment.record_id},
    )
    if any(utc(row[0]) > moment.applied_at for row in planned):
        return LaterIntent("newer_decision", "a planned batch decided about it")
    paths = earlier_places(session, {moment.record_id: moment.path})[moment.record_id]
    if any(utc(at) > moment.applied_at for _sequence, at in _removals(session, paths)):
        return LaterIntent("newer_decision", "it was removed from the library, or restored to it")
    # A proved folder move is not a later choice about this song. An unrelated departure
    # (including one from a reused name) must still stop the give-back.
    left = session.execute(
        text("""
            SELECT h.recorded_at FROM inventory_path_history h
            WHERE h.normalized_path IN (SELECT value FROM json_each(:keys))
            AND NOT (h.reason='folder_moved' AND h.inventory_record_id=:record AND EXISTS (
                SELECT 1 FROM music_folder_moves m JOIN music_folder_move_songs s ON s.move=m.id
                WHERE m.move_id=h.operation_id AND s.inventory_record_id=:record AND s.taken=1
                AND s.outcome='same' AND (s.old_key=h.normalized_path OR
                    (m.state='undone' AND s.new_key=h.normalized_path))
            ))
        """),
        {"keys": _keys(paths, moment.normalized_path), "record": moment.record_id},
    )
    if any(utc(row[0]) > moment.put_back_at for row in left):
        return LaterIntent("moved")
    return None


def _consented(session: Session, moment: ApprovalMoment) -> bool:
    """Whether the browser accepted an Apply naming the record after the approval was applied."""

    for submitted_at, records in session.execute(
        text(
            "SELECT run.submitted_at, consent.records_json FROM browser_apply_consents AS consent "
            "JOIN operation_runs AS run USING (run_id)"
        )
    ):
        try:
            named = json.loads(str(records))
        except ValueError:
            continue
        if (
            isinstance(named, list)
            and moment.record_id in named
            and utc(submitted_at) > moment.applied_at
        ):
            return True
    return False


def _keys(paths: Iterable[str], current: str) -> str:
    return json.dumps(sorted({current, *(normalize_path(path) for path in paths)}))


def _removals(session: Session, paths: Iterable[str]) -> list[tuple[int, Any]]:
    kinds, bound = _names("k", _REMOVAL_KINDS)
    events, bound_events = _names("e", _REMOVAL_EVENTS)
    return [
        (int(row[0]), row[1])
        for row in session.execute(
            text(
                "SELECT sequence, occurred_at FROM duplicate_recovery_events "  # nosec B608 # bound values
                f"WHERE transaction_kind IN ({kinds}) AND event_type IN ({events}) "
                "AND json_extract(payload_document, '$.source_path') IN "
                "(SELECT value FROM json_each(:paths))"
            ),
            {**bound, **bound_events, "paths": json.dumps(sorted(paths))},
        )
    ]


def _counts(session: Session, sql: str, **values: Any) -> list[str | None]:
    row = session.execute(text(sql), values).first()
    return [] if row is None else [None if value is None else str(value) for value in row]


def _confirmed_applies(session: Session, record_id: int) -> list[str]:
    found: list[str] = []
    decisions = _decision_ids(session, record_id)
    for start in range(0, len(decisions), _CHUNK):
        names, bound = _names("d", decisions[start : start + _CHUNK])
        found.extend(
            str(row[0])
            for row in session.execute(
                text(
                    "SELECT manifest_id FROM review_execution_snapshots "  # nosec B608 # bound values
                    f"WHERE decision_id IN ({names}) UNION ALL "
                    "SELECT manifest_id || ' ' || status FROM mutation_journal "
                    f"WHERE decision_id IN ({names})"
                ),
                bound,
            )
        )
    return sorted(found)


def authority_stamp(
    session: Session, *, record_id: int, path: str, normalized_path: str
) -> dict[str, Any]:
    """How far every place an intent about the file is kept has got (see the module)."""

    write = _last_write_event(session, record_id)
    paths = earlier_places(session, {record_id: path})[record_id]
    removals = _removals(session, paths)
    applies = _confirmed_applies(session, record_id)
    return {
        "review_decisions": _counts(
            session,
            "SELECT count(*), max(sequence) FROM review_decisions "
            "WHERE inventory_record_id = :record AND provider <> :inbox",
            record=record_id,
            inbox=INBOX_WRITE_PROVIDER,
        ),
        "reviewer_decisions": _counts(
            session,
            "SELECT count(*), max(sequence) FROM reviewer_decisions "
            "WHERE inventory_record_id = :record",
            record=record_id,
        ),
        "reviewer_decision_events": _counts(
            session,
            "SELECT count(*), max(event.sequence) FROM reviewer_decisions AS decision "
            "JOIN reviewer_decision_events AS event ON event.decision_id = decision.id "
            "WHERE decision.inventory_record_id = :record",
            record=record_id,
        ),
        "identification_runs": _counts(
            session,
            "SELECT count(*), max(created_at), group_concat(status) FROM (SELECT created_at, "
            "status FROM identification_runs WHERE inventory_record_id = :record ORDER BY id)",
            record=record_id,
        ),
        "file_writes": [] if write is None else [str(write[0]), write[1]],
        "confirmed_applies": [str(len(applies)), *applies[-4:]],
        "browser_applies": _counts(
            session,
            "SELECT count(*) FROM browser_apply_consents, json_each(records_json) AS named "
            "WHERE named.value = :record",
            record=record_id,
        ),
        "cover_approvals": _counts(
            session,
            "SELECT count(*), max(approval.authorized_at) FROM identification_candidates AS c "
            "JOIN artwork_authorizations AS approval ON approval.candidate_id = c.id "
            "WHERE c.inventory_record_id = :record",
            record=record_id,
        ),
        "planned_batches": _counts(
            session,
            "SELECT count(*), max(updated_at) FROM tranche_job_items "
            "WHERE inventory_record_id = :record",
            record=record_id,
        ),
        "removals": [
            str(len(removals)),
            str(max((sequence for sequence, _at in removals), default=0)),
        ],
        "paths_left": _counts(
            session,
            "SELECT count(*), max(sequence) FROM inventory_path_history "
            "WHERE normalized_path IN (SELECT value FROM json_each(:keys))",
            keys=_keys(paths, normalized_path),
        ),
    }


__all__ = [
    "ApprovalMoment",
    "LaterIntent",
    "LaterReason",
    "authority_stamp",
    "later_intent",
    "utc",
]
