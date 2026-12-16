"""Provider keys a provider rejected, and the pause that follows (0.8.x unreleased).

Example: AcoustID answered every lookup of an intake with HTTP 400 ``{"code": 4,
"message": "invalid API key"}``: the stored key had been overwritten. Every file still made its
own request, failed on its own, and nothing told the user why. This module is the one record
of such a rejection for the keyed providers (AcoustID, Discogs, Plex):

* **A rejection** (:meth:`CredentialHealth.rejected`): the provider refused the key itself (not
  a rate limit or an outage). It is kept in memory with a digest of the refused key (a keyed
  BLAKE2 hash with a random per-process salt: never written anywhere, never shown) and in the
  provider cache (``provider-credential``; the provider, the time, the provider's own short reason
  and status, never the key or anything derived from it), so the status of every process and the
  desktop's banner show it.
* **The pause** (:meth:`CredentialHealth.paused`): while the key in use is the one that was
  refused, its provider is asked nothing; the caller fails at once with the reason
  (:data:`PAUSED_MESSAGES`). A changed key (its digest differs) is tried at once. A process that
  only knows the stored record (another process saw the rejection, or the application restarted)
  tries the key once; a second refusal pauses it in that process too.
* **The retry** (:meth:`CredentialHealth.retry_ready`): files whose lookup the provider refused
  are retried by the next ``library.process`` only once the key is known to work again: no
  rejection at all, a changed key in this process, or a successful request.
* **Recovery**: any successful request (:meth:`CredentialHealth.accepted`) or storing a new key
  through Settings (:meth:`CredentialHealth.forget`) clears the rejection everywhere.

``snapshot`` gives ``system.status``'s ``provider_credentials``: each rejected provider with
when, why, the setting to fix it and one attention line.

0.8.61: AcoustID's lines come from ``providers.acoustid_keys`` in AcoustID's own names (the
application API key and the user API key). A refused application key whose two stored keys were
the same key (``same_keys``, a yes or no the gateway compared in memory) says so.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final

from beatneat.providers.acoustid_keys import (
    ACOUSTID_APPLICATION_KEY_SETTINGS,
    ACOUSTID_USER_KEY_SETTINGS,
    acoustid_rejection_next_step,
    acoustid_rejection_problem,
    acoustid_rejection_setting,
)
from beatneat.providers.cache import ProviderCache

CACHE_PROVIDER: Final = "provider-credential"
_CACHE_KEY_PREFIX: Final = "rejected-v1:"
# How long a process trusts what it last read of the stored record before reading it again.
STORED_RECORD_SECONDS: Final = 30.0
KEYED_PROVIDERS: Final[dict[str, str]] = {
    "acoustid": "AcoustID",
    "discogs": "Discogs",
    "plex": "Plex",
}
# Where each provider's key is fixed (Settings path the banner and status name).
SETTINGS_PATHS: Final[dict[str, str]] = {
    "acoustid": ACOUSTID_APPLICATION_KEY_SETTINGS,
    "discogs": (
        "Settings > Identification and research > Online sources > Discogs catalog > Change…"
    ),
    "plex": "Settings > Plex and media servers > Connection > Plex token > Change…",
}
PAUSED_MESSAGES: Final[dict[str, str]] = {
    provider: (
        f"{label} lookups are paused: {label} rejected the stored key. Store a new key in "
        f"{SETTINGS_PATHS[provider]}; files are looked up again once the key works."
    )
    for provider, label in KEYED_PROVIDERS.items()
}


@dataclass(slots=True)
class _Rejection:
    since: datetime
    reason: str
    http_status: int | None
    code: int | None
    digest: str | None
    # 0.8.61: the two stored AcoustID keys were the same key (compared in memory, never kept).
    same_keys: bool = False


class CredentialHealth:
    """Rejected provider keys of this process and the stored record (see the module)."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._lock = threading.Lock()
        self._salt = secrets.token_bytes(16)
        self._clock = clock
        self._rejections: dict[str, _Rejection] = {}
        # provider -> (read at, the stored record's document or None)
        self._stored: dict[str, tuple[float, dict[str, Any] | None]] = {}
        # 0.8.58: provider -> when a new key was stored here (``forget``). A stored rejection
        # written before then is the replaced key's: a read-only window stores keys but cannot
        # clear the record, which the writer clears on its next successful request.
        self._replaced: dict[str, datetime] = {}

    # ---- the key's digest (memory only) -------------------------------------------------------
    def _digest(self, secret: str | None) -> str | None:
        if not secret:
            return None
        return hashlib.blake2b(
            secret.strip().encode("utf-8"), key=self._salt, digest_size=16
        ).hexdigest()

    # ---- the stored record ----------------------------------------------------------------------
    def _read_stored(self, provider: str, cache: ProviderCache | None) -> dict[str, Any] | None:
        if cache is None:
            return None
        now = self._clock()
        with self._lock:
            known = self._stored.get(provider)
        if known is not None and now - known[0] < STORED_RECORD_SECONDS:
            return known[1]
        try:
            record = cache.get(provider=CACHE_PROVIDER, key=_CACHE_KEY_PREFIX + provider)
        except Exception:  # the record is telemetry; a provider never depends on it
            record = None
        document = (
            dict(record.payload)
            if record is not None and record.payload.get("state") == "rejected"
            else None
        )
        with self._lock:
            replaced = self._replaced.get(provider)
        if document is not None and record is not None and replaced is not None:
            written = record.retrieved_at
            if written.tzinfo is None:
                written = written.replace(tzinfo=UTC)
            if written <= replaced:
                document = None
        with self._lock:
            self._stored[provider] = (now, document)
        return document

    def _write_stored(
        self, provider: str, cache: ProviderCache | None, document: dict[str, Any]
    ) -> None:
        with self._lock:
            self._stored[provider] = (
                self._clock(),
                document if document.get("state") == "rejected" else None,
            )
        if cache is None:
            return
        try:
            cache.upsert(
                provider=CACHE_PROVIDER,
                key=_CACHE_KEY_PREFIX + provider,
                payload=document,
                retrieved_at=datetime.now(UTC),
            )
        except Exception:  # never fail a provider request because the record is unwritable
            return

    # ---- events ---------------------------------------------------------------------------------
    def rejected(
        self,
        provider: str,
        *,
        secret: str | None,
        reason: str,
        http_status: int | None = None,
        code: int | None = None,
        cache: ProviderCache | None = None,
        now: datetime | None = None,
        same_keys: bool = False,
    ) -> None:
        """The provider refused ``secret`` itself: pause it (see the module).

        ``same_keys`` (AcoustID, 0.8.61): the application API key was the user API key."""

        moment = (now or datetime.now(UTC)).astimezone(UTC)
        clean = " ".join(str(reason).split())[:120] or "the key was rejected"
        digest = self._digest(secret)
        with self._lock:
            previous = self._rejections.get(provider)
            self._rejections[provider] = _Rejection(
                since=previous.since if previous is not None else moment,
                reason=clean,
                http_status=http_status,
                code=code,
                digest=digest,
                same_keys=same_keys,
            )
            since = self._rejections[provider].since
        stored = self._read_stored(provider, cache)
        # 0.8.58: another refused key is written again, so a window that stored a new key since
        # sees that this one was refused too.
        another_key = previous is not None and previous.digest != digest
        same_changed = stored is not None and bool(stored.get("same_keys")) != same_keys
        if stored is None or stored.get("reason") != clean or another_key or same_changed:
            document: dict[str, Any] = {
                "state": "rejected",
                "since": (
                    str(stored.get("since"))
                    if stored is not None and stored.get("since")
                    else since.isoformat()
                ),
                "reason": clean,
                "http_status": http_status,
                "code": code,
            }
            if same_keys:
                document["same_keys"] = True
            self._write_stored(provider, cache, document)

    def accepted(self, provider: str, *, cache: ProviderCache | None = None) -> None:
        """A request with the provider's key succeeded: the rejection is over everywhere."""

        with self._lock:
            had = self._rejections.pop(provider, None) is not None
        # The stored record is read at most every STORED_RECORD_SECONDS, so a run of successful
        # requests costs no database read each.
        if had or self._read_stored(provider, cache) is not None:
            self._write_stored(provider, cache, {"state": "accepted"})

    def forget(self, provider: str, *, cache: ProviderCache | None = None) -> None:
        """A new key was stored through Settings: clear the rejection (no request is made).

        0.8.58: ``cache`` None (a read-only window, which cannot write the record) still hides the
        replaced key's stored rejection in this process (``_replaced``)."""

        with self._lock:
            self._rejections.pop(provider, None)
            self._replaced[provider] = datetime.now(UTC)
        self._write_stored(provider, cache, {"state": "replaced"})

    # ---- questions ------------------------------------------------------------------------------
    def paused(self, provider: str, secret: str | None) -> bool:
        """Whether this process refused ``secret`` for ``provider`` (ask the provider nothing)."""

        return self._paused_rejection(provider, secret) is not None

    def paused_message(self, provider: str, secret: str) -> str | None:
        """The safe repair steps for a key that is paused in this process."""
        rejection = self._paused_rejection(provider, secret)
        if rejection is None:
            return None
        if provider == "acoustid":
            problem = acoustid_rejection_problem(
                rejection.code, http_status=rejection.http_status, same_keys=rejection.same_keys
            )
            return (
                f"AcoustID lookups are paused: {problem} Files are looked up again once the "
                "key works."
            )
        return PAUSED_MESSAGES[provider]

    def _paused_rejection(self, provider: str, secret: str | None) -> _Rejection | None:
        digest = self._digest(secret)
        with self._lock:
            rejection = self._rejections.get(provider)
        if rejection is not None and digest is not None and rejection.digest == digest:
            return rejection
        return None

    def retry_ready(
        self, provider: str, secret: str | None, *, cache: ProviderCache | None = None
    ) -> bool:
        """Whether lookups the provider refused may be retried now (see the module)."""

        if not secret:
            return False
        digest = self._digest(secret)
        with self._lock:
            rejection = self._rejections.get(provider)
        if rejection is not None:
            return rejection.digest is not None and rejection.digest != digest
        return self._read_stored(provider, cache) is None

    def snapshot(self, *, cache: ProviderCache | None = None) -> dict[str, Any]:
        """``system.status``'s ``provider_credentials``: the rejected keys and attention."""

        rejected: list[dict[str, Any]] = []
        for provider, label in KEYED_PROVIDERS.items():
            with self._lock:
                rejection = self._rejections.get(provider)
            stored = self._read_stored(provider, cache)
            if rejection is None and stored is None:
                continue
            since = (
                rejection.since.isoformat()
                if rejection is not None
                else str((stored or {}).get("since") or "")
            )
            reason = (
                rejection.reason if rejection is not None else str((stored or {}).get("reason", ""))
            )
            status = (
                rejection.http_status
                if rejection is not None
                else (stored or {}).get("http_status")
            )
            code = rejection.code if rejection is not None else (stored or {}).get("code")
            same_keys = (
                rejection.same_keys
                if rejection is not None
                else bool((stored or {}).get("same_keys"))
            )
            acoustid = provider == "acoustid"
            setting = acoustid_rejection_setting(code) if acoustid else SETTINGS_PATHS[provider]
            message = (
                f"{acoustid_rejection_problem(code, http_status=status, same_keys=same_keys)} "
                "Its lookups are paused."
                if acoustid
                else (
                    f"{label} rejected its key: {reason}. Its lookups are paused. "
                    f"Store a new key in {setting}."
                )
            )
            rejected.append(
                {
                    "provider": provider,
                    "label": label,
                    "state": "rejected",
                    "since": since or None,
                    "reason": reason,
                    "http_status": status,
                    "provider_code": code,
                    "paused_here": rejection is not None,
                    "setting": setting,
                    "same_keys": same_keys,
                    "message": message,
                }
            )
        return {
            "rejected": rejected,
            "attention": [str(item["message"]) for item in rejected],
            "next_steps": [
                acoustid_rejection_next_step(item["provider_code"])
                if item["provider"] == "acoustid"
                else f"Store a new key in {item['setting']}."
                for item in rejected
            ],
        }

    def reset(self) -> None:
        """Forget everything in memory (tests)."""

        with self._lock:
            self._rejections.clear()
            self._stored.clear()
            self._replaced.clear()


CREDENTIALS: Final = CredentialHealth()


@dataclass(frozen=True, slots=True)
class CredentialWatch:
    """A keyed provider client's key, for ``JsonHttpClient``'s ``credential_watch``: a refused
    key (``credential_rejected``) is recorded and pauses the client, a success clears it.
    The key stays in memory for the client's life only, as the client's own headers do."""

    provider: str
    secret: str = field(repr=False)
    cache: ProviderCache | None = field(default=None, repr=False)
    health: CredentialHealth = field(default=CREDENTIALS, repr=False)


__all__ = [
    "ACOUSTID_USER_KEY_SETTINGS",
    "CACHE_PROVIDER",
    "CREDENTIALS",
    "KEYED_PROVIDERS",
    "PAUSED_MESSAGES",
    "SETTINGS_PATHS",
    "CredentialHealth",
    "CredentialWatch",
]
