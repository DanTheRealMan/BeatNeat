"""Plex ratings and plays follow renamed files (0.8.x, unreleased; setting
``plex_rename_user_data_carry``).

Plex indexes a renamed or moved file as a new item. A listener's rating, play count, last-played
time and skips are keyed by the item's guid, so they stay only when Plex matches the new item to the
same ``plex://`` guid; a ``local://`` item, or one matched to another guid, starts empty, and its
collections and labels (tags of the item itself) never follow. Before 0.8.x only the duplicates
removal carried them (0.7.98 part A); every rename lost them.

Every rename passes through the Plex playlist carry's scope (``CarryScope``: Full Auto, Review
single and bulk, the artist-name unification, ``library.rename``, the desktop's Rename, Undo of a
rename, lossless and MP2 conversions, the keep-path tools' renames to fit). This module rides along:

* **Capture** (before the file moves): its Plex item, found by its exact path, and that item's user
  data (``PlexClient.read_user_data``). A file whose item holds nothing a carry would give (no
  rating, no plays, no user-added collection, label, mood or genre) is not journaled. One
  ``rename_user_data_events`` entry per file: ``STARTED`` with what its item held. A file that
  moves again before its earlier carry finished takes the earlier entry's data along (the earlier
  entry ends ``NOT_NEEDED``, ``superseded_by`` the new one, once the file moves).
* **Move**: ``MOVED`` with the successor path once the file moved; ``ABANDONED`` when the scope
  closes and the file did not move.
* **Carry** (after a Plex synchronization verified the successor, beside the playlist carry, or
  ``plex.renames.user_data.carry.execute``): the successor's user data is read and
  ``domain/plex_user_data.plan_plex_carry`` decides what it receives (the rating when it has none,
  the plays unless it shares the guid, the user-added collections, labels, moods and genres it
  lacks); the changes are applied with the duplicates removal's Plex writes, read back and
  journaled: ``CARRIED``, ``PARTIAL``, ``FAILED`` (a later synchronization tries again) or
  ``NOT_NEEDED`` (nothing to add: Plex matched the same guid or kept the item).
* **Undo** (``plex.renames.user_data.undo``): the duplicates removal's rules (the rating when the
  item still has the carried one; plays by ``/:/unscrobble`` and one scrobble per own play; added
  tags removed, locks restored).

Removals are not renames: ``library.delete`` and the duplicate recycles keep no successor of their
own, and the duplicates removal carries user data itself (``duplicate_user_data_events``).

0.9.10: a restored song waits here too (``restored``; its path is its own successor): Plex gives it
a new item without the stars, plays and collections it had. ``automation/restored_songs_plex``
writes these entries and follows them; they do not depend on the setting for renamed files, and
the song gets only what Plex shows none of (``domain/plex_user_data.plan_own_values``).

Never blocking: a refused Plex read or an unavailable journal is reported and the file operation
goes on, as for the playlist carry.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4

from beatneat.application.companion_files import CompanionFileError
from beatneat.application.dropped_plex_history import USER_DATA_NOT_MOVED_MESSAGE
from beatneat.application.home_overview import plural
from beatneat.application.metadata_mutation import MetadataMutationError, capture_file_identity
from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    plex_path_match_key,
)
from beatneat.application.removal_playlists import retained_audio_digest
from beatneat.automation.duplicate_user_data_operations import TargetCarry, _rating_keys
from beatneat.config import UserSettings
from beatneat.db.plex_repair_journal import (
    RENAME_USER_DATA_SPEC,
    JournalEntry,
    NewJournalEvent,
    RepairJournal,
    restore_receipts,
    validate_hex_id,
)
from beatneat.db.repositories import normalize_path
from beatneat.domain.plex_user_data import (
    PlexCarryPlan,
    PlexUserData,
    plan_own_values,
    plan_plex_carry,
)
from beatneat.ui.messages_pages import (
    DUP_RESTORE_PLEX_CHANGED,
    DUP_RESTORE_PLEX_CHECK,
    DUP_RESTORE_PLEX_FOUND,
    DUP_RESTORE_PLEX_PARTIAL,
    DUP_RESTORE_PLEX_PLAYS,
)

if TYPE_CHECKING:
    from beatneat.application.plex_integration import PlexPathMapper
    from beatneat.automation.service import AutomationService
    from beatneat.db.engine import SessionFactory

LIST_OPERATION: Final = "plex.renames.user_data.list"
PREVIEW_OPERATION: Final = "plex.renames.user_data.carry.preview"
EXECUTE_OPERATION: Final = "plex.renames.user_data.carry.execute"
UNDO_OPERATION: Final = "plex.renames.user_data.undo"
CARRY_MODES: Final[tuple[str, ...]] = ("carry", "off")
# How a renamed file's data merges into its new item: the duplicates removal's defaults, fixed.
# The new item is the same recording, so a rating it already has wins and plays are added unless
# Plex shares them by guid.
RATING_POLICY: Final = "prefer_kept"
PLAY_POLICY: Final = "add"
TAG_POLICY: Final = "user_added"
OPEN_STATES: Final[tuple[str, ...]] = ("FAILED", "MOVED")
UNDO_STATES: Final = frozenset({"CARRIED", "PARTIAL", "UNDO_FAILED"})
# 0.9.10: on the entry of a song that a restore brought back, its kept copy, and the removal.
RESTORED_KEY: Final = "restored"
KEPT_KEY: Final = "kept_path"
REMOVAL_KEY: Final = "removal_operation_id"
# 0.9.10: what a restored song still waits for, once a part of it went to its own song again.
HELD_KEY: Final = "held_now"
# Removals have no renamed successor (library.delete, recycles) or carry user data themselves
# (the duplicates removal).
REMOVAL_KINDS: Final = frozenset(
    {"library.delete", "duplicates.recycle", "duplicates.auto_deduplicate"}
)
MAX_RUN_CARRIES: Final = 1_000
_LIST_LIMIT: Final = 5_000
# One carry at a time per process: two Plex synchronizations must not both scrobble an entry's
# plays; a capture's look at open entries waits for a running carry.
_CARRY_LOCK = threading.RLock()

WAITING_NOTE: Final = (
    "Before renaming, the journal recorded each file's Plex rating, plays, collections "
    "and labels. A Plex sync transfers them when it indexes the new path. You can also "
    "request that transfer separately."
)
LIMITATIONS: Final = (
    "Plex has no setter for a play count or a last-played time: plays are carried as one "
    "/:/scrobble each (at most 1,000 per file) and the last-played time becomes the carry's time. "
    "Skips are recorded, not carried. The Plex API acts for the token's account (the server "
    "owner's)."
)
UNDO_NOTE: Final = (
    "Undo a rename's Plex data transfer by run or by item. Undo puts back ratings when "
    "the item still has the transferred rating. It restores the original play count and "
    "removes the added tags and collections, with field locks restored."
)


class _Unavailable(Exception):
    """The carry is off, Plex is off or not configured: nothing is captured or carried."""

    def __init__(self, status: str, message: str) -> None:
        super().__init__(message)
        self.status = status


def _key(path: str | Path) -> str:
    return normalize_path(Path(str(path)))


def history_guid(item: PlexUserData) -> str | None:
    """Only an agent track GUID identifies listener history across Plex items."""
    guid = (item.guid or "").casefold()
    prefix = "plex://track/"
    return guid if guid.startswith(prefix) and guid[len(prefix) :].strip() else None


def worth_carrying(data: PlexUserData) -> bool:
    """Whether an item holds anything a carry gives its successor (skips are not carried)."""

    return bool(
        data.user_rating is not None
        or data.view_count > 0
        or any(data.tags.get(kind) for kind in data.carried_kinds(TAG_POLICY))
    )


def _successor(entry: JournalEntry) -> str | None:
    value = entry.outcome.get("successor_path")
    return value if isinstance(value, str) and value else None


def _sources(entry: JournalEntry) -> list[tuple[str, PlexUserData]]:
    found: list[tuple[str, PlexUserData]] = []
    held = entry.outcome.get(HELD_KEY)
    if is_restored(entry) and isinstance(held, Mapping):
        return [(entry.scope, PlexUserData.from_document(held))]
    for item in entry.started.get("sources") or ():
        if isinstance(item, Mapping) and isinstance(item.get("plex"), Mapping):
            try:
                found.append(
                    (str(item.get("path") or entry.scope), PlexUserData.from_document(item["plex"]))
                )
            except ValueError:
                continue
    return found


def is_restored(entry: JournalEntry) -> bool:
    """0.9.10: the entry of a restored song, which waits for its own stars and plays."""

    return entry.started.get(RESTORED_KEY) is True


def restored_file(factory: SessionFactory, path: str, removal: str) -> dict[str, Any] | None:
    """Bind a verified restore to its removal, bytes and audio, also for older receipts."""

    receipt = restore_receipts(factory, [path]).get(path)
    if not receipt or receipt.get(REMOVAL_KEY) != removal:
        return None
    return verified_restore(receipt)


def verified_restore(original: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not original:
        return None
    try:
        identity = capture_file_identity(Path(original["path"]))
        if (
            identity.size_bytes != original["size_bytes"]
            or identity.sha256_hex != original["sha256"]
        ):
            return None
        audio = retained_audio_digest(identity.path)
        if identity.path.stat().st_mtime_ns != identity.modified_time_ns:
            return None
    except (CompanionFileError, MetadataMutationError, OSError, ValueError):
        return None
    return {
        **original,
        "modified_time_ns": identity.modified_time_ns,
        "audio_sha256": audio,
    }


def matches_restore(factory: SessionFactory, entry: JournalEntry) -> bool:
    if not is_restored(entry):
        return True
    if _successor(entry) != entry.scope:
        return False
    removal = str(entry.started.get(REMOVAL_KEY) or "")
    proof = entry.outcome.get("restored_file")
    if "restored_file" not in entry.outcome:
        # Legacy entries can only be proved against the original removal and restore.
        return restored_file(factory, entry.scope, removal) is not None
    return isinstance(proof, dict) and proof == restored_file(factory, entry.scope, removal)


def restored_entries(
    session_factory: SessionFactory, paths: Sequence[str | Path]
) -> list[JournalEntry]:
    """0.9.10: the entries of these songs' restores, oldest first."""

    journal = RepairJournal(session_factory, RENAME_USER_DATA_SPEC)
    return [
        entry
        for entry in journal.scope_entries([str(path) for path in paths])
        if is_restored(entry)
        and (entry.state not in OPEN_STATES or matches_restore(session_factory, entry))
    ]


