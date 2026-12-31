"""Prove that a Navidrome scan ran after a bounded interval of verified changes."""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import batched
from threading import Lock
from typing import Final

from beatneat.application.media_server_settings import NavidromeConnection, map_navidrome_path
from beatneat.application.navidrome_moves import MoveGuard
from beatneat.db.engine import SessionFactory
from beatneat.db.media_server_follow_up import server_scope
from beatneat.db.navidrome_moves import incoming_move
from beatneat.db.navidrome_scan_state import (
    InvalidScanState,
    ScanSnapshot,
    VerifiedScan,
    mark_reread,
    read_scan_snapshot,
    read_verified_scan,
    save_scan_result,
    start_scan_tracking,
)
from beatneat.db.rehearsal import active_rehearsal
from beatneat.db.writer_lease import WriterLeaseUnavailableError, started_lease
from beatneat.providers.media_server_http import MediaServerRequestError
from beatneat.providers.media_server_navidrome import (
    NavidromeClient,
    NavidromeScanResult,
    NavidromeScanTarget,
)

# A local service and several windows may share one writer.
_SCANNER = Lock()
_SILENCE_SECONDS: Final = 600.0
_BACKOFF: Final = (15, 30, 60, 120, 300, 600, 900)
_PROBLEMS: Final = {
    "busy": "Navidrome is busy. The changes will be checked again.",
    "unreachable": "Navidrome did not answer. Check that the server is running.",
    "connection": "Check the Navidrome address and sign-in details in Settings.",
    "unconfirmed": "Navidrome has not confirmed a completed scan yet.",
    "scan_error": "Navidrome reported a scan problem. Check that it can reach all library folders.",
    "evidence": "The saved scan positions could not be read. Check Activity before scanning again.",
}
_STOPPED: Final = {"status": "stopped", "message": "Stopped waiting for Navidrome."}


class _Stopped(Exception):
    pass


class _Waiting(Exception):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        self.accepted = False


