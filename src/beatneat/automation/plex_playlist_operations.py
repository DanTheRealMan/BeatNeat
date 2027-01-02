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
   same-guid copy, is left as it is. Repeats of the moving song keep their own places.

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

0.9.10: a restored song takes its own places again (:meth:`PlexPlaylistOperations.bring_back`):
where its kept copy took the place, the song replaces it there; where the kept copy stood in the
playlist already, the song is inserted at its old place. The new entries wait like every other
one, until Plex lists the song.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError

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
from beatneat.application.plex_playlist_writer import Items, RecordedEntries, append_verified
from beatneat.automation.plex_playlist_hold import playlist_hold
from beatneat.automation.serialization import jsonable
from beatneat.config import UserSettings
from beatneat.db.plex_playlist_carry_repository import (
    NewPlexPlaylistCarryEvent,
    PlexPlaylistCarry,
    PlexPlaylistCarryStore,
    checkpoint,
)
from beatneat.db.plex_repair_journal import restore_receipts
from beatneat.db.repositories import normalize_path
from beatneat.db.writer_lease import (
    WriterLease,
    WriterLeaseUnavailableError,
    writing_has_ended,
)
from beatneat.domain.plex_playlist_carry import (
    CarryPlan,
    PlaylistEntry,
    PlaylistMembership,
    capture_memberships,
    plan_carry,
    plan_return,
)
from beatneat.domain.plex_playlist_change import (
    Order,
    UnexplainedChange,
    accept,
    difference,
    pairs,
    record_addition,
    restore_target,
    target,
    unconfirmed_add,
)
from beatneat.messages import Catalog
from beatneat.ui.messages_pages import (
    DUP_RESTORE_PLEX_PLACE,
    DUP_RESTORE_PLEX_VERIFIED,
    DUP_RESTORE_PLEX_WAIT,
)
from beatneat.ui.messages_tools_plex import (
    PLAYLIST_ADD_UNCONFIRMED,
    PLAYLIST_BRING_BACK,
    PLAYLIST_LEAVE,
    PLAYLIST_LEAVE_WAITING,
    PLAYLIST_TRANSFER,
)

if TYPE_CHECKING:
    from beatneat.automation.playlist_settlements import PlaylistSettlements
    from beatneat.automation.rename_user_data import RenameCapture
    from beatneat.automation.service import AutomationService

MAX_RUN_CARRIES: Final = 1_000
_LIST_LIMIT: Final = 5_000
NOT_IN_PLEX_MESSAGE: Final = (
    "The successor file is not in Plex yet; a Plex synchronization of it carries the "
    "entry once Plex has indexed it."
)
_PLACE_WAIT: Final = DUP_RESTORE_PLEX_WAIT.text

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
        if writing_has_ended(service.engine):
            raise WriterLeaseUnavailableError("This BeatNeat process cannot write now.")
        lease = WriterLease(service.engine, kind=kind, acquire_in_background=False)
        try:
            if not lease.start():
                raise WriterLeaseUnavailableError(
                    "Another BeatNeat process holds the writer lease."
                )
            yield lease
        finally:
            lease.stop(for_good=False)


