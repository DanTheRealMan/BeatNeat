"""Process-local ownership of an AcoustID approval and its pending credential."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from math import ceil
from threading import TIMEOUT_MAX, Event, RLock, Timer, current_thread
from time import monotonic as monotonic_clock
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from beatneat.application.provider_runtime import create_acoustid_link_gateway
from beatneat.providers.acoustid import ProviderBlockedError, resolve_acoustid_client_key
from beatneat.providers.acoustid_keys import ACOUSTID_SAME_KEYS_MESSAGE, acoustid_keys_match
from beatneat.providers.acoustid_link import (
    AcoustIdLinkError,
    AcoustIdLinkRateLimited,
    AcoustIdLinkUnavailable,
)
from beatneat.providers.credentials import (
    ACOUSTID_USER_KEY_REFERENCE,
    CredentialResolutionError,
    CredentialStorageError,
    SecureCredentialResolver,
    store_keyring_secret,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from beatneat.config import UserSettings
    from beatneat.providers.acoustid_link import AcoustIdLinkGateway, AcoustIdLinkRequest
    from beatneat.providers.credentials import CredentialResolver


_TERMINAL_MESSAGES = {
    "approved": "AcoustID user API key linked.",
    "declined": "The AcoustID approval was declined.",
    "expired": "The approval link expired. Request a new link to try again.",
    "revoked": "AcoustID revoked the approval.",
    "unknown": "There is no matching AcoustID approval.",
    "cancelled": "The AcoustID approval was cancelled.",
    "failed": "The AcoustID approval failed. Request a new link to try again.",
}
_WAIT = "Approve the link in your browser."
_CHANGE = "An AcoustID credential changed. Request a new link to try again."
_QUOTA = "AcoustID is rate limiting approvals. Wait before trying again."
_UNREACHABLE = "AcoustID can't be reached right now. BeatNeat keeps trying until the link expires."
_POLL_INTERVAL = 3.0
_MAX_INTERVAL = 60.0
TerminalState = Literal[
    "approved", "declined", "expired", "revoked", "unknown", "cancelled", "failed"
]


@dataclass(slots=True)
class _PendingLink:
    link_id: str
    request: AcoustIdLinkRequest = field(repr=False)
    application_mark: bytes = field(repr=False)
    user_mark: bytes | None = field(repr=False)
    expires_at: datetime
    deadline: float
    next_poll: float
    interval: float = _POLL_INTERVAL
    message: str = _WAIT
    stop: Event = field(default_factory=Event)
    timer: Timer | None = None
    polling: bool = False
    saving: bool = False
    result: dict[str, Any] | None = None


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _mark(secret: str) -> bytes:
    return hashlib.sha256(secret.encode("utf-8", errors="surrogatepass")).digest()


def _terminal(
    status: TerminalState, *, link_id: str | None = None, message: str | None = None
) -> dict[str, Any]:
    result = {"status": status, "message": message or _TERMINAL_MESSAGES[status]}
    if link_id is not None:
        result["link_id"] = link_id
    return result


class AcoustIdLinkSession:
    """Own at most one approval. Only a current, allowed provider approval writes the key."""

    def __init__(
        self,
        *,
        gateway_factory: Callable[
            [UserSettings], AcoustIdLinkGateway
        ] = create_acoustid_link_gateway,
        credentials: CredentialResolver | None = None,
        store_secret: Callable[[str, str], None] = store_keyring_secret,
        now: Callable[[], datetime] = _utc_now,
        monotonic: Callable[[], float] = monotonic_clock,
    ) -> None:
        self._gateway_factory = gateway_factory
        self._credentials = credentials if credentials is not None else SecureCredentialResolver()
        self._store_secret = store_secret
        self._now = now
        self._monotonic = monotonic
        self._lock = RLock()
        self._closed = False
        self._starting: Event | None = None
        self._start_after = 0.0
        self._pending: _PendingLink | None = None
        self._last: dict[str, Any] | None = None

    def start(
        self, settings: UserSettings, *, is_cancelled: Callable[[], bool] | None = None
    ) -> dict[str, Any]:
        with self._lock:
            if self._closed or (is_cancelled is not None and is_cancelled()):
                return _terminal("cancelled")
            if self._pending is not None:
                self._expire(self._pending)
            if self._starting is not None or self._pending is not None:
                return _terminal("failed", message="An AcoustID link request is already active.")
            if self._monotonic() < self._start_after:
                return _terminal("failed", message=_QUOTA)
            stop = self._starting = Event()

        def stopped() -> bool:
            return stop.is_set() or (is_cancelled is not None and is_cancelled())

        try:
            application_key = self._application_key(settings)
            previous = self._credentials.resolve(ACOUSTID_USER_KEY_REFERENCE)
            if acoustid_keys_match(application_key, previous):
                return _terminal("failed", message=ACOUSTID_SAME_KEYS_MESSAGE)
            request = self._gateway_factory(settings).request_link(
                application_key, is_cancelled=stopped
            )
            with self._lock:
                if stopped():
                    return _terminal("cancelled")
                # Never show or poll a returned copy of an already stored key.
                if (
                    previous
                    and previous.strip()
                    and (
                        acoustid_keys_match(request.key, previous)
                        or previous.strip().casefold() in request.code.casefold()
                    )
                ):
                    return _terminal("failed")
                remaining = (request.expires_at - self._now()).total_seconds()
                if remaining <= 0:
                    return _terminal("expired")
                monotonic = self._monotonic()
                link = _PendingLink(
                    link_id=uuid4().hex,
                    request=request,
                    application_mark=_mark(application_key),
                    user_mark=_mark(previous) if previous is not None else None,
                    expires_at=request.expires_at,
                    deadline=monotonic + remaining,
                    next_poll=monotonic + _POLL_INTERVAL,
                )
                self._pending = link
                self._schedule_expiry(link)
                return self._public_pending(link)
        except AcoustIdLinkRateLimited:
            with self._lock:
                self._start_after = self._monotonic() + _MAX_INTERVAL
            return _terminal("cancelled") if stopped() else _terminal("failed", message=_QUOTA)
        except ProviderBlockedError as error:
            return _terminal("cancelled") if stopped() else _terminal("failed", message=str(error))
        except CredentialResolutionError:
            return _terminal("cancelled") if stopped() else self._credential_unavailable()
        except AcoustIdLinkError:
            return _terminal("cancelled") if stopped() else _terminal("failed")
        finally:
            with self._lock:
                self._starting = None

    def poll(
        self,
        link_id: str,
        settings: UserSettings,
        *,
        allow_store: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            link = self._pending
            if link is None or link.link_id != link_id:
                if self._last is not None and self._last["link_id"] == link_id:
                    return self._last.copy()
                return _terminal("unknown")
            if self._expire(link):
                return self._result(link)
            if link.polling or self._monotonic() < link.next_poll:
                return self._public_pending(link)
            link.polling = True

        try:
            return self._check_status(link, settings, allow_store)
        finally:
            with self._lock:
                link.polling = False

    def cancel(self, link_id: str) -> dict[str, Any]:
        with self._lock:
            link = self._pending
            if link is None or link.link_id != link_id:
                if self._last is not None and self._last["link_id"] == link_id:
                    return self._last.copy()
                return _terminal("unknown")
            if self._expire(link):
                return self._result(link)
            if link.saving:
                return self._public_pending(link)
            return self._finish(link, "cancelled")

    def close(self) -> None:
        """Abandon this session and signal any request still in flight."""
        with self._lock:
            self._closed = True
            if self._starting is not None:
                self._starting.set()
            if self._pending is not None and not self._pending.saving:
                self._finish(self._pending, "cancelled")

    def _application_key(self, settings: UserSettings) -> str:
        return resolve_acoustid_client_key(self._credentials, settings.acoustid_credential_ref)

    def _user_mark(self) -> bytes | None:
        stored = self._credentials.resolve(ACOUSTID_USER_KEY_REFERENCE)
        return None if stored is None else _mark(stored)

    @staticmethod
    def _credential_unavailable() -> dict[str, Any]:
        return _terminal("failed", message="The AcoustID credential store is unavailable.")

    def _check_status(
        self, link: _PendingLink, settings: UserSettings, allow_store: Callable[[], bool] | None
    ) -> dict[str, Any]:
        try:
            application_key = self._application_key(settings)
            if _mark(application_key) != link.application_mark:
                return self._refuse(link, _CHANGE)
            status = self._gateway_factory(settings).link_status(
                application_key, link.request.key, is_cancelled=link.stop.is_set
            )
        except (AcoustIdLinkRateLimited, AcoustIdLinkUnavailable) as error:
            if refusal := self._check_access(link, settings, allow_store):
                return refusal
            with self._lock:
                if self._expire(link):
                    return self._result(link)
                link.interval = min(link.interval * 2, _MAX_INTERVAL)
                link.next_poll = self._monotonic() + link.interval
                link.message = (
                    _QUOTA if isinstance(error, AcoustIdLinkRateLimited) else _UNREACHABLE
                )
                return self._public_pending(link)
        except ProviderBlockedError:
            return self._refuse(link, _CHANGE)
        except AcoustIdLinkError:
            return self._refuse(link)

        with self._lock:
            if self._expire(link):
                return self._result(link)
            if status.expires_at is not None and status.expires_at < link.expires_at:
                link.expires_at = status.expires_at
                remaining = (link.expires_at - self._now()).total_seconds()
                link.deadline = min(link.deadline, self._monotonic() + remaining)
                if self._expire(link):
                    return self._result(link)
                self._schedule_expiry(link)
            if status.state == "pending":
                link.interval = _POLL_INTERVAL
                link.next_poll = self._monotonic() + link.interval
                link.message = _WAIT
                return self._public_pending(link)
            if status.state != "approved":
                return self._finish(link, status.state)

        return self._save_approved_key(link, settings, allow_store)

    def _check_access(
        self, link: _PendingLink, settings: UserSettings, allow_store: Callable[[], bool] | None
    ) -> dict[str, Any] | None:
        with self._lock:
            if self._expire(link):
                return self._result(link)
        # The writer check can wait on settings. Compare both keyring entries afterwards
        # so an intervening manual change wins.
        allowed = allow_store is None or allow_store()
        with self._lock:
            if self._expire(link):
                return self._result(link)
            if not allowed:
                return self._finish(
                    link, "failed", message="The AcoustID user API key cannot be saved right now."
                )
        try:
            if (
                _mark(self._application_key(settings)) != link.application_mark
                or self._user_mark() != link.user_mark
            ):
                return self._refuse(link, _CHANGE)
        except ProviderBlockedError:
            return self._refuse(link, _CHANGE)
        except CredentialResolutionError:
            return self._refuse(link, "The AcoustID credential store is unavailable.")
        return None

    def _save_approved_key(
        self, link: _PendingLink, settings: UserSettings, allow_store: Callable[[], bool] | None
    ) -> dict[str, Any]:
        if refusal := self._check_access(link, settings, allow_store):
            return refusal
        with self._lock:
            if self._expire(link):
                return self._result(link)
            link.saving = True
        # The verified, authorized keyring write has begun. Cancellation is available
        # before this point, while the approval or the writer check is still pending.
        try:
            self._store_secret(ACOUSTID_USER_KEY_REFERENCE, link.request.key)
        except (CredentialStorageError, ValueError):
            with self._lock:
                return self._finish(
                    link, "failed", message="The AcoustID user API key could not be saved."
                )
        with self._lock:
            return self._finish(link, "approved")

    def _remaining(self, link: _PendingLink) -> float:
        return max(
            0.0,
            min(link.deadline - self._monotonic(), (link.expires_at - self._now()).total_seconds()),
        )

    def _schedule_expiry(self, link: _PendingLink) -> None:
        if link.timer is not None:
            link.timer.cancel()
        timer = Timer(min(self._remaining(link), TIMEOUT_MAX), self._on_expiry, args=(link,))
        timer.daemon = True
        link.timer = timer
        timer.start()

    def _on_expiry(self, link: _PendingLink) -> None:
        with self._lock:
            if link.timer is current_thread() and not self._expire(link) and not link.saving:
                self._schedule_expiry(link)

    def _expire(self, link: _PendingLink) -> bool:
        if link.result is not None:
            return True
        if not link.saving and self._remaining(link) == 0:
            self._finish(link, "expired")
            return True
        return False

    def _result(self, link: _PendingLink) -> dict[str, Any]:
        if link.result is None:
            raise RuntimeError("The AcoustID approval has no terminal result.")
        return link.result.copy()

    def _refuse(self, link: _PendingLink, message: str | None = None) -> dict[str, Any]:
        with self._lock:
            if self._expire(link):
                return self._result(link)
            return self._finish(link, "failed", message=message)

    def _finish(
        self, link: _PendingLink, status: TerminalState, *, message: str | None = None
    ) -> dict[str, Any]:
        link.stop.set()
        if link.timer is not None:
            link.timer.cancel()
            link.timer = None
        link.result = self._last = _terminal(status, link_id=link.link_id, message=message)
        self._pending = None
        return self._result(link)

    def _public_pending(self, link: _PendingLink) -> dict[str, Any]:
        remaining = self._remaining(link)
        wait = max(_POLL_INTERVAL if link.polling else 0.0, link.next_poll - self._monotonic())
        # While the authorized keyring write finishes, avoid a busy loop at expiry.
        poll_after = wait if link.saving else min(remaining, wait)
        return {
            "status": "pending",
            "link_id": link.link_id,
            "url": link.request.url,
            "code": link.request.code,
            "expires_at": link.expires_at.isoformat(),
            "seconds_left": ceil(remaining),
            "poll_after": poll_after,
            "message": link.message,
        }