def still_waiting(entries: Iterable[JournalEntry]) -> dict[str, PlexUserData]:
    """0.9.10: what restored songs still wait to get back in Plex, by normalized path. A step that
    takes such a song away again records it as the song's own."""

    return {
        _key(entry.scope): replace(sources[0][1], rating_key=None)
        for entry in entries
        if entry.state in OPEN_STATES and (sources := _sources(entry))
    }


def _still_matching(client: PlexClient, library_key: str) -> bool:
    """Whether Plex reads the library now. A song it has just found gets its name afterwards, and
    what was given to it before that can be gone."""

    try:
        return client.library_is_scanning(library_key)
    except Exception:  # the values matter more than the best moment for them
        return False


def _given_at(journal: RepairJournal, entry: JournalEntry) -> int:
    """Where the journal says that this entry gave its data. An Undo that failed is journaled too,
    and counting it would turn the order around on the next try."""

    if entry.state != "UNDO_FAILED":
        return entry.last_sequence
    events = journal.events(entry.entry_id)
    return max(event.sequence for event in events if event.event_type != "UNDO_FAILED")


def _bounded(details: dict[str, Any]) -> dict[str, Any]:
    """A journal payload within the 64 KB bound: an item's title is dropped first."""

    if len(json.dumps(details, ensure_ascii=False, default=str).encode("utf-8")) <= 60_000:
        return details
    trimmed = dict(details)
    for name in ("target", "plan"):
        trimmed.pop(name, None)
    sources = trimmed.get("sources")
    if isinstance(sources, list):
        trimmed["sources"] = sources[:20]
        trimmed["sources_trimmed"] = len(sources) > 20
    return trimmed


