"""Durable reviewer decisions on every interface (0.7.70).

``review.decisions.record`` (and ``review.keep``) stores what a reviewer decided about a track
(``db/reviewer_decision_repository``): keep, hold, values, a candidate by its MusicBrainz release
id, a rejected release, or the track's cover. The decision belongs to the track's inventory
record, which follows the file through renames, and a former path still names it
(``db/inventory_path_history``; ``library.paths.resolve``). It survives new research: a
candidate or values decision becomes the track's manual Review approval on whatever research
run is current (``review.decisions.reconcile`` or Full Auto), a keep closes the proposals new
research brings, and a decision that no longer fits is recorded stale and held for the
reviewer. No media is written here: Apply and Full Auto write an approval through their own
previews and transactions, as for any approval.

Every decision is the reviewer's own; recording one never follows an authorization path from
History, and a materialized approval is an ordinary single-use Review decision.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application.review_warnings import approval_warnings
from beatneat.automation.serialization import document
from beatneat.automation.standing_decision_contract import (
    StandingBatchPreview,
    StandingBatchRecord,
    standing_candidate_digest,
)
from beatneat.db.inventory_path_history import (
    ResolvedInventoryPath,
    former_paths,
    resolve_inventory_path,
)
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.rehearsal import active_rehearsal
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ManualReleaseContext,
    ReviewDecisionTarget,
)
from beatneat.db.reviewer_decision_repository import (
    CANDIDATE_LOCKS,
    KEPT_AS_REVIEWED_REASON,
    KINDS,
    STATUSES,
    VALUE_FIELDS,
    VALUES_LOCKS,
    DecisionFit,
    ReviewerDecision,
    ReviewerDecisionRepository,
    kept_tags,
    normalized_musicbrainz_id,
)
from beatneat.domain.field_policies import FieldPolicies
from beatneat.domain.identification import carries_exact_values
from beatneat.domain.not_in_library import not_in_library
from beatneat.domain.pipeline import RECORDING_CHECK_REASONS
from beatneat.domain.review_dates import keep_finer_date

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

# Full Auto outcomes of a governing decision (counted in the batch result).
REVIEWER_OUTCOMES: Final[tuple[str, ...]] = (
    "reviewer_kept",
    "reviewer_hold",
    "reviewer_decision_written",
    "reviewer_decision_pending",
    "reviewer_decision_stale",
)
_MAXIMUM_PATHS: Final = 1000


@dataclass(frozen=True, slots=True)
class _StandingTarget:
    inventory: InventoryRecordModel
    candidate_id: str
    release_id: str | None
    recording_id: str | None


class ReviewerDecisionOperations:
    """The decision operations behind the service, HTTP, MCP and the CLI."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    @property
    def _sessions(self) -> Any:
        return self._service.session_factory

    # -- paths ------------------------------------------------------------------------------

    def resolve_paths(self, paths: Sequence[Path]) -> dict[str, Any]:
        """Where each current or former path's file is now (``library.paths.resolve``)."""

        if not 1 <= len(paths) <= _MAXIMUM_PATHS:
            raise ValueError(f"paths must name between 1 and {_MAXIMUM_PATHS} files.")
        items: list[dict[str, Any]] = []
        with self._sessions() as session:
            for path in paths:
                resolved = resolve_inventory_path(session, _absolute(path))
                if resolved is None:
                    items.append({"requested": str(path), "found": False})
                    continue
                items.append({**resolved.document(), "found": True})
        return {
            "items": items,
            "count": len(items),
            "followed_count": sum(bool(item.get("followed")) for item in items),
            "unknown_count": sum(not item["found"] for item in items),
            "media_changed": False,
        }

    def _resolve(self, session: Any, path: Path) -> ResolvedInventoryPath:
        resolved = resolve_inventory_path(session, _absolute(path))
        if resolved is None:
            raise ValueError(not_in_library(path))
        return resolved

    # -- record -----------------------------------------------------------------------------

    def record(
        self,
        path: Path,
        *,
        kind: str,
        note: str,
        release_id: str | None = None,
        recording_id: str | None = None,
        values: Mapping[str, Any] | None = None,
        locks: Sequence[str] | None = None,
        cover: Mapping[str, Any] | None = None,
        evidence: Mapping[str, Any] | None = None,
        clear: Sequence[str] | None = None,
        individual_review: bool = True,
    ) -> dict[str, Any]:
        """Record one decision for the track ``path`` names (current or former path).

        ``clear`` (0.7.96, part B; values only): the fields the decision clears
        (date, genre, track, disc; ``reviewer_values_clear``).

        ``evidence`` (0.7.85, values only): the research candidate the values were taken from
        (:func:`candidate_values_decision`: a written twin's or a Discogs proof's own values),
        kept with the decision as its provenance.
        """

        if kind not in KINDS:
            raise ValueError(f"kind must be one of: {', '.join(KINDS)}.")
        clean_note = " ".join(note.split()) if isinstance(note, str) else ""
        if not clean_note:
            raise ValueError("A note saying why the decision is right is required.")
        if len(clean_note) > 500:
            raise ValueError("The note must be at most 500 characters.")
        if values is not None and kind != "values":
            raise ValueError("values are given with kind values only.")
        from beatneat.domain.cleared_fields import normalize_clear

        cleared = normalize_clear(clear)
        if cleared and kind != "values":
            raise ValueError("clear is given with kind values only.")
        if cleared and self._service._settings().reviewer_values_clear != "allow":
            raise ValueError("Your Clearing fields in values rows setting refuses empty values.")
        if evidence is not None and kind != "values":
            raise ValueError("evidence is given with kind values only.")
        if cover is not None and kind != "cover":
            raise ValueError("cover is given with kind cover only.")
        if locks and kind not in {"candidate", "values"}:
            raise ValueError("locks are given with kind candidate or values only.")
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
        lock_names = _locks(kind, locks)
        with self._sessions() as session:
            resolved = self._resolve(session, path)
            inventory = session.get(InventoryRecordModel, resolved.inventory_record_id)
            if inventory is None:
                raise AssertionError("the resolved inventory record is gone")
            current_path = Path(inventory.path)
            document: dict[str, Any] = {}
            if lock_names:
                document["locks"] = list(lock_names)
            if kind == "keep":
                _require_unchanged_since_scan(inventory)
                document["kept"] = kept_tags(inventory)
            elif kind == "values":
                document["values"] = self._validated_values(
                    values, lock_names, clean_note, clear=cleared
                )
                if cleared:
                    document["clear"] = list(cleared)
                if evidence is not None:
                    document["evidence"] = _validated_evidence(evidence)
            elif kind == "candidate":
                self._require_release_offered(session, inventory, release, recording)
            elif kind == "cover":
                document["cover"] = self._validated_cover(current_path, cover)
                # 0.7.92: the fingerprint of the pinned picture, when this
                # process knows the pinned bytes, so a re-encoded download is still checked.
                reference = self._cover_reference(document["cover"])
                if reference is not None:
                    document["cover_reference"] = reference
        materialized: dict[str, Any] | None = None
        notice: dict[str, Any] = {}
        with self._sessions.begin() as session:
            inventory = session.get(InventoryRecordModel, resolved.inventory_record_id)
            if inventory is None:
                raise AssertionError("the resolved inventory record is gone")
            if (
                individual_review
                and kind in {"candidate", "values"}
                and inventory.unresolved_reason in RECORDING_CHECK_REASONS
            ):
                # Bind this new standing decision to the file the person heard.
                # Replaying an older decision never settles a recording check.
                if Path(inventory.path) != current_path:
                    raise ValueError("The song moved. Review it again.")
                message = IdentificationReviewRepository(session).accept_recording(current_path)
                if message is None:
                    raise ValueError("The proposal changed. Review the song again.")
                notice = {"recording_accepted": True, "message": message}
            decision, review_effect = _persist_decision(
                session,
                inventory,
                kind=kind,
                note=clean_note,
                values=document,
                release_id=release,
                recording_id=recording,
            )
            if notice:
                # The observation, standing decision and approval must stand or fall together.
                materialized = self.reconcile_track(resolved.inventory_record_id, _session=session)
                if materialized["action"] != "approved":
                    raise ValueError(materialized.get("message") or "Review the song again.")
                materialized["approval"].update(notice)
        if kind in {"candidate", "values"} and materialized is None:
            materialized = self.reconcile_track(resolved.inventory_record_id)
        view = self.decision_document(decision.id)
        return {
            "recorded": True,
            **notice,
            "decision": view,
            "path": str(current_path),
            "requested_path": str(path),
            "path_followed": resolved.followed,
            "review_effect": review_effect,
            "materialized": materialized,
            "media_changed": False,
        }

    def preview_batch(self, request: StandingBatchPreview) -> dict[str, Any]:
        """Inspect the exact standing decision scope without recording decisions."""
        with self._sessions() as session:
            targets, preview = self._standing_batch_scope(session, request)
            scope_id, note, cover = self._standing_authorization(
                request, preview["selection_id"], Path(targets[0].inventory.path)
            )
        return {**preview, "scope_id": scope_id, "note": note, "cover": cover}

    def record_batch(
        self, request: StandingBatchRecord, *, _session: Session | None = None
    ) -> dict[str, Any]:
        """Record the reviewed standing decisions and any exact approvals together."""
        results: list[dict[str, Any]] = []
        # Album decisions can include songs without proposals. Their caller owns the
        # same immediate transaction so a changed song rolls back the whole selection.
        with self._sessions.begin() if _session is None else nullcontext(_session) as session:
            if _session is None and active_rehearsal() is None:
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            targets, preview = self._standing_batch_scope(session, request)
            scope_id, clean_note, cover = self._standing_authorization(
                request, preview["selection_id"], Path(targets[0].inventory.path)
            )
            if clean_note is None or request.scope_id != scope_id:
                raise ValueError(
                    "The selected Review proposals or decision details changed. "
                    "Preview the batch again."
                )
            reference = None if cover is None else self._cover_reference(cover)
            for target in targets:
                inventory = target.inventory
                path = Path(inventory.path)
                values: dict[str, Any] = {}
                if request.kind == "keep":
                    values["kept"] = kept_tags(inventory)
                elif cover is not None:
                    values["cover"] = cover
                    if reference is not None:
                        values["cover_reference"] = reference
                decision, effect = _persist_decision(
                    session,
                    inventory,
                    kind=request.kind,
                    note=clean_note,
                    values=values,
                    release_id=target.release_id,
                    recording_id=target.recording_id,
                    candidate_id=target.candidate_id,
                )
                materialized = None
                if request.kind == "candidate":
                    approval = self._service.approve(
                        path,
                        target.candidate_id,
                        reviewer_decision_id=decision.id,
                        _session=session,
                    )
                    materialized = {"action": "approved", "approval": approval}
                decisions = ReviewerDecisionRepository(session)
                recorded = decisions.get(decision.id)
                if recorded is None:
                    raise RuntimeError("The batch decision could not be read after recording.")
                results.append(
                    {
                        "path": str(path),
                        "result": {
                            "recorded": True,
                            "decision": _view(session, decisions, recorded),
                            "path": str(path),
                            "review_effect": effect,
                            "materialized": materialized,
                            "media_changed": False,
                        },
                    }
                )
        return {"kind": request.kind, "results": results, "media_changed": False}

    def _standing_authorization(
        self, request: StandingBatchPreview, selection_id: str, first_path: Path
    ) -> tuple[str | None, str | None, dict[str, Any] | None]:
        if request.selection_id is not None and request.selection_id != selection_id:
            raise ValueError("The selected Review proposals changed. Preview the batch again.")
        if request.note is None:
            if request.cover is not None:
                raise ValueError("A cover choice needs the decision note.")
            return None, None, None
        clean_note = " ".join(request.note.split())
        if not clean_note:
            raise ValueError("A note saying why the decision is right is required.")
        cover = None
        if request.kind == "cover":
            if request.cover is None:
                raise ValueError("A cover batch needs one reviewed cover choice.")
            if "image_path" in request.cover and not request.cover.get("sha256"):
                raise ValueError("A reviewed cover file needs its SHA-256.")
            cover = self._validated_cover(first_path, request.cover)
        elif request.cover is not None:
            raise ValueError("A cover choice is used only with cover decisions.")
        snapshot = json.dumps([selection_id, clean_note, cover], sort_keys=True, ensure_ascii=False)
        scope_id = hashlib.sha256(("standing-review-decision:" + snapshot).encode()).hexdigest()
        return scope_id, clean_note, cover

    def _standing_batch_scope(
        self, session: Session, request: StandingBatchPreview
    ) -> tuple[list[_StandingTarget], dict[str, Any]]:
        reviews = IdentificationReviewRepository(session)
        decisions = ReviewerDecisionRepository(session)
        targets: list[_StandingTarget] = []
        items: list[dict[str, Any]] = []
        seen: set[int] = set()
        for selected in request.tracks:
            if selected.inventory_id in seen:
                raise ValueError("A track can appear only once in the reviewed batch.")
            seen.add(selected.inventory_id)
            inventory = session.get(InventoryRecordModel, selected.inventory_id)
            if (
                inventory is None
                or not selected.path.is_absolute()
                or normalize_path(selected.path) != inventory.normalized_path
                or inventory.status == "unavailable"
            ):
                raise ValueError("The selected Review tracks changed. Refresh the selection.")
            _require_unchanged_since_scan(inventory, action="recording a batch decision")
            path = Path(inventory.path)
            candidate = next(
                (
                    item
                    for item in reviews.list_current_candidates(path, limit=256)
                    if item.id == selected.candidate_id
                ),
                None,
            )
            if candidate is None:
                raise ValueError("The selected Review proposals changed. Refresh the selection.")
            release_id = None
            recording_id = None
            if request.kind in {"candidate", "reject"}:
                release_id = musicbrainz_release_or_none(candidate.provider_release_id)
                if release_id is None:
                    raise ValueError("The selected proposal has no MusicBrainz release.")
                if request.kind == "candidate":
                    recording_id = musicbrainz_release_or_none(candidate.provider_recording_id)
            if request.kind == "candidate" and len(request.tracks) > 1:
                row = reviews.get_queue_item(path)
                if (
                    row is None
                    or row.top_candidate_id != candidate.id
                    or approval_warnings(row)
                    or row.apply_undone
                ):
                    raise ValueError("Review this track on its own before approving it.")
            approved = reviews.get_approved_decision(path, selected.candidate_id)
            approval_id = None if approved is None else approved.id
            if (
                "approval_id" in selected.model_fields_set and selected.approval_id != approval_id
            ) or (
                selected.candidate_sha256 is not None
                and selected.candidate_sha256 != standing_candidate_digest(candidate)
            ):
                raise ValueError("The selected Review proposals changed. Refresh the selection.")
            latest = reviews.get_latest_decision(path)
            targets.append(_StandingTarget(inventory, candidate.id, release_id, recording_id))
            items.append(
                {
                    "path": str(path),
                    "inventory_id": int(inventory.id),
                    "candidate_id": candidate.id,
                    "candidate": document(candidate),
                    "approval_id": approval_id,
                    "latest_review_id": None if latest is None else latest.id,
                    "run_id": inventory.current_identification_run_id,
                    "review_state": inventory.review_state,
                    "source_size_bytes": inventory.size_bytes,
                    "source_modified_time_ns": inventory.modified_time_ns,
                    "current": kept_tags(inventory),
                    "release_id": release_id,
                    "recording_id": recording_id,
                    "standing_revision": [
                        [row.sequence, row.events[-1].sequence if row.events else None]
                        for row in decisions.track(int(inventory.id)).all
                    ],
                }
            )
        settings = self._service._settings()
        scope = {
            "kind": request.kind,
            "items": items,
            "field_policies": document(FieldPolicies.from_settings(settings)),
            "research_punctuation": settings.research_punctuation,
        }
        snapshot = json.dumps(scope, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        selection_id = hashlib.sha256(("standing-review-batch:" + snapshot).encode()).hexdigest()
        return targets, {"selection_id": selection_id, "items": items, "media_changed": False}

    def keep(self, path: Path, *, note: str) -> dict[str, Any]:
        """``review.keep``: accept the file's current tags as reviewed (no write)."""

        return self.record(path, kind="keep", note=note)

    def _validated_values(
        self,
        values: Mapping[str, Any] | None,
        locks: Sequence[str],
        note: str,
        *,
        clear: Sequence[str] = (),
    ) -> dict[str, Any]:
        from beatneat.automation.service import _validated_reviewer_values

        if clear and values is None:
            values = {}
        if not isinstance(values, Mapping) or (not values and not clear):
            raise ValueError("A values decision supplies values (an object of fields).")
        unknown = sorted(set(values) - set(VALUE_FIELDS))
        if unknown:
            raise ValueError(f"Unknown value field(s): {', '.join(unknown)}.")
        lock_flags = {name: name in locks for name in VALUES_LOCKS if name != "filename"}
        _validated_reviewer_values(
            evidence_note=note,
            title=values.get("title"),
            artist=values.get("artist"),
            album=values.get("album"),
            album_artist=values.get("album_artist"),
            date=values.get("date"),
            genre=values.get("genre"),
            composer=values.get("composer"),
            track_number=values.get("track_number"),
            track_total=values.get("track_total"),
            disc_number=values.get("disc_number"),
            disc_total=values.get("disc_total"),
            locks=lock_flags,
            clear=clear,
        )
        return {
            name: (value.strip() if isinstance(value, str) else value)
            for name, value in values.items()
            if value is not None
        }

    def _validated_cover(self, path: Path, cover: Mapping[str, Any] | None) -> dict[str, Any]:
        from beatneat.automation.service import _normalized_full_auto_artwork_choices

        if not isinstance(cover, Mapping) or not cover:
            raise ValueError("A cover decision supplies cover (an artwork choice object).")
        stable = (
            cover.get("keep_current") is True
            or "image_path" in cover
            or ("image_url" in cover and "sha256" in cover)
        )
        if not stable:
            raise ValueError(
                "A cover decision names its image by image_url and sha256 (optionally with "
                "provider_key, image_id and perceptual_hash), by image_path, or is "
                "{keep_current: true}; a discovery's image_id alone changes with research."
            )
        raw = dict(cover)
        if "image_url" in raw:
            # A discovery's image_id is a position in one research run's discovery; the durable
            # cover is the reviewed image itself (its URL, bound by its SHA-256).
            raw.pop("image_id", None)
        normalized = _normalized_full_auto_artwork_choices({str(path): raw}, allowed_paths=[path])
        if len(normalized) != 1:
            raise AssertionError("one cover choice normalizes to one entry")
        choice = dict(normalized[0])
        choice.pop("path", None)
        if "image_path" in choice:
            # The image file is bound by its SHA-256, read now; Full Auto reads it again.
            # 0.7.86: a representative cover's kind and a small cover's acceptance stay.
            choice = {
                "image_path": choice["image_path"],
                "sha256": choice["image_sha256"],
                **{
                    key: choice[key]
                    for key in ("representative_kind", "allow_small", "replace_reason")
                    if key in choice
                },
            }
        return choice

    def _cover_reference(self, cover: Mapping[str, Any]) -> dict[str, Any] | None:
        """0.7.92: the fingerprint of a URL pin's pinned picture (its dHash,
        size and grey sample) from bytes this process knows by the pinned SHA-256 (a preview
        held or shown by ``artwork.discover``, the reviewed-cover store's exact copy), with its
        ``source``; None when it knows none. The decision keeps it (``cover_reference``; the
        cover stays as the reviewer named it) and Full Auto checks a re-encoded download
        against it (``perceptual_reencoded``, reference ``decision_record``)."""

        pin = cover.get("sha256")
        if "image_url" not in cover or not isinstance(pin, str):
            return None
        service = self._service
        known = service._known_pin_fingerprint(pin, service._reviewed_cover_store())
        if known is None:
            return None
        fingerprint, source = known
        return {"source": source, **fingerprint.document()}

    def _require_release_offered(
        self,
        session: Any,
        inventory: InventoryRecordModel,
        release: str | None,
        recording: str | None,
    ) -> None:
        """A candidate decision names a release research offers (or research is incomplete)."""

        if release is None:
            raise AssertionError("a candidate decision names its release")
        probe = ReviewerDecision(
            sequence=0,
            id="00000000-0000-0000-0000-000000000000",
            inventory_record_id=int(inventory.id),
            kind="candidate",
            release_id=release,
            recording_id=recording,
            document={},
            note="probe",
            path=str(inventory.path),
            source_size_bytes=int(inventory.size_bytes),
            source_modified_time_ns=int(inventory.modified_time_ns),
            fingerprint_algorithm=None,
            fingerprint_digest=None,
            supersedes_id=None,
            decided_at=_now(),
        )
        fit = ReviewerDecisionRepository(session).evaluate(probe, inventory)
        if fit.state == "stale":
            raise ValueError(
                f"MusicBrainz release {release} is not among this track's research candidates; "
                "record kind values (with this release_id) to supply the values instead."
            )

    # -- read -------------------------------------------------------------------------------

    def decision_document(self, decision_id: str) -> dict[str, Any]:
        with self._sessions() as session:
            repository = ReviewerDecisionRepository(session)
            decision = repository.get(decision_id)
            if decision is None:
                raise ValueError("Unknown reviewer decision.")
            return _view(session, repository, decision)

    def list_decisions(
        self,
        *,
        paths: Sequence[Path] | None = None,
        kinds: Sequence[str] | None = None,
        statuses: Sequence[str] | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        """A newest-first page of decisions with whether each still fits (read-only)."""

        if paths is not None and not 1 <= len(paths) <= _MAXIMUM_PATHS:
            raise ValueError(f"paths must name between 1 and {_MAXIMUM_PATHS} files.")
        for name, chosen, allowed in (
            ("kinds", kinds, KINDS),
            ("statuses", statuses, STATUSES),
        ):
            unknown = sorted(set(chosen or ()) - set(allowed))
            if unknown:
                raise ValueError(f"Unknown {name}: {', '.join(unknown)}.")
        unknown_paths: list[str] = []
        with self._sessions() as session:
            record_ids: list[int] | None = None
            if paths is not None:
                record_ids = []
                for path in paths:
                    resolved = resolve_inventory_path(session, _absolute(path))
                    if resolved is None:
                        unknown_paths.append(str(path))
                    else:
                        record_ids.append(resolved.inventory_record_id)
            repository = ReviewerDecisionRepository(session)
            decisions, total = repository.page(
                inventory_record_ids=record_ids,
                kinds=kinds,
                statuses=statuses,
                limit=limit,
                offset=offset,
            )
            items = [_view(session, repository, decision) for decision in decisions]
        return {
            "items": items,
            "count": len(items),
            "total": total,
            "limit": limit,
            "offset": offset,
            "unknown_paths": unknown_paths,
            "media_changed": False,
        }

    # -- retire -----------------------------------------------------------------------------

    def revoke(self, decision_id: str, *, reason: str) -> dict[str, Any]:
        """Withdraw a decision (an active or a stale one); the Review row stays as it is."""

        clean = " ".join(reason.split()) if isinstance(reason, str) else ""
        if not clean:
            raise ValueError("A reason for revoking the decision is required.")
        with self._sessions.begin() as session:
            repository = ReviewerDecisionRepository(session)
            decision = repository.get(decision_id.strip())
            if decision is None:
                raise ValueError("Unknown reviewer decision.")
            if decision.status not in {"active", "stale"}:
                raise ValueError(f"The decision is already {decision.status}.")
            repository.append_event(decision.id, "revoked", reason="revoked", message=clean[:4096])
        return {"revoked": True, "decision": self.decision_document(decision.id)}

    # -- reconcile --------------------------------------------------------------------------

    def reconcile(self, *, paths: Sequence[Path] | None = None, limit: int = 500) -> dict[str, Any]:
        """Bring decisions and Review in step: record stale ones, approve fitting ones."""

        if isinstance(limit, bool) or not 1 <= limit <= _MAXIMUM_PATHS:
            raise ValueError(f"limit must be between 1 and {_MAXIMUM_PATHS}.")
        unknown: list[str] = []
        with self._sessions() as session:
            if paths is None:
                record_ids = ReviewerDecisionRepository(session).inventory_ids_with_open_decisions(
                    limit=limit
                )
            else:
                if not 1 <= len(paths) <= _MAXIMUM_PATHS:
                    raise ValueError(f"paths must name between 1 and {_MAXIMUM_PATHS} files.")
                record_ids = []
                for path in paths:
                    resolved = resolve_inventory_path(session, _absolute(path))
                    if resolved is None:
                        unknown.append(str(path))
                    else:
                        record_ids.append(resolved.inventory_record_id)
        items = [self.reconcile_track(record_id) for record_id in dict.fromkeys(record_ids)]
        counts: dict[str, int] = {}
        for item in items:
            counts[str(item["action"])] = counts.get(str(item["action"]), 0) + 1
        return {
            "items": items,
            "count": len(items),
            "actions": counts,
            "unknown_paths": unknown,
            "media_changed": False,
        }

    def reconcile_track(
        self, inventory_record_id: int, *, _session: Session | None = None
    ) -> dict[str, Any]:
        """Evaluate one track's governing decision; record staleness; approve when it fits."""

        transaction = self._sessions.begin() if _session is None else nullcontext(_session)
        with transaction as session:
            inventory = session.get(InventoryRecordModel, inventory_record_id)
            if inventory is None:
                return {"inventory_record_id": inventory_record_id, "action": "unknown_track"}
            repository = ReviewerDecisionRepository(session)
            track = repository.track(inventory_record_id)
            path = Path(inventory.path)
            intent = track.intent
            if intent is None:
                return {
                    "inventory_record_id": inventory_record_id,
                    "path": str(path),
                    "action": "none",
                    "decision_id": None,
                }
            fit = repository.evaluate(intent, inventory)
            if fit.state == "stale" and intent.status == "active":
                repository.append_event(
                    intent.id, "stale", reason=str(fit.reason), message=fit.message
                )
                action = "recorded_stale"
            elif fit.state == "stale":
                action = "stale"
            elif intent.kind in {"keep", "hold"} or fit.state in {"written", "pending"}:
                action = {"keep": "kept", "hold": "held"}.get(intent.kind, fit.state)
            elif fit.approved:
                action = "already_approved"
            else:
                action = "approve"
            if action == "approve" and _session is None:
                row = IdentificationReviewRepository(session).get_queue_item(path)
                if row and (row.apply_undone or approval_warnings(row)):
                    return {
                        "inventory_record_id": inventory_record_id,
                        "path": str(path),
                        "decision_id": intent.id,
                        "action": "not_approved",
                        "approval_warnings": list(approval_warnings(row)),
                        "message": " ".join(approval_warnings(row))
                        or "This change was undone. Decide again in Review.",
                    }
        result: dict[str, Any] = {
            "inventory_record_id": inventory_record_id,
            "path": str(path),
            "decision_id": intent.id,
            "kind": intent.kind,
            "fit": fit.state,
            "fit_reason": fit.reason,
            "message": fit.message or None,
        }
        if action != "approve":
            return {**result, "action": action}
        try:
            approval = self._materialize(intent, path, fit, session=_session)
        except ValueError as exc:
            return {**result, "action": "not_approved", "message": str(exc)}
        return {**result, "action": "approved", "approval": approval}

    def _materialize(
        self,
        decision: ReviewerDecision,
        path: Path,
        fit: DecisionFit,
        *,
        session: Session | None = None,
    ) -> dict[str, Any]:
        """Make the decision the track's manual approval on its current research."""

        locks = set(decision.locks)
        if decision.kind == "candidate":
            if fit.candidate_id is None:
                raise ValueError("Research offers no candidate of the decided release.")
            return self._service.approve(
                path,
                fit.candidate_id,
                lock_filename="filename" in locks,
                lock_title="title" in locks,
                lock_artist="artist" in locks,
                lock_album="album" in locks,
                lock_date="date" in locks,
                lock_genre="genre" in locks,
                lock_composer="composer" in locks,
                lock_producer="producer" in locks,
                lock_publisher="publisher" in locks,
                decision_origin="manual",
                reviewer_decision_id=decision.id,
                _session=session,
            )
        values = cast(Mapping[str, Any], decision.document.get("values") or {})
        release_candidate_id: str | None = None
        release_context: ManualReleaseContext | None = None
        if decision.release_id is not None:
            reader = self._sessions() if session is None else nullcontext(session)
            with reader as current:
                inventory = current.get(InventoryRecordModel, decision.inventory_record_id)
                candidate = (
                    None
                    if inventory is None
                    else ReviewerDecisionRepository(current).release_candidate(decision, inventory)
                )
                release_candidate_id = None if candidate is None else candidate.id
            if release_candidate_id is None:
                release_context = ManualReleaseContext(
                    candidate_id=f"reviewer decision {decision.id}",
                    provider="musicbrainz",
                    provider_release_id=decision.release_id,
                    release_group_id=None,
                    provider_recording_id=decision.recording_id,
                    edition=None,
                )
        return self._service.approve_values(
            path,
            evidence_note=decision.note,
            title=values.get("title"),
            artist=values.get("artist"),
            album=values.get("album"),
            album_artist=values.get("album_artist"),
            date=values.get("date"),
            genre=values.get("genre"),
            composer=values.get("composer"),
            track_number=values.get("track_number"),
            track_total=values.get("track_total"),
            disc_number=values.get("disc_number"),
            disc_total=values.get("disc_total"),
            lock_filename="filename" in locks,
            lock_title="title" in locks,
            lock_artist="artist" in locks,
            lock_album="album" in locks,
            lock_date="date" in locks,
            lock_genre="genre" in locks,
            lock_composer="composer" in locks,
            release_candidate_id=release_candidate_id,
            release_context=release_context,
            reviewer_decision_id=decision.id,
            _session=session,
            # 0.7.96 part B: the fields the decision clears.
            clear=decision.document.get("clear") or None,
        )

    # -- Full Auto --------------------------------------------------------------------------

    def full_auto_gate(self, source: Path) -> dict[str, Any] | None:
        """What a track's governing decision makes of it in Full Auto, or None to go on.

        A keep, a hold, a written decision or a pending one is an expected outcome (nothing is
        written; a pending one requires attention with ``reviewer_decision_pending_attention``,
        0.7.71); a fitting candidate or values decision becomes the track's manual approval and
        Full Auto goes on, writing it as it stands. A stale decision (0.7.71, setting
        ``reviewer_decision_stale_route``) lets the track take Full Auto's ordinary route and is
        reported stale ("ordinary", the default; "ordinary_attention" also requires attention),
        or holds the track for the reviewer ("hold", 0.7.70's default).
        """

        settings = self._service._settings()
        with self._sessions() as session:
            resolved = resolve_inventory_path(session, _absolute(source))
            if resolved is None or resolved.followed:
                return None
            record_id = resolved.inventory_record_id
            if ReviewerDecisionRepository(session).track(record_id).intent is None:
                return None
        outcome = self.reconcile_track(record_id)
        action = str(outcome.get("action"))
        decision = {
            "decision_id": outcome.get("decision_id"),
            "kind": outcome.get("kind"),
            "action": action,
        }
        if action in {"recorded_stale", "stale"}:
            route = settings.reviewer_decision_stale_route
            if route != "hold":
                # 0.7.71: the track takes the ordinary route; the item reports the decision
                # stale (and requires attention with "ordinary_attention").
                decision["stale_route"] = route
                decision["stale_reason"] = outcome.get("fit_reason")
                decision["message"] = (
                    "The reviewer's decision no longer fits this track. Full Auto used its "
                    "ordinary rules. Revoke the decision or record a new one."
                )
                return {"continue": True, "reviewer_decision": decision}
            decision["stale_route"] = route
            return {
                "outcome": "reviewer_decision_stale",
                "requires_attention": True,
                "message": (
                    "The reviewer's decision for this track no longer fits ("
                    f"{outcome.get('fit_reason')}): {outcome.get('message')} Nothing was "
                    "written; revoke the decision or record a new one."
                ),
                "classification": {
                    "reason": "reviewer_decision_stale",
                    "stale_reason": outcome.get("fit_reason"),
                    "decision_id": outcome.get("decision_id"),
                },
                "reviewer_decision": decision,
            }
        held = {
            "kept": (
                "reviewer_kept",
                "A reviewer kept this track's current tags as reviewed; nothing was written.",
            ),
            "held": (
                "reviewer_hold",
                "A reviewer holds this track; Full Auto writes nothing for it.",
            ),
            "written": (
                "reviewer_decision_written",
                "The reviewer's decision is already written and the file still carries it; "
                "newer research is left closed.",
            ),
            "pending": (
                "reviewer_decision_pending",
                "The reviewer chose a release research has not offered yet (research is "
                "incomplete); nothing was written.",
            ),
        }.get(action)
        if held is not None:
            return {
                "outcome": held[0],
                # 0.7.71 (setting reviewer_decision_pending_attention, off): a pending decision
                # may be listed for attention.
                "requires_attention": bool(
                    action == "pending" and settings.reviewer_decision_pending_attention
                ),
                "message": held[1],
                "classification": {
                    "reason": held[0],
                    "decision_id": outcome.get("decision_id"),
                },
                "reviewer_decision": decision,
            }
        if action == "not_approved":
            return {
                "outcome": "manual_release_review",
                "requires_attention": True,
                "message": (
                    "The reviewer's decision could not become this track's approval: "
                    f"{outcome.get('message')}"
                ),
                "classification": {
                    "reason": "reviewer_decision_not_approved",
                    "decision_id": outcome.get("decision_id"),
                },
                "reviewer_decision": decision,
            }
        # approved or already_approved: the normal route writes the manual approval.
        return {"continue": True, "reviewer_decision": decision}

    def cover_choices(
        self, records: Sequence[Any], *, named: set[str]
    ) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        """The tracks' active cover decisions as Full Auto artwork choices (by record path).

        ``named``: normalized paths the request's own ``artwork_choices`` name (they win).
        Returns the choices, the decisions used and the ones that could not be used (an image
        file that changed or is gone; reported, not fatal).
        """

        from beatneat.automation.service import _normalized_full_auto_artwork_choices
        from beatneat.db.repositories import normalize_path

        settings = self._service._settings()
        if not (
            settings.reviewer_decisions_in_full_auto
            and settings.reviewer_decision_covers_in_full_auto
        ):
            return {}, [], []
        by_id = {int(record.id): record for record in records}
        choices: dict[str, dict[str, Any]] = {}
        used: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        with self._sessions() as session:
            repository = ReviewerDecisionRepository(session)
            tracks = repository.tracks(by_id)
            for record_id, track in sorted(tracks.items()):
                record = by_id[record_id]
                path = str(record.path)
                if track.cover is None or normalize_path(Path(path)) in named:
                    continue
                inventory = session.get(InventoryRecordModel, record_id)
                if inventory is None:
                    continue
                fit = repository.evaluate(track.cover, inventory)
                if fit.state == "stale":
                    errors.append(
                        {
                            "path": path,
                            "decision_id": track.cover.id,
                            "error": fit.message,
                        }
                    )
                    continue
                choice = dict(track.cover.document.get("cover") or {})
                try:
                    _normalized_full_auto_artwork_choices(
                        {path: choice}, allowed_paths=[Path(path)]
                    )
                except ValueError as exc:
                    errors.append({"path": path, "decision_id": track.cover.id, "error": str(exc)})
                    continue
                # 0.7.92: the pinned picture's recorded fingerprint answers a re-encoded pin.
                self._seed_cover_reference(choice, track.cover.document.get("cover_reference"))
                choices[path] = choice
                used.append({"path": path, "decision_id": track.cover.id})
        return choices, used, errors

    def _seed_cover_reference(self, choice: Mapping[str, Any], reference: object) -> None:
        """0.7.92: a cover decision's recorded fingerprint, known to this process (12 hours) so
        Full Auto's preview and write check a re-encoded download of the pin against it."""

        from beatneat.automation.reviewed_cover_evidence import CoverFingerprint

        pin = choice.get("sha256")
        fingerprint = CoverFingerprint.from_document(reference)
        if not isinstance(pin, str) or fingerprint is None:
            return
        if self._service._pin_fingerprints.get(pin) is None:
            self._service._pin_fingerprints.record(
                pin,
                fingerprint,
                source="decision_record",
                url=cast(str | None, choice.get("image_url")),
            )

    # -- Review projections -----------------------------------------------------------------

    def queue_summaries(self, inventory_record_ids: Sequence[int]) -> dict[int, dict[str, Any]]:
        """The governing decision of each record, for Review queue items."""

        if not inventory_record_ids:
            return {}
        with self._sessions() as session:
            tracks = ReviewerDecisionRepository(session).tracks(inventory_record_ids)
        summaries: dict[int, dict[str, Any]] = {}
        for record_id, track in tracks.items():
            intent = track.intent
            summary: dict[str, Any] = {
                "decision_id": None if intent is None else intent.id,
                "kind": None if intent is None else intent.kind,
                "status": None if intent is None else intent.status,
                "rejected_release_ids": sorted(track.rejected_release_ids),
                "cover_decision_id": None if track.cover is None else track.cover.id,
            }
            if intent is not None or track.rejects or track.cover is not None:
                summaries[record_id] = summary
        return summaries

    def rejected_release_ids(self, path: Path) -> frozenset[str]:
        with self._sessions() as session:
            resolved = resolve_inventory_path(session, _absolute(path))
            if resolved is None:
                return frozenset()
            return (
                ReviewerDecisionRepository(session)
                .track(resolved.inventory_record_id)
                .rejected_release_ids
            )


def _view(
    session: Any, repository: ReviewerDecisionRepository, decision: ReviewerDecision
) -> dict[str, Any]:
    inventory = session.get(InventoryRecordModel, decision.inventory_record_id)
    view = decision.document_view()
    view["path"] = None if inventory is None else str(inventory.path)
    view["former_paths"] = former_paths(session, decision.inventory_record_id, limit=5)
    if inventory is not None and decision.status == "active":
        view.update(repository.evaluate(decision, inventory).document())
    else:
        view.update({"fit": None, "fit_reason": None, "fit_message": None})
    return view


def _persist_decision(
    session: Session,
    inventory: InventoryRecordModel,
    *,
    kind: str,
    note: str,
    values: Mapping[str, Any],
    release_id: str | None,
    recording_id: str | None,
    candidate_id: str | None = None,
) -> tuple[ReviewerDecision, str | None]:
    decision = ReviewerDecisionRepository(session).record(
        inventory,
        kind=kind,
        note=note,
        document=values,
        release_id=release_id,
        recording_id=recording_id,
    )
    effect = None
    if kind == "keep":
        effect = _close_kept_row(session, inventory, decision, candidate_id=candidate_id)

    elif (
        kind == "reject"
        and release_id is not None
        and IdentificationReviewRepository(session).withdraw_approval_of_release(
            Path(inventory.path), release_id
        )
    ):
        effect = "approval_withdrawn"
    return decision, effect


def _close_kept_row(
    session: Any,
    inventory: InventoryRecordModel,
    decision: ReviewerDecision,
    *,
    candidate_id: str | None = None,
) -> str | None:
    """Close the track's Review row for a keep, recorded as a manual keep-unresolved."""

    reviews = IdentificationReviewRepository(session)
    path = Path(inventory.path)
    run_id = inventory.current_identification_run_id
    if run_id is None:
        return None
    if candidate_id is not None:
        reviewed = session.get(IdentificationCandidateModel, candidate_id)
        if (
            reviewed is None
            or reviewed.identification_run_id != run_id
            or reviewed.status not in {"proposed", "selected", "rejected"}
        ):
            return None
    try:
        reviews.reopen_for_reviewer_decision(path)
    except ValueError:
        return None
    candidates = select(IdentificationCandidateModel).where(
        IdentificationCandidateModel.inventory_record_id == inventory.id,
        IdentificationCandidateModel.identification_run_id == run_id,
        IdentificationCandidateModel.status == "proposed",
    )
    if candidate_id is not None:
        candidates = candidates.where(IdentificationCandidateModel.id == candidate_id)
    top = session.scalars(
        candidates.order_by(
            IdentificationCandidateModel.rank, IdentificationCandidateModel.id
        ).limit(1)
    ).first()
    if top is None:
        return None
    reviews.keep_unresolved_candidates(
        (ReviewDecisionTarget(path=path, candidate_id=top.id),),
        reason=f"{KEPT_AS_REVIEWED_REASON} (reviewer decision {decision.id[:8]}): {decision.note}",
        origin="manual",
        reviewer_decision_id=decision.id,
    )
    ReviewerDecisionRepository(session).append_event(
        decision.id,
        "closed",
        reason="kept",
        message="The track's Review row was closed: the reviewer kept its tags.",
        details={"identification_run_id": run_id},
    )
    return "review_closed"


def _require_unchanged_since_scan(
    inventory: InventoryRecordModel, *, action: str = "keeping its tags"
) -> None:
    try:
        stat = Path(inventory.path).stat()
    except OSError as exc:
        raise ValueError("The track's file is not available; rescan it first.") from exc
    if stat.st_size != inventory.size_bytes or stat.st_mtime_ns != inventory.modified_time_ns:
        raise ValueError(
            f"The file changed since it was last scanned. Please rescan it before {action}."
        )


# 0.7.85: what a values decision keeps of the candidate its values came from.
EVIDENCE_FIELDS: Final[tuple[str, ...]] = (
    "source",
    "candidate_id",
    "provider",
    "provider_release_id",
    "release_group_id",
    "source_url",
    "title",
    "artist",
    "album",
    "date",
)


def _validated_evidence(evidence: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(evidence, Mapping) or not evidence:
        raise ValueError("evidence is an object naming the candidate the values came from.")
    unknown = sorted(set(evidence) - set(EVIDENCE_FIELDS))
    if unknown:
        raise ValueError(f"Unknown evidence field(s): {', '.join(unknown)}.")
    clean: dict[str, Any] = {}
    for name in EVIDENCE_FIELDS:
        value = evidence.get(name)
        if value is None:
            continue
        if not isinstance(value, str) or not value.strip() or len(value) > 500:
            raise ValueError(f"evidence {name} is a string of at most 500 characters.")
        clean[name] = value.strip()
    return clean


def musicbrainz_release_or_none(value: object) -> str | None:
    """A canonical MusicBrainz release id, or ``None`` when ``value`` is none (a Discogs
    proof's ``discogs-release-NNN``, a written twin's missing release)."""

    try:
        return normalized_musicbrainz_id(value, "release_id")
    except ValueError:
        return None


def candidate_values_decision(
    candidate: IdentificationCandidateModel,
    locks: Sequence[str] = (),
    *,
    current_date: str | None = None,
    date_evidence: Sequence[str] = (),
) -> tuple[dict[str, Any], dict[str, Any], tuple[str, ...]]:
    """0.7.85: a research candidate that names no MusicBrainz release as a values decision.

    A tranche's candidate decision binds the candidate's MusicBrainz release (a research run's
    candidate id changes with research). A written twin (0.7.36: the values a byte-identical
    copy was written with) or a Discogs proof (0.7.79: a Discogs release, ``discogs-release-N``)
    has none, so such decisions were refused. Their own values are
    the reviewer's choice: the decision records them as reviewer values (title, artist, album,
    album artist, the original date, positions, genre, composer), the locked fields left out
    and kept, and the candidate as the decision's evidence (provider, release, source URL).
    The candidate's locks that a values decision does not take (producer, publisher: values
    never write them) are dropped. Returns the values, the evidence and the values locks.
    """

    kept = tuple(name for name in VALUES_LOCKS if name in set(locks))
    proposed_date = candidate.original_release_date or candidate.release_date
    effective_date = proposed_date
    if not carries_exact_values(candidate.provider):
        effective_date = keep_finer_date(
            current_date, proposed_date, (candidate.release_date, *date_evidence)
        )
        if effective_date == current_date:
            effective_date = None  # An omitted field keeps the file's exact date.
    fields: dict[str, Any] = {
        "title": candidate.title,
        "artist": candidate.artist,
        "album": candidate.album,
        "album_artist": candidate.album_artist,
        "date": effective_date,
        "genre": candidate.genre,
        "composer": candidate.composer,
        "track_number": candidate.release_track_number,
        "track_total": candidate.release_track_total,
        "disc_number": candidate.release_disc_number,
        "disc_total": candidate.release_disc_total,
    }
    values = {
        name: (value.strip() if isinstance(value, str) else value)
        for name, value in fields.items()
        if value is not None
        and not (isinstance(value, str) and not value.strip())
        and name not in set(kept)
    }
    evidence = {
        "source": "research_candidate",
        "candidate_id": str(candidate.id),
        "provider": str(candidate.provider),
        "provider_release_id": candidate.provider_release_id,
        "release_group_id": candidate.release_group_id,
        "source_url": candidate.source_url,
        "title": candidate.title,
        "artist": candidate.artist,
        "album": candidate.album,
        "date": candidate.original_release_date or candidate.release_date,
    }
    return (
        values,
        {
            key: str(value)[:500]
            for key, value in evidence.items()
            if isinstance(value, str) and value.strip()
        },
        kept,
    )


def lock_name(name: str) -> str:
    """0.7.85: a lock's field name. The approval flags' names (``lock_title``,
    ``lock_artist``, ... of ``review.approve`` and older ledgers) are aliases of ``title``,
    ``artist``, ...; any other name is returned as given (and refused if unknown)."""

    clean = name.strip()
    if clean.casefold().startswith("lock_"):
        alias = clean[len("lock_") :].casefold()
        if alias in set(CANDIDATE_LOCKS) | set(VALUES_LOCKS):
            return alias
    return clean


def _locks(kind: str, locks: Sequence[str] | None) -> tuple[str, ...]:
    if not locks:
        return ()
    if isinstance(locks, str) or not all(isinstance(item, str) for item in locks):
        raise ValueError("locks must be a list of field names.")
    allowed = CANDIDATE_LOCKS if kind == "candidate" else VALUES_LOCKS
    locks = [lock_name(item) for item in locks]
    unknown = sorted(set(locks) - set(allowed))
    if unknown:
        raise ValueError(
            f"Unknown lock(s) for a {kind} decision: {', '.join(unknown)} (allowed: "
            f"{', '.join(allowed)})."
        )
    return tuple(name for name in allowed if name in set(locks))


def _absolute(path: Path) -> Path:
    return Path(path).expanduser().absolute()


def _now() -> Any:
    from datetime import UTC, datetime

    return datetime.now(UTC)


__all__ = [
    "EVIDENCE_FIELDS",
    "REVIEWER_OUTCOMES",
    "ReviewerDecisionOperations",
    "candidate_values_decision",
    "lock_name",
    "musicbrainz_release_or_none",
]
