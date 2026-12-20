"""Durable reviewer decisions per track (0.7.70, migration ``0066_reviewer_decisions``).

A reviewer decision says what a person decided about a track, independently of one research
run's candidate ids and of the file's current path:

* ``keep``: the current tags are right (an API "keep"; nothing is written);
* ``hold``: never write the track automatically, whatever research proposes;
* ``values``: the reviewer's own values (``review.approve_values``'s fields and locks), optionally
  with the MusicBrainz release whose context they keep;
* ``candidate``: research's candidate of a MusicBrainz release (by release id, optionally
  recording id) with its field locks;
* ``reject``: never propose or approve automatically a candidate of that release;
* ``cover``: the track's reviewed cover (an ``artwork_choices`` entry named by URL and SHA-256 or
  by an image file, or keep the current cover).

The decision belongs to the inventory record, which follows the file through renames
(``db.inventory_path_history``). A decision row is immutable; its life is a series of
append-only events (:data:`TRANSITIONS`, enforced by the migration's insert trigger too):
``approved`` (a ``candidate`` or ``values`` decision became the track's manual Review approval),
``closed`` (it closed a Review row that research reopened), ``stale`` (it no longer fits: the
audio changed, the kept tags changed, the named release is no longer among the evidence, or the
written values are gone, as after an Undo), ``superseded`` and ``revoked``. A stale decision is
held for the reviewer: it can only be revoked or superseded by a new decision.

One intent decision (keep, hold, values or candidate) governs a track at a time; recording a new
one supersedes the previous one. ``reject`` decisions accumulate (one per release) and a ``cover``
decision replaces the previous cover decision.

0.8.65: Review's Approve saves the cover chosen with a proposal as a ``cover`` decision whose
document names the approved candidate (``approved_with``) and what the reviewer saw
(``picture``); it waits for the Apply of that candidate, which embeds it. Once a write embedded
it, the decision is replaced by one carrying ``embedded_by`` instead; undoing the approval
revokes it. **Approve as is** records a ``keep`` whose document says ``confirmed``: its Review
row closes as confirmed (identified, nothing to change) instead of unresolved, and every kept
tag decides whether it still fits.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal, cast

import sqlalchemy as sa
from sqlalchemy import and_, case, exists, func, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from beatneat.application.metadata_comparison import metadata_values_differ
from beatneat.db.models import (
    FingerprintModel,
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
)

type DecisionKind = Literal["keep", "hold", "values", "candidate", "reject", "cover"]
type DecisionEventType = Literal["approved", "closed", "stale", "superseded", "revoked"]
type DecisionStatus = Literal["active", "stale", "superseded", "revoked"]
type FitState = Literal["fits", "pending", "written", "stale", "inactive"]

KINDS: Final[tuple[str, ...]] = ("keep", "hold", "values", "candidate", "reject", "cover")
INTENT_KINDS: Final[frozenset[str]] = frozenset({"keep", "hold", "values", "candidate"})
EVENT_TYPES: Final[frozenset[str]] = frozenset(
    {"approved", "closed", "stale", "superseded", "revoked"}
)
STATUSES: Final[tuple[str, ...]] = ("active", "stale", "superseded", "revoked")
# (state before, event) pairs; the state is "active" until a stale, superseded or revoked event.
TRANSITIONS: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("active", "approved"),
        ("active", "closed"),
        ("active", "stale"),
        ("active", "superseded"),
        ("active", "revoked"),
        ("stale", "superseded"),
        ("stale", "revoked"),
    }
)
# Kinds an approved or closed event may name (the trigger agrees).
APPROVABLE_KINDS: Final[frozenset[str]] = frozenset({"candidate", "values"})
CLOSABLE_KINDS: Final[frozenset[str]] = frozenset({"candidate", "values", "keep"})
CANDIDATE_LOCKS: Final[tuple[str, ...]] = (
    "filename",
    "title",
    "artist",
    "album",
    "date",
    "genre",
    "composer",
    "producer",
    "publisher",
)
VALUES_LOCKS: Final[tuple[str, ...]] = (
    "filename",
    "title",
    "artist",
    "album",
    "date",
    "genre",
    "composer",
)
VALUE_FIELDS: Final[tuple[str, ...]] = (
    "title",
    "artist",
    "album",
    "album_artist",
    "date",
    "genre",
    "composer",
    "track_number",
    "track_total",
    "disc_number",
    "disc_total",
)
# The tag fields a keep decision accepts; title, album and year decide whether it still fits.
KEPT_TAG_FIELDS: Final[tuple[str, ...]] = ("title", "artist", "album", "album_artist", "date")
# Review row reasons a decision writes when it closes research's new proposals.
KEPT_AS_REVIEWED_REASON: Final = "Kept as reviewed"
# 0.8.65: a cover decision's document keys for a cover an approval in Review saved.
APPROVED_WITH_KEY: Final = "approved_with"
EMBEDDED_BY_KEY: Final = "embedded_by"
PICTURE_KEY: Final = "picture"
APPROVED_COVER_NOTE: Final = "Chosen with the approval in Review."
# 0.8.65: a keep recorded by Review's Approve as is. Its Review row is closed as confirmed, with
# a reason that starts like a kept row's, so research leaves it alone the same way.
CONFIRMED_KEY: Final = "confirmed"
CONFIRMED_AS_IS_NOTE: Final = "Approved as it is in Review: nothing to change."
CONFIRMED_AS_IS_REASON: Final = f"{KEPT_AS_REVIEWED_REASON}: approved as it is"
# The tags an Approve as is confirms; a change of any of them makes the decision stale.
CONFIRMED_TAG_FIELDS: Final[tuple[str, ...]] = (
    "title",
    "artist",
    "album",
    "album_artist",
    "date",
    "genre",
)
DECISION_WRITTEN_REASON: Final = "A reviewer's decision is written"
# Fingerprint rows that are no audio identity (0.7.18 and 0.7.55 anchors).
_ANCHOR_ALGORITHMS: Final = frozenset({"unavailable", "manual"})
_MAXIMUM_DOCUMENT_BYTES: Final = 65_536
_PENDING_PROVIDER_STATES: Final = frozenset({"queued", "running", "partial", "failed_retryable"})

_METADATA: Final = sa.MetaData()
reviewer_decisions: Final = sa.Table(
    "reviewer_decisions",
    _METADATA,
    sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
    sa.Column("id", sa.String(36), nullable=False),
    sa.Column("inventory_record_id", sa.Integer(), nullable=False),
    sa.Column("kind", sa.String(16), nullable=False),
    sa.Column("release_id", sa.String(36)),
    sa.Column("recording_id", sa.String(36)),
    sa.Column("document", sa.Text(), nullable=False),
    sa.Column("note", sa.Text(), nullable=False),
    sa.Column("path", sa.Text(), nullable=False),
    sa.Column("source_size_bytes", sa.Integer(), nullable=False),
    sa.Column("source_modified_time_ns", sa.Integer(), nullable=False),
    sa.Column("fingerprint_algorithm", sa.String(32)),
    sa.Column("fingerprint_digest", sa.String(64)),
    sa.Column("supersedes_id", sa.String(36)),
    sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
)
reviewer_decision_events: Final = sa.Table(
    "reviewer_decision_events",
    _METADATA,
    sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
    sa.Column("decision_id", sa.String(36), nullable=False),
    sa.Column("event", sa.String(16), nullable=False),
    sa.Column("reason", sa.String(64), nullable=False),
    sa.Column("message", sa.Text(), nullable=False),
    sa.Column("details", sa.Text(), nullable=False),
    sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
)


@dataclass(frozen=True, slots=True)
class ReviewerDecisionEvent:
    sequence: int
    decision_id: str
    event: str
    reason: str
    message: str
    details: dict[str, Any]
    occurred_at: datetime

    def document(self) -> dict[str, Any]:
        return {
            "event": self.event,
            "reason": self.reason,
            "message": self.message,
            "details": self.details,
            "occurred_at": self.occurred_at.isoformat(),
        }


@dataclass(frozen=True, slots=True)
class ReviewerDecision:
    """One immutable reviewer decision and its events, oldest first."""

    sequence: int
    id: str
    inventory_record_id: int
    kind: str
    release_id: str | None
    recording_id: str | None
    document: dict[str, Any]
    note: str
    path: str
    source_size_bytes: int
    source_modified_time_ns: int
    fingerprint_algorithm: str | None
    fingerprint_digest: str | None
    supersedes_id: str | None
    decided_at: datetime
    events: tuple[ReviewerDecisionEvent, ...] = ()

    @property
    def status(self) -> DecisionStatus:
        kinds = {event.event for event in self.events}
        if "revoked" in kinds:
            return "revoked"
        if "superseded" in kinds:
            return "superseded"
        if "stale" in kinds:
            return "stale"
        return "active"

    @property
    def intent(self) -> bool:
        return self.kind in INTENT_KINDS

    @property
    def stale_event(self) -> ReviewerDecisionEvent | None:
        return next((event for event in self.events if event.event == "stale"), None)

    @property
    def approvals(self) -> tuple[ReviewerDecisionEvent, ...]:
        return tuple(event for event in self.events if event.event == "approved")

    @property
    def locks(self) -> tuple[str, ...]:
        return tuple(str(item) for item in self.document.get("locks") or ())

    def document_view(self) -> dict[str, Any]:
        """The decision as automation reports it (its events included)."""

        view: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "status": self.status,
            "inventory_record_id": self.inventory_record_id,
            "decided_path": self.path,
            "note": self.note,
            "decided_at": self.decided_at.isoformat(),
            "release_id": self.release_id,
            "recording_id": self.recording_id,
            "supersedes_id": self.supersedes_id,
        }
        # 0.7.85: "evidence" is the research candidate a values decision took its values from.
        # 0.7.92: "cover_reference" is the fingerprint of a cover decision's pinned picture.
        # 0.8.65: a cover an approval saved says which proposal chose it, what the reviewer
        # saw and, once embedded, which write; a keep says when it confirmed the tags as is.
        for key in (
            "locks",
            "values",
            "evidence",
            "cover",
            "cover_reference",
            "kept",
            APPROVED_WITH_KEY,
            EMBEDDED_BY_KEY,
            PICTURE_KEY,
            CONFIRMED_KEY,
        ):
            if key in self.document:
                view[key] = self.document[key]
        stale = self.stale_event
        view["stale_reason"] = None if stale is None else stale.reason
        view["stale_message"] = None if stale is None else stale.message
        view["events"] = [event.document() for event in self.events]
        return view


@dataclass(frozen=True, slots=True)
class DecisionFit:
    """Whether an active decision still fits the track (computed now; nothing recorded)."""

    state: FitState
    reason: str | None = None
    message: str = ""
    # candidate: the current research candidate of the decided release.
    candidate_id: str | None = None
    # candidate/values: the decision is the track's current manual Review approval.
    approved: bool = False

    def document(self) -> dict[str, Any]:
        return {
            "fit": self.state,
            "fit_reason": self.reason,
            "fit_message": self.message or None,
            "current_candidate_id": self.candidate_id,
            "approved_now": self.approved,
        }


@dataclass(frozen=True, slots=True)
class TrackDecisions:
    """The decisions that govern one track now."""

    inventory_record_id: int
    # The newest intent decision when it is active or stale (a stale one holds the track).
    intent: ReviewerDecision | None = None
    rejects: tuple[ReviewerDecision, ...] = ()
    cover: ReviewerDecision | None = None
    all: tuple[ReviewerDecision, ...] = field(default_factory=tuple)

    @property
    def rejected_release_ids(self) -> frozenset[str]:
        return frozenset(item.release_id for item in self.rejects if item.release_id)


def normalized_musicbrainz_id(value: object, name: str) -> str:
    """A canonical (lower-case, hyphenated) MusicBrainz UUID, else ``ValueError``."""

    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a MusicBrainz id (a UUID).")
    try:
        parsed = uuid.UUID(value.strip())
    except ValueError:
        raise ValueError(f"{name} must be a MusicBrainz id (a UUID).") from None
    return str(parsed)


def _musicbrainz_or_none(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return str(uuid.UUID(value)) if len(value) == 36 else None
    except ValueError:
        return None


def _decision_event_status() -> ColumnElement[str]:
    """SQL: the status of the ``reviewer_decisions`` row in scope (see ``ReviewerDecision``)."""

    events = reviewer_decision_events.alias("status_events")

    def has(event: str) -> ColumnElement[bool]:
        return exists(
            select(events.c.sequence).where(
                events.c.decision_id == reviewer_decisions.c.id, events.c.event == event
            )
        )

    return case(
        (has("revoked"), "revoked"),
        (has("superseded"), "superseded"),
        (has("stale"), "stale"),
        else_="active",
    )


def active_reject_exists(inventory_record_id: Any, release_id: Any) -> ColumnElement[bool]:
    """SQL: an active ``reject`` decision of this record names this release."""

    decision = reviewer_decisions.alias("reject_decision")
    event = reviewer_decision_events.alias("reject_event")
    return exists(
        select(decision.c.sequence).where(
            decision.c.inventory_record_id == inventory_record_id,
            decision.c.kind == "reject",
            decision.c.release_id == func.lower(release_id),
            ~exists(
                select(event.c.sequence).where(
                    event.c.decision_id == decision.c.id,
                    event.c.event.in_(("stale", "superseded", "revoked")),
                )
            ),
        )
    )


def active_intent_exists(inventory_record_id: Any) -> ColumnElement[bool]:
    """SQL: an intent decision of this record is active (not stale, superseded or revoked)."""

    decision = reviewer_decisions.alias("intent_decision")
    event = reviewer_decision_events.alias("intent_event")
    return exists(
        select(decision.c.sequence).where(
            decision.c.inventory_record_id == inventory_record_id,
            decision.c.kind.in_(tuple(INTENT_KINDS)),
            ~exists(
                select(event.c.sequence).where(
                    event.c.decision_id == decision.c.id,
                    event.c.event.in_(("stale", "superseded", "revoked")),
                )
            ),
        )
    )


class ReviewerDecisionRepository:
    """Record, read, evaluate and retire reviewer decisions inside one session."""

    def __init__(self, session: Session) -> None:
        self._session = session

    # -- reading ----------------------------------------------------------------------------

    def get(self, decision_id: str) -> ReviewerDecision | None:
        row = self._session.execute(
            select(reviewer_decisions).where(reviewer_decisions.c.id == decision_id)
        ).first()
        if row is None:
            return None
        return self._with_events([_decision(row)])[0]

    def for_inventory(self, inventory_record_id: int) -> list[ReviewerDecision]:
        """Every decision of one record, oldest first."""

        return self.for_inventories((inventory_record_id,)).get(inventory_record_id, [])

    def for_inventories(
        self, inventory_record_ids: Iterable[int]
    ) -> dict[int, list[ReviewerDecision]]:
        ids = sorted({int(value) for value in inventory_record_ids})
        found: dict[int, list[ReviewerDecision]] = {}
        for start in range(0, len(ids), 500):
            rows = self._session.execute(
                select(reviewer_decisions)
                .where(reviewer_decisions.c.inventory_record_id.in_(ids[start : start + 500]))
                .order_by(reviewer_decisions.c.sequence)
            ).all()
            for decision in self._with_events([_decision(row) for row in rows]):
                found.setdefault(decision.inventory_record_id, []).append(decision)
        return found

    def track(self, inventory_record_id: int) -> TrackDecisions:
        return track_decisions(inventory_record_id, self.for_inventory(inventory_record_id))

    def tracks(self, inventory_record_ids: Iterable[int]) -> dict[int, TrackDecisions]:
        found = self.for_inventories(inventory_record_ids)
        return {
            record_id: track_decisions(record_id, decisions)
            for record_id, decisions in found.items()
        }

    def page(
        self,
        *,
        inventory_record_ids: Sequence[int] | None = None,
        kinds: Sequence[str] | None = None,
        statuses: Sequence[str] | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[ReviewerDecision], int]:
        """A newest-first page of decisions and the number that match the filters."""

        if isinstance(limit, bool) or not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000.")
        if isinstance(offset, bool) or offset < 0:
            raise ValueError("offset must be zero or more.")
        status = _decision_event_status()
        conditions: list[ColumnElement[bool]] = []
        if inventory_record_ids is not None:
            conditions.append(
                reviewer_decisions.c.inventory_record_id.in_(sorted(set(inventory_record_ids)))
            )
        if kinds:
            unknown = sorted(set(kinds) - set(KINDS))
            if unknown:
                raise ValueError(f"Unknown decision kind(s): {', '.join(unknown)}.")
            conditions.append(reviewer_decisions.c.kind.in_(tuple(kinds)))
        if statuses:
            unknown = sorted(set(statuses) - set(STATUSES))
            if unknown:
                raise ValueError(f"Unknown decision status(es): {', '.join(unknown)}.")
            conditions.append(status.in_(tuple(statuses)))
        where = and_(*conditions) if conditions else sa.true()
        total = int(
            self._session.scalar(select(func.count()).select_from(reviewer_decisions).where(where))
            or 0
        )
        rows = self._session.execute(
            select(reviewer_decisions)
            .where(where)
            .order_by(reviewer_decisions.c.sequence.desc())
            .limit(limit)
            .offset(offset)
        ).all()
        return self._with_events([_decision(row) for row in rows]), total

    def inventory_ids_with_open_decisions(self, *, limit: int) -> list[int]:
        """Records with an active or stale intent or cover decision, newest decision first."""

        status = _decision_event_status()
        rows = self._session.execute(
            select(
                reviewer_decisions.c.inventory_record_id,
                func.max(reviewer_decisions.c.sequence).label("latest"),
            )
            .where(
                reviewer_decisions.c.kind.in_((*sorted(INTENT_KINDS), "cover")),
                status.in_(("active", "stale")),
            )
            .group_by(reviewer_decisions.c.inventory_record_id)
            .order_by(sa.desc("latest"))
            .limit(limit)
        ).all()
        return [int(row[0]) for row in rows]

    def _with_events(self, decisions: list[ReviewerDecision]) -> list[ReviewerDecision]:
        if not decisions:
            return decisions
        ids = [decision.id for decision in decisions]
        by_decision: dict[str, list[ReviewerDecisionEvent]] = {}
        for start in range(0, len(ids), 500):
            rows = self._session.execute(
                select(reviewer_decision_events)
                .where(reviewer_decision_events.c.decision_id.in_(ids[start : start + 500]))
                .order_by(reviewer_decision_events.c.sequence)
            ).all()
            for row in rows:
                by_decision.setdefault(str(row.decision_id), []).append(_event(row))
        return [
            _replace_events(decision, tuple(by_decision.get(decision.id, ())))
            for decision in decisions
        ]

    # -- recording --------------------------------------------------------------------------

    def record(
        self,
        inventory: InventoryRecordModel,
        *,
        kind: str,
        note: str,
        document: Mapping[str, Any] | None = None,
        release_id: str | None = None,
        recording_id: str | None = None,
    ) -> ReviewerDecision:
        """Record one decision and retire the ones it replaces (same session, atomic)."""

        if kind not in KINDS:
            raise ValueError(f"kind must be one of: {', '.join(KINDS)}.")
        clean_note = " ".join(str(note or "").split())
        if not clean_note:
            raise ValueError("A note saying why the decision is right is required.")
        if len(clean_note) > 500:
            raise ValueError("The note must be at most 500 characters.")
        release = (
            None if release_id is None else normalized_musicbrainz_id(release_id, "release_id")
        )
        recording = (
            None
            if recording_id is None
            else normalized_musicbrainz_id(recording_id, "recording_id")
        )
        if kind in {"candidate", "reject"} and release is None:
            raise ValueError(f"A {kind} decision names its MusicBrainz release_id.")
        if kind not in {"candidate", "reject", "values"} and release is not None:
            raise ValueError(f"A {kind} decision takes no release_id.")
        if kind not in {"candidate", "values"} and recording is not None:
            raise ValueError(f"A {kind} decision takes no recording_id.")
        content = dict(document or {})
        encoded = json.dumps(content, ensure_ascii=False, sort_keys=True)
        if len(encoded.encode("utf-8")) > _MAXIMUM_DOCUMENT_BYTES:
            raise ValueError("The decision document is larger than 64 KB.")
        if inventory.status == "unavailable":
            raise ValueError("The track is unavailable; rescan it before deciding.")
        algorithm, digest = self._fingerprint(inventory)
        existing = self.track(int(inventory.id))
        replaced: list[tuple[ReviewerDecision, str, str]] = []
        supersedes: str | None = None
        if kind in INTENT_KINDS:
            intent_rows = [
                item for item in existing.all if item.intent and item.status in {"active", "stale"}
            ]
            for item in intent_rows:
                replaced.append((item, "replaced", f"Replaced by a new {kind} decision."))
            if intent_rows:
                supersedes = intent_rows[-1].id
            if kind == "candidate":
                for item in existing.rejects:
                    if item.release_id == release:
                        replaced.append(
                            (item, "chosen", "The reviewer chose this release after all.")
                        )
        elif kind == "cover":
            for item in existing.all:
                if item.kind == "cover" and item.status in {"active", "stale"}:
                    replaced.append((item, "replaced", "Replaced by a new cover decision."))
                    supersedes = item.id
        elif kind == "reject":
            for item in existing.all:
                if (
                    item.kind == "reject"
                    and item.release_id == release
                    and item.status
                    in {
                        "active",
                        "stale",
                    }
                ):
                    replaced.append((item, "replaced", "The release was rejected again."))
                    supersedes = item.id
            intent = existing.intent
            if (
                intent is not None
                and intent.kind == "candidate"
                and intent.release_id == release
                and intent.status in {"active", "stale"}
            ):
                replaced.append(
                    (intent, "rejected", "The reviewer rejected the release this decision chose.")
                )
        decision_id = str(uuid.uuid4())
        now = datetime.now(UTC)
        self._session.execute(
            reviewer_decisions.insert().values(
                id=decision_id,
                inventory_record_id=int(inventory.id),
                kind=kind,
                release_id=release,
                recording_id=recording,
                document=encoded,
                note=clean_note,
                path=str(inventory.path),
                source_size_bytes=int(inventory.size_bytes),
                source_modified_time_ns=int(inventory.modified_time_ns),
                fingerprint_algorithm=algorithm,
                fingerprint_digest=digest,
                supersedes_id=supersedes,
                decided_at=now,
            )
        )
        for item, reason, message in replaced:
            self.append_event(
                item.id,
                "superseded",
                reason=reason,
                message=message,
                details={"by": decision_id},
            )
        found = self.get(decision_id)
        if found is None:
            raise AssertionError("the decision was just recorded")
        return found

    def append_event(
        self,
        decision_id: str,
        event: str,
        *,
        reason: str,
        message: str,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        """Append one event after checking :data:`TRANSITIONS` (the trigger checks it too)."""

        if event not in EVENT_TYPES:
            raise ValueError(f"Unknown decision event: {event}")
        decision = self.get(decision_id)
        if decision is None:
            raise ValueError("Unknown reviewer decision.")
        state = decision.status
        if (state, event) not in TRANSITIONS:
            raise ValueError(
                f"A {state} reviewer decision cannot be {event} "
                "(a stale decision is only revoked or superseded; a superseded or revoked one "
                "takes no more events)."
            )
        if event == "approved" and decision.kind not in APPROVABLE_KINDS:
            raise ValueError(f"A {decision.kind} decision is never approved.")
        if event == "closed" and decision.kind not in CLOSABLE_KINDS:
            raise ValueError(f"A {decision.kind} decision never closes a Review row.")
        clean_message = " ".join(message.split())[:4096] or event
        self._session.execute(
            reviewer_decision_events.insert().values(
                decision_id=decision_id,
                event=event,
                reason=reason,
                message=clean_message,
                details=json.dumps(dict(details or {}), ensure_ascii=False, sort_keys=True),
                occurred_at=datetime.now(UTC),
            )
        )

    def carry(self, *, from_record_id: int, to_record_id: int) -> int:
        """Give a record's active and stale decisions to the record that replaced it.

        A committed write's target can be a newer row than its source (``project_committed_file``
        promotes an unprocessed rescan observation and retires the source row); the decisions
        follow the file. Each is recorded again for the new record and the old one is
        superseded (reason ``moved``). Returns how many moved.
        """

        if from_record_id == to_record_id:
            return 0
        target = self._session.get(InventoryRecordModel, to_record_id)
        if target is None:
            return 0
        moved = 0
        for item in self.for_inventory(from_record_id):
            if item.status not in {"active", "stale"}:
                continue
            new_id = str(uuid.uuid4())
            self._session.execute(
                reviewer_decisions.insert().values(
                    id=new_id,
                    inventory_record_id=to_record_id,
                    kind=item.kind,
                    release_id=item.release_id,
                    recording_id=item.recording_id,
                    document=json.dumps(item.document, ensure_ascii=False, sort_keys=True),
                    note=item.note,
                    path=item.path,
                    source_size_bytes=item.source_size_bytes,
                    source_modified_time_ns=item.source_modified_time_ns,
                    fingerprint_algorithm=item.fingerprint_algorithm,
                    fingerprint_digest=item.fingerprint_digest,
                    supersedes_id=item.id,
                    decided_at=item.decided_at,
                )
            )
            for event in item.events:
                if event.event in {"approved", "closed", "stale"}:
                    self._session.execute(
                        reviewer_decision_events.insert().values(
                            decision_id=new_id,
                            event=event.event,
                            reason=event.reason,
                            message=event.message,
                            details=json.dumps(event.details, ensure_ascii=False, sort_keys=True),
                            occurred_at=event.occurred_at,
                        )
                    )
            self.append_event(
                item.id,
                "superseded",
                reason="moved",
                message="The file's inventory record was replaced; the decision moved with it.",
                details={"by": new_id, "inventory_record_id": to_record_id},
            )
            moved += 1
        return moved

    def supersede_for_review_decision(
        self,
        inventory_record_id: int,
        *,
        kind: Literal["approved", "values", "kept"],
        candidate: IdentificationCandidateModel | None,
        reviewer_decision_id: str | None,
    ) -> list[str]:
        """Retire the decisions a person's own Review decision overrides (0.7.70).

        A manual approval (``review.approve``, Approve All, the desktop) of a candidate retires an
        intent decision that says otherwise (keep, hold, another release, other values) and a
        rejection of that candidate's release; a manual keep-unresolved retires a values or
        candidate decision. The Review decision that materializes a reviewer decision
        (``reviewer_decision_id``) retires nothing. Returns the retired decision ids.
        """

        if reviewer_decision_id is not None:
            return []
        track = self.track(inventory_record_id)
        retired: list[str] = []
        release = None if candidate is None else _musicbrainz_or_none(candidate.provider_release_id)
        intent = track.intent
        if intent is not None and intent.status in {"active", "stale"}:
            # A stale decision is retired by any Review decision: the reviewer looked again.
            agrees = False
            if intent.status == "stale" or kind == "values":
                agrees = False
            elif kind == "kept":
                agrees = intent.kind in {"keep", "hold"}
            elif intent.kind == "candidate":
                agrees = release is not None and release == intent.release_id
            elif intent.kind == "values" and candidate is not None:
                agrees = any(
                    event.details.get("candidate_id") == candidate.id for event in intent.approvals
                )
            if not agrees:
                self.append_event(
                    intent.id,
                    "superseded",
                    reason="review_decision",
                    message={
                        "approved": "A reviewer approved another proposal in Review.",
                        "values": "A reviewer approved other values in Review.",
                        "kept": "A reviewer kept the track unresolved in Review.",
                    }[kind],
                    details={"candidate_id": None if candidate is None else candidate.id},
                )
                retired.append(intent.id)
        if kind in {"approved", "values"} and release is not None:
            for item in track.rejects:
                if item.release_id == release:
                    self.append_event(
                        item.id,
                        "superseded",
                        reason="approved_in_review",
                        message="A reviewer approved a candidate of this release in Review.",
                        details={"candidate_id": None if candidate is None else candidate.id},
                    )
                    retired.append(item.id)
        return retired

    # -- evaluation -------------------------------------------------------------------------

    def evaluate(self, decision: ReviewerDecision, inventory: InventoryRecordModel) -> DecisionFit:
        """Whether ``decision`` still fits ``inventory`` now (see the module documentation)."""

        if decision.status in {"superseded", "revoked"}:
            return DecisionFit("inactive", decision.status, f"The decision was {decision.status}.")
        stale = decision.stale_event
        if stale is not None:
            return DecisionFit("stale", stale.reason, stale.message)
        audio = self._audio_change(decision, inventory)
        if audio is not None:
            return DecisionFit("stale", "audio_changed", audio)
        if decision.kind == "keep":
            kept = cast(Mapping[str, Any], decision.document.get("kept") or {})
            differs = (
                _differing_confirmed_fields(inventory, kept)
                if decision.document.get(CONFIRMED_KEY) is True
                else _differing_fields(inventory, kept)
            )
            if differs:
                return DecisionFit(
                    "stale",
                    "tags_changed",
                    "The file's " + ", ".join(differs) + " changed since the reviewer kept its "
                    "tags.",
                )
            return DecisionFit("fits", message="The file carries the tags the reviewer kept.")
        if decision.kind not in APPROVABLE_KINDS:
            return DecisionFit("fits")
        written = self.written_approval(decision)
        if written is not None:
            values = cast(Mapping[str, Any], written.details.get("values") or {})
            differs = _differing_fields(inventory, values)
            if differs:
                return DecisionFit(
                    "stale",
                    "written_values_changed",
                    "The file no longer carries the values the decision wrote ("
                    + ", ".join(differs)
                    + " differ): an Undo or a later write changed them.",
                )
            return DecisionFit("written", message="The file carries the decision's values.")
        approved_now = self._approved_now(decision, inventory)
        if decision.kind == "values":
            return DecisionFit("fits", approved=approved_now)
        run = (
            None
            if inventory.current_identification_run_id is None
            else self._session.get(IdentificationRunModel, inventory.current_identification_run_id)
        )
        if run is None or run.status != "completed":
            return DecisionFit(
                "pending",
                "research_pending",
                "The track's research has not finished; the release is chosen once it has.",
            )
        candidate = self.release_candidate(decision, inventory)
        if candidate is not None:
            return DecisionFit("fits", candidate_id=candidate.id, approved=approved_now)
        if str(inventory.provider_lookup_state) in _PENDING_PROVIDER_STATES:
            return DecisionFit(
                "pending",
                "provider_retry_pending",
                "Research is incomplete (a provider retry is pending); the release is not among "
                "its candidates yet.",
            )
        return DecisionFit(
            "stale",
            "release_not_in_evidence",
            f"Research no longer offers a candidate of MusicBrainz release {decision.release_id}.",
        )

    def release_candidate(
        self, decision: ReviewerDecision, inventory: InventoryRecordModel
    ) -> IdentificationCandidateModel | None:
        """The current run's best candidate of the decided release (and recording, if named)."""

        if decision.release_id is None or inventory.current_identification_run_id is None:
            return None
        models = self._session.scalars(
            select(IdentificationCandidateModel)
            .where(
                IdentificationCandidateModel.inventory_record_id == inventory.id,
                IdentificationCandidateModel.identification_run_id
                == inventory.current_identification_run_id,
                func.lower(IdentificationCandidateModel.provider_release_id) == decision.release_id,
                IdentificationCandidateModel.status != "applied",
            )
            .order_by(
                case((IdentificationCandidateModel.status == "selected", 0), else_=1),
                IdentificationCandidateModel.rank,
                IdentificationCandidateModel.id,
            )
        ).all()
        if decision.recording_id is not None:
            models = [
                model
                for model in models
                if (model.provider_recording_id or "").lower() == decision.recording_id
            ]
        return models[0] if models else None

    def written_approval(self, decision: ReviewerDecision) -> ReviewerDecisionEvent | None:
        """The newest approval of ``decision`` whose candidate a write consumed (applied)."""

        for event in reversed(decision.approvals):
            candidate_id = event.details.get("candidate_id")
            if not isinstance(candidate_id, str):
                continue
            candidate = self._session.get(IdentificationCandidateModel, candidate_id)
            if candidate is not None and candidate.status == "applied":
                return event
        return None

    def _approved_now(self, decision: ReviewerDecision, inventory: InventoryRecordModel) -> bool:
        if inventory.review_state != "approved" or not decision.approvals:
            return False
        candidate_id = decision.approvals[-1].details.get("candidate_id")
        if not isinstance(candidate_id, str):
            return False
        candidate = self._session.get(IdentificationCandidateModel, candidate_id)
        return bool(
            candidate is not None
            and candidate.inventory_record_id == inventory.id
            and candidate.status == "selected"
            and candidate.identification_run_id == inventory.current_identification_run_id
        )

    def _fingerprint(self, inventory: InventoryRecordModel) -> tuple[str | None, str | None]:
        if inventory.current_fingerprint_id is None:
            return None, None
        row = self._session.get(FingerprintModel, inventory.current_fingerprint_id)
        if row is None or row.algorithm in _ANCHOR_ALGORITHMS:
            return None, None
        return f"{row.algorithm}:{row.algorithm_version}"[:32], row.fingerprint_digest

    def _audio_change(
        self, decision: ReviewerDecision, inventory: InventoryRecordModel
    ) -> str | None:
        if decision.fingerprint_digest is None:
            return None
        algorithm, digest = self._fingerprint(inventory)
        if digest is None or algorithm != decision.fingerprint_algorithm:
            return None
        if digest == decision.fingerprint_digest:
            return None
        return (
            "The file's audio fingerprint differs from the one it had when the reviewer decided: "
            "it is another recording or another file now."
        )

    # -- research closing -------------------------------------------------------------------

    def after_research(
        self,
        inventory: InventoryRecordModel,
        candidates: Sequence[IdentificationCandidateModel],
        *,
        identification_run_id: str,
    ) -> str | None:
        """Apply the track's decision to research's new Review row (0.7.70).

        Called by ``replace_candidates`` for a completed run. An active keep whose tags still
        fit, and a written candidate or values decision the file still carries, close the new
        proposals (they are not re-proposed); a decision that no longer fits is recorded stale.
        Returns ``"kept"``, ``"written"``, ``"stale"`` or ``None``.
        """

        track = self.track(int(inventory.id))
        intent = track.intent
        if intent is None or intent.status != "active":
            return None
        fit = self.evaluate(intent, inventory)
        if fit.state == "stale" and fit.reason in {
            "audio_changed",
            "tags_changed",
            "written_values_changed",
        }:
            self.append_event(intent.id, "stale", reason=str(fit.reason), message=fit.message)
            return "stale"
        if inventory.review_state != "required":
            return None
        if intent.kind == "keep" and fit.state == "fits":
            if intent.document.get(CONFIRMED_KEY) is True:
                # 0.8.65: Approve as is. The track stays identified and up to date.
                close_as_confirmed(inventory, candidates, intent)
            else:
                close_as_kept(inventory, candidates, intent)
            self.append_event(
                intent.id,
                "closed",
                reason="kept",
                message="Research's new proposals were closed: the reviewer kept the tags.",
                details={"identification_run_id": identification_run_id},
            )
            return "kept"
        if fit.state == "written":
            close_as_written(inventory, candidates, intent)
            self.append_event(
                intent.id,
                "closed",
                reason="written",
                message="Research's new proposals were closed: the decision is written.",
                details={"identification_run_id": identification_run_id},
            )
            return "written"
        return None

    # -- covers saved by an approval (0.8.65) -----------------------------------------------

    def record_approved_cover(
        self,
        inventory: InventoryRecordModel,
        *,
        candidate_id: str,
        cover: Mapping[str, Any],
        picture: Mapping[str, Any],
        apply_operation_id: str | None = None,
        backup_retained: bool | None = None,
    ) -> ReviewerDecision:
        """Save the cover chosen with the approval of ``candidate_id`` (it replaces the track's
        earlier cover decision). ``cover`` is the durable form every cover decision has;
        ``picture`` says what the reviewer saw (size, dimensions, source)."""

        if not isinstance(candidate_id, str) or not candidate_id.strip():
            raise ValueError("A saved cover names the approved proposal.")
        if not isinstance(cover.get("sha256"), str):
            raise ValueError("A saved cover names its picture by SHA-256.")
        approved_with: dict[str, Any] = {"candidate_id": candidate_id}
        if apply_operation_id is not None:
            approved_with["apply_operation_id"] = apply_operation_id
            if backup_retained is not None:
                approved_with["backup_retained"] = backup_retained
        return self.record(
            inventory,
            kind="cover",
            note=APPROVED_COVER_NOTE,
            document={
                "cover": dict(cover),
                APPROVED_WITH_KEY: approved_with,
                PICTURE_KEY: dict(picture),
            },
        )

    def approved_cover(
        self, inventory_record_id: int, *, candidate_id: str | None = None
    ) -> ReviewerDecision | None:
        """The cover an approval saved for the track and no write has embedded yet
        (``candidate_id``: only the one saved with that proposal's approval)."""

        cover = self.track(inventory_record_id).cover
        saved_with = None if cover is None else approved_cover_candidate(cover)
        if cover is None or saved_with is None:
            return None
        if candidate_id is not None and saved_with != candidate_id:
            return None
        return cover

    def approved_cover_candidates(
        self, inventory_record_ids: Iterable[int] | None = None
    ) -> dict[int, str]:
        """By record: the candidate whose approval saved a cover that still waits for Apply.

        The Review queue reads the requested records in one statement. None reads every record
        for the startup check for saved covers that have not yet been embedded.
        """
        event = reviewer_decision_events.alias("cover_event")
        source: sa.sql.FromClause = reviewer_decisions
        if inventory_record_ids is not None:
            ids = sorted({int(value) for value in inventory_record_ids})
            if not ids:
                return {}
            source = (
                sa.text("""
                    SELECT decision.id, decision.inventory_record_id, decision.sequence,
                           decision.document, decision.kind
                    FROM json_each(:ids) AS wanted
                    CROSS JOIN reviewer_decisions AS decision
                      INDEXED BY ix_reviewer_decision_inventory
                      ON decision.inventory_record_id = wanted.value
                    """)
                .bindparams(ids=json.dumps(ids))
                .columns(
                    reviewer_decisions.c.id,
                    reviewer_decisions.c.inventory_record_id,
                    reviewer_decisions.c.sequence,
                    reviewer_decisions.c.document,
                    reviewer_decisions.c.kind,
                )
                .subquery()
            )
        statement = select(
            source.c.inventory_record_id,
            source.c.sequence,
            source.c.document,
        ).where(
            source.c.kind == "cover",
            source.c.document.contains(f'"{APPROVED_WITH_KEY}"'),
            ~exists(
                select(event.c.sequence).where(
                    event.c.decision_id == source.c.id,
                    event.c.event.in_(("stale", "superseded", "revoked")),
                )
            ),
        )
        found: dict[int, tuple[int, str]] = {}
        for record_id, sequence, document in self._session.execute(statement):
            candidate = _document_approved_with(document)
            previous = found.get(int(record_id))
            if candidate is not None and (previous is None or previous[0] < int(sequence)):
                found[int(record_id)] = (int(sequence), candidate)
        return {record_id: candidate for record_id, (_sequence, candidate) in found.items()}

    def confirmed_cover_paths(self) -> tuple[Path, ...]:
        """Find active cover decisions tied to a specific desktop Apply, by current track path."""
        event = reviewer_decision_events.alias("cover_event")
        inventory = InventoryRecordModel.__table__
        rows = self._session.scalars(
            select(inventory.c.path)
            .select_from(
                reviewer_decisions.outerjoin(
                    inventory, inventory.c.id == reviewer_decisions.c.inventory_record_id
                )
            )
            .where(
                reviewer_decisions.c.kind == "cover",
                func.json_type(
                    reviewer_decisions.c.document, f"$.{APPROVED_WITH_KEY}.apply_operation_id"
                )
                == "text",
                ~exists(
                    select(event.c.sequence).where(
                        event.c.decision_id == reviewer_decisions.c.id,
                        event.c.event.in_(("stale", "superseded", "revoked")),
                    )
                ),
            )
        )
        return tuple(Path(path) for path in rows if path is not None)

    def withdraw_approved_cover(
        self,
        inventory_record_id: int,
        *,
        message: str = "The approval that chose this cover was undone.",
    ) -> str | None:
        """Revoke the cover an approval saved and no write embedded (the approval was undone or
        replaced by a decision without it). Returns the revoked decision's id, else None."""

        cover = self.approved_cover(inventory_record_id)
        if cover is None:
            return None
        self.append_event(cover.id, "revoked", reason="approval_withdrawn", message=message)
        return cover.id

    def settle_approved_cover(
        self,
        inventory: InventoryRecordModel,
        decision: ReviewerDecision,
        *,
        operation_id: str,
        apply_operation_id: str | None = None,
    ) -> ReviewerDecision:
        """A write embedded the saved cover: it stays the track's reviewed cover and no longer
        waits for Apply (a new decision, naming the write, replaces it). ``apply_operation_id``
        (0.8.65 verification): the Apply whose saved cover the write was."""

        saved_with = approved_cover_candidate(decision)
        document = {
            key: value for key, value in decision.document.items() if key != APPROVED_WITH_KEY
        }
        embedded: dict[str, Any] = {"operation_id": operation_id, "candidate_id": saved_with}
        if apply_operation_id is not None:
            embedded["apply_operation_id"] = apply_operation_id
        document[EMBEDDED_BY_KEY] = embedded
        return self.record(inventory, kind="cover", note=decision.note, document=document)

    def closes_research(self, inventory: InventoryRecordModel) -> bool:
        """Whether the record's Review row was closed by a decision that still fits."""

        reason = inventory.unresolved_reason or ""
        if not reason.startswith((KEPT_AS_REVIEWED_REASON, DECISION_WRITTEN_REASON)):
            return False
        intent = self.track(int(inventory.id)).intent
        if intent is None or intent.status != "active":
            return False
        return self.evaluate(intent, inventory).state in {"fits", "written"}