class _UnconfirmedAdd(PlexIntegrationError):
    """The journal still holds the intent, without Plex's new entry ID."""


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
        carry_entries: bool,
    ) -> None:
        self._operations = operations
        self._sources = {normalize_path(path): path for path in sources}
        self._successors = {
            normalize_path(source): target for source, target in (successors or {}).items()
        }
        self.operation_kind = operation_kind
        self.batch_id = uuid4().hex
        self._carry_entries = carry_entries
        self._captured = False
        self.status = "pending" if carry_entries else "disabled"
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

        if self._carry_entries and not self._captured:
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

    def __init__(
        self, service: AutomationService, settlements: PlaylistSettlements | None = None
    ) -> None:
        self._service = service
        self._settlements = settlements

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
        carry_entries: bool = True,
    ) -> Iterator[Scope]:
        """Capture the playlist entries of ``sources`` before the body moves them.

        ``moving`` False (an in-place write keeps its Plex item) captures nothing. ``lazy``
        defers the capture until a nested operation is about to move a file (Full Auto: most
        tracks keep their path). A nested scope inside an open scope that covers its sources
        records its moves there. With ``carry_entries`` false only the separate user-data
        capture follows the move. No playlist transfer can chain through this destination.
        """

        stack = cast(list[CarryScope], getattr(_SCOPES, "stack", None) or [])
        _SCOPES.stack = stack
        outer = stack[-1] if stack else None
        if carry_entries and outer is not None and outer.covers(sources):
            if moving:
                outer.ensure_captured(sources)
            yield _DelegatingScope(outer)
            return
        if not moving or not sources:
            yield _NoScope()
            return
        scope = CarryScope(
            self,
            sources,
            operation_kind=operation_kind,
            successors=successors,
            carry_entries=carry_entries,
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

    def bring_back(self, paths: Sequence[Path], *, run_id: str) -> int:
        """0.9.10: write down the places that these restored songs take again; how many. Nothing is
        sent to Plex here. A place whose return is written down already is left alone."""

        from beatneat.automation.rename_user_data import REMOVAL_KINDS, verified_restore

        settings = self._service._settings()
        if not paths or not settings.plex_enabled or not settings.plex_playlist_carry:
            return 0
        store = self._store()
        # The places of each song's latest removal.
        removed: dict[str, list[PlexPlaylistCarry]] = {}
        for carry in store.captured(sources=[str(path) for path in paths]):
            if carry.operation_kind in REMOVAL_KINDS and not carry.restored:
                places = removed.setdefault(normalize_path(Path(carry.source_path)), [])
                if places and places[0].batch_id != carry.batch_id:
                    places.clear()
                places.append(carry)
        events: list[NewPlexPlaylistCarryEvent] = []
        returns = {
            _return_id(carry): (carry, path)
            for path in paths
            for carry in removed.get(normalize_path(path), ())
        }
        for recorded in store.carries(list(returns)):
            returns.pop(recorded.carry_id, None)
        receipts = restore_receipts(
            self._service.session_factory, list({str(path) for _, path in returns.values()})
        )
        proofs = {path: verified_restore(receipt) for path, receipt in receipts.items()}
        for return_id, (carry, path) in returns.items():
            events += _return_events(carry, path, return_id, run_id, proofs.get(str(path)) or {})
        if events:
            # A return can start a new wait. Serialize it with the final check of a nightly copy.
            with _APPLY_LOCK:
                self._append(events)
        return sum(event.event_type == "CAPTURED" for event in events)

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
            self._look_again()
            return self._apply_verified(verification)

    def _look_again(self) -> None:
        """0.9.11: Plex has just answered, so BeatNeat can say what became of the playlists whose
        change ended while Plex could still change them. It never fails the synchronization."""

        from beatneat.automation.plex_playlist_arrange import PlexPlaylistWriter

        writer = PlexPlaylistWriter(self._service.session_factory, self._service._configured_plex)
        with suppress(SQLAlchemyError):  # then the next synchronization looks
            writer.look_again()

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
        # A saved place depends on the whole order, even if this run selects other songs.
        pending: dict[str, set[str]] = {}
        interrupted: dict[str, PlexPlaylistCarry] = {}
        paused = False
        opened = store.open_carries()
        blocked = {c.playlist_key for c in opened if unconfirmed_add(c.outcome.get("place") or {})}
        needs_choice = False
        returns = {c.carry_id for c in opened if c.restored}
        for carry in opened:
            if carry.outcome.get("place"):
                pending.setdefault(carry.playlist_key, set()).add(carry.carry_id)
                if not carry.restored:
                    interrupted[_return_id(carry)] = carry
                    if _return_id(carry) in returns:
                        continue  # Only the verified return may settle this interrupted change.
            if wanted is not None and carry.carry_id not in wanted:
                continue
            if carry.playlist_key in blocked:
                # Even a file Undo or a retry of a different song must wait for the choice.
                needs_choice = True
                counts["waiting_for_plex"] += 1
                items.append(_item(carry, "waiting_for_plex", None))
                continue
            if carry.successor_path is None or (carry.outcome.get("place") or {}).get("manual"):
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
        if not carries:
            return {
                "status": "failed" if needs_choice else "nothing_to_carry",
                "message": PLAYLIST_ADD_UNCONFIRMED.text if needs_choice else "",
                "counts": counts,
                "items": items,
            }
        # A moved file's own old item is never its successor (a case-only rename can still
        # resolve to it until Plex purges it), unless an Undo put the file back at its captured
        # path before Plex purged the item: then that item is the file again.
        stale = {
            carry.membership.rating_key
            for carry in carries
            if not carry.restored
            and not _same_spelling(Path(carry.source_path), Path(cast(str, carry.successor_path)))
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
        from beatneat.automation.rename_user_data import verified_restore

        receipts = restore_receipts(
            self._service.session_factory,
            [str(carry.successor_path) for carry in carries if carry.restored],
        )
        machine_identifier = client.status().machine_identifier
        if self._settlements:
            blocked.update(
                self._settlements.blocked(
                    machine_identifier, client.server_url, include_carries=False
                )
            )
        by_playlist: dict[str, list[PlexPlaylistCarry]] = {}
        for carry in carries:
            if carry.playlist_key in blocked:
                needs_choice = True
                counts["waiting_for_plex"] += 1
                items.append(_item(carry, "waiting_for_plex", None))
                continue
            by_playlist.setdefault(carry.playlist_key, []).append(carry)
        for playlist_key, members in by_playlist.items():
            held = playlist_hold(
                self._service.session_factory, client, [playlist_key], waits_only=True
            )
            if held is not None:
                # It stays open, so a later synchronization does it.
                counts["waiting_for_plex"] += len(members)
                items += [
                    {**_item(carry, "waiting_for_plex", None), "message": held.reason}
                    for carry in members
                ]
                continue
            unsettled = pending.get(playlist_key, set())
            members.sort(
                key=lambda c: (
                    c.carry_id not in unsettled and c.carry_id not in interrupted,
                    c.membership.position,
                    c.captured_at,
                )
            )
            aliases, stand_ins, additions = self._entry_aliases(store, playlist_key)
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
                prior = interrupted.get(carry.carry_id) if carry.restored else None
                if prior and unsettled != {prior.carry_id}:
                    prior = None
                if unsettled and unsettled != {carry.carry_id} and prior is None:
                    # No permission to retry another entry, or no single provable next step.
                    paused = True
                    counts["waiting_for_plex"] += 1
                    items.append(_item(carry, "waiting_for_plex", None))
                    continue
                successor_key = successor_keys.get(
                    normalize_path(Path(cast(str, carry.successor_path)))
                )
                if successor_key is None:
                    if unsettled:
                        paused = True
                    counts["waiting_for_plex"] += 1
                    items.append(_item(carry, "waiting_for_plex", None))
                    if record_missing:
                        self._finish(store, carry, "FAILED", NOT_IN_PLEX_MESSAGE, {})
                    continue
                if carry.restored:
                    proof = verified_restore(receipts.get(str(carry.successor_path)))
                    if not proof or (
                        carry.restored_file is not None and proof != carry.restored_file
                    ):
                        if unsettled:
                            paused = True
                        self._finish(
                            store,
                            carry,
                            "FAILED" if unsettled else "ABANDONED",
                            _PLACE_WAIT if unsettled else DUP_RESTORE_PLEX_PLACE.text,
                            {"reason": "restore_changed"},
                        )
                        counts["failed"] += 1
                        items.append(_item(carry, "failed" if unsettled else "left_out", None))
                        continue
                if prior is not None:
                    try:
                        entries, stand_in = self._reverse_pending(
                            client, store, prior, carry, entries, machine_identifier
                        )
                    except (PlexIntegrationError, ValueError):
                        paused = True
                        if not prior.outcome.get("choice"):
                            self._finish(
                                store,
                                prior,
                                "FAILED",
                                DUP_RESTORE_PLEX_PLACE.text,
                                {"choice": True},
                            )
                        counts["waiting_for_plex"] += 1
                        items.append(_item(carry, "waiting_for_plex", None))
                        continue
                    unsettled.remove(prior.carry_id)
                    if stand_in is not None:
                        aliases[prior.membership.playlist_item_id] = stand_ins[carry.carry_id] = (
                            stand_in
                        )
                # A retry can start after the replacement was settled but before the return
                # finished. Bind it to that exact entry, even then.
                if carry.restored and not carry.replaces and carry.carry_id in stand_ins:
                    item_id, key = stand_ins[carry.carry_id]
                    carry = replace(
                        carry,
                        replaces=True,
                        membership=replace(
                            carry.membership, playlist_item_id=item_id, rating_key=key, guid=None
                        ),
                    )
                membership = _translated(carry.membership, aliases, stand_in=carry.replaces)
                current = [_entry(item) for item in entries]
                # An earlier occurrence of this moving song in this same batch is not
                # evidence that the playlist already held the successor before the move.
                owned = additions.setdefault((carry.batch_id, carry.source_path), set())
                plan = (
                    plan_return(membership, current, successor_key)
                    if carry.replaces
                    else plan_carry(
                        membership,
                        current,
                        successor_key,
                        returning=carry.restored,
                        added_here=owned,
                    )
                )
                try:
                    entries, outcome = self._execute_plan(
                        client,
                        playlist_key,
                        plan,
                        successor_key,
                        entries,
                        carry=carry,
                        store=store,
                        membership=membership,
                        machine_identifier=machine_identifier,
                    )
                except (PlexIntegrationError, ValueError) as exc:
                    paused = True
                    unsettled.add(carry.carry_id)
                    choice = isinstance(exc, UnexplainedChange) or bool(carry.outcome.get("place"))
                    message = DUP_RESTORE_PLEX_PLACE.text if choice else _PLACE_WAIT
                    if isinstance(exc, _UnconfirmedAdd):
                        choice = needs_choice = True
                        message = PLAYLIST_ADD_UNCONFIRMED.text
                    if not carry.outcome.get("choice") or not isinstance(exc, UnexplainedChange):
                        self._finish(
                            store,
                            carry,
                            "FAILED",
                            message,
                            {"action": plan.action, "choice": choice},
                        )
                    counts["failed"] += 1
                    items.append(_item(carry, "failed", plan.action))
                    continue
                new_entry = outcome.get("new_playlist_item_id")
                if isinstance(new_entry, int) and outcome["action"] != "already_present":
                    aliases[membership.playlist_item_id] = (new_entry, successor_key)
                    if carry.batch_id and outcome["action"] in {"replaced", "inserted", "appended"}:
                        owned.add(new_entry)
                if outcome["action"] == "left_out":
                    self._finish(store, carry, "ABANDONED", plan.message, outcome)
                    counts["failed"] += 1
                    items.append(_item(carry, "left_out", plan.action, outcome))
                    continue
                message = DUP_RESTORE_PLEX_VERIFIED.text if unsettled else plan.message
                self._finish(store, carry, "CARRIED", message, outcome)
                unsettled.discard(carry.carry_id)
                counts["carried"] += 1
                items.append(_item(carry, str(outcome["action"]), plan.action, outcome))
        notice = PLAYLIST_ADD_UNCONFIRMED.text if needs_choice else _PLACE_WAIT
        return {
            "status": "failed" if counts["failed"] or paused or needs_choice else "carried",
            "message": (
                f"{counts['carried']} playlist entr(y/ies) carried, "
                f"{counts['waiting_for_plex']} waiting for Plex, {counts['failed']} failed."
                + (f" {notice}" if paused or needs_choice else "")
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
        from itertools import batched

        for page in batched(missing, MAX_RUN_CARRIES):
            tracks = client.list_tracks_for_paths(
                cast(str, settings.plex_library_key),
                path_titles=dict.fromkeys(page),
                allow_catalog_fallback=False,
            )
            by_match = {plex_path_match_key(path): missing[path] for path in page}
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
        carry: PlexPlaylistCarry,
        store: PlexPlaylistCarryStore,
        membership: PlaylistMembership,
        machine_identifier: str,
    ) -> tuple[tuple[PlexPlaylistItem, ...], dict[str, Any]]:
        place = dict(carry.outcome.get("place") or {})
        if not place and plan.action in {"already_present", "relinked_by_plex", "left_out"}:
            if carry.restored and plan.action == "relinked_by_plex":
                raise UnexplainedChange
            return entries, {
                "action": plan.action,
                "new_rating_key": plan.existing_rating_key,
                "new_playlist_item_id": plan.existing_item_id,
                "verified": plan.action != "left_out",
            }
        live = _order(entries)
        if not place:
            place = {
                "before": live,
                "base": live,
                "wanted": target(live, plan, successor_key),
                "machine": machine_identifier,
                "key": successor_key,
                "remove": plan.remove_item_id,
                "action": "replaced"
                if plan.remove_item_id is not None
                else "appended"
                if plan.appended
                else "inserted",
            }
        elif place.get("key") != successor_key or place.get("manual") or place.get("returning"):
            raise UnexplainedChange
        elif (
            carry.replaces
            and place.get("remove")
            and place["remove"] != membership.playlist_item_id
        ):
            # Only an independently journaled move can rebind a missing stand-in.
            replacement = membership.playlist_item_id, membership.rating_key
            if replacement not in live or not place.get("base"):
                raise UnexplainedChange
            place["base"] = [
                replacement if i == place["remove"] else (i, k) for i, k in pairs(place["base"])
            ]
            place["remove"] = replacement[0]
        entries = self._drive(client, store, carry, entries, place, machine_identifier)
        return entries, _verified(place, _order(entries))

    def _drive(
        self,
        client: PlexClient,
        store: PlexPlaylistCarryStore,
        carry: PlexPlaylistCarry,
        entries: tuple[PlexPlaylistItem, ...],
        place: dict[str, Any],
        machine: str,
    ) -> tuple[PlexPlaylistItem, ...]:
        """Recompute the difference after every verified read. Never replay a request blindly."""
        return self.drive_order(
            client, carry.playlist_key, entries, place, machine, lambda: _save(store, carry, place)
        )

    def drive_order(
        self,
        client: PlexClient,
        playlist: str,
        entries: Items,
        place: dict[str, Any],
        machine: str,
        save: Callable[[], None],
    ) -> Items:
        if not machine or place.get("machine") != machine:
            raise UnexplainedChange
        order = _order(entries)
        if place.get("request"):
            accept(place, order)
        elif order != pairs(place["base"]):
            raise UnexplainedChange
        run = self._service._run_plex_mutation
        while step := difference(order, pairs(place["wanted"])):
            if place.get("retry"):
                raise UnexplainedChange
            place["retry"] = "request" in place
            place["request"] = asdict(step)
            save()
            if step.action == "add":

                def received(rows: Items) -> None:
                    record_addition(place, _order(rows))
                    save()

                try:
                    entries = append_verified(
                        client, playlist, machine, order, (step.key,), received, run=run
                    )
                    order = _order(entries)
                except (PlexIntegrationError, ValueError) as exc:
                    raise _UnconfirmedAdd(PLAYLIST_ADD_UNCONFIRMED.text) from exc
                continue
            recorded = RecordedEntries(pairs(place["base"]))
            if step.action == "move":
                recorded.move(client, playlist, step.item, step.after, run)
            else:
                recorded.remove(client, playlist, step.item, run)
            entries = client.list_playlist_items(playlist)
            order = _order(entries)
            if not accept(place, order):
                raise PlexIntegrationError(DUP_RESTORE_PLEX_PLACE.text)
        return entries

    def _reverse_pending(
        self,
        client: PlexClient,
        store: PlexPlaylistCarryStore,
        prior: PlexPlaylistCarry,
        restored: PlexPlaylistCarry,
        entries: tuple[PlexPlaylistItem, ...],
        machine: str,
    ) -> tuple[tuple[PlexPlaylistItem, ...], tuple[int, str] | None]:
        """A verified file Undo supersedes the pending order, even between Add and Move."""
        place = dict(prior.outcome["place"])
        if (
            prior.membership != restored.membership
            or prior.source_path != restored.successor_path
            or place.get("machine") != machine
            or place.get("manual")
        ):
            raise UnexplainedChange
        order = _order(entries)
        if place.get("request"):
            accept(place, order)
        elif order != pairs(place["base"]):
            raise UnexplainedChange
        if not place.get("returning") and order == pairs(place["wanted"]):
            completed = _verified(place, order)
            self._finish(store, prior, "CARRIED", DUP_RESTORE_PLEX_VERIFIED.text, completed)
            return entries, (completed["new_playlist_item_id"], completed["new_rating_key"])
        if not place.get("returning"):
            # The old entry is still there. Undo only our append, wherever we moved it.
            place.pop("request", None)
            place.pop("retry", None)
            place.update(returning=True, wanted=place["before"])
        entries = self._drive(client, store, prior, entries, place, machine)
        self._finish(store, prior, "ABANDONED", DUP_RESTORE_PLEX_VERIFIED.text, {})
        return entries, None

    def _entry_aliases(
        self, store: PlexPlaylistCarryStore, playlist_key: str
    ) -> tuple[
        dict[int, tuple[int, str]],
        dict[str, tuple[int, str]],
        dict[tuple[str | None, str], set[int]],
    ]:
        additions: dict[tuple[str | None, str], set[int]] = {}
        aliases: dict[int, tuple[int, str]] = {}
        stand_ins: dict[str, tuple[int, str]] = {}
        for carry in store.replacements(playlist_key):
            outcome = carry.outcome
            new_entry, key = outcome.get("new_playlist_item_id"), outcome.get("new_rating_key")
            if (
                outcome.get("verified") is True
                and outcome.get("action") != "already_present"
                and isinstance(new_entry, int)
                and isinstance(key, str)
            ):
                aliases[carry.membership.playlist_item_id] = (new_entry, key)
                if (
                    outcome.get("action") in {"replaced", "appended", "inserted"}
                    and not carry.restored
                ):
                    stand_ins[_return_id(carry)] = (new_entry, key)
                    if carry.batch_id:
                        additions.setdefault((carry.batch_id, carry.source_path), set()).add(
                            new_entry
                        )
        return aliases, stand_ins, additions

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
            "recoveries": self.recovery_rows(),
            "open_counts": counts,
            "open": [{**carry.document(), "label": _open_label(carry)} for carry in open_carries],
            "recent": [carry.document() for carry in recent],
            "note": (
                "If a removed file has no successor, name one in the playlist transfer "
                "preview. A transfer waits when Plex has yet to index the successor, or "
                "when Plex refuses a change."
            ),
        }

    def recovery_rows(self) -> list[dict[str, Any]]:
        """Rows on the Playlists page, including recent settlements that can be undone."""
        store = self._store()
        still_open = store.open_carries()
        pending = [c for c in still_open if c.outcome.get("place")]
        recent = [
            c
            for c in store.list_recent(limit=50, states=["ABANDONED"])
            if c.outcome.get("undo_order")
        ]
        used = {c.carry_id for c in store.carries([_undo_id(c) for c in recent])}
        rows = [
            {
                "carry_id": c.carry_id,
                "name": c.membership.playlist_title,
                "position": c.membership.position,
                "unconfirmed_add": unconfirmed_add(c.outcome["place"]),
                "choices": ["undo"]
                if not c.open
                else ["restore", "leave"]
                if isinstance(c.outcome["place"].get("before"), list)
                else ["leave"],
            }
            for c in [*pending, *recent]
            if c.open or _undo_id(c) not in used
        ]
        rows.extend(
            {
                "carry_id": waiting[0].carry_id,
                "name": waiting[0].membership.playlist_title,
                "position": waiting[0].membership.position,
                "unconfirmed_add": False,
                "choices": ["leave"],
                "waiting": len(waiting),
            }
            for key in self._followed_playlists()
            for waiting in self._waiting_long(still_open, key)
        )
        if self._settlements:
            rows.extend(self._settlements.rows())
        return rows

    def _followed_playlists(self) -> list[str]:
        """0.9.12: the Plex playlists whose copies the person wants renewed every night."""

        from beatneat.application.playlist_contract import PlaylistRef
        from beatneat.application.playlist_copy_state import CopiesStore

        found: dict[str, None] = {}
        try:
            ticked = CopiesStore(self._service.session_factory).load().ticked
        except SQLAlchemyError:
            return []  # the other rows don't need it
        for tick in ticked.values():
            with suppress(KeyError, TypeError, ValueError):
                playlist = PlaylistRef.parse(tick.copy["playlist"])
                if playlist.program == "plex":
                    found[playlist.key] = None
        return list(found)

    @staticmethod
    def _waiting_long(
        still_open: Sequence[PlexPlaylistCarry], playlist_key: str
    ) -> list[list[PlexPlaylistCarry]]:
        """0.9.12: songs that never came back into this playlist. A nightly copy waits for them, so
        the person can end that. Only a single capture identifies one list: different Plex servers
        can have the same number and title. A note without a batch stands alone."""

        from beatneat.application.plex_playlist_waits import comes_back, waits_long

        now = datetime.now(UTC)
        groups: dict[tuple[str, str], list[PlexPlaylistCarry]] = {}
        for carry in still_open:
            if (
                carry.playlist_key == playlist_key
                and carry.open
                and not carry.outcome.get("place")
                and comes_back(carry)
                and waits_long(carry, now)
            ):
                key = (carry.membership.playlist_title, carry.batch_id or carry.carry_id)
                groups.setdefault(key, []).append(carry)
        return list(groups.values())

    def _settle(
        self,
        ids: Sequence[str] | None,
        settle: str,
        successors: Mapping[str, str] | None,
        dismiss: Sequence[str] | None,
        *,
        confirm: str | None = None,
    ) -> dict[str, Any]:
        """Bind a single choice to the exact journal heads and, for a write, the live order."""
        problem = DUP_RESTORE_PLEX_PLACE.text
        if (
            not ids
            or len(ids) != 1
            or successors
            or dismiss
            or settle not in {"restore", "leave", "undo"}
        ):
            raise ValueError(problem)
        store = self._store()
        carry = store.carry(ids[0])
        if carry is None and self._settlements:
            return self._settlements.choose(self, ids[0], settle, confirm)
        if not carry:
            raise ValueError(problem)
        place, waiting = carry.outcome.get("place") or {}, []
        if not place:
            if settle == "leave" and carry.playlist_key in self._followed_playlists():
                still_open = store.open_carries(carry.playlist_key)
                for group in self._waiting_long(still_open, carry.playlist_key):
                    if carry in group:
                        waiting = group
                        break
            if not waiting:
                raise ValueError(problem)
        undo = settle == "undo"
        if undo:
            if not carry.outcome.get("undo_order") or store.carry(_undo_id(carry)):
                raise ValueError(problem)
        elif not carry.open:
            raise ValueError(problem)
        linked = store.carry(_return_id(carry))
        closing = waiting or [carry]
        if not waiting and linked and linked.open and linked.restored:
            closing.append(linked)
        preview: dict[str, Any] = {
            "settle": settle,
            "carry_ids": list(ids),
            "name": carry.membership.playlist_title,
            "playlist_key": carry.playlist_key,
            "closing": {c.carry_id: c.event_count for c in closing},
        }
        if waiting:
            preview.update(
                waiting=len(waiting),
                entries=[c.source_path for c in waiting],
                message=Catalog("en").render(PLAYLIST_LEAVE_WAITING, n=len(waiting)),
            )
        if settle != "leave":
            _, client, _ = self._service._configured_plex()
            machine = client.status().machine_identifier
            if (
                not machine
                or place.get("machine") != machine
                or not any(
                    item.rating_key == carry.playlist_key and not item.smart
                    for item in client.list_static_audio_playlists()
                )
            ):
                raise ValueError(problem)
            entries = client.list_playlist_items(carry.playlist_key)
            live = _order(entries)
            if undo and carry.outcome["undo_order"] != _digest(live):
                raise ValueError(problem)
            before = pairs(place["backup" if undo else "before"])
            preview.update(machine=machine, current=live, before=before)
        token = hashlib.sha256(json.dumps(preview, sort_keys=True).encode()).hexdigest()
        if confirm is None:
            return {**preview, "preview_id": token, "confirmation_id": token}
        if confirm != token:
            raise ValueError(problem)
        details: dict[str, Any] = {}
        message = PLAYLIST_LEAVE.text
        if settle != "leave":
            # Undo is its own single-use journal. It has no automatic successor.
            initial: list[NewPlexPlaylistCarryEvent] = []
            if undo:
                carry = replace(carry, carry_id=_undo_id(carry))
                initial.append(
                    NewPlexPlaylistCarryEvent(
                        carry.carry_id,
                        "CAPTURED",
                        PLAYLIST_BRING_BACK.text,
                        carry.source_path,
                        carry.playlist_key,
                        details={
                            "membership": carry.membership.document(),
                            "operation_kind": "plex.playlists.carry.undo",
                        },
                    )
                )
                closing = [carry]
            manual: dict[str, Any] = {
                "before": before,
                "wanted": restore_target(before, live),
                "machine": machine,
                "manual": True,
                "base": live,
                "backup": live,
            }
            if place.get("manual") and not undo:
                # A re-confirmed, interrupted recovery keeps its original Undo copy.
                saved = dict(place)
                try:
                    if saved.get("request"):
                        accept(saved, live)
                    if live == pairs(saved["base"]):
                        saved.pop("retry", None)
                        saved.pop("request", None)
                        manual = saved
                except UnexplainedChange:
                    pass  # A fresh preview explicitly covered this later edit.
            store.append_many([*initial, *checkpoint(carry.carry_id, problem, manual)])
            stored = store.carry(carry.carry_id)
            if not stored or pairs(stored.outcome["place"]["backup"]) != pairs(manual["backup"]):
                raise ValueError(problem)
            try:
                final = self._drive(client, store, carry, entries, manual, machine)
            except UnexplainedChange as exc:
                raise ValueError(problem) from exc
            if not undo and carry.operation_kind != "plex.playlists.carry.undo":
                details = {"undo_order": _digest(_order(final))}
            message = DUP_RESTORE_PLEX_VERIFIED.text
        store.append_many(
            [
                NewPlexPlaylistCarryEvent(
                    row.carry_id, "ABANDONED", message, details=details if row == carry else None
                )
                for row in closing
            ]
        )
        return {
            "status": "settled",
            "settle": settle,
            "carry_ids": [c.carry_id for c in closing] if waiting else list(ids),
        }

    def preview_run(
        self,
        *,
        carry_ids: Sequence[str] | None = None,
        successors: Mapping[str, str] | None = None,
        dismiss: Sequence[str] | None = None,
        settle: str | None = None,
    ) -> dict[str, Any]:
        if settle is not None:
            return self._settle(carry_ids, settle, successors, dismiss)
        store = self._store()
        open_carries = {carry.carry_id: carry for carry in store.open_carries()}
        assignments = self._validated_assignments(open_carries, successors or {})
        dismissed = set(dismiss or ())
        unknown = [carry_id for carry_id in dismissed if carry_id not in open_carries]
        if unknown:
            raise ValueError(f"Not an open playlist carry: {', '.join(unknown[:5])}.")
        selected_ids = (
            sorted(open_carries) if carry_ids is None else sorted(dict.fromkeys(carry_ids))
        )
        missing = [carry_id for carry_id in selected_ids if carry_id not in open_carries]
        if missing:
            raise ValueError(f"Not an open playlist carry: {', '.join(missing[:5])}.")
        plan: list[dict[str, Any]] = []
        for carry_id in selected_ids:
            carry = open_carries[carry_id]
            if carry_id in dismissed and carry.outcome.get("place"):
                raise ValueError(DUP_RESTORE_PLEX_PLACE.text)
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
                    "event_count": carry.event_count,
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
            "effects": PLAYLIST_TRANSFER.text,
        }

    def execute_run(
        self,
        *,
        confirmation_id: str,
        carry_ids: Sequence[str] | None = None,
        successors: Mapping[str, str] | None = None,
        dismiss: Sequence[str] | None = None,
        settle: str | None = None,
    ) -> dict[str, Any]:
        if settle is not None:
            with playlist_writer(
                self._service, "plex.playlists.carry.execute", "Playlist recovery"
            ):
                return self._settle(carry_ids, settle, successors, dismiss, confirm=confirmation_id)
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
            # Naming a replacement for a deleted song also starts a wait.
            with _APPLY_LOCK:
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

    if carry.restored:
        return False  # its source is the kept copy, which stays
    source = Path(carry.source_path)
    successor = carry.successor_path
    if successor is not None and normalize_path(Path(successor)) == normalize_path(source):
        return False  # a case-only rename: both spellings name one file on Windows
    return source.exists()


def _verified(place: dict[str, Any], order: Order) -> dict[str, Any]:
    return {
        "action": place["action"],
        "new_rating_key": place["key"],
        "new_playlist_item_id": place["added"],
        "position": order.index((place["added"], place["key"])) + 1,
        "place": {"after": _digest(order)},
        "verified": True,
    }


def _save(store: PlexPlaylistCarryStore, carry: PlexPlaylistCarry, place: dict[str, Any]) -> None:
    message = PLAYLIST_ADD_UNCONFIRMED.text if unconfirmed_add(place) else _PLACE_WAIT
    events = checkpoint(carry.carry_id, message, place)
    if len(events) == 1:
        store.append(events[0])
    else:
        store.append_many(events)


def _undo_id(carry: PlexPlaylistCarry) -> str:
    return hashlib.sha256(f"playlist-undo:{carry.carry_id}".encode()).hexdigest()[:32]


def _return_id(carry: PlexPlaylistCarry) -> str:
    """The id of the carry that gives this carry's place back: one for each removal's place."""

    return hashlib.sha256(f"returned:{carry.carry_id}".encode()).hexdigest()[:32]


def _return_events(
    carry: PlexPlaylistCarry,
    path: Path,
    return_id: str,
    run_id: str,
    proof: dict[str, Any] | None = None,
) -> list[NewPlexPlaylistCarryEvent]:
    """The new entry of a restored song at ``path`` for the place that ``carry`` recorded."""

    if carry.state == "ABANDONED":
        return []  # the song did not leave then, or somebody dismissed it
    events: list[NewPlexPlaylistCarryEvent] = []
    membership = carry.membership.document()
    new_entry = carry.outcome.get("new_playlist_item_id")
    replaces = (
        carry.state == "CARRIED"
        and carry.outcome.get("action") in {"replaced", "inserted", "appended"}
        and isinstance(new_entry, int)
    )
    if replaces:
        membership |= {
            "playlist_item_id": new_entry,
            "rating_key": str(carry.outcome.get("new_rating_key") or ""),
            "guid": None,
        }
    # A file restore cannot prove what Plex did with an interrupted replacement.
    if carry.open and not carry.outcome.get("place"):
        events.append(
            NewPlexPlaylistCarryEvent(
                carry_id=carry.carry_id,
                event_type="ABANDONED",
                message="The song was restored; it takes its own place again.",
            )
        )
    title = carry.membership.playlist_title
    events.append(
        NewPlexPlaylistCarryEvent(
            carry_id=return_id,
            event_type="CAPTURED",
            source_path=str(carry.successor_path if replaces else path),
            playlist_key=carry.playlist_key,
            successor_path=str(path),
            message=f'The restored song takes its place in "{title}" again.',
            details={
                "membership": membership,
                "operation_kind": "library.recovery.restore",
                "batch_id": run_id,
                "restored": True,
                "restored_file": proof,
                "replaces": replaces,
            },
        )
    )
    return events


def _order(entries: Sequence[PlexPlaylistItem]) -> list[tuple[int, str]]:
    order = [(entry.playlist_item_id, entry.rating_key) for entry in entries]
    if len({item for item, _ in order}) != len(order):
        raise PlexIntegrationError(DUP_RESTORE_PLEX_PLACE.text)
    return order


def _digest(order: Sequence[tuple[int, str]]) -> str:
    return hashlib.sha256(json.dumps(order, separators=(",", ":")).encode()).hexdigest()


def _entry(item: PlexPlaylistItem) -> PlaylistEntry:
    return PlaylistEntry(
        playlist_item_id=item.playlist_item_id,
        rating_key=item.rating_key,
        guid=item.guid,
        file_paths=item.file_paths,
    )


def _translated(
    membership: PlaylistMembership,
    aliases: Mapping[int, tuple[int, str]],
    *,
    stand_in: bool = False,
) -> PlaylistMembership:
    if not aliases:
        return membership

    def now(item: int) -> int:
        # An entry can have changed hands more than once: the kept copy's, then the song's again.
        seen = {item}
        while item in aliases and (after := aliases[item][0]) not in seen:
            seen.add(after)
            item = after
        return item

    item = membership.playlist_item_id
    rating_key = membership.rating_key
    if stand_in:
        seen = {item}
        while item in aliases and aliases[item][0] not in seen:
            item, rating_key = aliases[item]
            seen.add(item)
    return PlaylistMembership(
        playlist_key=membership.playlist_key,
        playlist_title=membership.playlist_title,
        playlist_item_id=item,
        position=membership.position,
        rating_key=rating_key,
        guid=membership.guid,
        before_item_ids=tuple(now(item) for item in membership.before_item_ids),
        after_item_ids=tuple(now(item) for item in membership.after_item_ids),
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