def _instant(value: str | None) -> tuple[datetime, str] | None:
    """Two encodings of one status timestamp do not prove another scan."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            return None
        fraction = value[20:] if value[19:20] == "." else ""
        nanos = fraction.split("+")[0].split("-")[0].removesuffix("Z").ljust(9, "0")
        return parsed.astimezone(UTC), nanos[6:]
    except (ValueError, OverflowError):
        return None


@dataclass(frozen=True, slots=True)
class _Attempt:
    connection: NavidromeConnection
    owner: object
    cancelled: Callable[[], bool]
    report: Callable[[str], None] | None = None


def _restored(
    plan: VerifiedScan, connection: NavidromeConnection
) -> tuple[NavidromeScanTarget, ...]:
    return tuple(
        dict.fromkeys(
            NavidromeScanTarget(*target)
            for receipt in plan.receipts
            for path in receipt.restored
            if (target := map_navidrome_path(path, connection.mappings)) is not None
        )
    )


def _portions(
    targets: tuple[NavidromeScanTarget, ...],
) -> Iterator[tuple[NavidromeScanTarget, ...]]:
    # A library root or an ancestor folder already covers its descendants.
    wanted = {(item.library_id, item.folder) for item in targets}

    def top_level(item: NavidromeScanTarget) -> bool:
        folder = item.folder
        while folder:
            folder = folder.rpartition("/")[0]
            if (item.library_id, folder) in wanted:
                return False
        return True

    return batched(filter(top_level, dict.fromkeys(targets)), 1000)


def _destinations(
    connection: NavidromeConnection, targets: tuple[NavidromeScanTarget, ...]
) -> Callable[[str], bool]:
    folders = {(target.library_id, target.folder.casefold()) for target in targets}

    def includes(path: str) -> bool:
        mapped = map_navidrome_path(path, connection.mappings)
        if mapped is None:
            return False
        library, folder = mapped
        while (library, folder.casefold()) not in folders:
            if not folder:
                return False
            folder = folder.rpartition("/")[0]
        return True

    return includes


def _waiting(reason: str, retry_in: float | None = None) -> dict[str, object]:
    later = {} if retry_in is None else {"retry_in": retry_in}
    return {"status": "waiting", "reason": reason, "message": _PROBLEMS[reason], **later}


class NavidromeScanWorker:
    """Wait for a responsive scanner off the window thread and outside writes."""

    def __init__(
        self,
        factory: SessionFactory,
        connection: Callable[[], NavidromeConnection],
        connect: Callable[[NavidromeConnection], NavidromeClient],
        *,
        owner: Callable[[], object | None] | None = None,
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
        pause: Callable[[float], None] = time.sleep,
    ) -> None:
        self._factory = factory
        self._connection = connection
        self._connect = connect
        self._owner = owner or self._lease
        self._clock = clock
        self._monotonic = monotonic
        self._pause = pause
        self._failures = 0
        self._retry: VerifiedScan | None = None
        self._rereading: ScanSnapshot | None = None
        self._guard: MoveGuard | None = None

    @staticmethod
    def problem(reason: str) -> dict[str, object]:
        return {"reason": reason, "message": _PROBLEMS[reason]}

    def resume_move_guard(self) -> None:
        """Before admitting work after startup, a settings edit or a writer change."""
        connection = self._connection()
        if not connection.enabled or not connection.url or self._owner() is None:
            self._guard = None
            return
        current = self._head(server_scope("navidrome", connection.url))
        self._observe(current)

    def _observe(self, current: ScanSnapshot) -> MoveGuard:
        guard = self._guard = MoveGuard.for_writer(self._factory)
        self._rereading = current if current.reread_started_at is not None else None
        guard.interrupted(self._resume if self._rereading else None)
        return guard

    def _resume(self, paths: tuple[str, ...], remaining: float) -> bool:
        """For ten minutes after an interrupted request, get an idle status first."""
        connection = self._connection()
        if not connection.enabled or not any(
            map_navidrome_path(path, connection.mappings) for path in paths
        ):
            return True
        deadline = self._monotonic() + remaining
        if not _SCANNER.acquire(timeout=remaining):
            return False
        try:
            current = self._head(server_scope("navidrome", connection.url))
            started = current.reread_started_at
            if started is None or self._clock() >= started + 600:
                if self._guard:
                    self._guard.interrupted(None)
                return True
            owner = self._owner()
            if owner is None:
                return False
            attempt = _Attempt(connection, owner, lambda: False)
            client = self._connect(connection)
            while self._monotonic() < deadline:
                self._check(attempt)
                state = client.read_status(deadline=deadline).state
                self._check(attempt)
                if state in {"idle", "failed"}:
                    if not mark_reread(self._factory, current, None):
                        return False
                    if self._guard:
                        self._guard.interrupted(None)
                    return True
                self._pause(max(0.0, min(0.5, deadline - self._monotonic())))
            return False
        except (MediaServerRequestError, WriterLeaseUnavailableError, _Stopped, _Waiting):
            return False
        finally:
            _SCANNER.release()

    def answering(self, cancelled: Callable[[], bool]) -> bool:
        """Bound Undo's read-only status check before returning a file to its old name."""
        connection = self._connection()
        owner = self._owner()
        if owner is None or not connection.enabled:
            return False
        attempt = _Attempt(connection, owner, cancelled)
        try:
            self._check(attempt)
            status = self._connect(connection).read_status(
                deadline=self._monotonic() + 4.0, is_cancelled=cancelled
            )
            self._check(attempt)
            return status.state in {"idle", "running"}
        except (MediaServerRequestError, WriterLeaseUnavailableError, _Stopped, _Waiting):
            return False

    def _lease(self) -> object | None:
        lease = started_lease(self._factory.kw["bind"])
        return lease.acquisition_identity() if lease and lease.writes_admitted() else None

    def _check(self, attempt: _Attempt) -> None:
        if (
            attempt.cancelled()
            or self._owner() != attempt.owner
            or self._connection() != attempt.connection
        ):
            raise _Stopped

    def scan(
        self,
        *,
        force: bool = False,
        wait: bool = False,
        report: Callable[[str], None] | None = None,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> dict[str, object]:
        """``wait`` (a person asked) lets an attempt already going on end first."""

        while not _SCANNER.acquire(timeout=0.25 if wait else 0):
            if cancelled():
                return dict(_STOPPED)
            if not wait:
                return _waiting("busy", _BACKOFF[0])
        try:
            connection = self._connection()
            if not connection.enabled:
                return {"status": "disabled"}
            owner = self._owner()
            if owner is None or cancelled() or active_rehearsal() is not None:
                raise _Stopped
            if not connection.url:
                return _waiting("connection")
            attempt = _Attempt(connection, owner, cancelled, report)
            return self._scan(attempt, force)
        except (_Stopped, WriterLeaseUnavailableError):
            return dict(_STOPPED)
        except _Waiting as problem:
            return _waiting(problem.reason)
        finally:
            _SCANNER.release()

    def _head(self, scope: str) -> ScanSnapshot:
        try:
            return read_scan_snapshot(self._factory, scope, include_events=False)
        except InvalidScanState:
            raise _Waiting("evidence") from None

    def _scan(self, attempt: _Attempt, force: bool) -> dict[str, object]:
        connection = attempt.connection
        scope = server_scope("navidrome", connection.url)
        observed = self._head(scope)
        if observed.starting is None:
            # An enabled connection upgraded from an earlier release.
            self._check(attempt)
            with self._factory.begin() as session:
                start_scan_tracking(session, connection.url)
            observed = self._head(scope)
        if (
            observed.problem
            and observed.next_attempt_at is not None
            and observed.next_attempt_at > self._clock()
            and not force
        ):
            return _waiting(observed.problem, observed.next_attempt_at - self._clock())
        if not force and observed.covered == observed.positions:
            return {"status": "current"}
        refusal = None
        accepted = False
        try:
            if not connection.username or not connection.mappings:
                raise _Waiting("connection")
            return self._prove(attempt, observed, force)
        except MediaServerRequestError as error:
            if error.reason == "cancelled":
                raise _Stopped from None
            from beatneat.application.credential_test import navidrome_sign_in_message

            refusal = navidrome_sign_in_message(error.reason)
            reason = "unreachable" if error.reason in {"slow", "unreachable"} else "connection"
        except _Waiting as problem:
            reason = problem.reason
            accepted = problem.accepted
        self._check(attempt)
        delay = 3600 if reason == "scan_error" else _BACKOFF[min(self._failures, len(_BACKOFF) - 1)]
        if not save_scan_result(
            self._factory,
            observed,
            problem=reason,
            next_attempt_at=math.ceil(self._clock()) + delay,
            cancelled=attempt.cancelled,
        ):
            raise _Stopped
        self._failures += 1
        result = _waiting(reason, delay)
        if accepted:
            result.update(
                accepted=True,
                message=(
                    "Navidrome accepted the request. BeatNeat stopped waiting after 60 seconds. "
                    "The scan has not been confirmed."
                ),
            )
        if refusal is not None:
            result["message"] = refusal
        return result

    def _prove(self, attempt: _Attempt, observed: ScanSnapshot, force: bool) -> dict[str, object]:
        self._check(attempt)
        try:
            plan = read_verified_scan(
                self._factory,
                observed.scope,
                previous=self._retry,
                check=lambda: self._check(attempt),
            )
        except InvalidScanState:
            raise _Waiting("evidence") from None
        self._retry = plan
        snapshot = plan.snapshot
        guard = self._observe(snapshot)
        if observed.revision != snapshot.revision:
            raise _Stopped
        if not force and snapshot.covered is not None and not plan.receipts:
            return {"status": "current"}
        # Writes after this snapshot stay pending. They cannot invalidate the
        # earlier work or keep a long-running Apply from getting a proof.
        client = self._connect(attempt.connection)
        idle = self._poll(client, attempt, retry_error=force or observed.problem == "scan_error")
        proof = self._request_and_prove(client, attempt, idle)
        prior = proof
        for targets in _portions(_restored(plan, attempt.connection)):
            includes = _destinations(attempt.connection, targets)
            with guard.reserve(includes) as admitted:
                if not admitted or incoming_move(self._factory, snapshot, includes):
                    raise _Waiting("busy")
                self._check(attempt)
                if not mark_reread(self._factory, snapshot, int(self._clock())):
                    raise _Stopped
                self._rereading = snapshot
                guard.interrupted(self._resume)
                prior = self._request_and_prove(client, attempt, prior, restored=targets)
        self._check(attempt)
        if not save_scan_result(
            self._factory,
            snapshot,
            proven_at=int(self._clock()),
            proof_kind=proof.scan_type,
            cancelled=attempt.cancelled,
        ):
            raise _Stopped
        self._failures = 0
        self._retry = None
        result: dict[str, object] = {
            "status": "proven",
            "change_count": len(plan.receipts),
            "message": "Navidrome finished scanning.",
        }
        missing = sum(
            receipt.unverified
            and not any(
                map_navidrome_path(path, attempt.connection.mappings) is not None
                for path in receipt.restored
            )
            for receipt in plan.receipts
        )
        if missing:
            noun = "change" if missing == 1 else "changes"
            whose = "its" if missing == 1 else "their"
            result["warning"] = (
                f"{missing} {noun} couldn't be checked. Navidrome may show {whose} old details."
            )
        return result

    def _request_and_prove(
        self,
        client: NavidromeClient,
        attempt: _Attempt,
        idle: NavidromeScanResult,
        *,
        restored: tuple[NavidromeScanTarget, ...] = (),
    ) -> NavidromeScanResult:
        self._check(attempt)
        accepted = False
        try:
            client.request_scan(
                restored=restored,
                deadline=self._monotonic() + _SILENCE_SECONDS,
                is_cancelled=attempt.cancelled,
            )
            accepted = True
        except MediaServerRequestError as error:
            # A lost reply is ambiguous. Never start twice. A later status
            # may still prove a suitable scan, even one started by someone else.
            if error.reason not in {"unreachable", "slow"}:
                raise
        started = self._monotonic()
        try:
            proof = self._poll(client, attempt, previous=idle)
        except _Waiting as problem:
            problem.accepted = (
                accepted
                and attempt.report is not None
                and problem.reason == "unconfirmed"
                and self._monotonic() - started >= 60
            )
            raise
        allowed = {"full-selective", "full"} if restored else {"quick", "full"}
        if proof.scan_type not in allowed:
            raise _Waiting("unconfirmed")
        return proof

    def _poll(
        self,
        client: NavidromeClient,
        attempt: _Attempt,
        *,
        previous: NavidromeScanResult | None = None,
        retry_error: bool = False,
    ) -> NavidromeScanResult:
        interval = 0.25
        # Only Scan now has a short wait. Never expire a move guard or infer proof.
        manual = attempt.report is not None
        deadline = self._monotonic() + (60.0 if manual else _SILENCE_SECONDS)
        saw_work = False
        prior_stamp = _instant(previous.last_scan) if previous is not None else None
        while self._monotonic() < deadline:
            self._check(attempt)
            status = client.read_status(deadline=deadline, is_cancelled=attempt.cancelled)
            self._check(attempt)
            if attempt.report is not None:
                attempt.report(status.state if previous is not None else "before")
            if status.state == "running":
                # Slow disks can keep responding for hours. Only silence or
                # a status that never changes should time out.
                saw_work = True
                if not manual:
                    deadline = self._monotonic() + _SILENCE_SECONDS
            elif status.state in {"idle", "failed"}:
                stamp = _instant(status.last_scan)
                changed = (
                    previous is not None
                    and stamp is not None
                    and (prior_stamp is None or stamp > prior_stamp)
                )
                if self._rereading is not None and (previous is None or changed or saw_work):
                    if not mark_reread(self._factory, self._rereading, None):
                        raise _Stopped
                    self._rereading = None
                    if self._guard:
                        self._guard.interrupted(None)
                if previous is None:
                    if status.state == "failed" and (not retry_error or saw_work):
                        raise _Waiting("scan_error")
                    if status.last_scan and stamp is None:
                        raise _Waiting("unconfirmed")
                    return status
                if status.state == "failed":
                    if saw_work or changed:
                        raise _Waiting("scan_error")
                    # The start response and first polls may describe the old failure.
                    deadline = min(deadline, self._monotonic() + 5.0)
                elif changed:
                    return status
            wake = min(self._monotonic() + interval, deadline)
            while (remaining := wake - self._monotonic()) > 0:
                self._pause(min(remaining, 1.0))
                if attempt.cancelled():
                    raise _Stopped
            interval = min(interval * 2, 30.0 if saw_work else 2.0)
        raise _Waiting("unconfirmed")
