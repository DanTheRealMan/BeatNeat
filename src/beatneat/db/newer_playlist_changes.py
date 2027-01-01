"""Whether BeatNeat itself changed a playlist again after a change that is undone now (0.9.10).

An Undo leaves a playlist alone that something else saved since. A newer change of BeatNeat is not
such a one: undone first, it gives the playlist back exactly as the older change left it. So the
older Undo asks for that instead of leaving the playlist without its lines.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Generator, Iterator, Mapping, Sequence
from contextlib import closing, suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Protocol

from sqlalchemy import DateTime, bindparam, func, select, text
from sqlalchemy.orm import aliased

from beatneat.application.companion_files import CompanionFileError
from beatneat.application.playlist_file_updates import MAX_PLAYLIST_BYTES, PlaylistEdit
from beatneat.db.engine import SessionFactory
from beatneat.db.filename_evidence import UnreadableEvidenceError, unpacked_plan
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import (
    FilenamePlaylistCheckpointModel,
    FilenameRenameEventModel,
    FileTransactionEventModel,
    PlaylistFileEventModel,
)
from beatneat.db.plex_nfo_repository import playlist_target_key

# What each removal recorded before it replaced a playlist. A restore names the state that it found,
# which something else can have made.
_REMOVALS: Final = text(
    "SELECT event.payload_document FROM removal_playlist_checkpoints AS checkpoint "
    "JOIN duplicate_recovery_events AS event "
    "ON event.sequence = checkpoint.removal_event_sequence "
    "WHERE event.occurred_at > :since AND event.transaction_kind <> 'duplicate_restore' "
    "AND instr(event.payload_document, :sha256) > 0"
).bindparams(bindparam("since", type_=DateTime()))

# What each conversion, and its Undo, made of a playlist, and its song before and after.
_CONVERSIONS: Final = tuple(
    text(
        "SELECT event.occurred_at AS at, checkpoint.phase AS phase, "  # nosec B608
        f"checkpoint.{identifier} AS change, first.source_path AS source, "
        f"json_extract(first.payload_document, '$.details.{target}') AS target, "
        f"checkpoint.evidence_document AS evidence FROM {journal}_conversion_playlist_checkpoints "
        f"AS checkpoint JOIN {journal}_conversion_events AS event "
        f"ON event.sequence = checkpoint.{sequence} JOIN {journal}_conversion_events AS first "
        f"ON first.{identifier} = checkpoint.{identifier} AND first.event_index = 1 "
        "WHERE event.occurred_at > :since ORDER BY event.sequence"
    )
    .bindparams(bindparam("since", type_=DateTime()))
    .columns(at=DateTime())
    for journal, identifier, sequence, target in (
        ("format", "conversion_id", "conversion_event_sequence", "target"),
        ("lossless", "operation_id", "lossless_event_sequence", "target_path"),
    )
)

type Content = tuple[int, str]


class _AnyStep(Protocol):
    """A change of a playlist: when, and what the playlist held before and after it."""

    @property
    def at(self) -> datetime: ...
    @property
    def before(self) -> Content: ...
    @property
    def after(self) -> Content: ...


@dataclass(frozen=True, slots=True)
class PlaylistStep:
    """One change that BeatNeat made to a playlist, or the Undo of one.

    ``songs``: the file that the lines of each of its files name after the change (None: the lines
    went away). An Undo has those of the change that it takes back, and its ``change``."""

    change: str
    undo: bool
    at: datetime
    path: Path
    before: Content
    after: Content
    songs: Mapping[Path, Path | None]
    # A conversion's Undo finds its own lines, whatever the other changes made of the rest.
    conversion: bool = False


def utc(at: datetime) -> datetime:
    """The time as the journals hold it."""

    return at if at.tzinfo is None else at.astimezone(UTC).replace(tzinfo=None)


def playlist_steps(sessions: SessionFactory, since: datetime) -> dict[Path, list[PlaylistStep]]:
    """0.9.10: what Renames, Applies, conversions and their Undos made of each playlist since, the
    earliest first. Removals have their own journal (``application/removal_playlist_undo``).
    A change that stopped, or that left a playlist alone, is among them: only one that leads to
    the bytes a playlist holds says anything about it."""

    steps: dict[Path, list[PlaylistStep]] = {}
    found = [*_renames(sessions, since), *_applies(sessions, since), *_converted(sessions, since)]
    for step in sorted(found, key=lambda each: each.at):
        steps.setdefault(step.path, []).append(step)
    return steps


def _steps(
    evidence: Any, change: str, undo: bool, at: datetime, songs: Mapping[Path, Path], **kind: bool
) -> Iterator[PlaylistStep]:
    for swap in evidence["files"]:
        before, after = (swap[name]["identity"] for name in ("before", "staged"))
        yield PlaylistStep(
            change,
            undo,
            utc(at),
            Path(before["path"]),
            (before["size_bytes"], before["sha256_hex"]),
            (after["size_bytes"], after["sha256_hex"]),
            songs,
            **kind,
        )


def _renames(sessions: SessionFactory, since: datetime) -> Iterator[PlaylistStep]:
    event, checkpoint = FilenameRenameEventModel, FilenamePlaylistCheckpointModel
    with sessions() as session:
        rows = session.execute(
            select(event, checkpoint.evidence_document)
            .join(checkpoint, checkpoint.filename_event_sequence == event.sequence)
            .where(checkpoint.phase == "PREPARED", event.occurred_at > since)
            .order_by(event.sequence)
        ).all()
    for row, evidence in rows:
        with suppress(UnreadableEvidenceError, KeyError, TypeError, ValueError):
            plan = json.loads(unpacked_plan(json.loads(row.payload_document)["plan_document"]))
            songs = {
                Path(member["source"]["path"]): Path(member["target_path"])
                for member in plan["members"]
            }
            undo = row.transaction_kind == "filename_undo"
            change = str(row.parent_operation_id if undo else row.operation_id)
            yield from _steps(json.loads(evidence), change, undo, row.occurred_at, songs)


def _applies(sessions: SessionFactory, since: datetime) -> Iterator[PlaylistStep]:
    event = FileTransactionEventModel
    with sessions() as session:
        rows = session.scalars(
            select(event)
            .where(
                event.occurred_at > since,
                event.event_type.in_(("COMMITTED", "RECOVERED_COMMITTED")),
                func.instr(event.payload_document, '"playlist_swaps"') > 0,
            )
            .order_by(event.sequence)
        ).all()
    for row in rows:
        with suppress(KeyError, TypeError, ValueError):
            payload = json.loads(row.payload_document)
            manifest = json.loads(payload["manifest_document"])
            songs = {Path(manifest["source"]["path"]): Path(manifest["target_path"])}
            undo = row.transaction_kind == "file_undo"
            change = str(row.parent_operation_id if undo else row.operation_id)
            evidence = payload["after"]["playlist_swaps"]
            yield from _steps(evidence, change, undo, row.occurred_at, songs)


def _converted(sessions: SessionFactory, since: datetime) -> Iterator[PlaylistStep]:
    with sessions() as session:
        rows = [row for each in _CONVERSIONS for row in session.execute(each, {"since": since})]
    for row in rows:
        with suppress(KeyError, TypeError, ValueError):
            songs = {Path(row.source): Path(row.target)}
            undo = row.phase == "UNDO_STARTED"
            evidence = json.loads(row.evidence)["swaps"]
            yield from _steps(evidence, row.change, undo, row.at, songs, conversion=True)


class NewerPlaylistChange(CompanionFileError):
    """The playlist is as a newer change of BeatNeat left it. ``undone``: every newer change was
    undone again, so none is left to undo first. ``changed_elsewhere``: that too, but something
    else saved the playlist before those."""

    def __init__(
        self,
        edit: PlaylistEdit,
        *,
        undone: bool = False,
        changed_elsewhere: bool = False,
    ) -> None:
        super().__init__(
            f'Undo the newer change first. It also changed the playlist "{edit.path.name}".'
        )
        self.undone = undone
        self.changed_elsewhere = changed_elsewhere


def require_newest_playlist_change(
    sessions: SessionFactory, edit: PlaylistEdit, since: datetime, *, copy: Path | None = None
) -> None:
    """Refuse the Undo of ``edit`` while the playlist is as a newer change of BeatNeat left it. Not
    for the others of its own run (``edit.shared_base``), whose lines are known. ``copy``: a copy
    of the playlist to judge in its place."""

    try:
        with (copy or edit.path).open("rb") as stream:
            data = stream.read(MAX_PLAYLIST_BYTES + 1)
    except OSError:
        return
    sha256 = hashlib.sha256(data).hexdigest()
    before, undone = _before_the_conversions(sessions, edit, since, sha256)
    if before != sha256:
        own = before == edit.updated_sha256
        # A removal or a rename in between: its own Undo needs the playlist as it left it.
        between = not own and _changed_by_another(sessions, edit, since, before)
        undone = undone and not between
        whole = own or _of_its_run(sessions, edit, since, before)
        raise NewerPlaylistChange(
            edit,
            undone=undone and whole,
            changed_elsewhere=undone and not whole,
        )
    if _changed_by_another(sessions, edit, since, sha256):
        raise NewerPlaylistChange(edit)


def _before_the_conversions(
    sessions: SessionFactory, edit: PlaylistEdit, since: datetime, sha256: str
) -> tuple[str, bool]:
    """What the playlist held before the conversions since that made it what it is, and before the
    changes that were undone again. And whether there were only such ones."""

    from beatneat.application.removal_playlist_undo import removal_steps

    steps = [
        *playlist_steps(sessions, since).get(edit.path, ()),
        *(step.plain() for step in removal_steps(sessions).get(edit.path, ())),
    ]
    undone, only_undone = set[str](), True
    for step in sorted(steps, key=lambda each: each.at, reverse=True):
        if sha256 == edit.updated_sha256 or step.at <= utc(since):
            break
        if step.after[1] != sha256:
            continue
        if step.undo:
            undone.add(step.change)
        elif step.change not in undone:
            if not step.conversion:
                continue
            only_undone = False
        sha256 = step.before[1]
    return sha256, only_undone


def unknown_version(steps: Sequence[_AnyStep], written: str, now: str) -> str | None:
    """Where the way back from ``now`` through these ``steps``, the earliest first, ends when it
    doesn't come to ``written`` (all SHA-256). None: they made every change in between."""

    for step in reversed(steps):
        if now == written:
            return None
        if step.after[1] == now:
            now = step.before[1]
    return None if now == written else now


