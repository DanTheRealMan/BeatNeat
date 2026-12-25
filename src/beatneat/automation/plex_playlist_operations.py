"""Keep Plex playlist entries when BeatNeat moves a file (0.7.45).

A static Plex playlist entry points at one metadata item. Renaming a file during a write,
replacing it (lossless conversion) or removing a duplicate copy makes Plex's next scan delete the
old item (with "Empty trash automatically after every scan", Plex's default) and drop its playlist
entries; the new file gets a new item that no playlist holds. Plex only keeps an entry when
another item has the same agent guid, which it then relinks.

Every file-moving operation now runs inside :meth:`PlexPlaylistOperations.scope`:

1. before the first file moves, the static audio playlists are read once and every entry of an
   item whose file is about to move is journaled (``CAPTURED``: playlist, position, entry id,
   item, guid, neighbours; ``db/plex_playlist_carry_repository``);
2. the operation names each moved file's successor (``RETARGETED``): the written or renamed
   target, the converted FLAC, the kept duplicate (``library.delete`` ``successor_paths``,
   duplicate recycle's kept file), a later rename of that successor;
3. once the successor is in Plex (right away for a file Plex already knows, otherwise during the
   Plex synchronization that discovers it) its item takes the entry's place (``CARRIED``): added,
   moved after the nearest surviving neighbour, and the stale entry removed when Plex has not
   purged it yet. A playlist that already holds the successor, or whose entry Plex relinked to a
   same-guid copy, is left as it is: no playlist ever gets a second copy of an item.

``plex.playlists.carry.list`` reports the journal; ``plex.playlists.carry.preview``/``.execute``
retry open carries, name successors for removed files that had none and dismiss carries;
``plex.playlists.snapshot`` saves every static playlist to a JSON report. Smart playlists are
rules and are never edited. Media files are never touched here.

0.8.x (unreleased; ``plex_rename_user_data_carry``): the same scope records each moving file's
Plex rating, plays, collections and labels (``automation/rename_user_data``) and the Plex
synchronization that indexes its successor gives them to the new item; a scope's summary
reports it as ``user_data``. Removals (``library.delete``, the duplicate recycles) record
nothing there: they have no renamed successor, and the duplicates removal carries user data
itself.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4

from beatneat.application.dropped_plex_history import PLAYLIST_NOT_MOVED_MESSAGE
from beatneat.application.home_overview import plural
from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    PlexNotFoundError,
    PlexPathMapper,
    PlexPlaylist,
    PlexPlaylistItem,
    plex_path_match_key,
)
from beatneat.automation.serialization import jsonable
from beatneat.config import UserSettings
from beatneat.db.plex_playlist_carry_repository import (
    NewPlexPlaylistCarryEvent,
    PlexPlaylistCarry,
    PlexPlaylistCarryStore,
)
from beatneat.db.repositories import normalize_path
from beatneat.db.writer_lease import WriterLease, WriterLeaseUnavailableError
from beatneat.domain.plex_playlist_carry import (
    CarryPlan,
    PlaylistEntry,
    PlaylistMembership,
    capture_memberships,
    plan_carry,
)

if TYPE_CHECKING:
    from beatneat.automation.rename_user_data import RenameCapture
    from beatneat.automation.service import AutomationService

MAX_RUN_CARRIES: Final = 1_000
MAX_SUCCESSOR_ASSIGNMENTS: Final = 1_000
_LIST_LIMIT: Final = 5_000
NOT_IN_PLEX_MESSAGE: Final = (
    "The successor file is not in Plex yet; a Plex synchronization of it carries the "
    "entry once Plex has indexed it."
)

# One stack of open scopes per thread: a nested file operation (Full Auto -> Review Apply)
# records its moves in the outer scope, which captured every playlist once.
_SCOPES = threading.local()
# Capture and carry share the playlist view. A captured source stays reserved until the
# move records its successor or the scope closes, without locking over the media transaction.
_APPLY_LOCK = threading.RLock()
_CAPTURING: dict[str, frozenset[str]] = {}


@contextmanager
def playlist_writer(service: AutomationService, operation: str, kind: str) -> Iterator[WriterLease]:
    """Serialize remote playlist writes with this process and every other database writer."""
    with _APPLY_LOCK:
        if service.writer_readiness is not None:
            service.writer_readiness.admit_operation(operation)
        if not service.derived_writes_allowed():
            raise WriterLeaseUnavailableError("This BeatNeat process cannot write now.")
        existing = service.writer_lease
        if existing is not None:
            if not existing.held:
                raise WriterLeaseUnavailableError("This BeatNeat process cannot write now.")
            yield existing
            return
        lease = WriterLease(service.engine, kind=kind, acquire_in_background=False)
        try:
            if not lease.start():
                raise WriterLeaseUnavailableError(
                    "Another BeatNeat process holds the writer lease."
                )
            yield lease
        finally:
            lease.stop()


class _CaptureUnavailable(Exception):
    """Playlist carry is off or Plex is not configured; nothing is captured."""

    def __init__(self, status: str, message: str) -> None:
        super().__init__(message)
        self.status = status


class CarryScope:
    """The playlist entries captured for the files of one operation and their successors."""

    def __init__(
        self,
        operations: PlexPlaylistOperations,
        sources: Sequence[Path],
        *,
        operation_kind: str,
        successors: Mapping[Path, Path] | None,
        lazy: bool,
    ) -> None:
        self._operations = operations
        self._sources = {normalize_path(path): path for path in sources}
        self._successors = {
            normalize_path(source): target for source, target in (successors or {}).items()
        }
        self.operation_kind = operation_kind
        self.batch_id = uuid4().hex
        self._lazy = lazy
        self._captured = False
        self.status = "pending"
        self.message = ""
        # source key -> carry ids captured for it in this scope
        self._carries: dict[str, list[str]] = {}
        # source key -> open carries of earlier operations whose successor is that source
        self._chained: dict[str, list[str]] = {}
        self._moved: dict[str, Path | None] = {}
        self._playlists: set[str] = set()
        self.applied: dict[str, Any] | None = None
        self.abandoned = 0
        # 0.8.x (unreleased): the renamed files' Plex user data rides along.
        self._user_data = operations._rename_user_data_capture(
            run_id=self.batch_id, operation_kind=operation_kind
        )

    def covers(self, sources: Iterable[Path]) -> bool:
        return all(normalize_path(path) in self._sources for path in sources)

    def ensure_captured(self, sources: Iterable[Path] | None = None) -> None:
        """Capture the playlists once; and the Plex user data of ``sources`` (default all of
        the scope's files; a nested operation names only the files it is about to move)."""

        if not self._captured:
            self._captured = True
            try:
                with _APPLY_LOCK:
                    self._operations._capture(self)
                    _CAPTURING[self.batch_id] = frozenset(self.sources)
            except _CaptureUnavailable as exc:
                self.status, self.message = exc.status, str(exc)
            except Exception as exc:
                # The file operation still runs: a refused Plex read or an unavailable journal
                # must not block a confirmed write. The result says the entries were not
                # recorded.
                self.status = "capture_failed"
                self.message = (
                    "Plex playlists could not be read before the files moved; their playlist "
                    f"entries were not recorded ({str(exc) or type(exc).__name__})."
                )
        if self._user_data is not None:
            self._user_data.capture(
                self._sources.values() if sources is None else sources,
                context=self._sources.values(),
            )

    def moved(self, source: Path, successor: Path | None) -> None:
        """Record that ``source`` moved; ``successor`` is the file that takes its place.

        A case-only rename is a move: Plex's file system tells the two spellings apart.
        """

        key = normalize_path(source)
        if successor is not None and _same_spelling(source, successor):
            return
        target = successor if successor is not None else self._successors.get(key)
        self._moved[key] = target
        if self._user_data is not None:
            self._user_data.moved(key, target)
        if target is None:
            return
        events = [
            NewPlexPlaylistCarryEvent(
                carry_id=carry_id,
                event_type="RETARGETED",
                successor_path=str(target),
                message=f"The file moved; its successor is {target.name}.",
                details={"operation_kind": self.operation_kind, "batch_id": self.batch_id},
            )
            for carry_id in [*self._carries.get(key, ()), *self._chained.get(key, ())]
        ]
        if not events:
            return
        try:
            self._operations._append(events, retarget=True)
        except Exception as exc:  # the file already moved; its operation must still report it
            self.message = (
                f"{self.message} The successor of {source.name} was not recorded: "
                f"{str(exc) or type(exc).__name__}. Choose it when previewing the playlist "
                f"transfer."
            ).strip()

    def finish(self) -> None:
        """Abandon entries of files that did not move, then carry what Plex already knows."""

        events: list[NewPlexPlaylistCarryEvent] = []
        for key, carry_ids in self._carries.items():
            if key in self._moved:
                continue
            source = self._sources.get(key)
            if source is not None and source.exists():
                events.extend(
                    NewPlexPlaylistCarryEvent(
                        carry_id=carry_id,
                        event_type="ABANDONED",
                        message=PLAYLIST_NOT_MOVED_MESSAGE,
                    )
                    for carry_id in carry_ids
                )
        if events:
            # A record already carried meanwhile (by the dropped-history repair or a parallel
            # synchronization) has ended and is no longer this batch's to close: closing it
            # would be refused, and with it every other closing step of the batch.
            still_open = {carry.carry_id for carry in self._operations._store().open_carries()}
            events = [event for event in events if event.carry_id in still_open]
        if events:
            self._operations._append(events)
            self.abandoned = len(events)
        carry_ids = [
            carry_id
            for key, ids in [*self._carries.items(), *self._chained.items()]
            if key in self._moved
            for carry_id in ids
        ]
        if carry_ids:
            self.applied = self._operations.apply(carry_ids=carry_ids, record_missing=False)

    def finish_user_data(self) -> None:
        """Close the renamed files' user-data entries of files that did not move."""

        if self._user_data is None:
            return
        try:
            self._user_data.finish()
        except Exception as exc:  # the file operation's own result must survive
            self._user_data.message = (
                f"{self._user_data.message} Closing the entries of files that did not move "
                f"failed: {str(exc)[:200] or type(exc).__name__}."
            ).strip()

    def summary(self) -> dict[str, Any] | None:
        captured = sum(len(ids) for ids in self._carries.values())
        user_data = None if self._user_data is None else self._user_data.summary()
        if self.status == "pending" and not captured and not self._chained:
            return None
        applied = self.applied or {}
        counts = cast(dict[str, int], applied.get("counts", {}))
        needs_successor = sum(
            len(ids)
            for key, ids in self._carries.items()
            if key in self._moved and self._moved[key] is None
        )
        return {
            "status": self.status,
            "message": self.message,
            "batch_id": self.batch_id,
            "operation_kind": self.operation_kind,
            "captured_count": captured,
            "chained_count": sum(len(ids) for ids in self._chained.values()),
            "playlists": sorted(self._playlists),
            "abandoned_count": self.abandoned,
            "needs_successor_count": needs_successor,
            "carried_count": int(counts.get("carried", 0)),
            "waiting_for_plex_count": int(counts.get("waiting_for_plex", 0)),
            "failed_count": int(counts.get("failed", 0)),
            "carried": applied.get("items", []),
            # 0.8.x (unreleased): the renamed files' Plex rating, plays and tags.
            **({} if user_data is None else {"user_data": user_data}),
        }

    # internal, used by PlexPlaylistOperations._capture
    def _record(
        self,
        carries: dict[str, list[str]],
        chained: dict[str, list[str]],
        playlists: set[str],
    ) -> None:
        self._carries = carries
        self._chained = chained
        self._playlists = playlists
        self.status = "captured" if carries or chained else "no_entries"
        self.message = (
            f"{sum(len(ids) for ids in carries.values())} playlist entr(y/ies) recorded in "
            f"{plural(len(playlists), 'playlist')} before the files moved."
            if carries
            else "None of the files is in a static Plex playlist."
        )

    @property
    def sources(self) -> dict[str, Path]:
        return self._sources

    @property
    def successors(self) -> dict[str, Path]:
        return self._successors


class _DelegatingScope:
    """A nested operation's view of the enclosing scope (one capture per outer operation)."""

    def __init__(self, outer: CarryScope) -> None:
        self._outer = outer

    def moved(self, source: Path, successor: Path | None) -> None:
        self._outer.moved(source, successor)

    def summary(self) -> dict[str, Any] | None:
        return None


class _NoScope:
    def moved(self, source: Path, successor: Path | None) -> None:
        return None

    def summary(self) -> dict[str, Any] | None:
        return None


Scope = CarryScope | _DelegatingScope | _NoScope


class PlexPlaylistOperations:
    """Playlist carry for every automation interface; the service keeps thin delegates."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    # ---------------------------------------------------------------- capture scope

    @contextmanager
    def scope(
        self,
        sources: Sequence[Path],
        *,
        operation_kind: str,
        successors: Mapping[Path, Path] | None = None,
        lazy: bool = False,
        moving: bool = True,
    ) -> Iterator[Scope]:
        """Capture the playlist entries of ``sources`` before the body moves them.

        ``moving`` False (an in-place write keeps its Plex item) captures nothing. ``lazy``
        defers the capture until a nested operation is about to move a file (Full Auto: most
        tracks keep their path). A nested scope inside an open scope that covers its sources
        records its moves there.
        """

        stack = cast(list[CarryScope], getattr(_SCOPES, "stack", None) or [])
        _SCOPES.stack = stack
        outer = stack[-1] if stack else None
        if outer is not None and outer.covers(sources):
            if moving:
                outer.ensure_captured(sources)
            yield _DelegatingScope(outer)
            return
        if not moving or not sources:
            yield _NoScope()
            return
        scope = CarryScope(
            self, sources, operation_kind=operation_kind, successors=successors, lazy=lazy
        )
        stack.append(scope)
        try:
            if not lazy:
                scope.ensure_captured()
            yield scope
        finally:
            stack.pop()
            with _APPLY_LOCK:
                _CAPTURING.pop(scope.batch_id, None)
            if scope.status == "captured":
                try:
                    scope.finish()
                except Exception as exc:  # the file operation's own result must survive
                    scope.message = (
                        f"{scope.message} Carrying the entries failed: "
                        f"{str(exc) or type(exc).__name__}. Retry the waiting playlist "
                        f"transfers."
                    ).strip()
            scope.finish_user_data()

    def _rename_user_data_capture(
        self, *, run_id: str, operation_kind: str
    ) -> RenameCapture | None:
        """0.8.x (unreleased): the scope's Plex user-data capture; None for a removal, or
        when the journal is unavailable (the file operation still runs)."""

        try:
            return self._service._rename_user_data().capture_for(
                run_id=run_id, operation_kind=operation_kind
            )
        except Exception:
            return None

    def _settings_and_client(self) -> tuple[UserSettings, PlexClient, PlexPathMapper]:
        if not self._service._settings().plex_playlist_carry:
            raise _CaptureUnavailable("disabled", "Playlist carry is off in Settings.")
        try:
            return self._service._configured_plex()
        except ValueError as exc:  # Plex off, no library, no mapping or no stored token
            raise _CaptureUnavailable("not_configured", str(exc)) from exc

    def _capture(self, scope: CarryScope) -> None:
        settings, client, mapper = self._settings_and_client()
        del settings
        store = self._store()
        sources_by_key: dict[tuple[str, ...], str] = {}
        for key, source in scope.sources.items():
            try:
                sources_by_key[plex_path_match_key(mapper.to_plex(source))] = key
            except PlexIntegrationError:
                continue
        chained: dict[str, list[str]] = {}
        for carry in store.open_carries():
            if carry.successor_path is None:
                continue
            successor_key = normalize_path(Path(carry.successor_path))
            if successor_key in scope.sources:
                chained.setdefault(successor_key, []).append(carry.carry_id)
        carries: dict[str, list[str]] = {}
        playlists: set[str] = set()
        events: list[NewPlexPlaylistCarryEvent] = []
        if sources_by_key:
            for playlist, entries in self._read_static_playlists(client):
                rating_keys: dict[str, str] = {}
                for entry in entries:
                    for path in entry.file_paths:
                        source_key = sources_by_key.get(plex_path_match_key(path))
                        if source_key is not None:
                            rating_keys[entry.rating_key] = source_key
                if not rating_keys:
                    continue
                memberships = capture_memberships(
                    playlist_key=playlist.rating_key,
                    playlist_title=playlist.title,
                    entries=[_entry(item) for item in entries],
                    rating_keys=rating_keys,
                )
                for membership in memberships:
                    source_key = rating_keys[membership.rating_key]
                    carry_id = uuid4().hex
                    successor = scope.successors.get(source_key)
                    events.append(
                        NewPlexPlaylistCarryEvent(
                            carry_id=carry_id,
                            event_type="CAPTURED",
                            source_path=str(scope.sources[source_key]),
                            playlist_key=playlist.rating_key,
                            successor_path=None if successor is None else str(successor),
                            message=(
                                f'Entry {membership.position} of "{playlist.title}" recorded '
                                "before the file moved."
                            ),
                            details={
                                "membership": membership.document(),
                                "operation_kind": scope.operation_kind,
                                "batch_id": scope.batch_id,
                            },
                        )
                    )
                    carries.setdefault(source_key, []).append(carry_id)
                    playlists.add(playlist.title)
        if events:
            self._append(events)
        scope._record(carries, chained, playlists)

    def memberships(self, paths: Sequence[Path]) -> dict[str, list[str]]:
        """Read-only (0.7.61): the static playlists (titles) that hold each of ``paths``, by
        normalized path; a path no playlist holds is left out. Raises ``_CaptureUnavailable``
        (``status`` disabled or not_configured) or the Plex read's error."""

        _settings, client, mapper = self._service._configured_plex()
        by_key: dict[tuple[str, ...], str] = {}
        for path in paths:
            try:
                by_key[plex_path_match_key(mapper.to_plex(path))] = normalize_path(path)
            except PlexIntegrationError:
                continue
        found: dict[str, list[str]] = {}
        if not by_key:
            return found
        for playlist, entries in self._read_static_playlists(client):
            for entry in entries:
                for file_path in entry.file_paths:
                    key = by_key.get(plex_path_match_key(file_path))
                    if key is not None and playlist.title not in found.get(key, []):
                        found.setdefault(key, []).append(playlist.title)
        return found

    def _read_static_playlists(
        self, client: PlexClient
    ) -> list[tuple[PlexPlaylist, tuple[PlexPlaylistItem, ...]]]:
        return [
            (playlist, client.list_playlist_items(playlist.rating_key))
            for playlist in client.list_playlists()
            if not playlist.smart
        ]

    def _store(self) -> PlexPlaylistCarryStore:
        return PlexPlaylistCarryStore(self._service.session_factory)

    def _append(
        self, events: Sequence[NewPlexPlaylistCarryEvent], *, retarget: bool = False
    ) -> None:
        store = self._store()
        if not retarget:
            store.append_many(events)
            return
        # A carry that a parallel Plex sync already finished is not retargeted.
        with _APPLY_LOCK:
            open_ids = {carry.carry_id for carry in store.open_carries()}
            store.append_many([event for event in events if event.carry_id in open_ids])

    # ---------------------------------------------------------------- carry

    def apply_after_sync(
        self,
        verification: Mapping[str, Any],
        *,
        can_carry_history: Callable[[], bool] | None = None,
    ) -> dict[str, Any] | None:
        """Carry open entries whose successor a Plex synchronization just verified."""

        # 0.8.65: once per start, Plex history a stopped batch dropped is brought back first
        # (Plex has just answered this synchronization); it never blocks or fails the carry.
        from beatneat.automation.plex_history_repair import repair_once

        repair_once(self._service)
        with _APPLY_LOCK:
            if can_carry_history is not None and not can_carry_history():
                return {"status": "deferred"}
            return self._apply_verified(verification)

    def _apply_verified(self, verification: Mapping[str, Any]) -> dict[str, Any] | None:
        items = verification.get("items")
        if not isinstance(items, list):
            return None
        rating_keys = {
            normalize_path(Path(str(item["source_path"]))): str(item["rating_key"])
            for item in items
            if isinstance(item, dict)
            and isinstance(item.get("rating_key"), str)
            and item.get("source_path")
        }
        if not rating_keys:
            return None
        try:
            open_ids = [
                carry.carry_id
                for carry in self._store().open_carries()
                if carry.successor_path is not None
                and normalize_path(Path(carry.successor_path)) in rating_keys
            ]
        except Exception as exc:  # pragma: no cover - database unavailable
            return {"status": "failed", "message": str(exc) or type(exc).__name__}
        if not open_ids:
            return None
        try:
            return self.apply(
                carry_ids=open_ids, rating_keys_by_path=rating_keys, record_missing=False
            )
        except (PlexIntegrationError, ValueError) as exc:
            return {"status": "failed", "message": str(exc) or type(exc).__name__}

    def apply(
        self,
        *,
        carry_ids: Sequence[str] | None = None,
        rating_keys_by_path: Mapping[str, str] | None = None,
        record_missing: bool,
    ) -> dict[str, Any]:
        """Give each open carry's entry to its successor's Plex item, playlist by playlist."""

        try:
            settings, client, mapper = self._settings_and_client()
        except _CaptureUnavailable as exc:
            return {"status": exc.status, "message": str(exc), "counts": {}, "items": []}
        # One carry at a time per process: a Full Auto Plex wave and the batch's own carry must
        # not both add the same successor to a playlist.
        with _APPLY_LOCK:
            return self._apply_locked(
                settings,
                client,
                mapper,
                carry_ids=carry_ids,
                rating_keys_by_path=rating_keys_by_path,
                record_missing=record_missing,
            )

    def _apply_locked(
        self,
        settings: UserSettings,
        client: PlexClient,
        mapper: PlexPathMapper,
        *,
        carry_ids: Sequence[str] | None,
        rating_keys_by_path: Mapping[str, str] | None,
        record_missing: bool,
    ) -> dict[str, Any]:
        store = self._store()
        wanted = None if carry_ids is None else set(carry_ids)
        counts: dict[str, int] = {
            "carried": 0,
            "waiting_for_plex": 0,
            "failed": 0,
            "source_still_present": 0,
        }
        items: list[dict[str, Any]] = []
        carries: list[PlexPlaylistCarry] = []
        capturing = set().union(*_CAPTURING.values())
        for carry in store.open_carries():
            if carry.successor_path is None or (
                wanted is not None and carry.carry_id not in wanted
            ):
                continue
            if normalize_path(Path(carry.successor_path)) in capturing:
                continue
            if _source_still_present(carry):
                # Not moved yet (or the move failed): carrying now would replace an entry whose
                # file is still there.
                counts["source_still_present"] += 1
                items.append(_item(carry, "source_still_present", None))
                continue
            carries.append(carry)
        carries = carries[:MAX_RUN_CARRIES]
        if not carries:
            return {"status": "nothing_to_carry", "message": "", "counts": counts, "items": items}
        # A moved file's own old item is never its successor (a case-only rename can still
        # resolve to it until Plex purges it), unless an Undo put the file back at its captured
        # path before Plex purged the item: then that item is the file again.
        stale = {
            carry.membership.rating_key
            for carry in carries
            if not _same_spelling(Path(carry.source_path), Path(cast(str, carry.successor_path)))
        }
        successor_keys = {
            path: key
            for path, key in self._successor_rating_keys(
                client,
                mapper,
                settings,
                carries,
                {
                    path: key
                    for path, key in (rating_keys_by_path or {}).items()
                    if key not in stale
                },
                stale,
            ).items()
            if key not in stale
        }
        machine_identifier = client.status().machine_identifier
        by_playlist: dict[str, list[PlexPlaylistCarry]] = {}
        for carry in carries:
            by_playlist.setdefault(carry.playlist_key, []).append(carry)
        for playlist_key, members in by_playlist.items():
            members.sort(key=lambda carry: (carry.membership.position, carry.captured_at))
            aliases = self._entry_aliases(store, playlist_key)
            try:
                entries = client.list_playlist_items(playlist_key)
            except PlexIntegrationError as exc:
                gone = isinstance(exc, PlexNotFoundError)
                for carry in members:
                    self._finish(
                        store,
                        carry,
                        "ABANDONED" if gone else "FAILED",
                        (
                            "The playlist no longer exists in Plex."
                            if gone
                            else f"The playlist could not be read: {exc}"
                        ),
                        {},
                    )
                    counts["failed"] += 1
                    items.append(_item(carry, "playlist_missing" if gone else "failed", None))
                continue
            for carry in members:
                successor_key = successor_keys.get(
                    normalize_path(Path(cast(str, carry.successor_path)))
                )
                if successor_key is None:
                    counts["waiting_for_plex"] += 1
                    items.append(_item(carry, "waiting_for_plex", None))
                    if record_missing:
                        self._finish(store, carry, "FAILED", NOT_IN_PLEX_MESSAGE, {})
                    continue
                membership = _translated(carry.membership, aliases)
                plan = plan_carry(membership, [_entry(item) for item in entries], successor_key)
                try:
                    entries, outcome = self._execute_plan(
                        client,
                        playlist_key,
                        plan,
                        successor_key,
                        entries,
                        machine_identifier=machine_identifier,
                    )
                except (PlexIntegrationError, ValueError) as exc:
                    self._finish(
                        store,
                        carry,
                        "FAILED",
                        f"Plex refused the playlist change: {str(exc) or type(exc).__name__}",
                        {"action": plan.action},
                    )
                    counts["failed"] += 1
                    items.append(_item(carry, "failed", plan.action))
                    try:
                        entries = client.list_playlist_items(playlist_key)
                    except PlexIntegrationError:
                        break
                    continue
                new_entry = outcome.get("new_playlist_item_id")
                if isinstance(new_entry, int):
                    aliases[carry.membership.playlist_item_id] = new_entry
                self._finish(store, carry, "CARRIED", plan.message, outcome)
                counts["carried"] += 1
                items.append(_item(carry, str(outcome["action"]), plan.action, outcome))
        return {
            "status": "failed" if counts["failed"] else "carried",
            "message": (
                f"{counts['carried']} playlist entr(y/ies) carried, "
                f"{counts['waiting_for_plex']} waiting for Plex, {counts['failed']} failed."
            ),
            "counts": counts,
            "items": items,
        }

    def _successor_rating_keys(
        self,
        client: PlexClient,
        mapper: PlexPathMapper,
        settings: UserSettings,
        carries: Sequence[PlexPlaylistCarry],
        known: dict[str, str],
        stale: set[str],
    ) -> dict[str, str]:
        missing: dict[str, str] = {}
        for carry in carries:
            key = normalize_path(Path(cast(str, carry.successor_path)))
            if key in known:
                continue
            try:
                missing[mapper.to_plex(cast(str, carry.successor_path))] = key
            except PlexIntegrationError:
                continue
        if missing:
            tracks = client.list_tracks_for_paths(
                cast(str, settings.plex_library_key),
                path_titles=dict.fromkeys(missing),
                allow_catalog_fallback=False,
            )
            by_match = {plex_path_match_key(path): key for path, key in missing.items()}
            for track in tracks:
                for path in track.file_paths or (track.file_path,):
                    found = by_match.get(plex_path_match_key(path))
                    if found is not None and track.rating_key not in stale:
                        known.setdefault(found, track.rating_key)
        return known

    def _execute_plan(
        self,
        client: PlexClient,
        playlist_key: str,
        plan: CarryPlan,
        successor_key: str,
        entries: tuple[PlexPlaylistItem, ...],
        *,
        machine_identifier: str,
    ) -> tuple[tuple[PlexPlaylistItem, ...], dict[str, Any]]:
        if plan.action in {"already_present", "relinked_by_plex"}:
            return entries, {
                "action": plan.action,
                "new_rating_key": plan.existing_rating_key,
                "new_playlist_item_id": plan.existing_item_id,
                "verified": True,
            }
        run = self._service._run_plex_mutation
        before = {entry.playlist_item_id for entry in entries}
        run(
            client.add_playlist_item,
            playlist_key,
            successor_key,
            machine_identifier=machine_identifier,
        )
        current = client.list_playlist_items(playlist_key)
        added = [
            entry
            for entry in current
            if entry.rating_key == successor_key and entry.playlist_item_id not in before
        ]
        if not added:
            raise PlexIntegrationError("Plex did not add the successor to the playlist.")
        new_entry = added[-1].playlist_item_id
        if plan.anchor_item_id is not None or plan.move_to_top:
            run(
                client.move_playlist_item,
                playlist_key,
                new_entry,
                after_item_id=plan.anchor_item_id,
            )
        if plan.remove_item_id is not None:
            run(client.remove_playlist_item, playlist_key, plan.remove_item_id)
        current = client.list_playlist_items(playlist_key)
        order = [entry.playlist_item_id for entry in current]
        position = order.index(new_entry) + 1 if new_entry in order else None
        if plan.move_to_top:
            verified = position == 1
        elif plan.anchor_item_id is not None and plan.anchor_item_id != plan.remove_item_id:
            verified = (
                position is not None
                and position >= 2
                and order[position - 2] == plan.anchor_item_id
            )
        else:
            verified = position is not None
        if plan.remove_item_id is not None and plan.remove_item_id in order:
            verified = False
        action = {
            "replace_in_place": "replaced",
            "insert": "appended" if plan.appended else "inserted",
        }[plan.action]
        return current, {
            "action": action,
            "new_rating_key": successor_key,
            "new_playlist_item_id": new_entry,
            "position": position,
            "verified": verified,
        }

    def _entry_aliases(self, store: PlexPlaylistCarryStore, playlist_key: str) -> dict[int, int]:
        """Old entry id -> the successor's entry id, from carries already finished here.

        Two neighbouring entries that moved in one batch anchor to each other through this.
        """

        aliases: dict[int, int] = {}
        for carry in reversed(store.list_recent(limit=_LIST_LIMIT, states=("CARRIED",))):
            new_entry = carry.outcome.get("new_playlist_item_id")
            if carry.playlist_key == playlist_key and isinstance(new_entry, int):
                aliases[carry.membership.playlist_item_id] = new_entry
        return aliases

    def _finish(
        self,
        store: PlexPlaylistCarryStore,
        carry: PlexPlaylistCarry,
        event_type: str,
        message: str,
        details: dict[str, Any],
    ) -> None:
        store.append(
            NewPlexPlaylistCarryEvent(
                carry_id=carry.carry_id,
                event_type=cast(Any, event_type),
                message=message,
                details=details or None,
            )
        )

    # ---------------------------------------------------------------- public operations

    def snapshot(self) -> dict[str, Any]:
        """Save every audio playlist (static entries in full, smart ones by count) to a report."""

        _settings, client, _mapper = self._service._configured_plex()
        playlists = client.list_playlists()
        documents: list[dict[str, Any]] = []
        for playlist in playlists:
            entries = () if playlist.smart else client.list_playlist_items(playlist.rating_key)
            documents.append(
                {
                    "rating_key": playlist.rating_key,
                    "title": playlist.title,
                    "smart": playlist.smart,
                    "leaf_count": playlist.leaf_count,
                    "entries": [
                        {"position": index + 1, **cast(dict[str, Any], jsonable(entry))}
                        for index, entry in enumerate(entries)
                    ],
                }
            )
        directory = self._service.paths.data_dir / "reports"
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        path = directory / f"plex-playlists-{stamp}-{uuid4().hex[:8]}.json"
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(
                {"taken_at": stamp, "server": client.server_url, "playlists": documents},
                stream,
                ensure_ascii=False,
                indent=1,
            )
        return {
            "report_path": str(path),
            "playlist_count": len(documents),
            "static_entry_count": sum(len(item["entries"]) for item in documents),
            "playlists": [
                {
                    "rating_key": item["rating_key"],
                    "title": item["title"],
                    "smart": item["smart"],
                    "entry_count": len(item["entries"]) if not item["smart"] else None,
                    "leaf_count": item["leaf_count"],
                }
                for item in documents
            ],
        }

    def carry_list(
        self, *, states: Sequence[str] | None = None, limit: int = 200
    ) -> dict[str, Any]:
        store = self._store()
        open_carries = store.open_carries()
        recent = store.list_recent(limit=limit, states=states)
        counts: dict[str, int] = {}
        for carry in open_carries:
            label = _open_label(carry)
            counts[label] = counts.get(label, 0) + 1
        return {
            "open_count": len(open_carries),
            "open_counts": counts,
            "open": [{**carry.document(), "label": _open_label(carry)} for carry in open_carries],
            "recent": [carry.document() for carry in recent],
            "note": (
                "If a removed file has no successor, name one in the playlist transfer "
                "preview. A transfer waits when Plex has yet to index the successor, or "
                "when Plex refuses a change."
            ),
        }

    def preview_run(
        self,
        *,
        carry_ids: Sequence[str] | None = None,
        successors: Mapping[str, str] | None = None,
        dismiss: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        store = self._store()
        open_carries = {carry.carry_id: carry for carry in store.open_carries()}
        assignments = self._validated_assignments(open_carries, successors or {})
        dismissed = sorted(dict.fromkeys(dismiss or ()))
        unknown = [carry_id for carry_id in dismissed if carry_id not in open_carries]
        if unknown:
            raise ValueError(f"Not an open playlist carry: {', '.join(unknown[:5])}.")
        selected_ids = (
            sorted(open_carries) if carry_ids is None else sorted(dict.fromkeys(carry_ids))
        )
        missing = [carry_id for carry_id in selected_ids if carry_id not in open_carries]
        if missing:
            raise ValueError(f"Not an open playlist carry: {', '.join(missing[:5])}.")
        if len(selected_ids) > MAX_RUN_CARRIES:
            raise ValueError(f"One run carries at most {MAX_RUN_CARRIES} entries.")
        plan: list[dict[str, Any]] = []
        for carry_id in selected_ids:
            carry = open_carries[carry_id]
            if carry_id in dismissed:
                action = "dismiss"
                successor = carry.successor_path
            else:
                successor = assignments.get(carry_id, carry.successor_path)
                action = "carry" if successor else "needs_successor"
            plan.append(
                {
                    "carry_id": carry_id,
                    "action": action,
                    "playlist_key": carry.playlist_key,
                    "playlist_title": carry.membership.playlist_title,
                    "position": carry.membership.position,
                    "source_path": carry.source_path,
                    "successor_path": successor,
                    "state": carry.state,
                }
            )
        authority = {"plan": plan}
        confirmation_id = hashlib.sha256(
            json.dumps(authority, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return {
            "confirmation_id": confirmation_id,
            "preview_id": confirmation_id,
            "plan": plan,
            "carry_count": sum(item["action"] == "carry" for item in plan),
            "dismiss_count": sum(item["action"] == "dismiss" for item in plan),
            "needs_successor_count": sum(item["action"] == "needs_successor" for item in plan),
            "effects": (
                "Adds each successor's Plex item to its playlist after the entry's nearest "
                "surviving neighbour and removes a stale entry of the moved file. Never adds an "
                "item a playlist already holds; smart playlists and media files are not changed."
            ),
        }

    def execute_run(
        self,
        *,
        confirmation_id: str,
        carry_ids: Sequence[str] | None = None,
        successors: Mapping[str, str] | None = None,
        dismiss: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        preview = self.preview_run(carry_ids=carry_ids, successors=successors, dismiss=dismiss)
        if confirmation_id != preview["confirmation_id"]:
            raise ValueError("The open playlist carries changed since the preview; preview again.")
        events: list[NewPlexPlaylistCarryEvent] = []
        to_carry: list[str] = []
        store = self._store()
        current = {carry.carry_id: carry for carry in store.open_carries()}
        for item in cast(list[dict[str, Any]], preview["plan"]):
            carry = current[item["carry_id"]]
            if item["action"] == "dismiss":
                events.append(
                    NewPlexPlaylistCarryEvent(
                        carry_id=carry.carry_id,
                        event_type="ABANDONED",
                        message="Dismissed by the reviewer; the entry is not carried.",
                    )
                )
            elif item["action"] == "carry":
                if item["successor_path"] != carry.successor_path:
                    events.append(
                        NewPlexPlaylistCarryEvent(
                            carry_id=carry.carry_id,
                            event_type="RETARGETED",
                            successor_path=str(item["successor_path"]),
                            message="Successor named by the reviewer.",
                        )
                    )
                to_carry.append(carry.carry_id)
        if events:
            store.append_many(events)
        result = (
            self.apply(carry_ids=to_carry, record_missing=True)
            if to_carry
            else {"status": "nothing_to_carry", "counts": {}, "items": []}
        )
        return {
            **result,
            "dismissed_count": int(preview["dismiss_count"]),
            "needs_successor_count": int(preview["needs_successor_count"]),
        }

    def _validated_assignments(
        self, open_carries: Mapping[str, PlexPlaylistCarry], successors: Mapping[str, str]
    ) -> dict[str, str]:
        if len(successors) > MAX_SUCCESSOR_ASSIGNMENTS:
            raise ValueError(f"Name at most {MAX_SUCCESSOR_ASSIGNMENTS} successors at once.")
        by_source: dict[str, list[str]] = {}
        for carry in open_carries.values():
            by_source.setdefault(normalize_path(Path(carry.source_path)), []).append(carry.carry_id)
        assignments: dict[str, str] = {}
        for source, successor in successors.items():
            ids = by_source.get(normalize_path(Path(source)))
            if not ids:
                raise ValueError(f"No open playlist carry was captured for {source}.")
            target = Path(successor).expanduser().absolute()
            if not target.is_file():
                raise ValueError(f"The successor file does not exist: {successor}.")
            if normalize_path(target) == normalize_path(Path(source)):
                raise ValueError("A successor must be another file than the moved one.")
            for carry_id in ids:
                assignments[carry_id] = str(target)
        return assignments


def _same_spelling(left: Path, right: Path) -> bool:
    return os.path.abspath(os.fspath(left)) == os.path.abspath(os.fspath(right))


def path_changed(source: Path, target: Path) -> bool:
    """The file gets another Plex path (a case-only rename counts): its Plex item changes."""

    return not _same_spelling(source, target)


def inactive_scope() -> Scope:
    """A scope that records nothing, for callers that cannot reach the service."""

    return _NoScope()


def _source_still_present(carry: PlexPlaylistCarry) -> bool:
    """The moved file is still at its path (not moved yet, or the move failed)."""

    source = Path(carry.source_path)
    successor = carry.successor_path
    if successor is not None and normalize_path(Path(successor)) == normalize_path(source):
        return False  # a case-only rename: both spellings name one file on Windows
    return source.exists()


def _entry(item: PlexPlaylistItem) -> PlaylistEntry:
    return PlaylistEntry(
        playlist_item_id=item.playlist_item_id,
        rating_key=item.rating_key,
        guid=item.guid,
        file_paths=item.file_paths,
    )


def _translated(membership: PlaylistMembership, aliases: Mapping[int, int]) -> PlaylistMembership:
    if not aliases:
        return membership
    return PlaylistMembership(
        playlist_key=membership.playlist_key,
        playlist_title=membership.playlist_title,
        playlist_item_id=membership.playlist_item_id,
        position=membership.position,
        rating_key=membership.rating_key,
        guid=membership.guid,
        before_item_ids=tuple(aliases.get(item, item) for item in membership.before_item_ids),
        after_item_ids=tuple(aliases.get(item, item) for item in membership.after_item_ids),
    )


def _item(
    carry: PlexPlaylistCarry,
    result: str,
    plan_action: str | None,
    outcome: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "carry_id": carry.carry_id,
        "result": result,
        "plan_action": plan_action,
        "playlist_key": carry.playlist_key,
        "playlist_title": carry.membership.playlist_title,
        "position": carry.membership.position,
        "source_path": carry.source_path,
        "successor_path": carry.successor_path,
        **({} if outcome is None else {"outcome": dict(outcome)}),
    }


def _open_label(carry: PlexPlaylistCarry) -> str:
    if carry.successor_path is None:
        return "needs_successor"
    return "failed" if carry.state == "FAILED" else "waiting"


__all__ = [
    "NOT_IN_PLEX_MESSAGE",
    "CarryScope",
    "PlexPlaylistOperations",
    "Scope",
    "inactive_scope",
    "path_changed",
]