def track_decisions(
    inventory_record_id: int, decisions: Sequence[ReviewerDecision]
) -> TrackDecisions:
    """Fold a record's decisions (oldest first) into the ones that govern it now."""

    intents = [item for item in decisions if item.intent]
    intent = intents[-1] if intents else None
    if intent is not None and intent.status not in {"active", "stale"}:
        intent = None
    covers = [item for item in decisions if item.kind == "cover" and item.status == "active"]
    return TrackDecisions(
        inventory_record_id=inventory_record_id,
        intent=intent,
        rejects=tuple(
            item for item in decisions if item.kind == "reject" and item.status == "active"
        ),
        cover=covers[-1] if covers else None,
        all=tuple(decisions),
    )


def approved_cover_candidate(decision: ReviewerDecision) -> str | None:
    """The candidate whose approval saved this cover decision, while it waits for Apply
    (None: another kind of decision, a cover recorded another way, or one already embedded)."""

    if decision.kind != "cover" or decision.status != "active":
        return None
    saved_with = decision.document.get(APPROVED_WITH_KEY)
    candidate = saved_with.get("candidate_id") if isinstance(saved_with, dict) else None
    return candidate if isinstance(candidate, str) and candidate else None


def _document_approved_with(document: object) -> str | None:
    try:
        parsed = json.loads(str(document))
    except ValueError:
        return None
    saved_with = parsed.get(APPROVED_WITH_KEY) if isinstance(parsed, dict) else None
    candidate = saved_with.get("candidate_id") if isinstance(saved_with, dict) else None
    return candidate if isinstance(candidate, str) and candidate else None


