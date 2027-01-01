"""Restores that broke off before they took ratings and tags back from the kept copy (0.9.10).

A restore first puts its songs back. Then it takes back what the kept copies had received for
them: ratings, plays and labels in Plex, and tags in the file. A power cut or a killed program
before the end leaves the songs and their playlists whole, but a kept copy can keep something. The
restore's journal entry names what it was going to take back (``TAKES_BACK``), and the journals of
the two carries say what became of each. Activity and the answer of a second restore say it with
one sentence for as long as a carry stands. Only journals are read here, never Plex or a file.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Iterator, Mapping
from itertools import batched
from typing import Any, Final

from sqlalchemy import bindparam, select, text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.duplicate_recovery_repository import payload_path
from beatneat.db.models import DuplicateRecoveryEventModel, FileTransactionEventModel
from beatneat.db.plex_repair_journal import USER_DATA_CARRY_SPEC, RepairJournal

# On a restore's journal entries: the carries it takes back once its songs are there.
TAKES_BACK: Final = "restore_takes_back"
RUN_KEY: Final = "recovery_restore_run_id"
CARRY_UNFINISHED: Final = "carry_unfinished"
CARRY_UNFINISHED_TEXT: Final = (
    "The copy you kept may still have ratings or tags of the restored one."
)

_WRITTEN: Final = ("COMMITTED", "RECOVERED_COMMITTED")
# Few and large questions: SQLite may look through every restore for each.
_CHUNK: Final = 5_000


def takes_back(carries: Iterable[object]) -> dict[str, object]:
    """What a restore's journal entries say of these carries (none: nothing)."""

    named = [carry for carry in carries if isinstance(carry, str) and carry]
    return {TAKES_BACK: named} if named else {}


def give_back_run_id(run_id: str) -> str:
    """The run id of the rating carries an Undo of restore run ``run_id`` gives back."""

    return hashlib.sha256(f"restore-undo:{run_id}".encode()).hexdigest()[:32]


def unfinished_restores(
    session_factory: sessionmaker[Session], restores: Iterable[str]
) -> frozenset[str]:
    """Those of these restores that did not take everything back."""

    return _unfinished(
        session_factory, restores, DuplicateRecoveryEventModel.operation_id, include_undo=True
    )


def unfinished_removals(
    session_factory: sessionmaker[Session], removals: Iterable[str]
) -> frozenset[str]:
    """Those of these removals that a restore reversed without taking everything back."""

    return _unfinished(session_factory, removals, payload_path("$.details.parent_operation_id"))


def said_unfinished(
    session_factory: sessionmaker[Session], already_back: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """The songs a second restore finds back already, with the sentence where it is true."""

    rows = [dict(item) for item in already_back]
    unfinished = unfinished_removals(session_factory, (str(row["operation_id"]) for row in rows))
    return [
        {**row, CARRY_UNFINISHED: True, "message": f"{row['message']} {CARRY_UNFINISHED_TEXT}"}
        if row["operation_id"] in unfinished
        else row
        for row in rows
    ]


def _unfinished(
    session_factory: sessionmaker[Session],
    operations: Iterable[str],
    named_by: Any,
    *,
    include_undo: bool = False,
) -> frozenset[str]:
    model = DuplicateRecoveryEventModel
    promised = payload_path(f"$.details.{TAKES_BACK}")
    carries: dict[str, set[str]] = {}
    returns: dict[tuple[str, str], set[str]] = {}
    with session_factory() as session:
        for chunk in batched(dict.fromkeys(operations), _CHUNK):
            for operation, named, run in session.execute(
                select(named_by, promised, payload_path(f"$.details.{RUN_KEY}")).where(
                    model.transaction_kind == "duplicate_restore",
                    model.event_type == "COMPLETED",
                    named_by.in_(chunk),
                    promised.is_not(None),
                )
            ):
                for carry in json.loads(named):
                    carries.setdefault(str(carry), set()).add(str(operation))
                    if include_undo and run:
                        key = (give_back_run_id(str(run)), str(carry))
                        returns.setdefault(key, set()).add(str(operation))
        over = set(_tags_back(session, carries)) if carries else set()
        interrupted = _interrupted_returns(session, returns)
    if left := [carry for carry in carries if carry not in over]:
        # A rating carry is over once it was taken back, or when it never gave anything.
        over |= RepairJournal(session_factory, USER_DATA_CARRY_SPEC).ended(left)
    return interrupted | frozenset(
        operation
        for carry, restores in carries.items()
        if carry not in over
        for operation in restores
    )


def _interrupted_returns(
    session: Session, returns: Mapping[tuple[str, str], set[str]]
) -> frozenset[str]:
    """Last attempt for this restore and this carry only. A retry supersedes a cut-off attempt."""
    query = text(
        "SELECT first.run_id, json_extract(first.payload_document, '$.details.given_back_from'), "
        "(SELECT last.event_type FROM duplicate_user_data_events last "
        "WHERE last.carry_id = first.carry_id ORDER BY last.event_index DESC LIMIT 1) "
        "FROM duplicate_user_data_events first WHERE first.event_type = 'STARTED' "
        "AND first.run_id IN :runs ORDER BY first.sequence"
    ).bindparams(bindparam("runs", expanding=True))
    unfinished: set[str] = set()
    for runs in batched(dict.fromkeys(run for run, _ in returns), _CHUNK):
        heads = {
            (run, carry): state for run, carry, state in session.execute(query, {"runs": runs})
        }
        for key, state in heads.items():
            if state in {"STARTED", "PARTIAL", "UNDO_FAILED"}:
                unfinished.update(returns.get(key, ()))
    return frozenset(unfinished)


def _tags_back(session: Session, writes: Iterable[str]) -> Iterator[str]:
    """Those of these tag writes that an Undo reversed."""

    model = FileTransactionEventModel
    for chunk in batched(writes, _CHUNK):
        found = session.scalars(
            select(model.parent_operation_id).where(
                model.transaction_kind == "file_undo",
                model.parent_operation_id.in_(chunk),
                model.event_type.in_(_WRITTEN),
            )
        )
        yield from map(str, found)


__all__ = [
    "CARRY_UNFINISHED",
    "CARRY_UNFINISHED_TEXT",
    "TAKES_BACK",
    "said_unfinished",
    "takes_back",
    "unfinished_removals",
    "unfinished_restores",
]
