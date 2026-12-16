"""Back off a track whose research fails the same way (0.8.37 part AC2, limitation FA-9).

A track whose research fails the same way on every pass (an unexpected error, or a provider's
final refusal: identification "failed", provider state "failed_terminal", the same reason) was
researched and reported failed again on every Full Auto and ``library.process`` pass. Nothing
about the track or the app had changed, so the next attempt could only fail the same way. A
passing provider fault (``failed_retryable``) keeps its own retry schedule and is not counted.

Each failed research is remembered (the ``batch_refusal_memory`` table, operation
:data:`OPERATION`): the failure's reason (``code``: a digest of it) and the track's state when it
failed (``identity``: the app version, the file's size and modification time and its current
fingerprint). After :data:`REPEATS` failures with the same reason and the same state in a row,
the automatic passes leave the track until the app version or the file changes, or a person asks
for its research again (a forced research ignores the memory). A research that ends without
failing forgets it.

``research_repeat_failure_backoff``: ``until_change`` (default) backs off as above,
``every_pass`` researches such a track on every pass (before 0.8.37).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, Final

from beatneat import __version__
from beatneat.db.inventory_scope import normalize_path

OPERATION: Final = "research.repeat_failure"
REPEATS: Final = 2
MAX_AGE_DAYS: Final = 365
_NUMBERS: Final = re.compile(r"\d+")


def failure_code(reason: str) -> str:
    """A digest of a failure's reason with its numbers left out (an id or a count in an error
    message does not make it another failure)."""

    text = _NUMBERS.sub("#", " ".join(str(reason or "").split()).casefold())
    return "failure-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def state_identity(record: Any, *, version: str = __version__) -> str:
    """The app version and the file's state a failure is remembered with."""

    return "|".join(
        str(part)
        for part in (
            version,
            getattr(record, "size_bytes", ""),
            getattr(record, "modified_time_ns", ""),
            getattr(record, "current_fingerprint_id", ""),
        )
    )


def item_key(path: Path | str) -> str:
    return normalize_path(Path(path))


class ResearchFailureMemory:
    """Remembers failed research and tells whether a track should wait (see the module)."""

    def __init__(
        self,
        session_factory: Any,
        *,
        version: str = __version__,
        memory_factory: Callable[[Any], Any] | None = None,
    ) -> None:
        from beatneat.application.batch_planning import RefusalMemory

        self._version = version
        self._memory = (memory_factory or RefusalMemory)(session_factory)

    def remember(self, record: Any, reason: str) -> None:
        from beatneat.application.batch_planning import Refusal

        self._memory.record(
            OPERATION,
            (
                Refusal(
                    item=item_key(record.path),
                    code=failure_code(reason),
                    identity=state_identity(record, version=self._version),
                    message=str(reason or "")[:300] or None,
                ),
            ),
            max_age_days=MAX_AGE_DAYS,
        )

    def forget(self, paths: Iterable[Path | str]) -> None:
        items = [item_key(path) for path in paths]
        if items:
            self._memory.record(OPERATION, (), cleared=items, max_age_days=MAX_AGE_DAYS)

    def waits(self, record: Any) -> bool:
        """The track failed :data:`REPEATS` times the same way in its present state and app
        version."""

        item = item_key(record.path)
        standing = self._memory.standing(
            OPERATION,
            {item: state_identity(record, version=self._version)},
            max_age_days=MAX_AGE_DAYS,
        )
        refusal = standing.get(item)
        return refusal is not None and int(refusal.count) >= REPEATS
