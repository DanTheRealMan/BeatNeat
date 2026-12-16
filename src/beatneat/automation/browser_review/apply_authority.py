"""Process-local, one-use authority for an exact browser Apply preview.

Only authenticated callers may supply sessions or complete native verification. The shared
writer must call consume at admission and persist its operation run before starting any work.
The store keeps no durable write authority.
"""

from __future__ import annotations

import hmac
import secrets
import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from beatneat.automation.writer_readiness import PreviewWriterIdentity

from .sessions import APPLY, MAX_SESSIONS, BrowserSession

type ApplyVerification = Literal["hello", "desktop", "no_check"]
type AttemptStatus = Literal["admitting", "recorded", "failed"]

MAX_ATTEMPTS = MAX_SESSIONS * 4


class ApplyRefused(ValueError):
    """The browser cannot use this preview or verification."""


@dataclass(frozen=True, slots=True)
class ApplyAuthority:
    """The exact writer acquisition and settings read for this preview."""

    writer: PreviewWriterIdentity = field(repr=False)
    revision: int
    verification: ApplyVerification
    preview_seconds: float
    verified_seconds: float


@dataclass(slots=True)
class _Preview[Plan]:
    session: BrowserSession = field(repr=False)
    ref: str = field(repr=False)
    authority: ApplyAuthority = field(repr=False)
    plan: Plan = field(repr=False)
    removes_sources: bool
    deadline: float
    challenge: str | None = field(default=None, repr=False)
    grant: str | None = field(default=None, repr=False)


@dataclass(slots=True)
class _Attempt:
    session: BrowserSession = field(repr=False)
    grant: str = field(repr=False)
    run_id: str
    authority: ApplyAuthority = field(repr=False)
    deadline: float
    status: AttemptStatus = "admitting"