def saved_elsewhere(
    sessions: SessionFactory, path: Path, written: str, since: datetime, now: str
) -> str | None:
    """0.9.10: what another program saved in this playlist since a change of BeatNeat that left it
    as ``written``, while it holds ``now`` (all SHA-256). BeatNeat can have changed it again after
    that. None: nobody but BeatNeat changed it."""

    from beatneat.application.playlist_catch_up import catch_up_steps
    from beatneat.application.removal_playlist_undo import removal_steps

    steps: list[_AnyStep] = [
        *playlist_steps(sessions, since).get(path, ()),
        *(each for each in removal_steps(sessions).get(path, ()) if each.at > utc(since)),
    ]
    steps.sort(key=lambda step: step.at)
    if (found := unknown_version(steps, written, now)) is None:
        return None
    if not (repairs := [each for each in catch_up_steps(sessions, path) if each.at > utc(since)]):
        return found
    return unknown_version(sorted([*steps, *repairs], key=lambda step: step.at), written, now)


def _of_its_run(sessions: SessionFactory, edit: PlaylistEdit, since: datetime, sha256: str) -> bool:
    """Whether another change of its own run left the playlist so."""

    return edit.shared_base is not None and _changed_by_another(
        sessions, replace(edit, shared_base=None), since, sha256
    )


