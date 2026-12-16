"""Internal orchestration of browser Apply across its preview and the shared writer."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from beatneat.db.browser_apply_repository import BrowserApplyConsent, BrowserApplyScope

from ..lanes import LaneUnavailableError
from ..runs import BROWSER_APPLY, CONTINUE_AFTER_CANCEL, BrowserApplyAdmission
from .apply_authority import ApplyAuthority, ApplyRefused, AttemptStatus, BrowserApplyStore
from .apply_preview import BrowserApplyPlan, BrowserApplyPreview
from .projection import ReviewReadModel
from .sessions import BrowserSession

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.config import UserSettings

MAX_PREVIEW_BYTES = 2 * 1024 * 1024
_LOG = logging.getLogger("beatneat.browser_review")


@dataclass(frozen=True, slots=True)
class PreparedApply:
    plan: BrowserApplyPlan = field(repr=False)
    settings_stamp: bytes = field(repr=False)
    summary: tuple[str, ...] = field(repr=False)


class BrowserApply:
    """One bounded preview worker and the single-use handshake with the shared writer."""

    def __init__(
        self,
        service: AutomationService,
        model: ReviewReadModel,
        *,
        current: Callable[[BrowserSession], tuple[UserSettings, ApplyAuthority]],
        clock: Callable[[], float],
    ) -> None:
        self._runs = service.operation_runs
        self._planner = BrowserApplyPreview(service, model)
        self._current = current
        self._preview_worker = threading.Lock()
        self.store: BrowserApplyStore[PreparedApply] = BrowserApplyStore(clock=clock)

    def preview(self, session: BrowserSession, refs: object) -> dict[str, Any]:
        settings, authority = self._current(session)
        if not self._preview_worker.acquire(blocking=False):
            raise ApplyRefused("Review is already preparing an Apply preview. Try again shortly.")
        try:
            plan, public = self._planner.prepare(refs, settings)
            if len(json.dumps(public, ensure_ascii=False).encode("utf-8")) > MAX_PREVIEW_BYTES:
                raise ApplyRefused("This preview is too large. Select fewer tracks and try again.")
            stamp = _settings_stamp(settings)
            after_settings, after_authority = self._current(session)
            if after_authority != authority or _settings_stamp(after_settings) != stamp:
                raise ApplyRefused("Settings or the library writer changed. Preview Apply again.")
            ref = self.store.preview(
                session,
                authority,
                PreparedApply(plan, stamp, tuple(row["source"] for row in public["rows"][:3])),
                removes_sources=plan.source_removal is not None,
            )
            return {**public, "preview": ref, "verification": authority.verification}
        finally:
            self._preview_worker.release()

    def begin_verification(self, session: BrowserSession, preview: str) -> str | None:
        _, authority = self._current(session)
        return self.store.request_verification(session, preview, authority)

    def desktop_challenge(
        self, proof: str, *, challenge: str | None, approved: bool
    ) -> dict[str, Any] | None:
        pending = self.store.pending_for_desktop(proof)
        if pending is None:
            if challenge is not None:
                raise ApplyRefused("This verification is no longer open.")
            return None
        session, preview, expected, prepared = pending
        settings, authority = self._current(session)
        if (
            _settings_stamp(settings) != prepared.settings_stamp
            or self.store.plan(session, preview, authority) is not prepared
        ):
            raise ApplyRefused("Settings or the library writer changed. Preview Apply again.")
        if challenge is None:
            return {
                "challenge": expected,
                "verification": authority.verification,
                "count": len(prepared.plan.records),
                "selection": list(prepared.summary),
            }
        if not challenge.isascii() or not hmac.compare_digest(expected, challenge):
            raise ApplyRefused("This verification is no longer open.")
        self.store.finish_verification(challenge, authority, approved=approved)
        return None

    def grant(self, session: BrowserSession, preview: str) -> str | None:
        _, authority = self._current(session)
        return self.store.grant(session, preview, authority)

    def verification_state(self, session: BrowserSession, preview: str) -> dict[str, Any]:
        _, authority = self._current(session)
        grant, waiting, expires_in = self.store.verification_state(session, preview, authority)
        return {"grant": grant, "waiting": waiting, "expires_in": expires_in}

    def confirm(
        self, session: BrowserSession, preview: str, grant: str, *, retire_originals: bool
    ) -> tuple[AttemptStatus, str | None]:
        settings, authority = self._current(session)
        existing = self.store.attempt(session, preview, grant)
        if existing is not None:
            return existing
        try:
            prepared = self.store.plan(session, preview, authority)
            if _settings_stamp(settings) != prepared.settings_stamp:
                raise ApplyRefused("Settings changed. Preview Apply again.")
            plan = prepared.plan
            self._planner.recheck(plan)
        except ApplyRefused:
            existing = self.store.attempt(session, preview, grant)
            if existing is not None:
                return existing
            raise
        taken: str | None = None

        def current() -> ApplyAuthority:
            latest_settings, latest = self._current(session)
            if _settings_stamp(latest_settings) != prepared.settings_stamp:
                raise ApplyRefused("Settings changed. Preview Apply again.")
            return latest

        def consume(run_id: str) -> None:
            nonlocal taken
            self.store.consume(
                session,
                preview,
                grant,
                current(),
                removes_sources=retire_originals,
                run_id=run_id,
            )
            taken = run_id

        def dispatch(run_id: str) -> None:
            self.store.finish_attempt(session, preview, run_id, recorded=True)
            self._planner.recheck(plan)
            self.store.check_dispatch(session, preview, run_id, current())

        try:
            run = self._runs.submit(
                plan.operation,
                plan.arguments(),
                transport=BROWSER_APPLY,
                browser_apply=BrowserApplyAdmission(
                    consume, dispatch, _consent_scope(session, authority, prepared), plan.scope()
                ),
            )
        except (ApplyRefused, LaneUnavailableError):
            existing = self.store.attempt(session, preview, grant)
            if existing is not None:
                return existing
            _LOG.info(
                "browser Apply refused before admission",
                extra={"origin": session.origin, "inventory_record_ids": plan.records},
            )
            raise
        except BaseException:
            if taken is not None:
                self.store.finish_attempt(session, preview, taken, recorded=False)
            raise
        self.store.finish_attempt(session, preview, run["run_id"], recorded=True)
        _LOG.info(
            "browser Apply admitted",
            extra={
                "origin": session.origin,
                "run_id": run["run_id"],
                "inventory_record_ids": plan.records,
                "result": "admitted",
            },
        )
        return "recorded", run["run_id"]

    def read_interrupted(self, session: BrowserSession, run_id: str) -> BrowserApplyConsent | None:
        consent = self._runs.browser_apply_consent(run_id)
        if consent is None or consent.run_status != "interrupted":
            return None
        settings, authority = self._current(session)
        return consent if _scope_matches(consent, session, settings, authority.revision) else None

    def continue_run(self, session: BrowserSession, run_id: str) -> str:
        """Explicitly continue an admitted exact plan the shared writer never dispatched."""
        settings, authority = self._current(session)
        consent = self._runs.browser_apply_consent(run_id)
        if consent is None or not _scope_matches(consent, session, settings, authority.revision):
            raise ApplyRefused("Open this Apply in desktop Activity to review it again.")
        if consent.cancelled:
            # 0.8.62: the shared Cancel ended it and discarded its progress.
            raise ApplyRefused(CONTINUE_AFTER_CANCEL)
        if consent.continued_by is not None:
            continued = self._runs.browser_apply_consent(consent.continued_by)
            if continued is not None and continued.scope == consent.scope:
                self.store.remember_continued(session, consent.continued_by)
                return consent.continued_by
        if not consent.resumable or not self._preview_worker.acquire(blocking=False):
            raise ApplyRefused("This Apply cannot continue now. Check desktop Activity.")
        try:
            plan = self._planner.rebuild(consent.scope.records, settings)
        finally:
            self._preview_worker.release()
        prepared = PreparedApply(plan, _settings_stamp(settings), ())
        if _consent_scope(session, authority, prepared) != consent.scope:
            raise ApplyRefused("The remaining files need a new confirmation in desktop Review.")

        def revalidate(_successor: str) -> None:
            current, latest = self._current(session)
            if latest != authority or _settings_stamp(current) != prepared.settings_stamp:
                raise ApplyRefused("Permission to continue this Apply changed.")

        def dispatch(successor: str) -> None:
            self.store.remember_continued(session, successor)
            self._planner.recheck(plan)
            revalidate(successor)

        run = self._runs.submit(
            plan.operation,
            plan.arguments(),
            transport=BROWSER_APPLY,
            resumed_from=run_id,
            browser_apply=BrowserApplyAdmission(
                revalidate, dispatch, consent.scope, plan.scope(), continuation_of=run_id
            ),
        )
        successor = str(run["run_id"])
        self.store.remember_continued(session, successor)
        _LOG.info(
            "browser Apply continued",
            extra={
                "origin": session.origin,
                "run_id": successor,
                "previous_run_id": run_id,
                "inventory_record_ids": plan.records,
            },
        )
        return successor


def _consent_scope(
    session: BrowserSession, authority: ApplyAuthority, prepared: PreparedApply
) -> BrowserApplyScope:
    encoded = json.dumps(
        prepared.plan.arguments(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return BrowserApplyScope(
        session.origin,
        session.generation,
        authority.revision,
        prepared.settings_stamp.hex(),
        hashlib.sha256(encoded).hexdigest(),
        prepared.plan.records,
    )


def _scope_matches(
    consent: BrowserApplyConsent, session: BrowserSession, settings: UserSettings, revision: int
) -> bool:
    scope = consent.scope
    return (
        scope.origin == session.origin
        and scope.identity == session.generation
        and scope.revision == revision
        and scope.settings_sha256 == _settings_stamp(settings).hex()
    )


def _settings_stamp(settings: UserSettings) -> bytes:
    """Bind every setting except the backup choice already fixed by browser Apply."""
    # Browser previews require a full backup. Keep the original full-file stamp across
    # a later preference change, including when continuing a previously approved run.
    bound = settings.model_copy(update={"backup_strategy": "full_file"})
    return hashlib.sha256(bound.model_dump_json().encode("utf-8")).digest()