def kept_tags(inventory: InventoryRecordModel) -> dict[str, str | None]:
    """The tags a keep decision accepts, as the inventory read them."""

    return {name: getattr(inventory, name) for name in KEPT_TAG_FIELDS}


def _differing_fields(inventory: InventoryRecordModel, values: Mapping[str, Any]) -> list[str]:
    """Which of title, album and year differ from ``values`` (folded; absent values skipped)."""

    differs: list[str] = []
    title = values.get("title")
    if isinstance(title, str) and title and metadata_values_differ(inventory.title, title):
        differs.append("title")
    album = values.get("album")
    if isinstance(album, str) and album and metadata_values_differ(inventory.album, album):
        differs.append("album")
    date = values.get("date")
    if isinstance(date, str) and len(date) >= 4 and (inventory.date or "")[:4] != date[:4]:
        differs.append("year")
    return differs


def confirmed_tags(inventory: InventoryRecordModel) -> dict[str, str | None]:
    """The tags an Approve as is confirms, as the inventory read them (0.8.65)."""

    return {name: getattr(inventory, name) for name in CONFIRMED_TAG_FIELDS}


def _differing_confirmed_fields(
    inventory: InventoryRecordModel, values: Mapping[str, Any]
) -> list[str]:
    """Which confirmed tags differ from ``values`` now (0.8.65): every tag the reviewer confirmed
    counts, a removed one too; the date by its year, as a keep's."""

    differs: list[str] = []
    for name in CONFIRMED_TAG_FIELDS:
        if name not in values:
            continue
        confirmed = values.get(name)
        current = getattr(inventory, name)
        if name == "date":
            if str(confirmed or "")[:4] != str(current or "")[:4]:
                differs.append("year")
        elif metadata_values_differ(
            current if isinstance(current, str) else None,
            confirmed if isinstance(confirmed, str) else None,
        ):
            differs.append(name.replace("_", " "))
    return differs


