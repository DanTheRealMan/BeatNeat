"""Conservative AcoustID fingerprint lookup gateway."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final, Literal, TypedDict
from urllib.parse import urlencode
from uuid import UUID

from beatneat import __version__
from beatneat.providers.acoustid_keys import (
    ACOUSTID_APPLICATION_KEY_DESCRIPTION,
    ACOUSTID_APPLICATION_KEY_LABEL,
    ACOUSTID_APPLICATION_KEY_LINK,
    ACOUSTID_APPLICATION_KEY_SETTINGS,
    ACOUSTID_APPLICATION_KEY_URL,
    ACOUSTID_MIX_UP_HINT,
    ACOUSTID_SAME_KEYS_MESSAGE,
    ACOUSTID_SETTINGS_SECTION,
    ACOUSTID_USER_KEY_DESCRIPTION,
    ACOUSTID_USER_KEY_LABEL,
    ACOUSTID_USER_KEY_LINK,
    ACOUSTID_USER_KEY_SETTINGS,
    ACOUSTID_USER_KEY_URL,
    acoustid_key_test_problem,
    acoustid_keys_match,
    acoustid_rejection_next_step,
    acoustid_rejection_problem,
    acoustid_rejection_setting,
    acoustid_rejection_title,
    acoustid_rejection_words,
    acoustid_stored_keys_match,
    resolve_application_key,
)
from beatneat.providers.cache import ProviderCache
from beatneat.providers.credential_health import CREDENTIALS, CredentialHealth
from beatneat.providers.credentials import (
    ACOUSTID_USER_KEY_REFERENCE,
    CredentialResolutionError,
    CredentialResolver,
    SecureCredentialResolver,
    keyring_target,
)
from beatneat.providers.http import (
    HttpRequest,
    HttpResponse,
    JsonHttpClient,
    ProviderErrorReason,
    ProviderHttpError,
    ProviderResponseError,
)

_ACOUSTID_LOOKUP_URL = "https://api.acoustid.org/v2/lookup"
_USER_AGENT = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
_MAX_RESULTS_PER_LOOKUP = 256
_MAX_RECORDINGS_PER_RESULT = 256
_MAX_CREDENTIAL_CHARACTERS = 256
_MAX_FINGERPRINT_CHARACTERS = 1_000_000
# 0.8.x (unreleased): AcoustID's error codes (https://acoustid.org/webservice) by what they
# mean. The key: 4 invalid API key, 6 invalid user API key, 17 unknown application. A quota: 14
# too many requests. The service: 5 internal error, 13 service unavailable. Anything else (3
# invalid fingerprint, 8 invalid duration ...) refuses this one request.
ACOUSTID_KEY_ERROR_CODES: Final[frozenset[int]] = frozenset({4, 6, 17})
ACOUSTID_QUOTA_ERROR_CODES: Final[frozenset[int]] = frozenset({14})
ACOUSTID_SERVICE_ERROR_CODES: Final[frozenset[int]] = frozenset({5, 13})
_ERROR_DOCUMENT_BYTES = 4_096
_USER_KEY_REQUIRED_FROM = datetime(2027, 1, 1, tzinfo=UTC)


class ProviderBlockedError(RuntimeError):
    """Provider work cannot start until a local prerequisite is configured."""


class AcoustIdUserKeyUnavailableError(ProviderBlockedError):
    """A personal key is needed before sending an uncached fingerprint lookup."""


class AcoustIdUserKeyStatus(TypedDict):
    """Whether a usable personal key is stored, without its value."""

    state: Literal["set", "missing"]
    message: str
    get_key_url: str


def resolve_acoustid_client_key(credentials: CredentialResolver, reference: str | None) -> str:
    """Resolve and validate the application key without reading the personal key slot."""
    if reference and keyring_target(reference) == keyring_target(ACOUSTID_USER_KEY_REFERENCE):
        raise ProviderBlockedError(
            f"The {ACOUSTID_APPLICATION_KEY_LABEL} needs its own keyring reference, apart from "
            "the user API key."
        )
    try:
        key = resolve_application_key(credentials, reference)
    except CredentialResolutionError as error:
        raise ProviderBlockedError("AcoustID credential store is unavailable.") from error
    if key is None:
        raise ProviderBlockedError(
            f"AcoustID credential is not configured: store the {ACOUSTID_APPLICATION_KEY_LABEL} "
            f"in {ACOUSTID_APPLICATION_KEY_SETTINGS}."
        )
    if not key.strip() or len(key) > _MAX_CREDENTIAL_CHARACTERS:
        raise ProviderBlockedError(
            f"AcoustID credential is invalid: store the {ACOUSTID_APPLICATION_KEY_LABEL} again."
        )
    return key.strip()


def resolve_acoustid_user_key(credentials: CredentialResolver) -> str | None:
    """Read the same personal key used for submissions."""
    key = credentials.resolve(ACOUSTID_USER_KEY_REFERENCE)
    if key is None or len(key) > _MAX_CREDENTIAL_CHARACTERS:
        return None
    return key.strip() or None


def acoustid_key_matches_stored(secret: str, reference: str | None) -> bool:
    """Whether ``secret`` is the key already stored at ``reference`` (0.8.61).

    Settings asks before it stores one AcoustID key whether it is the other one (the most common
    mix-up). The stored key is read with this module's resolver and compared with
    ``acoustid_keys_match`` (hashes in memory, constant time); neither key is shown or kept."""

    if not reference or keyring_target(reference.strip()) is None:
        return False
    try:
        stored = SecureCredentialResolver().resolve(reference.strip())
    except CredentialResolutionError:
        return False
    return acoustid_keys_match(secret, stored)


def acoustid_lookup_key_identity(client_key: str, user_key: str) -> str:
    """Bind the rejection pause to both keys for the in-memory credential digest."""
    return f"{len(client_key)}:{client_key}{user_key}"


def acoustid_user_key_requirement(*, now: datetime | None = None) -> str:
    """Describe AcoustID's policy without checking the credential store."""

    return (
        "AcoustID will require your user API key for lookups from January 1, 2027."
        if _as_utc(now or datetime.now(UTC)) < _USER_KEY_REQUIRED_FROM
        else "AcoustID requires your user API key for lookups."
    )


