"""The MusicBrainz mirror's health, for ``system.status`` (0.7.99).

Example: the local mirror (``musicbrainz_mirror_url``, a WSL distro) hung; every
lookup failed with "Provider transport failed" or "MusicBrainz mirror is in a shared temporary
cooldown", and nothing in ``system.status`` said so. :class:`MirrorHealthTracker` (one per
process, :data:`TRACKER`) hears every mirror request's outcome from
``providers/musicbrainz_mirror.MirrorFallbackClient`` and from the status check's own probe:
the mirror answered (any answer but a transport failure, its breaker's cooldown or HTTP
500/502/503/504) or did not; each request the public service answered instead
(``musicbrainz_mirror_fallback`` = ``public_rate_limited``) and each wait (``wait``). Its state is
kept in a small file in the app's data folder on each change of state (an outage that outlives a
restart keeps its start), like Plex's (``application/plex_health``). :meth:`snapshot` says ``ok``,
``unavailable`` (``long_outage`` after ``musicbrainz_mirror_alert_minutes``) or ``unknown``, with
the shared breaker's cooldown and the next steps.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

_STATE_FILE: Final = "musicbrainz-mirror-health.json"


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _parse(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


@dataclass(slots=True)
class _State:
    unavailable_since: datetime | None = None
    last_success_at: datetime | None = None
    last_failure_at: datetime | None = None
    consecutive_failures: int = 0
    last_cause: str | None = None
    last_message: str | None = None
    last_outage: dict[str, Any] | None = None
    fallback_requests: int = 0
    fallback_failures: int = 0
    last_fallback_at: datetime | None = None
    last_fallback_problem: str | None = None
    waits: int = 0
    waited_seconds: float = 0.0


class MirrorHealthTracker:
    """Whether the mirror answers (see the module). Thread-safe; cheap on every request."""

    def __init__(self, clock: Callable[[], datetime] | None = None) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()
        self._save_lock = threading.Lock()
        self._state = _State()
        self._path: Path | None = None

    def configure(self, data_dir: Path | None) -> None:
        """Keep the state in ``data_dir`` (and read what an earlier process left there)."""

        path = None if data_dir is None else data_dir / _STATE_FILE
        state = _State()
        if path is not None:
            try:
                document = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                document = {}
            if isinstance(document, dict):
                state.unavailable_since = _parse(document.get("unavailable_since"))
                state.last_success_at = _parse(document.get("last_success_at"))
                state.last_failure_at = _parse(document.get("last_failure_at"))
                state.consecutive_failures = int(document.get("consecutive_failures") or 0)
                state.last_cause = (
                    str(document["last_cause"]) if document.get("last_cause") else None
                )
                outage = document.get("last_outage")
                state.last_outage = outage if isinstance(outage, dict) else None
        with self._lock:
            self._state = state
            self._path = path

    def reset(self) -> None:
        with self._lock:
            self._state = _State()
            self._path = None

    # -- the observer (providers/musicbrainz_mirror.MirrorObserver) ---------------------------

    def mirror_answered(self) -> None:
        now = self._clock()
        with self._lock:
            state = self._state
            ended = state.unavailable_since is not None
            if ended and state.unavailable_since is not None:
                state.last_outage = {
                    "since": _iso(state.unavailable_since),
                    "until": _iso(now),
                    "minutes": round((now - state.unavailable_since).total_seconds() / 60, 1),
                    "last_cause": state.last_cause,
                    "failures": state.consecutive_failures,
                    "fallback_requests": state.fallback_requests,
                }
                state.unavailable_since = None
            first = state.last_success_at is None
            state.consecutive_failures = 0
            state.last_success_at = now
        if ended or first:
            self._save()

    def mirror_unavailable(self, cause: str, message: str) -> None:
        now = self._clock()
        with self._lock:
            state = self._state
            started = state.unavailable_since is None
            if started:
                state.unavailable_since = now
            state.consecutive_failures += 1
            state.last_failure_at = now
            state.last_cause = cause
            state.last_message = message[:300]
        if started:
            self._save()

    def public_fallback(self, succeeded: bool, message: str | None = None) -> None:
        now = self._clock()
        with self._lock:
            state = self._state
            state.fallback_requests += 1
            state.last_fallback_at = now
            if not succeeded:
                state.fallback_failures += 1
                state.last_fallback_problem = None if message is None else message[:300]

    def mirror_waited(self, seconds: float) -> None:
        with self._lock:
            self._state.waits += 1
            self._state.waited_seconds += max(0.0, float(seconds))

    def _save(self) -> None:
        with self._lock:
            path = self._path
            state = self._state
            document = {
                "unavailable_since": _iso(state.unavailable_since),
                "last_success_at": _iso(state.last_success_at),
                "last_failure_at": _iso(state.last_failure_at),
                "consecutive_failures": state.consecutive_failures,
                "last_cause": state.last_cause,
                "last_outage": state.last_outage,
            }
        if path is None:
            return
        try:
            if not path.parent.is_dir():
                return
            temporary = path.with_name(path.name + ".tmp")
            with self._save_lock:
                temporary.write_text(json.dumps(document, sort_keys=True), encoding="utf-8")
                os.replace(temporary, path)
        except OSError:  # health is advisory; a full disk never fails a lookup
            return

    # -- the report -----------------------------------------------------------------------------

    def snapshot(
        self,
        *,
        mirror_url: str | None,
        fallback: str,
        alert_minutes: int,
        breaker: Mapping[str, Any] | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """``ok``, ``unavailable`` (``long_outage`` after ``alert_minutes``), ``unknown``; or
        ``{"configured": False}`` without a mirror."""

        if not mirror_url:
            return {"configured": False}
        moment = now or self._clock()
        with self._lock:
            state = _State(**{name: getattr(self._state, name) for name in _State.__slots__})
            state.last_outage = None if state.last_outage is None else dict(state.last_outage)
        remaining = float((breaker or {}).get("cooldown_remaining_seconds") or 0.0)
        cooldown = {
            "state": "open" if remaining > 0 else "closed",
            "remaining_seconds": round(remaining, 1),
            "open_count": (breaker or {}).get("open_count"),
        }
        document: dict[str, Any] = {
            "configured": True,
            "mirror_url": mirror_url,
            "fallback": fallback,
            "last_success_at": _iso(state.last_success_at),
            "last_failure_at": _iso(state.last_failure_at),
            "consecutive_failures": state.consecutive_failures,
            "cooldown": cooldown,
            "public_fallback": {
                "requests": state.fallback_requests,
                "failures": state.fallback_failures,
                "last_at": _iso(state.last_fallback_at),
                "last_problem": state.last_fallback_problem,
            },
            "waits": {"count": state.waits, "seconds": round(state.waited_seconds, 1)},
            "last_outage": state.last_outage,
            "alert_minutes": alert_minutes,
        }
        if state.unavailable_since is None:
            known = state.last_success_at is not None
            return {
                **document,
                "state": "ok" if known else "unknown",
                "long_outage": False,
                "message": (
                    "The MusicBrainz mirror answers."
                    if known
                    else "No MusicBrainz mirror request has been answered or refused yet."
                ),
                "next_steps": [],
            }
        minutes = max(0.0, (moment - state.unavailable_since).total_seconds() / 60)
        long_outage = minutes >= alert_minutes
        cause = state.last_cause or "unknown"
        behind = {
            "public_rate_limited": (
                "lookups go to musicbrainz.org at its one request per second meanwhile"
            ),
            "wait": "lookups wait for the mirror for the configured wait time, then fail",
            "fail": "lookups fail until it answers under your mirror fallback setting",
        }.get(fallback, fallback)
        steps = [
            f"Check that the mirror answers: GET {mirror_url.rstrip('/')}/ws/2/artist/"
            "89ad4ac3-39f7-470e-963a-56509c546377?fmt=json should return 200.",
            "If the mirror runs in WSL, check its distro is running and a session keeps it "
            "alive (WSL stops a distro no session holds); 'wsl --shutdown' and a restart clear a "
            "hung relay. After a restart its search index answers 503 for 2-5 minutes.",
            "BeatNeat's lookups resume on the mirror by themselves once it answers "
            "(the next request after the shared cooldown).",
        ]
        return {
            **document,
            "state": "unavailable",
            "long_outage": long_outage,
            "unavailable_since": _iso(state.unavailable_since),
            "minutes": round(minutes, 1),
            "last_cause": cause,
            "last_message": state.last_message,
            "message": (
                f"The MusicBrainz mirror has not answered for {minutes:.0f} minutes (since "
                f"{state.unavailable_since:%Y-%m-%d %H:%M} UTC; last: {cause}); {behind}."
            ),
            "next_steps": steps if long_outage else steps[:1],
        }


TRACKER: Final = MirrorHealthTracker()


__all__ = ["TRACKER", "MirrorHealthTracker"]