def _close(
    inventory: InventoryRecordModel,
    candidates: Iterable[IdentificationCandidateModel],
    *,
    review_state: str,
    identification_state: str,
    reason: str,
) -> None:
    for candidate in candidates:
        if candidate.status in {"proposed", "selected"}:
            candidate.status = "rejected"
    inventory.review_state = review_state
    inventory.identification_state = identification_state
    inventory.unresolved_reason = reason[:500]


def close_as_kept(
    inventory: InventoryRecordModel,
    candidates: Iterable[IdentificationCandidateModel],
    decision: ReviewerDecision,
) -> None:
    """Close the Review row as Review's keep-unresolved does (state ``rejected``)."""

    _close(
        inventory,
        candidates,
        review_state="rejected",
        identification_state="unresolved",
        reason=f"{KEPT_AS_REVIEWED_REASON} (reviewer decision {decision.id[:8]}): {decision.note}",
    )
    inventory.confidence_score = None
    inventory.recording_confidence_band = "unmatched"
    inventory.release_confidence_score = None
    inventory.release_confidence_band = "unmatched"
    inventory.identified_at = None


def close_as_confirmed(
    inventory: InventoryRecordModel,
    candidates: Iterable[IdentificationCandidateModel],
    decision: ReviewerDecision,
) -> None:
    """Close the Review row as research that matches the tags does (0.8.65, Approve as is): the
    track stays identified with its confidence, and nothing waits for a decision or a write.
    Research's open proposals of the run are closed; a candidate the approval selected stays
    selected, as the History approval names it."""

    for candidate in candidates:
        if candidate.status == "proposed":
            candidate.status = "rejected"
    inventory.review_state = "not_ready"
    inventory.identification_state = "identified"
    inventory.unresolved_reason = (
        f"{CONFIRMED_AS_IS_REASON} (reviewer decision {decision.id[:8]}): {decision.note}"
    )[:500]