class BrowserApplyStore[Plan]:
    """Bounded previews, native challenges, and same-tab lookup of admitted attempts."""

    def __init__(self, *, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._previews: OrderedDict[str, _Preview[Plan]] = OrderedDict()
        self._attempts: OrderedDict[str, _Attempt] = OrderedDict()
        self._continued: OrderedDict[str, BrowserSession] = OrderedDict()

    def preview(
        self,
        session: BrowserSession,
        authority: ApplyAuthority,
        plan: Plan,
        *,
        removes_sources: bool,
    ) -> str:
        with self._lock:
            if session.ended is not None or APPLY not in session.permissions:
                raise ApplyRefused("Open Review again from BeatNeat to apply files.")
            now = self._clock()
            self._discard_ended(now)
            ref = secrets.token_urlsafe(32)
            self._previews.pop(session.session_id, None)
            self._previews[session.session_id] = _Preview(
                session, ref, authority, plan, removes_sources, now + authority.preview_seconds
            )
            while len(self._previews) > MAX_SESSIONS:
                self._previews.popitem(last=False)
            return ref

    def _discard_ended(self, now: float) -> None:
        for key in [
            key
            for key, preview in self._previews.items()
            if preview.session.ended is not None or now >= preview.deadline
        ]:
            del self._previews[key]
        for ref in [ref for ref, item in self._attempts.items() if item.session.ended is not None]:
            del self._attempts[ref]
        for run_id in [run_id for run_id, tab in self._continued.items() if tab.ended is not None]:
            del self._continued[run_id]

    def discard_ended(self) -> None:
        with self._lock:
            self._discard_ended(self._clock())

    def _require(
        self, session: BrowserSession, ref: str, authority: ApplyAuthority, now: float
    ) -> _Preview[Plan]:
        preview = self._previews.get(session.session_id)
        if preview is None or preview.session is not session or not _same(preview.ref, ref):
            raise ApplyRefused("This Apply preview is no longer open. Preview it again.")
        if session.ended is not None or preview.authority != authority or now >= preview.deadline:
            del self._previews[session.session_id]
            if now >= preview.deadline:
                raise ApplyRefused("This Apply preview expired. Preview it again.")
            raise ApplyRefused("Permission to apply these files changed. Preview them again.")
        return preview

    def cancel(self, session: BrowserSession, ref: str) -> None:
        with self._lock:
            preview = self._previews.get(session.session_id)
            if preview is not None and preview.session is session and _same(preview.ref, ref):
                del self._previews[session.session_id]

    def request_verification(
        self, session: BrowserSession, ref: str, authority: ApplyAuthority
    ) -> str | None:
        with self._lock:
            now = self._clock()
            preview = self._require(session, ref, authority, now)
            if preview.grant is not None:
                return None
            if authority.verification == "no_check":
                self._arm(preview, now)
                return None
            if preview.challenge is None:
                preview.challenge = secrets.token_urlsafe(32)
            return preview.challenge

    def pending_for_desktop(self, proof: str) -> tuple[BrowserSession, str, str, Plan] | None:
        with self._lock:
            self._discard_ended(self._clock())
            for preview in self._previews.values():
                if preview.challenge is not None and preview.session.matches_native_apply(proof):
                    return preview.session, preview.ref, preview.challenge, preview.plan
            return None

    def remember_continued(self, session: BrowserSession, run_id: str) -> None:
        with self._lock:
            self._continued[run_id] = session
            self._continued.move_to_end(run_id)
            while len(self._continued) > MAX_ATTEMPTS:
                self._continued.popitem(last=False)

    def owns_run(self, session: BrowserSession, run_id: str) -> bool:
        with self._lock:
            if self._continued.get(run_id) is session:
                return True
            return any(
                item.session is session and item.run_id == run_id and item.status == "recorded"
                for item in self._attempts.values()
            )

    def finish_verification(
        self, challenge: str, authority: ApplyAuthority, *, approved: bool
    ) -> None:
        """Complete one outstanding challenge, from the authenticated native desktop."""
        with self._lock:
            preview = next(
                (
                    item
                    for item in self._previews.values()
                    if item.challenge is not None and _same(item.challenge, challenge)
                ),
                None,
            )
            if preview is None:
                raise ApplyRefused("This verification is no longer open.")
            now = self._clock()
            self._require(preview.session, preview.ref, authority, now)
            preview.challenge = None
            if approved:
                self._arm(preview, now)

    @staticmethod
    def _arm(preview: _Preview[Plan], now: float) -> None:
        preview.deadline = min(preview.deadline, now + preview.authority.verified_seconds)
        preview.grant = secrets.token_urlsafe(32)

    def grant(self, session: BrowserSession, ref: str, authority: ApplyAuthority) -> str | None:
        with self._lock:
            return self._require(session, ref, authority, self._clock()).grant

    def verification_state(
        self, session: BrowserSession, ref: str, authority: ApplyAuthority
    ) -> tuple[str | None, bool, int]:
        with self._lock:
            now = self._clock()
            preview = self._require(session, ref, authority, now)
            return preview.grant, preview.challenge is not None, int(preview.deadline - now)

    def plan(self, session: BrowserSession, ref: str, authority: ApplyAuthority) -> Plan:
        with self._lock:
            return self._require(session, ref, authority, self._clock()).plan

    def consume(
        self,
        session: BrowserSession,
        ref: str,
        grant: str,
        authority: ApplyAuthority,
        *,
        removes_sources: bool,
        run_id: str,
    ) -> Plan:
        """Spend the grant inside writer admission, before the first durable run write."""
        with self._lock:
            preview = self._require(session, ref, authority, self._clock())
            if preview.grant is None or not _same(preview.grant, grant):
                raise ApplyRefused("Verify this Apply preview before confirming it.")
            if removes_sources != preview.removes_sources:
                raise ApplyRefused("Confirm whether this Apply retires the original files.")
            del self._previews[session.session_id]
            self._attempts[ref] = _Attempt(
                session, preview.grant, run_id, authority, preview.deadline
            )
            while len(self._attempts) > MAX_ATTEMPTS:
                self._attempts.popitem(last=False)
            return preview.plan

    def check_dispatch(
        self, session: BrowserSession, ref: str, run_id: str, authority: ApplyAuthority
    ) -> None:
        """Recheck the consumed grant just before the run invokes the shared writer."""
        with self._lock:
            attempt = self._attempts.get(ref)
            if (
                attempt is None
                or attempt.session is not session
                or session.ended is not None
                or attempt.run_id != run_id
                or attempt.authority != authority
                or self._clock() >= attempt.deadline
            ):
                raise ApplyRefused("Permission to apply these files changed before writing.")

    def finish_attempt(
        self, session: BrowserSession, ref: str, run_id: str, *, recorded: bool
    ) -> None:
        with self._lock:
            item = self._attempts.get(ref)
            if (
                item is not None
                and item.session is session
                and item.run_id == run_id
                and item.status == "admitting"
            ):
                item.status = "recorded" if recorded else "failed"

    def attempt(
        self, session: BrowserSession, ref: str, grant: str
    ) -> tuple[AttemptStatus, str | None] | None:
        with self._lock:
            item = self._attempts.get(ref)
            if (
                session.ended is not None
                or item is None
                or item.session is not session
                or not _same(item.grant, grant)
            ):
                return None
            return item.status, item.run_id if item.status == "recorded" else None


def _same(expected: str, presented: str) -> bool:
    # Token references are ASCII. Reject any other input without disclosing a comparison error.
    return presented.isascii() and hmac.compare_digest(expected, presented)
