"""Launch codes, bootstrap nonces and browser sessions of Review in a browser (0.8.62, T0913).

Everything here lives in the automation server's memory only: a restart, turning the feature
off, a mode change and a change of the configured full-access credential end every launch and
session. Nothing secret is stored in the clear: codes, nonces, cookies and proofs are kept as
SHA-256 digests, compared in constant time, and never logged.

* **Authority** (0.8.62 hardening, T0976). Every launch and session is bound to two values the
  server observes as it reads its settings (:meth:`BrowserSessionStore.observe`): the
  **generation** of the configured full-access credential (a non-secret digest) and the saved
  **authorization revision** (``db/settings_repository``), which every saved change of the
  mode, and every save that turns Control jobs from browser Review off, increases in the
  database. A change of either ends every launch, nonce and session at once. Because the
  revision is saved, a session that made no request while the mode was lower still cannot
  sign in when the earlier mode returns.
* **Queued writes** re-check their session when the single writer takes them
  (:meth:`BrowserSessionStore.recheck`): one queued before a sign-out, a revocation or a
  narrowing never starts.

* **A launch** (``mint_launch``) is minted for the desktop or the terminal by the API server's
  native-only broker. Its random code lives 60 seconds, is single use, and is bound to one
  exact Review origin, the permissions granted at that moment and the server's authentication
  generation. The launcher carries it in the URL fragment only.
* **A bootstrap nonce** (``issue_nonce``) is embedded in the sign-in page; the exchange must
  present it with the code, from the same origin, within its short life.
* **A session** (``exchange``) is a fresh opaque cookie (``HttpOnly``, ``SameSite=Strict``,
  ``Path=/review``) plus an independent proof the page keeps in its tab and sends in a header.
  Private requests need both: a stolen cookie alone grants nothing. A new launch in the same
  browser profile and origin replaces the session the browser presented, and that tab is told
  Review was opened in another tab.
* **Limits.** The session ends at its lifetime (``browser_review_session_hours``) and after its
  idle limit (``browser_review_idle_minutes``) without user activity; a background feed never
  counts as activity. Shortening either setting takes effect at the next request.
* **Permissions** are a default-deny set: ``view``, ``decide``, ``jobs``, ``apply``. Apply uses
  a separate desktop-bound launch. Each request intersects the session's grant with what the
  current settings allow; extra permission needs a new launch.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Final

VIEW: Final = "view"
DECIDE: Final = "decide"
JOBS: Final = "jobs"
# A separate native launch may request file Apply when the current policy permits it.
APPLY: Final = "apply"
PERMISSIONS: Final = frozenset({VIEW, DECIDE, JOBS, APPLY})

LAUNCH_SECONDS: Final = 60.0
NONCE_SECONDS: Final = 120.0
MAX_LAUNCHES: Final = 16
MAX_NONCES: Final = 128
MAX_SESSIONS: Final = 32
MAX_TOMBSTONES: Final = 256
MAX_SKIPPED: Final = 5_000
MODES: Final = ("off", "view_only", "decisions")

# Plain words for each reason a request is refused (the page shows them as text).
REFUSALS: Final[dict[str, str]] = {
    "missing": "Open Review from BeatNeat to sign in.",
    "proof": "This tab is not signed in. Open Review again from BeatNeat.",
    "origin": "This tab is not signed in. Open Review again from BeatNeat.",
    "signed_out": "You signed out of Review. Open Review again from BeatNeat.",
    "replaced": "Review was opened in another tab.",
    "expired": "Your Review session has ended. Open Review again from BeatNeat.",
    "idle": "Your Review session ended after a period without use. Open Review again from "
    "BeatNeat.",
    "revoked": "Browser sessions were signed out. Open Review again from BeatNeat.",
    "mode": "Review in a browser changed in Settings. Open Review again from BeatNeat.",
    "off": "Review in a browser is off. Turn it on in BeatNeat's Settings.",
    "launch_expired": "This link has expired. Open Review again from BeatNeat.",
    "nonce": "This sign-in page has expired. Open Review again from BeatNeat.",
}


class SessionRefused(Exception):
    """A launch, an exchange or a session was refused; ``reason`` is a key of ``REFUSALS``."""

    def __init__(self, reason: str) -> None:
        super().__init__(REFUSALS.get(reason, REFUSALS["missing"]))
        self.reason = reason
        self.message = REFUSALS.get(reason, REFUSALS["missing"])


def _digest(value: str) -> bytes:
    return hashlib.sha256(b"mp3-cleaner-review\x00" + value.encode("utf-8", "replace")).digest()


def authentication_generation(full_token: str) -> str:
    """A non-secret identity of the accepted full-access credential (never the value)."""

    return hashlib.sha256(b"mp3-cleaner-review-generation\x00" + full_token.encode()).hexdigest()[
        :24
    ]


def permissions_for(settings: Any) -> frozenset[str]:
    """What the current settings allow a browser session (default deny).

    ``View only`` allows viewing; ``Allow Review decisions`` adds decisions, and with
    Control jobs from browser Review also Pause and Continue of eligible jobs.
    """

    mode = str(getattr(settings, "browser_review_mode", "off"))
    if mode not in {"view_only", "decisions"}:
        return frozenset()
    granted = {VIEW}
    if mode == "decisions":
        granted.add(DECIDE)
        if bool(getattr(settings, "browser_review_job_controls", False)):
            granted.add(JOBS)
        if (
            getattr(settings, "browser_review_apply_enabled", False)
            and getattr(settings, "browser_review_apply_verification", "disabled") != "disabled"
        ):
            granted.add(APPLY)
    return frozenset(granted)


def session_limits(settings: Any) -> tuple[float, float]:
    """The lifetime and idle limit, in seconds, the settings set now."""

    hours = float(getattr(settings, "browser_review_session_hours", 12))
    minutes = float(getattr(settings, "browser_review_idle_minutes", 120))
    return max(1.0, hours) * 3600.0, max(1.0, minutes) * 60.0


ABSENT_GENERATION: Final = "absent"


def credential_generation(read: Callable[[], str | None]) -> Callable[[], str | None]:
    """The generation of the credential ``read`` returns now (never the value itself).

    ``read`` answers the configured full-access token, or None when none is configured; the
    generation is :data:`ABSENT_GENERATION` then. A read that fails answers None ("not known
    now"), so a credential store that cannot be read for a moment signs nobody out.
    """

    def current() -> str | None:
        try:
            value = read()
        except Exception:  # the store cannot be read now: nothing changes
            return None
        if not value:
            return ABSENT_GENERATION
        return authentication_generation(value)

    return current


@dataclass(slots=True)
class _Launch:
    origin: str
    permissions: frozenset[str]
    mode: str
    generation: str
    authorization: int | None
    expires_at: float
    native_apply_digest: bytes | None = field(default=None, repr=False)


@dataclass(slots=True)
class _Nonce:
    origin: str
    expires_at: float


@dataclass(slots=True)
class BrowserSession:
    """One signed-in browser tab: its origin, grant and limits (no credential in it)."""

    session_id: str
    origin: str
    permissions: frozenset[str]
    mode: str
    generation: str
    created_at: float
    last_activity: float
    lifetime_seconds: float
    idle_seconds: float
    proof_digest: bytes = field(repr=False)
    skipped: OrderedDict[str, None] = field(default_factory=OrderedDict, repr=False)
    revision: int = 0
    authorization: int | None = None
    # Why the session ended (a key of REFUSALS), once it has; set only under the store's lock.
    ended: str | None = None
    native_apply_digest: bytes | None = field(default=None, repr=False)

    def matches_native_apply(self, proof: str) -> bool:
        return self.native_apply_digest is not None and hmac.compare_digest(
            self.native_apply_digest, _digest(proof)
        )

    def allows(self, permission: str, current: frozenset[str]) -> bool:
        return permission in self.permissions and permission in current

    def effective(self, current: frozenset[str]) -> frozenset[str]:
        return self.permissions & current

    def skip(self, refs: Iterable[str]) -> None:
        for ref in refs:
            self.skipped.pop(ref, None)
            self.skipped[ref] = None
        while len(self.skipped) > MAX_SKIPPED:
            self.skipped.popitem(last=False)
        self.revision += 1

    def unskip(self, refs: Iterable[str]) -> None:
        for ref in refs:
            self.skipped.pop(ref, None)
        self.revision += 1


@dataclass(frozen=True, slots=True)
class Exchanged:
    """A new session's two credentials (each returned once) and the session."""

    cookie: str = field(repr=False)
    proof: str = field(repr=False)
    session: BrowserSession
    replaced: bool


class BrowserSessionStore:
    """Bounded in-memory launches, nonces and sessions (see the module); thread-safe."""

    def __init__(
        self,
        *,
        generation: str,
        authorization: int | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._lock = threading.Lock()
        self._clock = clock
        self._generation = generation
        self._authorization = authorization
        self._launches: OrderedDict[bytes, _Launch] = OrderedDict()
        self._nonces: OrderedDict[bytes, _Nonce] = OrderedDict()
        self._sessions: OrderedDict[bytes, BrowserSession] = OrderedDict()
        self._tombstones: OrderedDict[bytes, str] = OrderedDict()
        # The proofs of ended sessions and why they ended: an old tab whose browser now holds
        # a newer tab's cookie is told why, and that cookie's session is left alone.
        self._ended_proofs: OrderedDict[bytes, str] = OrderedDict()
        self._listeners: list[Callable[[], None]] = []

    @property
    def generation(self) -> str:
        return self._generation

    @property
    def authorization(self) -> int | None:
        return self._authorization

    def on_revocation(self, callback: Callable[[], None]) -> None:
        """Call ``callback`` (no arguments) after sessions end, so open feeds close."""

        self._listeners.append(callback)

    def _notify(self) -> None:
        for callback in list(self._listeners):
            # A feed's wake-up never fails a sign-out.
            with contextlib.suppress(Exception):
                callback()

    # -- launches and nonces -------------------------------------------------------------------

    def mint_launch(
        self,
        origin: str,
        permissions: frozenset[str],
        *,
        mode: str,
        generation: str | None = None,
        native_apply: str | None = None,
    ) -> str:
        """A new single-use launch code for ``origin`` (60 seconds).

        ``generation``, when given, is the generation of the credential the native broker
        holds: unless it is the configured one now, nothing is minted (``SessionRefused``
        ``revoked``), checked under the same lock a change of credential takes.
        """

        unknown = permissions - PERMISSIONS
        if unknown or not permissions or VIEW not in permissions:
            raise ValueError("A launch needs the view permission and only known permissions.")
        if APPLY in permissions and (DECIDE not in permissions or not native_apply):
            raise ValueError("Browser Apply requires a separate desktop launch.")
        code = secrets.token_urlsafe(32)
        with self._lock:
            if generation is not None and generation != self._generation:
                raise SessionRefused("revoked")
            now = self._clock()
            self._prune(now)
            self._launches[_digest(code)] = _Launch(
                origin,
                frozenset(permissions),
                mode,
                self._generation,
                self._authorization,
                now + LAUNCH_SECONDS,
                None if native_apply is None else _digest(native_apply),
            )
            while len(self._launches) > MAX_LAUNCHES:
                self._launches.popitem(last=False)
        return code

    def issue_nonce(self, origin: str) -> str:
        """A bootstrap nonce for one sign-in page of ``origin``."""

        nonce = secrets.token_urlsafe(24)
        with self._lock:
            now = self._clock()
            self._prune(now)
            self._nonces[_digest(nonce)] = _Nonce(origin, now + NONCE_SECONDS)
            while len(self._nonces) > MAX_NONCES:
                self._nonces.popitem(last=False)
        return nonce

    def _prune(self, now: float) -> None:
        for store in (self._launches, self._nonces):
            for key in [key for key, item in store.items() if item.expires_at <= now]:
                del store[key]

    # -- the exchange --------------------------------------------------------------------------

    def exchange(
        self,
        code: str,
        nonce: str,
        origin: str,
        *,
        lifetime_seconds: float,
        idle_seconds: float,
        allowed: frozenset[str],
        mode: str,
        previous_cookie: str | None = None,
    ) -> Exchanged:
        """Consume ``code`` and ``nonce`` atomically and create the session they grant.

        The code is consumed whether or not the exchange succeeds. ``allowed`` (the current
        settings' permissions) narrows the grant; a mode or an authorization revision that
        changed since the launch, or a credential generation that changed, refuses it.
        """

        if not isinstance(code, str) or not isinstance(nonce, str):
            raise SessionRefused("launch_expired")
        with self._lock:
            now = self._clock()
            self._prune(now)
            held_nonce = self._nonces.pop(_digest(nonce), None)
            launch = self._launches.pop(_digest(code), None)
            if held_nonce is None or held_nonce.origin != origin:
                raise SessionRefused("nonce")
            if (
                launch is None
                or launch.origin != origin
                or launch.generation != self._generation
                or launch.expires_at <= now
            ):
                raise SessionRefused("launch_expired")
            if launch.mode != mode or launch.authorization != self._authorization:
                raise SessionRefused("mode")
            granted = launch.permissions & allowed
            if VIEW not in granted:
                raise SessionRefused("off")
            replaced = False
            if previous_cookie:
                key = _digest(previous_cookie)
                old = self._sessions.get(key)
                if old is not None and old.origin == origin:
                    self._end(key, "replaced")
                    replaced = True
            cookie = secrets.token_urlsafe(32)
            proof = secrets.token_urlsafe(32)
            session = BrowserSession(
                session_id=secrets.token_hex(6),
                origin=origin,
                permissions=granted,
                mode=mode,
                generation=self._generation,
                created_at=now,
                last_activity=now,
                lifetime_seconds=float(lifetime_seconds),
                idle_seconds=float(idle_seconds),
                proof_digest=_digest(proof),
                authorization=self._authorization,
                native_apply_digest=launch.native_apply_digest,
            )
            self._sessions[_digest(cookie)] = session
            while len(self._sessions) > MAX_SESSIONS:
                self._end(next(iter(self._sessions)), "expired")
        if replaced:
            self._notify()
        return Exchanged(cookie, proof, session, replaced)

    # -- sessions ------------------------------------------------------------------------------

    def authenticate(
        self,
        cookie: str | None,
        proof: str | None,
        origin: str,
        *,
        activity: bool,
        lifetime_seconds: float,
        idle_seconds: float,
        mode: str,
    ) -> BrowserSession:
        """The session ``cookie`` and ``proof`` prove for ``origin``, or ``SessionRefused``.

        ``activity`` (a user action) renews the idle limit; a background read never does. A
        proof that does not match the cookie's session refuses the request and leaves that
        session alone: another tab of the same browser may hold it now.
        """

        ended = False
        try:
            with self._lock:
                if not cookie:
                    raise SessionRefused("missing")
                key = _digest(cookie)
                session = self._sessions.get(key)
                if session is None:
                    raise SessionRefused(self._tombstones.get(key, "missing"))
                if not proof:
                    raise SessionRefused("proof")
                presented = _digest(proof)
                if not hmac.compare_digest(presented, session.proof_digest):
                    # An older tab's proof: say why its own session ended, if it did.
                    raise SessionRefused(self._ended_proofs.get(presented, "proof"))
                if session.origin != origin:
                    raise SessionRefused("origin")
                now = self._clock()
                reason = self._verdict(session, now, mode, lifetime_seconds, idle_seconds)
                if reason is not None:
                    self._end(key, reason)
                    ended = True
                    raise SessionRefused(reason)
                if activity:
                    session.last_activity = now
                return session
        finally:
            if ended:
                self._notify()

    def recheck(
        self,
        session: BrowserSession,
        *,
        lifetime_seconds: float,
        idle_seconds: float,
        mode: str,
    ) -> None:
        """Refuse ``session`` (``SessionRefused``) unless it is still signed in now, under the
        current credential, authorization revision, mode and limits.

        The single writer calls it when it takes a queued decision or job control, before the
        operation starts, so authority that ended while the request waited never reaches the
        shared service. It is not user activity.
        """

        ended = False
        try:
            with self._lock:
                if session.ended is not None:
                    raise SessionRefused(session.ended)
                key = next((key for key, item in self._sessions.items() if item is session), None)
                if key is None:
                    raise SessionRefused("missing")
                now = self._clock()
                reason = self._verdict(session, now, mode, lifetime_seconds, idle_seconds)
                if reason is not None:
                    self._end(key, reason)
                    ended = True
                    raise SessionRefused(reason)
        finally:
            if ended:
                self._notify()

    def _verdict(
        self,
        session: BrowserSession,
        now: float,
        mode: str,
        lifetime_seconds: float,
        idle_seconds: float,
    ) -> str | None:
        """Why ``session`` ends now (a key of ``REFUSALS``), else None (under the lock)."""

        if session.generation != self._generation:
            return "revoked"
        if mode != session.mode or session.authorization != self._authorization:
            return "off" if mode == "off" else "mode"
        if now >= session.created_at + min(session.lifetime_seconds, lifetime_seconds):
            return "expired"
        if now - session.last_activity >= min(session.idle_seconds, idle_seconds):
            return "idle"
        return None

    def alive(self, session: BrowserSession) -> bool:
        """Whether ``session`` is still signed in (an open feed checks this)."""

        with self._lock:
            return session.ended is None

    def sign_out(self, session: BrowserSession) -> bool:
        with self._lock:
            key = next((key for key, item in self._sessions.items() if item is session), None)
            if key is None:
                return False
            self._end(key, "signed_out")
        self._notify()
        return True

    def revoke_all(self, reason: str = "revoked") -> int:
        """End every session, launch and nonce (Sign out all browser sessions)."""

        with self._lock:
            count = self._end_all(reason)
        self._notify()
        return count

    def observe(
        self,
        *,
        generation: str | None = None,
        authorization: int | None = None,
        mode: str = "",
    ) -> str | None:
        """What the server reads now: the configured credential's ``generation`` and the saved
        ``authorization`` revision (None: not known now, so nothing changes).

        A change of either ends every launch, nonce and session at once and answers why: a
        changed credential is ``revoked``, a changed revision ``mode`` (``off`` while ``mode``,
        the current mode, is off). Otherwise the answer is None.
        """

        reason: str | None = None
        with self._lock:
            if generation is not None and generation != self._generation:
                self._generation = generation
                reason = "revoked"
            if authorization is not None and authorization != self._authorization:
                self._authorization = authorization
                reason = reason or ("off" if mode == "off" else "mode")
            if reason is not None:
                self._end_all(reason)
        if reason is not None:
            self._notify()
        return reason

    def set_generation(self, generation: str) -> bool:
        """A changed configured credential: every launch and session ends (True when it did)."""

        return self.observe(generation=generation) is not None

    def _end(self, key: bytes, reason: str) -> None:
        """End the session stored under ``key`` (under the lock)."""

        session = self._sessions.pop(key)
        session.ended = reason
        self._tombstone(key, reason)
        self._ended_proofs.pop(session.proof_digest, None)
        self._ended_proofs[session.proof_digest] = reason
        while len(self._ended_proofs) > MAX_TOMBSTONES:
            self._ended_proofs.popitem(last=False)

    def _end_all(self, reason: str) -> int:
        """End every session and forget every launch and nonce (under the lock)."""

        count = len(self._sessions)
        for key in list(self._sessions):
            self._end(key, reason)
        self._launches.clear()
        self._nonces.clear()
        return count

    def _tombstone(self, key: bytes, reason: str) -> None:
        self._tombstones.pop(key, None)
        self._tombstones[key] = reason
        while len(self._tombstones) > MAX_TOMBSTONES:
            self._tombstones.popitem(last=False)

    def summary(self) -> dict[str, int]:
        """Counts only: no credential, origin or session identity."""

        with self._lock:
            now = self._clock()
            self._prune(now)
            return {"sessions": len(self._sessions), "launches_pending": len(self._launches)}


__all__ = [
    "ABSENT_GENERATION",
    "APPLY",
    "DECIDE",
    "JOBS",
    "LAUNCH_SECONDS",
    "MODES",
    "PERMISSIONS",
    "REFUSALS",
    "VIEW",
    "BrowserSession",
    "BrowserSessionStore",
    "Exchanged",
    "SessionRefused",
    "authentication_generation",
    "credential_generation",
    "permissions_for",
    "session_limits",
]