def close_as_written(
    inventory: InventoryRecordModel,
    candidates: Iterable[IdentificationCandidateModel],
    decision: ReviewerDecision,
) -> None:
    """Close the Review row as research that matches the tags does (state ``not_ready``)."""

    _close(
        inventory,
        candidates,
        review_state="not_ready",
        identification_state="identified",
        reason=(
            f"{DECISION_WRITTEN_REASON} (reviewer decision {decision.id[:8]}, {decision.kind}); "
            f"newer research is left closed. {decision.note}"
        ),
    )


def _decision(row: Any) -> ReviewerDecision:
    try:
        document = json.loads(str(row.document))
    except ValueError:
        document = {}
    return ReviewerDecision(
        sequence=int(row.sequence),
        id=str(row.id),
        inventory_record_id=int(row.inventory_record_id),
        kind=str(row.kind),
        release_id=row.release_id,
        recording_id=row.recording_id,
        document=document if isinstance(document, dict) else {},
        note=str(row.note),
        path=str(row.path),
        source_size_bytes=int(row.source_size_bytes),
        source_modified_time_ns=int(row.source_modified_time_ns),
        fingerprint_algorithm=row.fingerprint_algorithm,
        fingerprint_digest=row.fingerprint_digest,
        supersedes_id=row.supersedes_id,
        decided_at=_as_utc(row.decided_at),
    )


