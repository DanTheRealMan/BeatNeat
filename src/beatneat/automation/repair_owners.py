"""Which program is working on a repair that its journal shows half done (0.9.1).

A repair writes each step into its journal, so another program can finish or close one that
stopped. That is only right when it did stop: closed while its program still worked, the entry was
over and the original, which that program then moved, had no way back. So ``STARTED`` (and the
start of an Undo) names its program: the computer, the process with its start time, and the writer
lease it had.

* This program: it works on the entry while the entry is marked running here
  (``recovery_availability.running``).
* Another program on this computer: while that very process runs. Not only while it has the lease:
  one that just lost it may still be moving a file.
* A program on another computer cannot be asked: while its lease is the current one, and for as
  long as a lease lasts after its last step (as ``automation/run_owners`` decides for runs).

An entry that names no program is older than this rule, and its program has ended. One that stays
open with a reason is not worked on either: each start looks at it again.

A program on another computer can also only sleep. So the one that works asks once more, right
before a song leaves its place, whether it still has the writing role (:func:`still_writing`).
"""

from __future__ import annotations

import os
import socket
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Final, Literal

from sqlalchemy import text

from beatneat.application import recovery_availability
from beatneat.automation.run_owners import LEASE_SQL, holds_lease
from beatneat.db.engine import SessionFactory
from beatneat.db.plex_repair_journal import JournalEntry
from beatneat.db.writer_lease import LEASE_TTL, started_lease, writing_has_ended
from beatneat.process_alive import process_is_running, process_started_at

_HALF_DONE: Final = frozenset({"STARTED", "STAGED", "ORIGINAL_RECOVERED", "UNDO_FAILED"})


def this_program(session_factory: SessionFactory) -> dict[str, Any]:
    """What a journal event keeps of the program that writes it."""

    lease = started_lease(session_factory.kw["bind"])
    return {
        "computer": socket.gethostname(),
        "process_id": os.getpid(),
        "process_started": process_started_at(os.getpid()),
        "lease": None if lease is None else lease.holder,
    }


def at_work(session_factory: SessionFactory, entry: JournalEntry) -> bool:
    """Whether a program is working on ``entry`` now, so nobody else may finish or close it."""

    if recovery_availability.is_running(entry.entry_id):
        return True
    owner = _owner(entry)
    if owner is None:
        return False
    if _on_this_computer(owner):
        process = int(owner["process_id"])
        if process == os.getpid() or not process_is_running(process):
            return False  # here it would be marked running; there it has ended
        started, recorded = process_started_at(process), owner.get("process_started")
        return started is None or recorded is None or started == recorded
    with session_factory() as session:
        lease = session.execute(text(LEASE_SQL)).first()
    if holds_lease(str(owner.get("lease") or ""), lease):
        return True
    return datetime.now(UTC) - entry.updated_at <= LEASE_TTL


def looked_at_again(state: str, outcome: Mapping[str, Any]) -> bool:
    """Whether each start looks at an entry again: the repair, or an Undo that began, is not
    finished. An Undo that ended with a reason waits for the person."""

    return state in _HALF_DONE and (state != "UNDO_FAILED" or bool(outcome.get("undo_began")))


type Stands = Literal["repaired", "back", "open", "failed"]


def how_it_stands(state: str, outcome: Mapping[str, Any]) -> Stands:
    """Which file the song of an entry has: the repaired one, its original again (``back``) or still
    (``failed``), or that is open. A Library that is behind changes nothing about the file, and an
    Undo that ended with a reason left the repaired one."""

    if state in {"FAILED", "UNDONE"}:
        return "failed" if state == "FAILED" else "back"
    if outcome.get("library_behind"):
        return "back" if state == "UNDO_FAILED" else "repaired"
    return "open" if looked_at_again(state, outcome) else "repaired"


def still_writing(session_factory: SessionFactory) -> bool:
    """Whether this program still holds the writing role. After a sleep another one may have it."""

    engine = session_factory.kw["bind"]
    lease = started_lease(engine)
    if lease is None:
        # A maintenance script takes no lease. A program that closes has had one (0.9.11).
        return not writing_has_ended(engine)
    with session_factory() as session:
        row = session.execute(text(LEASE_SQL)).first()
    return row is not None and str(row[0]) == lease.holder


def _owner(entry: JournalEntry) -> Mapping[str, Any] | None:
    if entry.state not in _HALF_DONE or entry.outcome.get("problem"):
        return None
    if entry.state == "UNDO_FAILED":
        if not entry.outcome.get("undo_began"):
            return None
        owner = entry.outcome.get("program")
    elif entry.outcome.get("resumed"):
        return None  # a later Undo or start went on with it, and stopped too
    else:
        owner = entry.started.get("program")
    return owner if isinstance(owner, Mapping) and owner.get("process_id") else None


def _on_this_computer(owner: Mapping[str, Any]) -> bool:
    return str(owner.get("computer") or "").casefold() == socket.gethostname().casefold()


__all__ = [
    "Stands",
    "at_work",
    "how_it_stands",
    "looked_at_again",
    "still_writing",
    "this_program",
]