def _user_key_message(*, key_set: bool, now: datetime, store_unavailable: bool = False) -> str:
    requirement = acoustid_user_key_requirement(now=now)
    if key_set:
        return f"{ACOUSTID_USER_KEY_LABEL}: set. {requirement}"
    problem = " The credential store is unavailable." if store_unavailable else ""
    return (
        f"{ACOUSTID_USER_KEY_LABEL}: missing. Fingerprint lookups are paused.{problem} "
        f"{requirement} In {ACOUSTID_SETTINGS_SECTION} > {ACOUSTID_USER_KEY_LABEL}, choose "
        f"Connect account… or use Enter a key… to paste your key from {ACOUSTID_USER_KEY_URL}."
    )


def acoustid_user_key_status(*, now: datetime | None = None) -> AcoustIdUserKeyStatus:
    """Read local personal key readiness without contacting AcoustID."""
    store_unavailable = False
    try:
        key_set = resolve_acoustid_user_key(SecureCredentialResolver()) is not None
    except CredentialResolutionError:
        key_set = False
        store_unavailable = True
    return {
        "state": "set" if key_set else "missing",
        "message": _user_key_message(
            key_set=key_set, now=now or datetime.now(UTC), store_unavailable=store_unavailable
        ),
        "get_key_url": ACOUSTID_USER_KEY_URL,
    }


class ProviderCredentialRejectedError(ProviderBlockedError):
    """The provider rejected the stored key, or its lookups are paused because it did
    (0.8.x unreleased). The file stays retryable: it is looked up again once the key works."""

    def __init__(self, message: str, *, http_status: int | None = None) -> None:
        super().__init__(message)
        self.http_status = http_status


