"""Preview and confirm an external contribution from one reviewed fingerprint."""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from beatneat.application.metadata_mutation import MetadataMutationError, capture_source_identity
from beatneat.application.provider_runtime import (
    acoustid_rate,
    create_acoustid_contribution_gateway,
)
from beatneat.audio.fingerprint import (
    MAX_FINGERPRINT_PAYLOAD_CHARS,
    ChromaprintAdapter,
    FingerprintGenerationError,
)
from beatneat.config import UserSettings
from beatneat.db.acoustid_contribution_repository import (
    ContributionJournal,
    ReviewedFingerprint,
    reviewed_fingerprint,
)
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.providers.acoustid import ProviderBlockedError
from beatneat.providers.acoustid_contribution import (
    ACOUSTID_SUBMIT_URL,
    AcoustIdSubmission,
)
from beatneat.providers.acoustid_keys import application_key_configured
from beatneat.providers.credentials import ACOUSTID_USER_KEY_REFERENCE, keyring_target

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_FINGERPRINT = re.compile(r"[A-Za-z0-9_-]+={0,2}")


@dataclass(frozen=True, slots=True)
class _Plan:
    link: ReviewedFingerprint
    submission: AcoustIdSubmission
    plan_digest: str
    payload_digest: str


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _client_reference(settings: UserSettings) -> str | None:
    if not settings.acoustid_contributions_enabled:
        raise ValueError("AcoustID contributions are turned off in Settings.")
    if not settings.online_lookup_enabled or not settings.acoustid_enabled:
        raise ValueError("Turn on online lookup and AcoustID in Settings first.")
    if not application_key_configured(settings.acoustid_credential_ref):
        raise ValueError("Store the AcoustID application API key in Settings first.")
    if not settings.acoustid_credential_ref:
        return None
    target = keyring_target(settings.acoustid_credential_ref)
    if target is None or target == keyring_target(ACOUSTID_USER_KEY_REFERENCE):
        raise ValueError(
            "Give the AcoustID application API key its own keyring reference in Settings."
        )
    return settings.acoustid_credential_ref


def _require_writes(service: AutomationService) -> None:
    if not service.derived_writes_allowed():
        raise ValueError("AcoustID contributions require the database writer to be ready.")


def _source(path: Path, link: ReviewedFingerprint, settings: UserSettings, *, preview: bool) -> str:
    try:
        before = capture_source_identity(path)
        if (before.size_bytes, before.modified_time_ns) != (link.size_bytes, link.modified_time_ns):
            raise ValueError("The audio file changed after its approved fingerprint was recorded.")
        if preview:
            result = ChromaprintAdapter(
                executable=settings.fingerprint_executable, timeout_seconds=12
            ).fingerprint(path)
            if (
                result.fingerprint != link.fingerprint
                or round(result.duration_seconds * 1000) != link.duration_ms
                or capture_source_identity(path) != before
            ):
                raise ValueError("The original fingerprint no longer matches this file.")
    except FingerprintGenerationError:
        raise ValueError(
            "Chromaprint could not verify the original fingerprint of this file."
        ) from None
    except (OSError, MetadataMutationError):
        raise ValueError(
            "The reviewed audio file is unavailable or changed while being read."
        ) from None
    return before.sha256_hex


def _plan(
    service: AutomationService, path: Path, settings: UserSettings, *, preview: bool
) -> _Plan:
    with service.session_factory() as session:
        link = reviewed_fingerprint(session, path)
    payload = link.fingerprint
    if (
        len(payload) > MAX_FINGERPRINT_PAYLOAD_CHARS
        or _FINGERPRINT.fullmatch(payload) is None
        or hashlib.sha256(payload.encode()).hexdigest() != link.fingerprint_digest
        or round(link.duration_ms / 1000) > 2**31 - 1
    ):
        raise ValueError("The saved fingerprint or duration is invalid.")
    submission = AcoustIdSubmission(
        payload, max(1, round(link.duration_ms / 1000)), link.recording_id
    )
    payload_digest = _digest(submission.fields())
    source_sha256 = _source(Path(link.path), link, settings, preview=preview)
    return _Plan(
        link,
        submission,
        _digest(
            [
                "acoustid-contribution-v1",
                ACOUSTID_SUBMIT_URL,
                link.path,
                link.size_bytes,
                link.modified_time_ns,
                source_sha256,
                link.decision_id,
                link.candidate_id,
                link.run_id,
                link.fingerprint_id,
                payload_digest,
                _client_reference(settings),
            ]
        ),
        payload_digest,
    )


def preview_contribution(service: AutomationService, path: Path) -> dict[str, object]:
    settings = service._settings()
    reference = _client_reference(settings)
    _require_writes(service)
    plan = _plan(service, path, settings, preview=True)
    _require_writes(service)
    with service.session_factory.begin() as session:
        journal = ContributionJournal(session)
        journal.lock()
        current = UserSettingsRepository(session).load()
        if _client_reference(current) != reference:
            raise ValueError("AcoustID settings changed. Open a new preview.")
        if reviewed_fingerprint(session, path) != plan.link:
            raise ValueError("The reviewed fingerprint changed. Open a new preview.")
        confirmation_id = journal.prepare(
            plan_digest=plan.plan_digest,
            payload_digest=plan.payload_digest,
            decision_id=plan.link.decision_id,
            duration_seconds=plan.submission.duration,
            recording_id=plan.submission.mbid,
            now_ms=_now_ms(),
        )
    return {
        "confirmation_id": confirmation_id,
        "path": plan.link.path,
        "destination": ACOUSTID_SUBMIT_URL,
        "fields": plan.submission.fields(),
        "authentication": (
            "AcoustID application and personal contribution keys from the credential store"
            if reference
            else "Built-in AcoustID application key and personal key from the credential store"
        ),
    }


def execute_contribution(
    service: AutomationService, path: Path, confirmation_id: str
) -> dict[str, object]:
    settings = service._settings()
    reference = _client_reference(settings)
    _require_writes(service)
    plan = _plan(service, path, settings, preview=False)
    with service.session_factory() as session:
        ContributionJournal(session).require_current(
            confirmation_id,
            plan_digest=plan.plan_digest,
            payload_digest=plan.payload_digest,
            now_ms=_now_ms(),
        )
    gateway = create_acoustid_contribution_gateway(service.session_factory, settings)
    try:
        credentials = gateway.credentials(reference)
    except ProviderBlockedError as error:
        raise ValueError(str(error)) from None
    _require_writes(service)
    with service.session_factory.begin() as session:
        journal = ContributionJournal(session)
        journal.lock()
        current = UserSettingsRepository(session).load()
        if _client_reference(current) != reference:
            raise ValueError("AcoustID settings changed. Open a new preview.")
        if reviewed_fingerprint(session, path) != plan.link:
            raise ValueError("The reviewed fingerprint changed. Open a new preview.")
        journal.claim(
            confirmation_id,
            plan_digest=plan.plan_digest,
            payload_digest=plan.payload_digest,
            now_ms=_now_ms(),
            minimum_interval_ms=math.ceil(1000 / acoustid_rate(current)),
        )
    outcome = gateway.submit(plan.submission, credentials)
    with service.session_factory.begin() as session:
        ContributionJournal(session).finish(
            confirmation_id, outcome.status, _now_ms(), outcome.submission_id
        )
    return {
        "confirmation_id": confirmation_id,
        "status": outcome.status,
        "submission_id": outcome.submission_id,
    }
