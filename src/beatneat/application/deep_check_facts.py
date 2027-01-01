"""What the Library check-up's page says about its runs: the deep check's weekly time and its last
run, and the check-up that runs or is paused already, in this window or on the server."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from beatneat.db.engine import SessionFactory
from beatneat.db.settings_repository import UserSettingsRepository

_LAST = text(
    "SELECT max(finished_at) FROM operation_runs "
    "WHERE operation = 'library.checkup.run' AND status = 'completed' "
    "AND json_type(arguments_document, '$.deep') = 'true'"
)
# By status (the plus sign): few runs wait, and a library keeps thousands of ended check-ups.
_WAITING = text(
    "SELECT run_id, status, json_type(arguments_document, '$.deep') = 'true' FROM operation_runs "
    "WHERE +operation = 'library.checkup.run' AND status IN ('queued', 'running', 'paused') "
    "ORDER BY submitted_at DESC, rowid DESC"
)
# A deep check whose program ended without a Pause can be continued until another one starts.
_NEWEST_DEEP = text(
    "SELECT run_id, status FROM operation_runs WHERE operation = 'library.checkup.run' "
    "AND json_type(arguments_document, '$.deep') = 'true' "
    "ORDER BY submitted_at DESC, rowid DESC LIMIT 1"
)
_CONTINUED = text(
    "SELECT 1 FROM operation_runs WHERE operation = 'library.checkup.run' "
    "AND json_extract(progress_document, '$.resumed_from') = :run_id LIMIT 1"
)
_PACE = text(
    "SELECT result_document, segments_document FROM operation_runs "
    "WHERE operation = 'library.checkup.run' AND status = 'completed' "
    "AND json_type(arguments_document, '$.deep') = 'true' "
    "ORDER BY finished_at DESC LIMIT 5"
)
# A deep check that read fewer tracks than this, or than this part of what waits now, says too
# little about how fast the next one reads.
_READS = "decode_verify"
_PACE_TRACKS = 50
_PACE_REACH = 4


@dataclass(frozen=True, slots=True)
class UnfinishedCheckup:
    """A check-up that waits, runs or can be continued, as its row says."""

    run_id: str
    status: str
    deep: bool

    @property
    def active(self) -> bool:
        return self.status in {"queued", "running"}


@dataclass(frozen=True, slots=True)
class DeepCheckFacts:
    # "off", or the hour on Sundays ("03:00"), in this computer's time.
    schedule: str = "off"
    finished_at: datetime | None = None
    # The check-up to follow: the one that runs, else the paused one.
    unfinished: UnfinishedCheckup | None = None


def unfinished_checkups(session: Session) -> tuple[UnfinishedCheckup, ...]:
    """The check-ups that did not end: those that run first, then the deep checks, each newest
    first. Whoever started them: this window, the server or another program."""

    found = [
        UnfinishedCheckup(str(run_id), str(status), bool(deep))
        for run_id, status, deep in session.execute(_WAITING)
    ]
    newest = session.execute(_NEWEST_DEEP).first()
    if (
        newest is not None
        and newest[1] == "interrupted"
        # A Continue, and a Cancel, of an interrupted check are runs of their own.
        and session.scalar(_CONTINUED, {"run_id": newest[0]}) is None
    ):
        found.append(UnfinishedCheckup(str(newest[0]), "interrupted", True))
    return tuple(sorted(found, key=lambda run: (not run.active, not run.deep)))


def read_deep_check_facts(session_factory: SessionFactory) -> DeepCheckFacts:
    """Read the setting, the newest completed deep check and the check-up to follow. It starts
    nothing."""

    with session_factory() as session:
        schedule = UserSettingsRepository(session).read().library_checkup_deep_schedule
        newest = session.scalar(_LAST)
        unfinished = next(iter(unfinished_checkups(session)), None)
    if not isinstance(newest, str):
        return DeepCheckFacts(schedule, None, unfinished)
    try:
        finished = datetime.fromisoformat(newest)
    except ValueError:
        return DeepCheckFacts(schedule, None, unfinished)
    if finished.tzinfo is None:
        finished = finished.replace(tzinfo=UTC)
    return DeepCheckFacts(schedule, finished, unfinished)


def reading_seconds(session: Session, tracks: int) -> float | None:
    """How long the next deep check takes to read ``tracks`` whole at the speed of the last one;
    None when no run tells. A run's time holds its other work too, so one that read far fewer
    tracks would say much too much."""

    with session.execute(_PACE) as rows:
        for result, segments in rows:
            saved = _document(result)
            stage = next((item for item in saved.get("items", ()) if item["tool"] == _READS), None)
            if stage is None or stage.get("status") in {"unavailable", "disabled"}:
                continue  # a stage that could not finish counts its tracks as done all the same
            done = saved.get("checkpoint", {}).get("done", {}).get(_READS)
            last = _document(segments)
            seconds = (
                last[-1].get("run_active_seconds") if isinstance(last, list) and last else None
            )
            if (
                isinstance(done, int)
                and done >= _PACE_TRACKS
                and done * _PACE_REACH >= tracks > 0
                and isinstance(seconds, (int, float))
                and seconds > 0
            ):
                return float(seconds) / done * tracks
    return None


def _document(value: object) -> Any:
    try:
        return json.loads(value) if isinstance(value, str) else {}
    except ValueError:
        return {}


__all__ = [
    "DeepCheckFacts",
    "UnfinishedCheckup",
    "read_deep_check_facts",
    "reading_seconds",
    "unfinished_checkups",
]