def acoustid_error_reason(
    response: HttpResponse,
) -> tuple[ProviderErrorReason | None, int | None]:
    """What AcoustID's refusal means, from its status and its error document's code.

    Only the code is read (``{"status": "error", "error": {"code": 4, "message": "invalid API
    key"}}``, or the code at the top level); the body is never kept.
    """

    code: int | None = None
    if response.body and len(response.body) <= _ERROR_DOCUMENT_BYTES:
        try:
            document = json.loads(response.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            document = None
        if isinstance(document, dict):
            nested = document.get("error")
            raw = nested.get("code") if isinstance(nested, dict) else document.get("code")
            if isinstance(raw, int) and not isinstance(raw, bool) and 0 <= raw < 1000:
                code = raw
    if code in ACOUSTID_KEY_ERROR_CODES or response.status in {401, 403}:
        return "credential_rejected", code
    if code in ACOUSTID_QUOTA_ERROR_CODES or response.status == 429:
        return "rate_limited", code
    if code in ACOUSTID_SERVICE_ERROR_CODES or response.status >= 500:
        return "provider_error", code
    if response.status == 400:
        return "request_rejected", code
    return None, code


def _rejection_words(error: ProviderHttpError) -> tuple[str, str]:
    """(the short reason, the status words) of a rejected AcoustID key; never the key."""

    return acoustid_rejection_words(error.provider_code, error.status)


@dataclass(frozen=True, slots=True)
class AcoustIdMatch:
    """One AcoustID result and its linked MusicBrainz recording identifiers."""

    acoustid_id: str
    score: float
    recording_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AcoustIdLookup:
    """Parsed AcoustID lookup plus cache provenance."""

    matches: tuple[AcoustIdMatch, ...]
    retrieved_at: datetime
    from_cache: bool


class AcoustIdGateway:
    """POST fingerprints to AcoustID with credential gating and SQLite caching."""

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        cache: ProviderCache,
        credentials: CredentialResolver,
        credential_reference: str | None,
        now: Callable[[], datetime],
        cache_days: int | None = 30,
        credential_health: CredentialHealth | None = None,
    ) -> None:
        if cache_days is not None and cache_days < 1:
            raise ValueError("AcoustID cache duration must be at least one day.")
        # 0.8.x (unreleased): a rejected key pauses lookups until the key changes.
        self._credential_health = credential_health or CREDENTIALS
        self._http_client = http_client
        self._cache = cache
        self._credentials = credentials
        self._credential_reference = credential_reference
        self._now = now
        self._cache_days = cache_days

    def lookup(
        self,
        *,
        fingerprint: str,
        duration_seconds: float,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> AcoustIdLookup:
        """Return conservative recording links without treating a score as identification."""
        payload = fingerprint.strip()
        if not payload:
            raise ValueError("Fingerprint must not be blank.")
        if len(payload) > _MAX_FINGERPRINT_CHARACTERS:
            raise ValueError("Fingerprint exceeded the safe length limit.")
        if (
            isinstance(duration_seconds, bool)
            or not math.isfinite(duration_seconds)
            or duration_seconds <= 0
        ):
            raise ValueError("Fingerprint duration must be a positive finite value.")
        client_key = resolve_acoustid_client_key(self._credentials, self._credential_reference)
        health = self._credential_health

        duration = max(1, round(duration_seconds))
        cache_key = _cache_key(payload, duration)
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="acoustid", key=cache_key, now=timestamp)
        if cached is not None:
            return AcoustIdLookup(
                matches=_parse_matches(cached.payload),
                retrieved_at=cached.retrieved_at,
                from_cache=True,
            )

        try:
            user_key = resolve_acoustid_user_key(self._credentials)
        except CredentialResolutionError:
            raise AcoustIdUserKeyUnavailableError(
                _user_key_message(key_set=False, now=timestamp, store_unavailable=True)
            ) from None
        if user_key is None:
            raise AcoustIdUserKeyUnavailableError(_user_key_message(key_set=False, now=timestamp))
        key_identity = acoustid_lookup_key_identity(client_key, user_key)
        paused_message = health.paused_message("acoustid", key_identity)
        if paused_message is not None:
            raise ProviderCredentialRejectedError(paused_message)
        body = urlencode(
            {
                "client": client_key,
                "user": user_key,
                "duration": str(duration),
                "fingerprint": payload,
                "meta": "recordings",
                "format": "json",
            }
        ).encode("ascii")
        try:
            response = self._http_client.request_json(
                HttpRequest(
                    method="POST",
                    url=_ACOUSTID_LOOKUP_URL,
                    headers={
                        "Accept": "application/json",
                        "Content-Type": "application/x-www-form-urlencoded",
                        "User-Agent": _USER_AGENT,
                    },
                    body=body,
                    timeout=20,
                    is_cancelled=is_cancelled,
                )
            )
        except ProviderHttpError as error:
            if error.provider_reason != "credential_rejected":
                raise
            reason, words = _rejection_words(error)
            # 0.8.61: a refused key is compared with the other stored key in memory (hashes,
            # constant time): the same key in both rows is the most common mix-up.
            same_keys = acoustid_keys_match(client_key, user_key)
            health.rejected(
                "acoustid",
                secret=key_identity,
                reason=f"{reason} ({words})",
                http_status=error.status,
                code=error.provider_code,
                cache=self._cache,
                same_keys=same_keys,
            )
            problem = acoustid_rejection_problem(
                error.provider_code, http_status=error.status, same_keys=same_keys
            )
            raise ProviderCredentialRejectedError(
                f"{problem} Lookups are paused until a key changes; this file is looked up again "
                "once the key works.",
                http_status=error.status,
            ) from error
        if response.get("status") != "ok":
            raise ProviderResponseError("AcoustID returned a non-success response.")
        health.accepted("acoustid", cache=self._cache)
        matches = _parse_matches(response)
        cache_record = self._cache.upsert(
            provider="acoustid",
            key=cache_key,
            payload=_normalized_cache_payload(matches),
            retrieved_at=timestamp,
            expires_at=(
                None if self._cache_days is None else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return AcoustIdLookup(
            matches=matches,
            retrieved_at=cache_record.retrieved_at,
            from_cache=False,
        )


def _cache_key(fingerprint: str, duration: int) -> str:
    digest = hashlib.sha256(f"{duration}\0{fingerprint}".encode()).hexdigest()
    return f"fingerprint:recordings-only-v1:{digest}"


def _normalized_cache_payload(matches: tuple[AcoustIdMatch, ...]) -> dict[str, object]:
    """Return only parsed provider facts; never persist the untrusted response envelope."""
    return {
        "status": "ok",
        "results": [
            {
                "id": match.acoustid_id,
                "score": match.score,
                "recordings": [{"id": recording_id} for recording_id in match.recording_ids],
            }
            for match in matches
        ],
    }


def _parse_matches(payload: Mapping[str, object]) -> tuple[AcoustIdMatch, ...]:
    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        raise ProviderResponseError("AcoustID response results must be a list.")
    if len(raw_results) > _MAX_RESULTS_PER_LOOKUP:
        raise ProviderResponseError("AcoustID response contains too many results.")
    matches: list[AcoustIdMatch] = []
    for raw_result in raw_results:
        if not isinstance(raw_result, Mapping):
            raise ProviderResponseError("AcoustID result entries must be objects.")
        acoustid_id = raw_result.get("id")
        score = raw_result.get("score")
        if (
            not isinstance(acoustid_id, str)
            or isinstance(score, bool)
            or not isinstance(score, (float, int))
        ):
            raise ProviderResponseError("AcoustID result identity or score is invalid.")
        canonical_acoustid_id = _canonical_uuid(acoustid_id, provider="AcoustID")
        try:
            normalized_score = float(score)
        except (OverflowError, ValueError) as error:
            raise ProviderResponseError("AcoustID result score is invalid.") from error
        if not math.isfinite(normalized_score) or not 0 <= normalized_score <= 1:
            raise ProviderResponseError("AcoustID result score is outside the valid range.")
        recording_ids: list[str] = []
        raw_recordings = raw_result.get("recordings")
        if raw_recordings is not None and not isinstance(raw_recordings, list):
            raise ProviderResponseError("AcoustID result recordings must be a list.")
        if isinstance(raw_recordings, list):
            if len(raw_recordings) > _MAX_RECORDINGS_PER_RESULT:
                raise ProviderResponseError("AcoustID result contains too many recordings.")
            for raw_recording in raw_recordings:
                if not isinstance(raw_recording, Mapping):
                    raise ProviderResponseError("AcoustID recording entries must be objects.")
                recording_id = raw_recording.get("id")
                if not isinstance(recording_id, str):
                    raise ProviderResponseError("AcoustID recording identity is invalid.")
                recording_ids.append(_canonical_uuid(recording_id, provider="MusicBrainz"))
        matches.append(
            AcoustIdMatch(
                acoustid_id=canonical_acoustid_id,
                score=normalized_score,
                recording_ids=tuple(dict.fromkeys(recording_ids)),
            )
        )
    return tuple(sorted(matches, key=lambda match: (-match.score, match.acoustid_id)))


def _canonical_uuid(value: str, *, provider: str) -> str:
    try:
        return str(UUID(value))
    except (ValueError, AttributeError) as error:
        raise ProviderResponseError(f"{provider} identity must be a UUID.") from error


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


__all__ = [
    "ACOUSTID_APPLICATION_KEY_DESCRIPTION",
    "ACOUSTID_APPLICATION_KEY_LABEL",
    "ACOUSTID_APPLICATION_KEY_LINK",
    "ACOUSTID_APPLICATION_KEY_SETTINGS",
    "ACOUSTID_APPLICATION_KEY_URL",
    "ACOUSTID_KEY_ERROR_CODES",
    "ACOUSTID_MIX_UP_HINT",
    "ACOUSTID_QUOTA_ERROR_CODES",
    "ACOUSTID_SAME_KEYS_MESSAGE",
    "ACOUSTID_SERVICE_ERROR_CODES",
    "ACOUSTID_USER_KEY_DESCRIPTION",
    "ACOUSTID_USER_KEY_LABEL",
    "ACOUSTID_USER_KEY_LINK",
    "ACOUSTID_USER_KEY_SETTINGS",
    "ACOUSTID_USER_KEY_URL",
    "AcoustIdGateway",
    "AcoustIdLookup",
    "AcoustIdMatch",
    "AcoustIdUserKeyStatus",
    "AcoustIdUserKeyUnavailableError",
    "ProviderBlockedError",
    "ProviderCredentialRejectedError",
    "acoustid_error_reason",
    "acoustid_key_matches_stored",
    "acoustid_key_test_problem",
    "acoustid_keys_match",
    "acoustid_lookup_key_identity",
    "acoustid_rejection_next_step",
    "acoustid_rejection_problem",
    "acoustid_rejection_setting",
    "acoustid_rejection_title",
    "acoustid_rejection_words",
    "acoustid_stored_keys_match",
    "acoustid_user_key_requirement",
    "acoustid_user_key_status",
    "resolve_acoustid_client_key",
    "resolve_acoustid_user_key",
]
