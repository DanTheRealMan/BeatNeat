"""``library.sound.copies.update``: copies take over what was corrected in their original (0.9.11).

A copy from the Sound workshop gets the tags and the cover its original has now, as long as it is
still what BeatNeat last wrote. One that a person changed is listed and stays as it is. Its sound,
its loudness and its note stay too. Each copy that is written has its own Undo, and the whole run
has one: ``library.sound.undo``.

The program that writes looks for such copies when a job that changed files has ended, and every
quarter of an hour. A copy that could not take over a correction is tried again after a day, or
when its original changes once more. One that isn't there any more is only counted: a person may
delete a copy, and its original has nothing to do with that.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Callable, Collection, Iterator, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol, get_args

from beatneat.application.format_conversion_transactions import FormatConversionTransactions
from beatneat.application.recovery_usage import recovery_journal_mark
from beatneat.automation.format_conversion_operations import FormatConversionOperations
from beatneat.automation.scheduled_runs import WORKS, followed
from beatneat.db.engine import SessionFactory
from beatneat.db.models import AppSettingModel
from beatneat.domain.sound_requests import CopyState, SoundCopiesRequest

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

SOUND_COPIES_UPDATE: Final = "library.sound.copies.update"
NO_RECOVERY: Final = "Choose a recovery folder in Settings before copies are updated."
_LOOK_EVERY: Final = timedelta(minutes=15)
_TRY_AGAIN: Final = timedelta(days=1)
_STATE_KEY: Final = "sound-copies-look"


class SoundCopy(Protocol):
    """A copy whose original has changed (``application/sound_copies``)."""

    @property
    def copy(self) -> Path: ...
    @property
    def original(self) -> Path: ...
    @property
    def status(self) -> str: ...


class CopyUpdate(Protocol):
    """What became of one copy."""

    @property
    def copy(self) -> SoundCopy: ...
    @property
    def status(self) -> str: ...
    @property
    def reason(self) -> str: ...
    @property
    def operation_id(self) -> str | None: ...
    @property
    def changed(self) -> tuple[str, ...]: ...
    @property
    def stays(self) -> tuple[str, ...]: ...


class CopiesBehind(Protocol):
    @property
    def copies(self) -> Sequence[SoundCopy]: ...
    @property
    def checked(self) -> int: ...


class Followers(Protocol):
    """The two calls of ``application/sound_copies``."""

    def copies_behind(
        self, session_factory: SessionFactory, originals: Collection[Path] | None = None
    ) -> CopiesBehind: ...

    def update_copies(
        self,
        session_factory: SessionFactory,
        transactions: Any,
        copies: Sequence[Any],
        *,
        recovery_root: Path,
        run_id: str,
        cover_max_dimension: int | None = None,
        should_stop: Callable[[], bool] = ...,
    ) -> Iterator[CopyUpdate]: ...


def followers() -> Followers:
    module: Any = import_module("beatneat.application.sound_copies")
    found: Followers = module
    return found


@dataclass(frozen=True, slots=True)
class _Looked:
    """``tried``: the copies that the last run took, each with the state of its original.
    ``mark``: how far the journals of file changes were then."""

    at: str | None = None
    run_id: str | None = None
    tried_at: str | None = None
    tried: tuple[str, ...] = ()
    mark: tuple[int, ...] = ()


class SoundCopiesUpdate:
    def __init__(self, service: AutomationService, copies: Followers | None = None) -> None:
        self.service, self.sessions = service, service.session_factory
        self.copies = followers() if copies is None else copies

    def update(self, request: SoundCopiesRequest, controls: Any) -> dict[str, Any]:
        """Update the copies of these originals, or all copies, and list the ones that stay."""

        service, settings = self.service, self.service._settings()
        conversions = FormatConversionOperations(service)
        transactions = FormatConversionTransactions(self.sessions)
        found = self.copies.copies_behind(self.sessions, request.originals)
        root = conversions._recovery_root(settings)
        there = [copy for copy in found.copies if copy.status != "missing"]
        behind = [copy.copy for copy in there if copy.status == "behind"]
        if behind:
            if root is None:
                raise ValueError(NO_RECOVERY)
            sizes = [_size(copy) for copy in behind]
            service._require_recovery_capacity(
                conversions._capacity(root, len(sizes), sum(sizes), reserve=True)
            )
        items: list[dict[str, Any]] = []
        for one in self.copies.update_copies(
            self.sessions,
            transactions,
            there,
            recovery_root=root or Path(),
            run_id=str(controls.run_id),
            cover_max_dimension=settings.conversion_cover_max_dimension or None,
            should_stop=controls.should_stop,
        ):
            if one.status == "updated" and one.operation_id is not None:
                entry = transactions.journal.entry(one.operation_id)
                if entry is not None:
                    conversions._project(entry, undo=False)
            items.append(
                {
                    "operation_id": one.operation_id,
                    "path": str(one.copy.copy),
                    "original": str(one.copy.original),
                    "state": one.status,
                    "message": one.reason,
                    "changed": list(one.changed),
                    "stays": list(one.stays),
                    "can_undo": one.status == "updated",
                }
            )
            controls.position_progress(len(items), len(there), str(one.copy.copy))
        states = Counter(item["state"] for item in items)
        states["missing"] += len(found.copies) - len(there)
        return {
            "items": items,
            "counts": {state: states[state] for state in get_args(CopyState.__value__)},
            "checked_count": found.checked,
            "completed_count": len(items),
            "total": len(there),
            "stopped": len(items) < len(there),
        }

    # -- by itself ------------------------------------------------------------------------------

    def look(self, now: datetime, *, transport: str, scheduled_by: str) -> str:
        """Start a run when an original has changed that no run has seen yet."""

        state, mark = self._load(), recovery_journal_mark(self.sessions)
        early = state.at is not None and now < datetime.fromisoformat(state.at) + _LOOK_EVERY
        if early and (mark == state.mark or self._a_job_works()):
            return "waits"
        if state.run_id is not None:
            run = followed(self.service, state.run_id)
            if run is not None and run.get("status") in WORKS:
                run_id = str(run["run_id"])
                self._save(replace(state, at=now.isoformat(), run_id=run_id, mark=mark))
                return "busy"
        old = state.tried_at is None or now >= datetime.fromisoformat(state.tried_at) + _TRY_AGAIN
        found = self.copies.copies_behind(self.sessions, None)
        behind = {_sign(copy) for copy in found.copies if copy.status == "behind"}
        tried = set() if old else behind.intersection(state.tried)
        if behind == tried:
            self._save(_Looked(now.isoformat(), None, state.tried_at, tuple(sorted(tried)), mark))
            return "nothing_new"
        started = self.service.submit_operation_run(
            SOUND_COPIES_UPDATE, {}, transport=transport, scheduled_by=scheduled_by
        )
        at, run_id = now.isoformat(), str(started["run_id"])
        self._save(_Looked(at, run_id, at, tuple(sorted(behind)), mark))
        return "updates"

    def _a_job_works(self) -> bool:
        """Whether a job is under way: its last change is worth a look, and not each one."""

        return any(
            self.service.list_operation_runs(status=status, limit=1)["runs"]
            for status in ("running", "queued")
        )

    def _load(self) -> _Looked:
        with self.sessions() as session:
            row = session.get(AppSettingModel, _STATE_KEY)
        try:
            values = {} if row is None else json.loads(row.value)
            lists = {name: tuple(values.get(name, ())) for name in ("tried", "mark")}
            return _Looked(**{**values, **lists})
        except (AttributeError, TypeError, ValueError):
            return _Looked()

    def _save(self, state: _Looked) -> None:
        with self.sessions.begin() as session:
            row = session.get(AppSettingModel, _STATE_KEY)
            if row is None:
                row = AppSettingModel(key=_STATE_KEY)
                session.add(row)
            row.value = json.dumps(asdict(state))
            row.updated_at = datetime.fromisoformat(str(state.at))


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _sign(copy: SoundCopy) -> str:
    """The copy and the state of its original."""

    try:
        found = copy.original.stat()
        state = f"{found.st_size} {found.st_mtime_ns}"
    except OSError:
        state = "away"
    return hashlib.sha256(f"{copy.copy}\n{copy.original}\n{state}".encode()).hexdigest()[:16]


__all__ = ["SOUND_COPIES_UPDATE", "SoundCopiesUpdate", "followers"]