def _event(row: Any) -> ReviewerDecisionEvent:
    try:
        details = json.loads(str(row.details))
    except ValueError:
        details = {}
    return ReviewerDecisionEvent(
        sequence=int(row.sequence),
        decision_id=str(row.decision_id),
        event=str(row.event),
        reason=str(row.reason),
        message=str(row.message),
        details=details if isinstance(details, dict) else {},
        occurred_at=_as_utc(row.occurred_at),
    )


def _replace_events(
    decision: ReviewerDecision, events: tuple[ReviewerDecisionEvent, ...]
) -> ReviewerDecision:
    return replace(decision, events=events)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def decision_path_view(
    decision: ReviewerDecision, current_path: str | Path | None
) -> dict[str, Any]:
    """``document_view`` with the record's current path."""

    view = decision.document_view()
    view["path"] = None if current_path is None else str(current_path)
    return view


__all__ = [
    "APPROVABLE_KINDS",
    "APPROVED_COVER_NOTE",
    "APPROVED_WITH_KEY",
    "CANDIDATE_LOCKS",
    "CLOSABLE_KINDS",
    "CONFIRMED_AS_IS_NOTE",
    "CONFIRMED_AS_IS_REASON",
    "CONFIRMED_KEY",
    "CONFIRMED_TAG_FIELDS",
    "DECISION_WRITTEN_REASON",
    "EMBEDDED_BY_KEY",
    "EVENT_TYPES",
    "INTENT_KINDS",
    "KEPT_AS_REVIEWED_REASON",
    "KEPT_TAG_FIELDS",
    "KINDS",
    "PICTURE_KEY",
    "STATUSES",
    "TRANSITIONS",
    "VALUES_LOCKS",
    "VALUE_FIELDS",
    "DecisionFit",
    "ReviewerDecision",
    "ReviewerDecisionEvent",
    "ReviewerDecisionRepository",
    "TrackDecisions",
    "active_intent_exists",
    "active_reject_exists",
    "approved_cover_candidate",
    "close_as_confirmed",
    "close_as_kept",
    "close_as_written",
    "confirmed_tags",
    "decision_path_view",
    "kept_tags",
    "normalized_musicbrainz_id",
    "track_decisions",
]