def _changed_by_another(
    sessions: SessionFactory, edit: PlaylistEdit, since: datetime, sha256: str
) -> bool:
    key = normalize_path(edit.path)
    if newer_order(sessions, edit.path, since, sha256):
        return True
    with closing(_others_changes(sessions, since, sha256)) as changes:
        for document in changes:
            for found in _edits(document, sha256):
                newer = PlaylistEdit.from_document(found)
                if normalize_path(newer.path) == key and (
                    newer.shared_base is None or newer.shared_base != edit.shared_base
                ):
                    return True
    return False


def newer_order(sessions: SessionFactory, path: Path, since: datetime, sha256: str) -> bool:
    """0.9.11: whether the Playlists page wrote the playlist as it is now. A saved rule's file is
    another matter: the rule fills it again."""

    event = PlaylistFileEventModel
    later = aliased(PlaylistFileEventModel)
    moment = since if since.tzinfo is not None else since.replace(tzinfo=UTC)
    with sessions() as session:
        return (
            session.scalar(
                select(event.sequence)
                .where(
                    event.target_key == playlist_target_key(path),
                    event.phase == "COMMITTED",
                    event.occurred_at >= int(moment.timestamp()),
                    func.json_type(event.plan_document, "$.purpose") == "text",
                    func.json_extract(event.plan_document, "$.sha256") == sha256,
                    ~select(later.sequence)
                    .where(later.operation_id == event.operation_id, later.phase == "UNDONE")
                    .exists(),
                )
                .limit(1)
            )
            is not None
        )


def _others_changes(sessions: SessionFactory, since: datetime, sha256: Any) -> Generator[Any]:
    files, renames = FileTransactionEventModel, FilenameRenameEventModel
    with sessions() as session:
        yield from session.scalars(
            select(files.payload_document).where(
                files.occurred_at > since,
                files.event_type.in_(("COMMITTED", "RECOVERED_COMMITTED")),
                files.transaction_kind == "file_apply",
                func.instr(files.payload_document, sha256) > 0,
            )
        )
        for document in session.scalars(
            select(renames.payload_document).where(
                renames.occurred_at > since,
                renames.event_type == "COMMITTED",
                renames.transaction_kind == "filename_apply",
            )
        ):
            try:
                yield unpacked_plan(json.loads(document)["plan_document"])
            except UnreadableEvidenceError:
                continue  # it proves nothing about any playlist
        yield from session.scalars(_REMOVALS, {"since": since, "sha256": sha256})


def _edits(value: Any, sha256: Any) -> Iterator[dict[str, Any]]:
    """The playlist changes in a journal's document that end with these bytes. One document can
    hold another one as text."""

    if isinstance(value, str) and sha256 in value and value.startswith(("{", "[")):
        yield from _edits(json.loads(value), sha256)
    elif isinstance(value, dict):
        if value.get("updated_sha256") == sha256:
            yield value
        else:
            for each in value.values():
                yield from _edits(each, sha256)
    elif isinstance(value, list):
        for each in value:
            yield from _edits(each, sha256)


__all__ = [
    "NewerPlaylistChange",
    "PlaylistStep",
    "playlist_steps",
    "require_newest_playlist_change",
    "saved_elsewhere",
    "unknown_version",
    "utc",
]