class RenameCapture:
    """The rename user-data carry of one playlist-carry scope (one run)."""

    def __init__(
        self, operations: RenameUserDataOperations, *, run_id: str, operation_kind: str
    ) -> None:
        self._operations = operations
        self.run_id = run_id
        self.operation_kind = operation_kind
        self.status = "pending"
        self.message = ""
        self._looked_up: set[str] = set()
        self._entries: dict[str, str] = {}
        self._paths: dict[str, Path] = {}
        self._chained: dict[str, list[JournalEntry]] = {}
        self._moved: dict[str, Path | None] = {}
        # Each looked-up path's Plex item (None: not in Plex), so the scope's later captures in
        # the same folders cost no further path query.
        self._rating_keys: dict[str, str | None] = {}
        self.moved_count = 0
        self.abandoned_count = 0
        self.superseded_count = 0

    def capture(self, sources: Iterable[Path], context: Iterable[Path] = ()) -> None:
        """Record the user data of the Plex items of ``sources`` not looked up yet.

        ``context`` is every file of the scope: the items of those that share a folder with a
        file looked up now are found by the same folder query and kept for the scope's later
        captures (Full Auto captures one moving file at a time)."""

        wanted: dict[str, Path] = {}
        for path in sources:
            key = _key(path)
            if key not in self._looked_up:
                wanted[key] = path
        if not wanted:
            return
        self._looked_up.update(wanted)
        try:
            entries, chained = self._operations._capture(
                wanted,
                run_id=self.run_id,
                operation_kind=self.operation_kind,
                rating_keys=self._rating_keys,
                context=[path for path in context if _key(path) not in self._looked_up],
            )
        except _Unavailable as exc:
            self.status, self.message = exc.status, str(exc)
            return
        except Exception as exc:  # never block the confirmed file operation
            self.status = "capture_failed"
            self.message = (
                "The Plex ratings and plays of the files could not be read before they moved; "
                f"they were not recorded ({str(exc)[:300] or type(exc).__name__})."
            )
            return
        self._entries.update(entries)
        self._paths.update({key: wanted[key] for key in entries})
        self._chained.update(chained)
        if self.status != "capture_failed":
            self.status = "recorded" if self._entries else "no_user_data"
            self.message = (
                f"{plural(len(self._entries), 'file')} had a Plex rating, plays or tags; "
                "they follow "
                "the files to their new Plex items."
                if self._entries
                else "None of the files' Plex items has a rating, plays or tags to carry."
            )

    def moved(self, key: str, successor: Path | None) -> None:
        carry_id = self._entries.get(key)
        if carry_id is None or key in self._moved:
            return
        self._moved[key] = successor
        if successor is None:
            return
        try:
            superseded = self._operations._mark_moved(
                carry_id,
                run_id=self.run_id,
                source=self._paths[key],
                successor=successor,
                chained=self._chained.get(key, ()),
            )
            self.moved_count += 1
            self.superseded_count += superseded
        except Exception as exc:  # the file already moved; its operation still reports it
            self.message = (
                f"{self.message} The new name of {self._paths[key].name} was not recorded for "
                f"its Plex ratings and plays: {str(exc)[:200] or type(exc).__name__}."
            ).strip()

    def finish(self) -> None:
        """Abandon the entries of files that did not move (their Plex item keeps its data)."""

        events: list[NewJournalEvent] = []
        for key, carry_id in self._entries.items():
            if self._moved.get(key) is not None:
                continue
            events.append(
                NewJournalEvent(
                    entry_id=carry_id,
                    event_type="ABANDONED",
                    run_id=self.run_id,
                    scope=str(self._paths[key]),
                    message=(
                        USER_DATA_NOT_MOVED_MESSAGE
                        if key not in self._moved
                        else "The file was removed without a successor; nothing is carried."
                    ),
                    details={"operation_kind": self.operation_kind},
                )
            )
        if events:
            self._operations._journal().append_many(events)
            self.abandoned_count = len(events)

    def summary(self) -> dict[str, Any] | None:
        if not self._entries and self.status != "capture_failed":
            return None
        return {
            "status": self.status,
            "message": self.message,
            "run_id": self.run_id,
            "operation_kind": self.operation_kind,
            "recorded_count": len(self._entries),
            "moved_count": self.moved_count,
            "abandoned_count": self.abandoned_count,
            "superseded_count": self.superseded_count,
            "carry_ids": sorted(self._entries.values()),
            "note": WAITING_NOTE if self.moved_count else "",
        }


