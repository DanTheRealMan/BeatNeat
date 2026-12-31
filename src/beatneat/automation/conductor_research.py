"""Count approved recordings in the Library, then explicitly refresh missing performance roles."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from itertools import batched
from typing import Any, Final, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application import provider_runtime, release_fill
from beatneat.application.lookup_consent import SettingsUnreadableError
from beatneat.automation.tag_editor import TagTrackReference, _require_record
from beatneat.automation.tag_editor_batches import CHUNK_TRACKS, MAX_BATCH_TRACKS
from beatneat.config import UserSettings
from beatneat.db import conductor_research as counts
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import scope_expressions
from beatneat.db.models import (
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
)
from beatneat.db.repositories import (
    InventoryRecord,
    InventoryRepository,
    RootRepository,
)
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionTarget
from beatneat.domain.identification import carries_exact_values
from beatneat.domain.library import InventoryFilter
from beatneat.domain.pipeline import ReviewState
from beatneat.domain.release_identity import canonical_uuid
from beatneat.domain.scope import ScanRoot
from beatneat.providers.http import ProviderHttpError, ProviderResponseError, RetryPolicy
from beatneat.providers.musicbrainz_works import MusicBrainzWorkCreditsGateway, cached_conductor

OPERATION: Final = "library.conductor_research.run"


class ConductorResearchRequest(BaseModel):
    """Callers choose Library rows. Only their effective approvals can name recordings."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    tracks: tuple[TagTrackReference, ...] | None = Field(
        default=None, min_length=1, max_length=MAX_BATCH_TRACKS
    )
    whole_library: bool = Field(default=False, strict=True)
    conductor_only_manual: bool = Field(default=False, strict=True)
    confirmation_id: str | None = Field(default=None, strict=True, pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def _scope(self) -> Self:
        if self.whole_library == bool(self.tracks):
            raise ValueError("Choose selected songs or the whole Library.")
        if self.tracks and len({row.inventory_id for row in self.tracks}) != len(self.tracks):
            raise ValueError("Choose each song only once.")
        return self


def _approved(
    session: Session, records: Mapping[int, InventoryRecord], only_manual: bool
) -> set[str]:
    """Use Fill's applied decisions and Review's current manual approvals, never a proposal."""
    pending = {key for key, row in records.items() if row.review_state == ReviewState.APPROVED}
    finished = release_fill.decisions(
        session, {key: row for key, row in records.items() if key not in pending}
    )
    candidate = IdentificationCandidateModel
    run = IdentificationRunModel
    rows = session.scalars(
        select(candidate)
        .join(run, run.id == candidate.identification_run_id)
        .where(
            candidate.inventory_record_id.in_(records),
            candidate.status.in_(("applied", "selected")),
            run.inventory_record_id == candidate.inventory_record_id,
            run.status == "completed",
        )
    ).all()
    current = IdentificationReviewRepository(session).get_approved_decisions(
        [
            ReviewDecisionTarget(records[item.inventory_record_id].path, item.id)
            for item in rows
            if item.status == "selected" and item.inventory_record_id in pending
        ]
    )
    approved: set[str] = set()
    for item in rows:
        key = item.inventory_record_id
        decision = current.get(item.id) if key in pending else finished.get(key)
        if (
            decision is None
            or decision.candidate_id != item.id
            or decision.inventory_record_id != key
            or decision.provider != item.provider
            or decision.provider_release_id != item.provider_release_id
            or carries_exact_values(decision.provider)
            or (decision.origin != "manual" and (key in pending or only_manual))
        ):
            continue
        identity = canonical_uuid(decision.provider_recording_id)
        if identity and identity == item.provider_recording_id:
            approved.add(identity)
    return approved


def _recordings(
    session: Session, request: ConductorResearchRequest, stopped: Callable[[], bool]
) -> set[str]:
    """The Fill scope in bounded database pages. No filesystem or provider calls."""
    roots = tuple(
        ScanRoot(item.path, recursive=item.recursive)
        for item in RootRepository(session).list_roots()
    )
    scope = InventoryFilter(scope_required=True, scope_roots=roots, include_unavailable=False)
    model = InventoryRecordModel
    query = select(model.id, model.path).where(*scope_expressions(scope))
    tracks: Iterable[tuple[int, str]]
    if request.tracks:
        tracks = ((item.inventory_id, item.path) for item in request.tracks)
    else:
        rows = session.execute(query.order_by(model.id).execution_options(yield_per=CHUNK_TRACKS))
        tracks = ((item.id, item.path) for item in rows)
    result: set[str] = set()
    for portion in batched(tracks, CHUNK_TRACKS):
        if stopped():
            break
        ids = [key for key, _ in portion]
        if request.tracks and len(session.execute(query.where(model.id.in_(ids))).all()) != len(
            ids
        ):
            raise ValueError("Choose songs in the current Library.")
        records = InventoryRepository(session).get_by_ids(ids)
        if request.tracks:
            for key, path in portion:
                _require_record(records.get(key), path)
        available = {k: r for k, r in records.items() if r.status not in {"error", "unavailable"}}
        result.update(_approved(session, available, request.conductor_only_manual))
    return result


def _policy(settings: UserSettings) -> tuple[object, ...]:
    return (
        settings.online_lookup_enabled,
        settings.musicbrainz_enabled,
        settings.credit_model_work_lookups,
        settings.musicbrainz_mirror_url,
        settings.musicbrainz_mirror_fallback,
        settings.musicbrainz_mirror_requests_per_second,
        settings.musicbrainz_requests_per_second,
        provider_runtime.musicbrainz_fixed_id_cache_days(settings),
    )


def _refusal(settings: UserSettings) -> str:
    if not settings.online_lookup_enabled or not settings.musicbrainz_enabled:
        return "Turn on online lookups and MusicBrainz in Settings, then count again."
    if settings.credit_model_work_lookups == "off":
        return "Turn on MusicBrainz work lookups in Settings, then count again."
    return ""


def _consent(settings: UserSettings, total: int) -> str:
    if not total:
        return "No approved recordings need new performance credits."
    if reason := _refusal(settings):
        return reason
    text = f"This looks up {total:,} recordings at MusicBrainz now."
    if total == 1:
        text = "This looks up one recording at MusicBrainz now."
    if settings.credit_model_work_lookups == "cached_only":
        text += (
            " Your setting keeps automatic lookups to saved answers. "
            "This one lookup doesn't change it."
        )
    if settings.musicbrainz_mirror_url:
        text += " The configured MusicBrainz mirror is tried first."
        if settings.musicbrainz_mirror_fallback == "public_rate_limited":
            text += " The public service may answer if the mirror is unavailable."
    return text


def _retired_message(total: int) -> str:
    if not total:
        return ""
    if total == 1:
        return " One recording is no longer at MusicBrainz."
    return f" {total:,} recordings are no longer at MusicBrainz."


def research(
    sessions: SessionFactory,
    read_settings: Callable[[], UserSettings],
    arguments: Mapping[str, Any],
    *,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """A new count resumes from saved answers after cancellation or an outage."""
    request = ConductorResearchRequest.model_validate(arguments)
    stopped = is_cancelled or (lambda: False)
    scope = request.model_dump(mode="json", exclude={"confirmation_id"})
    if scope["tracks"]:
        scope["tracks"].sort(key=lambda track: track["inventory_id"])
    selection = json.dumps(scope, sort_keys=True, separators=(",", ":"))
    confirmed = (
        counts.consume(sessions, selection, request.confirmation_id)
        if request.confirmation_id is not None
        else None
    )
    settings = read_settings()
    policy = _policy(settings)
    with sessions() as session:
        identities = _recordings(session, request, stopped)
        now = datetime.now(UTC)
        missing: list[str] = []
        retired = 0
        for group in batched(sorted(identities), CHUNK_TRACKS):
            if stopped():
                break
            usable = release_fill.usable_conductor_recordings(session, group, now=now)
            absent = counts.retired_recordings(session, set(group) - usable, now=now)
            retired += len(absent)
            missing.extend(item for item in group if item not in usable and item not in absent)
    if stopped():
        return {
            "cancelled": True,
            "refreshed": 0,
            "failed": 0,
            "retired": 0,
            "confirmation_id": None,
        }
    bound = json.dumps([OPERATION, scope, policy, missing], sort_keys=True, separators=(",", ":"))
    plan = (
        hashlib.sha256(bound.encode()).hexdigest() if missing and not _refusal(settings) else None
    )
    result: dict[str, Any] = {
        "approved_recordings": len(identities),
        "missing": len(missing),
        "cached": len(identities) - len(missing) - retired,
        "retired": retired,
        "policy": settings.credit_model_work_lookups,
        "mirror": bool(settings.musicbrainz_mirror_url),
        "fallback": settings.musicbrainz_mirror_fallback == "public_rate_limited",
        "online": settings.online_lookup_enabled and settings.musicbrainz_enabled,
        "message": _consent(settings, len(missing)) + _retired_message(retired),
        "confirmation_id": None,
        "cancelled": False,
        "refreshed": 0,
        "failed": 0,
    }
    if request.confirmation_id is None:
        result["confirmation_id"] = counts.issue(sessions, selection, plan)
        return result
    if refusal := _refusal(settings):
        raise ValueError(refusal)
    if confirmed != plan:
        raise ValueError("Recordings or settings changed. Count the missing credits again.")
    client = provider_runtime.musicbrainz_http_client(
        settings, sessions, retry_policy=RetryPolicy(max_attempts=1)
    )
    shared_cache = provider_runtime.TransactionalProviderCache(sessions)
    cache_days = provider_runtime.musicbrainz_fixed_id_cache_days(settings) or 180
    gateway = MusicBrainzWorkCreditsGateway(
        http_client=client,
        cache=shared_cache,
        now=lambda: datetime.now(UTC),
        cache_days=cache_days,
        base_url=provider_runtime.musicbrainz_web_service(settings).base_url,
    )
    for index, identity in enumerate(missing):
        if stopped():
            result["cancelled"] = True
            break
        if _policy(read_settings()) != policy:
            result["stop_reason"] = "settings_changed"
            break
        try:
            gateway.work_credits(
                identity, fetch=True, require_performance=True, is_cancelled=stopped
            )
        except ProviderHttpError as exc:
            if exc.failure_kind == "cancelled" or stopped():
                result["cancelled"] = True
                break
            if exc.failure_kind == "not_sent":
                unreadable = isinstance(exc, SettingsUnreadableError)
                result["stop_reason"] = "settings_unreadable" if unreadable else "settings_changed"
                break
            # A retired recording says nothing about the next ID. Stop on an outage,
            # a rate limit or a policy refusal without sending the rest of the batch.
            if (
                exc.failure_kind != "http"
                or exc.status is None
                or exc.status not in (404, 410)
                or exc.rate_limited
                or exc.retryable
            ):
                result["failed"] += 1
                result["stop_reason"] = "provider_unavailable"
                break
            with sessions.begin() as session:
                counts.remember_retired(session, identity, exc.status, cache_days=cache_days)
            result["retired"] += 1
        except ProviderResponseError:
            result["failed"] += 1
        else:
            evidence = cached_conductor(shared_cache, identity, now=datetime.now(UTC))
            result["failed" if evidence.status == "needs_research" else "refreshed"] += 1
        if progress:
            progress(index + 1, len(missing), "Researching conductors")
    result["remaining"] = len(missing) - result["refreshed"] - (result["retired"] - retired)
    refreshed = result["refreshed"]
    remaining = result["remaining"]
    done = "Refreshed 1 recording." if refreshed == 1 else f"Refreshed {refreshed:,} recordings."
    left = "1 still needs research." if remaining == 1 else f"{remaining:,} still need research."
    result["message"] = f"{done} {left}" + _retired_message(result["retired"])
    return result
