"""Read-only evidence for Hidden songs. A path alone cannot identify the song."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterator, Mapping
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import select, text

from beatneat.application import gui_yield
from beatneat.db.audio_repair_repository import DONE, AudioRepairRepository
from beatneat.db.engine import SessionFactory
from beatneat.db.filename_evidence import unpacked_plan
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.media_repair_journal import AUDIO_REPAIR_SPEC
from beatneat.db.models import (
    ArtworkTransactionEventModel,
    FileTransactionEventModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)
from beatneat.db.plex_repair_journal import RepairJournal

_PAGE: Final = 100
_DAMAGED: Final = (AttributeError, IndexError, KeyError, RecursionError, TypeError, ValueError)
_FROM_REVIEW: Final = text(
    "SELECT sequence, transaction_kind, json_extract(payload_document, '$.plan_document'), "
    "occurred_at FROM filename_rename_events "
    "WHERE event_type = 'COMMITTED' AND sequence > :last ORDER BY sequence LIMIT :page"
)
_OF_THE_LIBRARY: Final = text(
    "SELECT done.sequence, plan.kind, plan.plan_document, done.occurred_at "
    "FROM album_move_events AS done "
    "JOIN album_move_plans AS plan ON plan.operation_id = done.operation_id "
    "WHERE done.phase = 'COMMITTED' AND done.sequence > :last ORDER BY done.sequence LIMIT :page"
)


class Renames:
    """When BeatNeat gave a song the name that it has. One entry of a rename journal names many
    songs, and no index finds one of them. So the first question reads every finished rename once,
    and each check asks one of these. ``stop`` ends that read: no answer is used after it."""

    def __init__(self, factory: SessionFactory, stop: Callable[[], bool] = lambda: False) -> None:
        self._factory, self._stop = factory, stop
        self._moments: dict[bytes, datetime] | None = None

    def at(self, path: str, sha: str) -> datetime | None:
        if self._moments is None:
            self._moments = {}
            for name, digest, at in self._read():
                key = _key(name, digest)
                self._moments[key] = max(at, self._moments.get(key, at))
        return self._moments.get(_key(path, sha))

    def _read(self) -> Iterator[tuple[str, str, datetime]]:
        for query, names in ((_FROM_REVIEW, _reviewed), (_OF_THE_LIBRARY, _moved)):
            last = 0
            while not self._stop():
                with self._factory() as session:
                    rows = session.execute(query, {"last": last, "page": _PAGE}).all()
                if not rows:
                    break
                last = rows[-1][0]
                for _sequence, kind, document, at in rows:
                    gui_yield.pause_for_gui()
                    found: list[tuple[str, str]] = []
                    with suppress(*_DAMAGED):  # a damaged entry proves nothing
                        found = names(kind, document)
                    for name, digest in found:
                        yield name, digest, _moment(at)


def _reviewed(kind: str, document: str) -> list[tuple[str, str]]:
    """The names that a Rename gave, or gave back (its Undo has the same plan)."""
    members = json.loads(unpacked_plan(document))["members"]
    return [
        (
            member["target_path"] if kind == "filename_apply" else member["source"]["path"],
            member["source"]["sha256_hex"],
        )
        for member in members
    ]


def _moved(_kind: str, document: str) -> list[tuple[str, str]]:
    """The names of a whole-library Rename (its Undo has a plan of its own)."""
    stored = json.loads(document)
    hashes = stored["hashes"]
    return [
        (member["target"], hashes[str(member["ordinal"])]) for member in stored["plan"]["members"]
    ]


def _key(path: str, sha: str) -> bytes:
    """300,000 renamed songs take 40 MB as keys, and several times that as whole names."""
    name = f"{normalize_path(path)}\0{sha}".encode("utf-8", "surrogatepass")
    return hashlib.blake2b(name, digest_size=16).digest()


def _moment(value: str | int) -> datetime:
    if isinstance(value, int):
        return datetime.fromtimestamp(value / 1e9, UTC)
    at = datetime.fromisoformat(value)
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def changed_days(
    factory: SessionFactory, songs: Mapping[str, str], renames: Renames | None = None
) -> dict[str, str]:
    """Latest documented change of these exact bytes at this name, in local time. A song that is
    missing here can have been changed all the same: not every journal is asked."""
    days: dict[str, str] = {}
    if not songs:
        return days
    named = {normalize_path(path): path for path in songs}

    def remember(path: str, sha: object, at: datetime) -> None:
        song = named.get(normalize_path(path))
        if song is not None and sha == songs[song]:
            if at.tzinfo is None:
                at = at.replace(tzinfo=UTC)
            days[song] = max(days.get(song, ""), at.astimezone().date().isoformat())

    renames = renames or Renames(factory)
    for path, sha in songs.items():
        if (at := renames.at(path, sha)) is not None:
            remember(path, sha, at)
    with factory() as session:
        decisions = (
            select(ReviewDecisionModel.id)
            .join(
                InventoryRecordModel,
                InventoryRecordModel.id == ReviewDecisionModel.inventory_record_id,
            )
            .where(InventoryRecordModel.normalized_path.in_([normalize_path(p) for p in songs]))
        )
        committed = ("COMMITTED", "RECOVERED_COMMITTED")
        files = select(FileTransactionEventModel).where(
            FileTransactionEventModel.manifest_decision_id.in_(decisions),
            FileTransactionEventModel.transaction_kind == "file_apply",
            FileTransactionEventModel.event_type.in_(committed),
        )
        covers = select(ArtworkTransactionEventModel).where(
            ArtworkTransactionEventModel.review_decision_id.in_(decisions),
            ArtworkTransactionEventModel.transaction_kind == "artwork_apply",
            ArtworkTransactionEventModel.event_type.in_(committed),
        )

        def transaction(row: FileTransactionEventModel | ArtworkTransactionEventModel) -> None:
            payload: dict[str, Any] = json.loads(row.payload_document)
            after = payload.get("after")
            if isinstance(after, dict):
                remember(
                    str(after.get("path") or payload.get("source_path")),
                    after.get("sha256_hex") or after.get("sha256"),
                    row.occurred_at,
                )

        for file in session.scalars(files):
            transaction(file)
        for cover in session.scalars(covers):
            transaction(cover)
        for trim in AudioRepairRepository(session).list_for_paths([Path(p) for p in songs]):
            if trim.state == DONE:
                remember(str(trim.path), trim.after_sha256, datetime.fromisoformat(trim.created_at))
    journal = RepairJournal(factory, AUDIO_REPAIR_SPEC)
    for entry in journal.scope_entries(list(songs)):
        if entry.state == "REPAIRED":
            remember(entry.scope, entry.outcome.get("sha256"), entry.updated_at)
        elif entry.state == "UNDONE":
            remember(entry.scope, entry.started.get("sha256"), entry.updated_at)
    return days