class RenameUserDataOperations:
    """Capture, carry, list and undo the Plex user data of renamed files."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _journal(self) -> RepairJournal:
        return RepairJournal(self._service.session_factory, RENAME_USER_DATA_SPEC)

    def mode(self) -> str:
        return str(getattr(self._service._settings(), "plex_rename_user_data_carry", "carry"))

    def capture_for(self, *, run_id: str, operation_kind: str) -> RenameCapture | None:
        """The capture of one scope; None for a removal (no renamed successor)."""

        if operation_kind in REMOVAL_KINDS:
            return None
        return RenameCapture(self, run_id=run_id, operation_kind=operation_kind)

    def _plex(self, *, check_setting: bool) -> tuple[UserSettings, PlexClient, PlexPathMapper]:
        settings = self._service._settings()
        if check_setting and getattr(settings, "plex_rename_user_data_carry", "carry") != "carry":
            raise _Unavailable(
                "disabled", "Carrying Plex ratings and plays to renamed files is off in Settings."
            )
        if not settings.plex_enabled:
            raise _Unavailable("plex_off", "Plex is off; no Plex rating or plays are read.")
        try:
            return self._service._configured_plex()
        except ValueError as exc:  # no library, no mapping or no stored token
            raise _Unavailable("not_configured", str(exc)) from exc

    # ---------------------------------------------------------------- capture

    def _capture(
        self,
        wanted: Mapping[str, Path],
        *,
        run_id: str,
        operation_kind: str,
        rating_keys: dict[str, str | None] | None = None,
        context: Sequence[Path] = (),
    ) -> tuple[dict[str, str], dict[str, list[JournalEntry]]]:
        settings, client, mapper = self._plex(check_setting=True)
        library_key = str(settings.plex_library_key or "")
        journal = self._journal()
        known = {} if rating_keys is None else rating_keys
        with _CARRY_LOCK:
            chained: dict[str, list[JournalEntry]] = {}
            for entry in journal.head_entries(OPEN_STATES):
                successor = _successor(entry)
                if (
                    successor is not None
                    and _key(successor) in wanted
                    and matches_restore(self._service.session_factory, entry)
                ):
                    chained.setdefault(_key(successor), []).append(entry)
            unresolved = [path for key, path in wanted.items() if key not in known]
            if unresolved:
                # Files Plex synchronized or compared within 30 days: their cached identities,
                # read back by rating key (no file= query, which costs Plex a pass over every
                # media part).
                cached = self._cached_rating_keys(client, settings, mapper, unresolved)
                known.update(cached)
                unresolved = [path for path in unresolved if _key(path) not in known]
            if unresolved:
                folders = {_key(path.parent) for path in unresolved}
                siblings = [
                    path
                    for path in context
                    if _key(path) not in known
                    and _key(path) not in wanted
                    and _key(path.parent) in folders
                ]
                lookup = [*unresolved, *siblings]
                found_keys = _rating_keys(client, mapper, library_key, [str(p) for p in lookup])
                for path in lookup:
                    known[_key(path)] = found_keys.get(_key(path))
            keys = {key: value for key in wanted if (value := known.get(key)) is not None}
            found = (
                {
                    item.rating_key: item
                    for item in client.read_user_data(sorted(set(keys.values())))
                    if item.rating_key
                }
                if keys
                else {}
            )
            events: list[NewJournalEvent] = []
            entries: dict[str, str] = {}
            for key, path in wanted.items():
                sources: list[dict[str, Any]] = []
                for earlier in chained.get(key, ()):
                    sources.extend(
                        item
                        for item in earlier.started.get("sources") or ()
                        if isinstance(item, dict)
                    )
                rating_key = keys.get(key)
                item = None if rating_key is None else found.get(rating_key)
                if item is not None and worth_carrying(item):
                    sources.append({"path": str(path), "plex": item.document()})
                if not sources:
                    continue
                carry_id = uuid4().hex
                events.append(
                    NewJournalEvent(
                        entry_id=carry_id,
                        event_type="STARTED",
                        run_id=run_id,
                        scope=str(path),
                        message=(
                            f"{Path(path).name}'s Plex rating, plays and tags recorded before it "
                            "moves."
                        ),
                        details=_bounded(
                            {
                                "operation_kind": operation_kind,
                                "rating_key": rating_key,
                                "sources": sources,
                                "chained_from": [
                                    earlier.entry_id for earlier in chained.get(key, ())
                                ],
                            }
                        ),
                    )
                )
                entries[key] = carry_id
            if events:
                journal.append_many(events)
        return entries, {key: value for key, value in chained.items() if key in entries}

    def _cached_rating_keys(
        self,
        client: PlexClient,
        settings: UserSettings,
        mapper: PlexPathMapper,
        paths: Sequence[Path],
    ) -> dict[str, str | None]:
        """The Plex items of ``paths`` the service's path identity cache knows, re-read by
        rating key and their exact file re-checked (``_cached_plex_identity_tracks``)."""

        reader = getattr(self._service, "_cached_plex_identity_tracks", None)
        if not callable(reader):
            return {}
        wanted: dict[tuple[str, ...], str] = {}
        plex_paths: list[str] = []
        for path in paths:
            try:
                plex_path = mapper.to_plex(path)
            except (PlexIntegrationError, ValueError):
                continue
            wanted[plex_path_match_key(plex_path)] = _key(path)
            plex_paths.append(plex_path)
        if not plex_paths:
            return {}
        try:
            tracks = reader(client, settings, mapper, plex_paths)
        except (PlexIntegrationError, ValueError):
            return {}
        found: dict[str, str | None] = {}
        for track in tracks:
            for plex_path in track.file_paths or (track.file_path,):
                local = wanted.get(plex_path_match_key(plex_path))
                if local is not None and track.rating_key:
                    found.setdefault(local, track.rating_key)
        return found

    def _mark_moved(
        self,
        carry_id: str,
        *,
        run_id: str,
        source: Path,
        successor: Path,
        chained: Sequence[JournalEntry],
    ) -> int:
        """Journal ``MOVED``; supersede the earlier open entries the file carried along."""

        journal = self._journal()
        journal.append(
            NewJournalEvent(
                entry_id=carry_id,
                event_type="MOVED",
                run_id=run_id,
                scope=str(source),
                message=(
                    f"Moved to {successor.name}; its Plex rating and plays follow once Plex "
                    "indexes it."
                ),
                details={"successor_path": str(successor)},
            )
        )
        superseded = 0
        with _CARRY_LOCK:
            still_open = {entry.entry_id for entry in journal.head_entries(OPEN_STATES)}
            for earlier in chained:
                if earlier.entry_id not in still_open:
                    continue
                journal.append(
                    NewJournalEvent(
                        entry_id=earlier.entry_id,
                        event_type="NOT_NEEDED",
                        run_id=earlier.run_id,
                        scope=earlier.scope,
                        message=(
                            "The file moved again before its Plex data was carried; the newer "
                            "carry takes it along."
                        ),
                        details={
                            "successor_path": _successor(earlier),
                            "superseded_by": carry_id,
                            "reason": "moved_again",
                        },
                    )
                )
                superseded += 1
        return superseded

    # ---------------------------------------------------------------- carry

    def apply_after_sync(self, verification: Mapping[str, Any]) -> dict[str, Any] | None:
        """Carry the open entries whose successor a Plex synchronization just verified."""

        # 0.8.65: once per start, Plex history a stopped batch dropped is brought back first
        # (Plex has just answered this synchronization); it never blocks or fails the carry.
        from beatneat.automation.plex_history_repair import repair_once

        repair_once(self._service)
        items = verification.get("items")
        if not isinstance(items, list):
            return None
        rating_keys = {
            _key(str(item["source_path"])): str(item["rating_key"])
            for item in items
            if isinstance(item, dict)
            and isinstance(item.get("rating_key"), str)
            and item.get("source_path")
        }
        if not rating_keys:
            return None
        follows = self.mode() == "carry"
        try:
            journal = self._journal()
            ordinary = journal.head_entries(OPEN_STATES) if follows else ()
            entries = [
                entry
                for entry in (
                    *(entry for entry in ordinary if not is_restored(entry)),
                    *journal.restored_heads(OPEN_STATES),
                )
                if (successor := _successor(entry)) is not None and _key(successor) in rating_keys
            ]
        except Exception as exc:  # pragma: no cover - database unavailable
            return {"status": "failed", "message": str(exc)[:300] or type(exc).__name__}
        if not entries:
            return None
        try:
            return self._carry(entries, rating_keys, look_up=False, check_setting=follows)
        except _Unavailable as exc:
            return {"status": exc.status, "message": str(exc), "counts": {}, "items": []}
        except (PlexIntegrationError, ValueError) as exc:
            return {"status": "failed", "message": str(exc)[:300] or type(exc).__name__}

    def _carry(
        self,
        entries: Sequence[JournalEntry],
        rating_keys: Mapping[str, str],
        *,
        look_up: bool,
        check_setting: bool,
    ) -> dict[str, Any]:
        settings, client, mapper = self._plex(check_setting=check_setting)
        library_key = str(settings.plex_library_key or "")
        journal = self._journal()
        writer = self._service._duplicate_user_data()
        items: list[dict[str, Any]] = []
        with _CARRY_LOCK:
            entries = [
                entry
                for entry in journal.entries([entry.entry_id for entry in entries])
                if entry.state in OPEN_STATES
            ]
            keys = dict(rating_keys)
            if look_up:
                missing = sorted(
                    {
                        successor
                        for entry in entries
                        if (successor := _successor(entry)) is not None
                        and _key(successor) not in keys
                    },
                    key=str.casefold,
                )
                if missing:
                    keys.update(_rating_keys(client, mapper, library_key, missing))
            wanted = sorted(
                {
                    keys[_key(successor)]
                    for entry in entries
                    if (successor := _successor(entry)) is not None and _key(successor) in keys
                }
            )
            targets = (
                {item.rating_key: item for item in client.read_user_data(wanted) if item.rating_key}
                if wanted
                else {}
            )
            restored = [entry for entry in entries if is_restored(entry)]
            shared = self._shared_with_kept(client, mapper, library_key, restored, keys, targets)
            matching: bool | None = None
            groups: dict[str, list[JournalEntry]] = {}
            histories: dict[str, list[str]] = {}
            for member in restored:
                resolved = keys.get(_key(member.scope))
                if resolved and resolved in targets:
                    if not matches_restore(self._service.session_factory, member):
                        items.append(self._changed(journal, member))
                        continue
                    if resolved not in groups and (guid := history_guid(targets[resolved])):
                        histories.setdefault(guid, []).append(resolved)
                    groups.setdefault(resolved, []).append(member)
            # Each rating key owns its tags. Only one of the keys for a Plex track
            # may restore the listener's history, even before the batched read-back.
            peers: dict[str, list[str]] = {}
            members: dict[str, list[JournalEntry]] = {}
            uncertain: set[str] = set()
            for keys_together in histories.values():
                if len(keys_together) < 2:
                    continue
                first = keys_together[0]
                peers.update(dict.fromkeys(keys_together, keys_together))
                members[first] = [e for k in keys_together for e in groups[k]]
                readings = {
                    (targets[k].account_id, targets[k].view_count, targets[k].user_rating)
                    for k in keys_together
                }
                if len(readings) != 1 or any("restore_intent" in e.outcome for e in members[first]):
                    uncertain.add(first)
            history_plans: dict[str, PlexCarryPlan] = {}
            handled: set[str] = set()
            companions: dict[str, list[JournalEntry]] = {}
            pending: list[tuple[JournalEntry, PlexCarryPlan, str, dict[str, Any], list[str]]] = []
            for entry in entries:
                successor = cast(str, _successor(entry))
                key = keys.get(_key(successor))
                target = None if key is None else targets.get(key)
                own = is_restored(entry)
                if own and target is not None and not str(target.guid or "").startswith("plex://"):
                    if matching is None:
                        matching = _still_matching(client, library_key)
                    target = None if matching else target
                if key is None or target is None:
                    items.append(
                        {
                            "carry_id": entry.entry_id,
                            "source_path": entry.scope,
                            "successor_path": successor,
                            "result": "waiting_for_plex",
                            "state": entry.state,
                        }
                    )
                    continue
                group = [entry]
                if own:
                    if key in handled or key not in groups:
                        continue
                    handled.add(key)
                    group = groups[key]
                    group.sort(key=lambda e: "restore_intent" not in e.outcome)
                    entry = group[0]
                    successor = entry.scope
                sources = [source for member in group for source in _sources(member)]
                related = peers.get(key) if own else None
                owners = group
                if related:
                    owners = members[related[0]]
                    if "restore_intent" not in entry.outcome and (
                        related[0] in uncertain
                        or (key != related[0] and related[0] not in history_plans)
                    ):
                        for member in group:
                            items.append(
                                self._item(
                                    member,
                                    member.scope,
                                    member.state,
                                    failures=[DUP_RESTORE_PLEX_PARTIAL.text],
                                )
                            )
                        continue
                    if key == related[0]:
                        sources.extend(
                            (path, replace(data, tags={}))
                            for other in related[1:]
                            for member in groups[other]
                            for path, data in _sources(member)
                        )
                plan = (
                    plan_own_values(
                        target,
                        *sources[0],
                        also=sources[1:],
                        shared=bool(related and key != related[0])
                        or any(member.entry_id in shared for member in owners),
                    )
                    if own and sources
                    else plan_plex_carry(
                        target,
                        sources,
                        rating_policy=RATING_POLICY,
                        play_count_policy=PLAY_POLICY,
                        tag_policy=TAG_POLICY,
                    )
                )
                if own and "restore_intent" in entry.outcome:
                    items.extend(self._recover(journal, group, target, plan))
                    continue
                if plan.empty and not related:
                    journal.append_many(
                        [
                            NewJournalEvent(
                                entry_id=member.entry_id,
                                event_type="NOT_NEEDED",
                                run_id=member.run_id,
                                scope=member.scope,
                                message=(
                                    DUP_RESTORE_PLEX_FOUND.text
                                    if own
                                    else "The new Plex item already holds the rating, plays "
                                    "and tags (the same guid, or Plex kept the item)."
                                ),
                                details=_bounded(
                                    {
                                        "successor_path": _successor(member),
                                        "target_rating_key": key,
                                        "plan": plan.authority() if own else plan.document(),
                                        "target": target.document(),
                                    }
                                ),
                            )
                            for member in group
                        ]
                    )
                    items.extend(
                        self._item(
                            member,
                            cast(str, _successor(member)),
                            "NOT_NEEDED",
                            plan=plan if member is entry else None,
                        )
                        for member in group
                    )
                    continue
                applied: dict[str, Any] = {"rating": None, "plays_added": 0, "tags": {}}
                failures: list[str] = []
                carry = TargetCarry(
                    group_id="rename",
                    carry_id=entry.entry_id,
                    target_path=successor,
                    target_reason="renamed",
                    plex_plan=plan,
                )
                if own and not plan.empty:
                    self._intent(journal, entry, target, plan)
                    check = owners if related and key == related[0] else group
                    if changed := [
                        e for e in check if not matches_restore(self._service.session_factory, e)
                    ]:
                        items.extend(self._changed(journal, e) for e in changed)
                        continue
                if own:
                    companions[key] = group[1:]
                    if related and key == related[0]:
                        history_plans[key] = plan
                if not plan.empty:
                    writer._apply_plex_writes(carry, applied, failures, target)
                pending.append((entry, plan, key, applied, failures))
            after: dict[str, PlexUserData] = {}
            read_error: str | None = None
            if pending:
                try:
                    after = {
                        item.rating_key: item
                        for item in client.read_user_data(
                            sorted({key for _entry, _plan, key, _applied, _f in pending})
                        )
                        if item.rating_key
                    }
                except (PlexIntegrationError, ValueError) as exc:
                    read_error = str(exc)[:200]
            for entry, plan, key, applied, failures in pending:
                if is_restored(entry) and key in peers and (seen := after.get(key)):
                    history = history_plans[peers[key][0]]
                    if (
                        seen.guid != targets[key].guid
                        or seen.account_id != targets[key].account_id
                        or seen.user_rating != history.rating_after
                        or seen.view_count != targets[key].view_count + history.plays_to_add
                        or history.plays_capped
                    ):
                        failures.append(DUP_RESTORE_PLEX_PARTIAL.text)
                items.extend(
                    self._finish(
                        journal,
                        entry,
                        plan,
                        key,
                        applied,
                        failures,
                        targets[key],
                        after.get(key),
                        read_error,
                        companions.get(key, ()) if is_restored(entry) else (),
                    )
                )
        counts: dict[str, int] = {}
        for item in items:
            label = str(item.get("result") or item.get("state"))
            counts[label] = counts.get(label, 0) + 1
        return {
            "status": "partial"
            if any(item.get("failures") for item in items)
            else "carried"
            if items
            else "nothing_to_carry",
            "counts": counts,
            "items": items,
            "limitations": LIMITATIONS,
        }

    @staticmethod
    def _shared_with_kept(
        client: PlexClient,
        mapper: PlexPathMapper,
        library_key: str,
        restored: Sequence[JournalEntry],
        keys: Mapping[str, str],
        targets: Mapping[str, PlexUserData],
    ) -> frozenset[str]:
        """0.9.10: the entries of restored songs that Plex shows as the same track as their kept
        copy (one agent guid): they have one rating and one play count in Plex."""

        wanted: dict[str, tuple[str, str]] = {}
        for entry in restored:
            kept, successor = entry.started.get(KEPT_KEY), _successor(entry)
            target = targets.get(keys.get(_key(successor or ""), ""))
            guid = "" if target is None else str(target.guid or "").casefold()
            if isinstance(kept, str) and guid.startswith("plex://"):
                wanted[entry.entry_id] = kept, guid
        if not wanted:
            return frozenset()
        found = _rating_keys(
            client, mapper, library_key, sorted({kept for kept, _guid in wanted.values()})
        )
        guids = (
            {
                item.rating_key: str(item.guid or "").casefold()
                for item in client.read_user_data(sorted(set(found.values())))
            }
            if found
            else {}
        )
        return frozenset(
            entry_id
            for entry_id, (kept, guid) in wanted.items()
            if guids.get(found.get(_key(kept), "")) == guid
        )

    @staticmethod
    def _item(
        entry: JournalEntry,
        successor: str,
        state: str,
        *,
        plan: PlexCarryPlan | None = None,
        applied: Mapping[str, Any] | None = None,
        failures: Sequence[str] = (),
    ) -> dict[str, Any]:
        return {
            "carry_id": entry.entry_id,
            "source_path": entry.scope,
            "successor_path": successor,
            "result": state,
            "state": state,
            **({} if plan is None else {"plan": plan.document()}),
            **({} if applied is None else {"applied": dict(applied)}),
            "failures": list(failures),
        }

    def _changed(self, journal: RepairJournal, entry: JournalEntry) -> dict[str, Any]:
        journal.append(
            NewJournalEvent(
                entry.entry_id,
                "NOT_NEEDED",
                entry.run_id,
                entry.scope,
                DUP_RESTORE_PLEX_CHANGED.text,
                {"successor_path": entry.scope, "reason": "restore_changed"},
            )
        )
        return self._item(
            entry, entry.scope, "NOT_NEEDED", failures=[DUP_RESTORE_PLEX_CHANGED.text]
        )

    @staticmethod
    def _intent(
        journal: RepairJournal, entry: JournalEntry, target: PlexUserData, plan: PlexCarryPlan
    ) -> None:
        # FAILED is the journal's retryable state. On restart inspect Plex before
        # deciding what was delivered. A scrobble has no idempotency key.
        journal.append(
            NewJournalEvent(
                entry.entry_id,
                "FAILED",
                entry.run_id,
                entry.scope,
                DUP_RESTORE_PLEX_CHECK.text,
                {
                    **entry.outcome,
                    "restore_intent": {
                        **plan.authority(),
                        "before": target.view_count,
                        "guid": target.guid,
                        "locked": sorted(target.locked or ()),
                        "capped": plan.plays_capped,
                    },
                },
            )
        )

    def _recover(
        self,
        journal: RepairJournal,
        group: Sequence[JournalEntry],
        target: PlexUserData,
        plan: PlexCarryPlan,
    ) -> list[dict[str, Any]]:
        """Read back an interrupted request. Never replay uncertain increments."""
        entry = group[0]
        intent = entry.outcome["restore_intent"]
        key = intent["target"]
        rating = intent["rating"]
        before = replace(target, view_count=intent["before"])
        plan = replace(
            plan,
            target_rating_key=key,
            plays_to_add=intent["plays"],
            plays_capped=intent["capped"],
            tags_to_add=intent["tags"],
            rating_before=rating[0] if rating else target.user_rating,
            rating_after=rating[1] if rating else target.user_rating,
        )
        failures: list[str] = []
        applied: dict[str, Any] = {
            "rating": None,
            "plays_added": 0,
            "tags": {},
            "view_count_before": before.view_count,
        }
        if target.rating_key == key and target.guid == intent["guid"]:
            if rating and target.user_rating == rating[1]:
                applied["rating"] = {"before": rating[0], "after": rating[1]}
            elif rating:
                failures.append(DUP_RESTORE_PLEX_PARTIAL.text)
            if plan.plays_to_add:
                count = target.view_count - before.view_count
                if 0 < count <= plan.plays_to_add:
                    applied["plays_added"] = count
                if count != plan.plays_to_add:
                    failures.append(DUP_RESTORE_PLEX_PARTIAL.text)
            for kind, values in plan.tags_to_add.items():
                added = [value for value in values if value in target.tags.get(kind, ())]
                if added:
                    applied["tags"][kind] = {"added": added, "was_locked": kind in intent["locked"]}
                if len(added) != len(values):
                    failures.append(DUP_RESTORE_PLEX_PARTIAL.text)
        else:
            failures.append(DUP_RESTORE_PLEX_PARTIAL.text)
        return self._finish(
            journal, entry, plan, key, applied, failures, before, target, None, group[1:]
        )

    def _finish(
        self,
        journal: RepairJournal,
        entry: JournalEntry,
        plan: PlexCarryPlan,
        key: str,
        applied: dict[str, Any],
        failures: list[str],
        before: PlexUserData,
        after: PlexUserData | None,
        read_error: str | None,
        companions: Sequence[JournalEntry] = (),
    ) -> list[dict[str, Any]]:
        """Check what Plex reads back and journal the carry's outcome (the duplicates' rules)."""

        successor = cast(str, _successor(entry))
        verification: dict[str, Any] = {}
        if after is None:
            failures.append(f"read_back: {read_error or 'Plex did not list the item'}")
        else:
            verification = {"rating": after.user_rating, "view_count": after.view_count}
            if applied["rating"] is not None and after.user_rating != plan.rating_after:
                failures.append("rating_not_read_back")
            if after.view_count < before.view_count + int(applied["plays_added"]):
                failures.append("plays_not_read_back")
            for kind, info in cast(dict[str, Any], applied["tags"]).items():
                have = {value.casefold() for value in after.tags.get(kind, ())}
                if any(value.casefold() not in have for value in info["added"]):
                    failures.append(f"{kind}_not_read_back")
        if plan.plays_capped:
            verification["plays_capped"] = True
            failures.append(DUP_RESTORE_PLEX_PLAYS.text)
        did = bool(applied["rating"] is not None or applied["plays_added"] or applied["tags"])
        state = "CARRIED" if not failures else "PARTIAL" if did or is_restored(entry) else "FAILED"
        if not failures and plan.empty and is_restored(entry):
            state = "NOT_NEEDED"
        receipt = NewJournalEvent(
            entry_id=entry.entry_id,
            event_type=state,
            run_id=entry.run_id,
            scope=entry.scope,
            message=(
                "Carried to the new Plex item and read back."
                if state == "CARRIED"
                else DUP_RESTORE_PLEX_FOUND.text
                if state == "NOT_NEEDED"
                else DUP_RESTORE_PLEX_PLAYS.text
                if plan.plays_capped
                else DUP_RESTORE_PLEX_PARTIAL.text
                if is_restored(entry)
                else f"Not everything was carried: {', '.join(failures)}."
            ),
            details=_bounded(
                {
                    "successor_path": successor,
                    **{
                        name: entry.outcome[name]
                        for name in ("restored_file", HELD_KEY)
                        if name in entry.outcome
                    },
                    "applied": {**applied, "target_rating_key": key},
                    "failures": failures,
                    "verification": verification,
                    "plan": plan.authority(),
                }
            ),
        )
        # One Undo receipt owns the actual mutation. Close aliases in the same transaction.
        other_state = "NOT_NEEDED" if state == "CARRIED" else state
        journal.append_many(
            [
                receipt,
                *(
                    NewJournalEvent(
                        other.entry_id,
                        other_state,
                        other.run_id,
                        other.scope,
                        receipt.message,
                        {
                            "successor_path": other.scope,
                            "shared_with": entry.entry_id,
                            "verification": verification,
                            "target_rating_key": key,
                        },
                    )
                    for other in companions
                ),
            ]
        )
        return [
            self._item(entry, successor, state, plan=plan, applied=applied, failures=failures),
            *(
                self._item(other, other.scope, other_state, failures=failures)
                for other in companions
            ),
        ]

    # ---------------------------------------------------------------- operations

    def journal(
        self,
        *,
        states: Sequence[str] | None = None,
        run_id: str | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        """``plex.renames.user_data.list`` (read-only)."""

        if run_id is not None:
            validate_hex_id(run_id, "run_id")
        store = self._journal()
        open_entries = store.head_entries(OPEN_STATES, limit=_LIST_LIMIT)
        recent = store.list_recent(limit=int(limit), run_id=run_id, states=states)
        labels = {"MOVED": "waiting", "FAILED": "failed"}
        counts: dict[str, int] = {}
        for entry in open_entries:
            counts[labels[entry.state]] = counts.get(labels[entry.state], 0) + 1
        return {
            "read_only": True,
            "setting": self.mode(),
            "open_count": len(open_entries),
            "open_counts": counts,
            "open": [{**entry.document(), "label": labels[entry.state]} for entry in open_entries],
            "entries": [entry.document() for entry in recent],
            "count": len(recent),
            "runs": store.runs(limit=50) if run_id is None else [],
            "run_id": run_id,
            "states": None if states is None else list(states),
            "note": (
                "A transfer waits when Plex has not indexed the renamed file. Sync the "
                "file or request the transfer after Plex sees it. If Plex refused the "
                "changes, the next sync retries them."
            ),
            "undo": {"note": UNDO_NOTE},
            "limitations": LIMITATIONS,
        }

    def preview_carry(self, *, carry_ids: Sequence[str] | None = None) -> dict[str, Any]:
        """``plex.renames.user_data.carry.preview`` (read-only): bind open entries."""

        open_entries = {
            entry.entry_id: entry for entry in self._journal().head_entries(OPEN_STATES)
        }
        selected = sorted(open_entries) if carry_ids is None else sorted(dict.fromkeys(carry_ids))
        missing = [carry_id for carry_id in selected if carry_id not in open_entries]
        if missing:
            raise ValueError(f"Not an open rename user-data carry: {', '.join(missing[:5])}.")
        if len(selected) > MAX_RUN_CARRIES:
            raise ValueError(f"One run carries at most {MAX_RUN_CARRIES} entries.")
        plan: list[dict[str, Any]] = []
        for carry_id in selected:
            entry = open_entries[carry_id]
            successor = _successor(entry)
            plan.append(
                {
                    "carry_id": carry_id,
                    "state": entry.state,
                    "event_count": entry.event_count,
                    "source_path": entry.scope,
                    "successor_path": successor,
                    "successor_exists": successor is not None and Path(successor).is_file(),
                    "recorded": [
                        {
                            "path": path,
                            "user_rating": data.user_rating,
                            "view_count": data.view_count,
                            "tags": {kind: list(values) for kind, values in data.tags.items()},
                        }
                        for path, data in _sources(entry)
                    ],
                }
            )
        confirmation_id = hashlib.sha256(
            json.dumps({"plan": plan}, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return {
            "confirmation_id": confirmation_id,
            "preview_id": confirmation_id,
            "plan": plan,
            "carry_count": len(plan),
            "effects": (
                "Looks up each renamed file's Plex item by its path and gives it the recorded "
                "rating (when it has none), plays (unless Plex shares them by guid) and "
                "user-added collections, labels, moods and genres it lacks; every change is read "
                "back and journaled. A file Plex has not indexed yet keeps waiting. Media files "
                "are not changed."
            ),
            "limitations": LIMITATIONS,
        }

    def execute_carry(
        self, *, confirmation_id: str, carry_ids: Sequence[str] | None = None
    ) -> dict[str, Any]:
        """``plex.renames.user_data.carry.execute``: carry an unchanged preview's entries."""

        preview = self.preview_carry(carry_ids=carry_ids)
        if confirmation_id != preview["confirmation_id"]:
            raise ValueError("The open rename user-data carries changed since the preview.")
        wanted = {item["carry_id"] for item in cast(list[dict[str, Any]], preview["plan"])}
        if not wanted:
            return {"status": "nothing_to_carry", "counts": {}, "items": []}
        entries = [
            entry for entry in self._journal().head_entries(OPEN_STATES) if entry.entry_id in wanted
        ]
        try:
            return self._carry(entries, {}, look_up=True, check_setting=False)
        except _Unavailable as exc:
            raise ValueError(str(exc)) from exc

    def undo(self, operation_id: str) -> dict[str, Any]:
        """``plex.renames.user_data.undo``: undo one carry, or every carry of one run."""

        validate_hex_id(operation_id, "operation_id")
        journal = self._journal()
        single = journal.entry(operation_id)
        entries = [single] if single is not None else list(journal.run_entries(operation_id))
        if not entries:
            raise ValueError("No rename user-data carry or run has this operation_id.")
        entries.sort(key=lambda entry: _given_at(journal, entry), reverse=True)
        writer = self._service._duplicate_user_data()
        results: list[dict[str, Any]] = []
        for entry in entries:
            if entry.state not in UNDO_STATES:
                results.append(
                    {"carry_id": entry.entry_id, "result": "nothing_to_undo", "state": entry.state}
                )
                continue
            applied = cast(dict[str, Any], entry.outcome.get("applied") or {})
            undone: dict[str, Any] = dict(cast(dict[str, Any], entry.outcome.get("undone") or {}))
            failures: list[str] = []
            notes: list[str] = []
            key = applied.get("target_rating_key")
            if isinstance(key, str) and (
                applied.get("rating") or applied.get("plays_added") or applied.get("tags")
            ):
                writer._undo_plex(key, applied, undone, failures, notes, operation=entry.entry_id)
            event = "UNDONE" if not failures else "UNDO_FAILED"
            journal.append(
                NewJournalEvent(
                    entry_id=entry.entry_id,
                    event_type=event,
                    run_id=entry.run_id,
                    scope=entry.scope,
                    message="Undone."
                    if not failures
                    else f"The undo failed: {', '.join(failures)}.",
                    details=_bounded(
                        {
                            "successor_path": entry.outcome.get("successor_path"),
                            "applied": applied,
                            "undone": undone,
                            "failures": failures,
                            "notes": notes,
                        }
                    ),
                )
            )
            results.append(
                {
                    "carry_id": entry.entry_id,
                    "source_path": entry.scope,
                    "successor_path": entry.outcome.get("successor_path"),
                    "result": "undone" if not failures else "undo_failed",
                    "undone": undone,
                    "failures": failures,
                    "notes": notes,
                }
            )
        return {
            "operation_id": operation_id,
            "items": results,
            "undone_count": sum(item["result"] == "undone" for item in results),
            "failed_count": sum(item["result"] == "undo_failed" for item in results),
            "note": UNDO_NOTE,
        }


__all__ = [
    "CARRY_MODES",
    "EXECUTE_OPERATION",
    "KEPT_KEY",
    "LIMITATIONS",
    "LIST_OPERATION",
    "PREVIEW_OPERATION",
    "REMOVAL_KEY",
    "REMOVAL_KINDS",
    "RESTORED_KEY",
    "UNDO_NOTE",
    "UNDO_OPERATION",
    "RenameCapture",
    "RenameUserDataOperations",
    "is_restored",
    "restored_entries",
    "still_waiting",
    "worth_carrying",
]
