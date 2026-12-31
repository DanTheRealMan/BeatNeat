"""Preview and record the unchanged subset of a confirmed Approve all."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from threading import Lock
from time import monotonic, sleep
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application.decode_damage import held_keys
from beatneat.application.evidence_confidence import KNOWN_PROPOSAL_PROVIDERS
from beatneat.application.review_rows import (
    respelled_artist,
    review_item_can_approve_in_bulk,
    review_item_has_date_change,
)
from beatneat.application.review_warnings import approval_warnings
from beatneat.application.write_readiness import approvals_left_out
from beatneat.automation.writer_permit import WriterPermit
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionTarget
from beatneat.domain.artist_names import approval_artist_changed
from beatneat.domain.identification import ReviewQueueItem
from beatneat.domain.plugin_provider import is_plugin_provider

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_PREVIEW_SECONDS = 600
_PREVIEW_LIMIT = 4
_CHUNK = 500
_WRITER_GAP_SECONDS = 0.1


@dataclass(frozen=True, slots=True)
class _ApprovedSet:
    expires: float
    writer: WriterPermit
    members: dict[int, bytes]
    artists: dict[int, str]  # 0.9.10: as Review showed them


def _continue(_message: str) -> bool:
    return True


def _ignore(_message: str) -> None:
    pass


class ReviewBulkApproval:
    def __init__(self, service: AutomationService) -> None:
        self._service = service
        self._lock = Lock()
        self._previews: dict[str, _ApprovedSet] = {}

    def _eligible(
        self, session: Session, group: tuple[int, ...] | None = None
    ) -> tuple[list[ReviewQueueItem], int]:
        repository = IdentificationReviewRepository(session)
        if group is None:
            queue = repository.list_full_queue(undecided_only=True)
        else:
            # The bounded projection takes at most 256 IDs. Never rescan the entire queue
            # while holding the writer for one group.
            queue = [
                item
                for start in range(0, len(group), 256)
                for item in repository.list_queue_for_inventory(
                    group[start : start + 256], undecided_only=True
                )
            ]
        damaged = held_keys(self._service.session_factory, self._service._settings())
        changing = [item for item in queue if review_item_can_approve_in_bulk(item)]
        eligible = [
            item
            for item in changing
            if item.provider in KNOWN_PROPOSAL_PROVIDERS
            and not is_plugin_provider(item.provider)
            and not item.damaged_source
            and (not damaged or normalize_path(Path(item.path)) not in damaged)
            and item.field_policy_hold is None
        ]
        return eligible, len(changing) - len(eligible) + sum(
            bool(approval_warnings(item)) for item in queue
        )

    @staticmethod
    def _member_evidence(session: Session, items: list[ReviewQueueItem]) -> dict[int, bytes]:
        evidence = {}
        track = InventoryRecordModel
        for start in range(0, len(items), _CHUNK):
            batch = items[start : start + _CHUNK]
            identities = {
                identifier: (size, modified)
                for identifier, size, modified in session.execute(
                    select(track.id, track.size_bytes, track.modified_time_ns).where(
                        track.id.in_([item.inventory_record_id for item in batch])
                    )
                )
            }
            for item in batch:
                identifier = item.inventory_record_id
                if identifier in identities:
                    evidence[identifier] = sha256(
                        repr((item, identities[identifier])).encode("utf-8")
                    ).digest()
        return evidence

    def preview(self) -> dict[str, Any]:
        writer = WriterPermit.admit(self._service)
        if writer is None:
            raise ValueError("The inventory writer cannot preview approvals now.")
        with self._service.session_factory() as session:
            session.connection().exec_driver_sql("BEGIN")
            eligible, skipped = self._eligible(session)
            members = self._member_evidence(session, eligible)
        confirmation = uuid4().hex
        now = monotonic()
        expires = now + _PREVIEW_SECONDS
        with self._lock:
            self._previews = {
                key: preview for key, preview in self._previews.items() if preview.expires > now
            }
            if len(self._previews) >= _PREVIEW_LIMIT:
                self._previews.pop(next(iter(self._previews)))
            self._previews[confirmation] = _ApprovedSet(
                expires,
                writer,
                members,
                {item.inventory_record_id: item.proposed_artist for item in eligible},
            )
        example = respelled_artist(eligible)
        return {
            "confirmation_id": confirmation,
            "proposal_count": len(members),
            "own_edit_count": sum(bool(item.own_edits) for item in eligible),
            "skipped_count": skipped,
            "date_change_count": sum(review_item_has_date_change(item) for item in eligible),
            "respelled_artist": None if example is None else example[0],
            "respelled_artist_count": 0 if example is None else example[1],
            "expires_in_seconds": _PREVIEW_SECONDS,
        }

    def record(
        self,
        confirmation_id: str,
        *,
        progress: Callable[[str], None] = _ignore,
        begin_write: Callable[[str], bool] = _continue,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        progress("Checking the confirmed Review proposals.")
        with self._lock:
            preview = self._previews.get(confirmation_id)
        if preview is None or preview.expires <= monotonic() or not preview.writer():
            return {"status": "preview_expired"}
        if not begin_write("Recording unchanged approvals."):
            return {"status": "cancelled"}
        with self._lock:
            if self._previews.pop(confirmation_id, None) is not preview:
                return {"status": "preview_expired"}
        if preview.expires <= monotonic():
            return {"status": "preview_expired"}
        identifiers = tuple(preview.members)
        approved = 0
        changed_ids: list[int] = []
        changed_paths: dict[int, str] = {}
        left_out: list[tuple[Path, str]] = []
        stop_reason = ""
        for start in range(0, len(identifiers), _CHUNK):
            if start:
                progress(f"{approved:,} approved. Checking the next group.")
                # A waiting SQLite writer looks again at most every 100 ms. A shorter gap is
                # missed again and again, and that writer then waits for the whole set.
                sleep(_WRITER_GAP_SECONDS)
            if is_cancelled is not None and is_cancelled():
                stop_reason = "Approval stopped."
                break
            group = identifiers[start : start + _CHUNK]
            with self._service.session_factory.begin() as session:
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
                if not preview.writer.holds_in(session):
                    if not start:
                        return {"status": "preview_expired"}
                    stop_reason = "The writer changed."
                    break
                if is_cancelled is not None and is_cancelled():
                    # A stop may have arrived while another transaction held the lock.
                    stop_reason = "Approval stopped."
                    break
                confirmed, _ = self._eligible(session, group)
                fresh = self._member_evidence(session, confirmed)
                targets = tuple(
                    ReviewDecisionTarget(path=Path(item.path), candidate_id=item.top_candidate_id)
                    for item in confirmed
                    if fresh.get(item.inventory_record_id)
                    == preview.members[item.inventory_record_id]
                )
                if targets:
                    approved += IdentificationReviewRepository(session).approve_candidates(targets)
                changed = [key for key in group if fresh.get(key) != preview.members[key]]
                left_out.extend(
                    (Path(item.path), approval_artist_changed(shown, item.proposed_artist))
                    for item in confirmed
                    if (shown := preview.artists[item.inventory_record_id]) != item.proposed_artist
                )
                if changed:
                    changed_ids.extend(changed)
                    track = InventoryRecordModel
                    changed_paths.update(
                        session.execute(
                            select(track.id, track.path).where(track.id.in_(changed))
                        ).all()
                    )
        result = {
            "status": "stopped" if stop_reason else "completed",
            "approved": approved,
            "changed": len(changed_ids),
            "changed_track_ids": changed_ids,
            "changed_tracks": [
                changed_paths.get(identifier, f"Track #{identifier} has left the Library.")
                for identifier in changed_ids
            ],
            "left_out": approvals_left_out(left_out),
        }
        if stop_reason:
            result["message"] = (
                f"{stop_reason} {approved:,} approved. Open Approve all again for the rest."
            )
        return result
