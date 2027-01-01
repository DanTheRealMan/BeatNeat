"""Keep media server follow-up separate from confirmed media writes."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
from pathlib import PurePath
from typing import TYPE_CHECKING, Any, Concatenate, Protocol

from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationError
from beatneat.application.media_server_refresh import (
    MediaChange,
    MediaServerPreview,
    MediaServerRefresh,
    RefreshResult,
    navidrome_sidecar,
)
from beatneat.application.media_server_settings import (
    absolute_media_server_path,
    relative_media_server_parts,
)
from beatneat.automation.jriver_operations import JRiverOperations
from beatneat.automation.kodi_operations import KodiOperations
from beatneat.automation.media_server_programs import MediaServerPrograms
from beatneat.automation.navidrome_operations import NavidromeOperations
from beatneat.db.engine import database_path_of
from beatneat.db.media_server_receipts import (
    MediaMove,
    media_changes_for_operation,
    media_moves_for_operation,
    media_receipt_writes_covers,
)
from beatneat.db.settings_repository import UserSettingsRepository

if TYPE_CHECKING:
    from beatneat.config import UserSettings
    from beatneat.db.engine import SessionFactory

MAX_REFRESH_RECEIPTS = 256
_RECEIPT_ID = re.compile(r"[0-9a-f]{32}")
_RECEIPT_FIELDS = {"operation_id", "metadata_operation_id", "filename_operation_id"}
_RECEIPT_LIST_FIELDS = {"operation_ids", "file_operation_ids", "artwork_operation_ids"}


class _Refresh(Protocol):
    def any_integration_enabled(self) -> bool: ...

    def preview_changes(self, changes: Sequence[MediaChange]) -> MediaServerPreview: ...

    def refresh_changes(self, changes: Sequence[MediaChange]) -> dict[str, RefreshResult]: ...

    def check_lidarr(self, library_roots: Sequence[str]) -> RefreshResult: ...


class MediaServerOperations:
    def __init__(
        self,
        refresh: _Refresh,
        read_changes: Callable[[str], Sequence[MediaChange]],
        *,
        read_moves: Callable[[str], tuple[Sequence[MediaChange], Sequence[MediaMove]]]
        | None = None,
        jriver: JRiverOperations | None = None,
        kodi: KodiOperations | None = None,
        read_covers: Callable[[str], bool] | None = None,
        navidrome: NavidromeOperations | None = None,
        read_fields: Callable[[str], Mapping[str, frozenset[str]]] | None = None,
    ) -> None:
        self._refresh = refresh
        self._read_changes = read_changes
        # 0.8.63: JRiver points entries at new file names, so it needs each move's pair.
        self._read_moves = read_moves or (lambda operation_id: (read_changes(operation_id), ()))
        self.jriver = jriver
        # 0.8.63: Kodi scans, carries history and drops cached covers after a cover write.
        self.kodi = kodi
        self._read_covers = read_covers or (lambda _operation_id: False)
        self.navidrome = navidrome
        self.programs = MediaServerPrograms(jriver, kodi, navidrome)

    @classmethod
    def for_session(
        cls, session_factory: SessionFactory, settings: Callable[[], UserSettings] | None = None
    ) -> MediaServerOperations:
        def saved_settings() -> UserSettings:
            with session_factory() as session:
                return UserSettingsRepository(session).load()

        database = database_path_of(session_factory)
        health = None if database is None else database.parent
        read_settings = settings or saved_settings
        refresh = MediaServerRefresh(read_settings, health_data_directory=health)

        def read_changes(operation_id: str) -> Sequence[MediaChange]:
            return media_changes_for_operation(session_factory, operation_id)

        return cls(
            refresh,
            read_changes,
            read_moves=lambda operation_id: media_moves_for_operation(
                session_factory, operation_id
            ),
            jriver=JRiverOperations(session_factory, read_settings, health_data_directory=health),
            kodi=KodiOperations(session_factory, read_settings, health_data_directory=health),
            read_covers=lambda operation_id: media_receipt_writes_covers(
                session_factory, operation_id
            ),
            navidrome=NavidromeOperations(
                session_factory,
                read_settings,
                refresh.navidrome_client,
                health_data_directory=health,
            ),
        )

    def enabled(self) -> bool:
        return self._refresh.any_integration_enabled()

    def check_lidarr(self, library_roots: Sequence[str]) -> RefreshResult:
        return self._refresh.check_lidarr(library_roots)

    def preview_receipts(
        self, operation_ids: Sequence[str], *, folder: str | None = None
    ) -> dict[str, Any]:
        ids = _checked_receipts(operation_ids)
        scope = _folder_scope(folder)
        if not self.enabled():
            return {
                "status": "disabled",
                "operation_ids": [],
                "items": [],
                "change_count": 0,
                "mapped_change_count": 0,
                "folder_count": 0,
                "left_out": len(ids),
                "in_other_folders": 0,
                "servers": [],
                "targets": {},
            }
        elsewhere: set[str] = set()
        receipts, changes, _moves = self._project_receipt_moves(ids, scope, elsewhere)
        mapping = self._refresh.preview_changes(changes)
        all_mapped = frozenset().union(*mapping.mapped.values())
        folder_counts = {key: _folder_count(group) for key, group in receipts.items()}
        folder_count = (
            next(iter(folder_counts.values()))
            if len(folder_counts) == 1
            else _folder_count(changes)
        )
        return {
            "status": "ready" if receipts else "no_changes",
            "operation_ids": list(receipts),
            "items": [
                {
                    "operation_id": operation_id,
                    "change_count": len(group),
                    "folder_count": folder_counts[operation_id],
                    "mapped_change_count": sum(change in all_mapped for change in group),
                    "mapped_servers": [
                        name
                        for name, matched in mapping.mapped.items()
                        if any(change in matched for change in group)
                    ],
                }
                for operation_id, group in receipts.items()
            ],
            "change_count": len(changes),
            "mapped_change_count": len(all_mapped),
            "folder_count": folder_count,
            "left_out": len(ids) - len(receipts),
            # 0.9.9: of ``left_out``, the writes that changed files, but none in ``folder``.
            "in_other_folders": len(elsewhere),
            "servers": list(mapping.targets),
            "targets": mapping.targets,
        }

    def _project_receipt_moves(
        self,
        ids: Sequence[str],
        scope: PurePath | None = None,
        elsewhere: set[str] | None = None,
    ) -> tuple[
        dict[str, Sequence[MediaChange]],
        tuple[MediaChange, ...],
        dict[str, Sequence[MediaMove]],
    ]:
        receipts: dict[str, Sequence[MediaChange]] = {}
        moves: dict[str, Sequence[MediaMove]] = {}
        notified: dict[MediaChange, None] = {}
        for operation_id in ids:
            changes, receipt_moves = self._read_moves(operation_id)
            verified = bool(changes)
            if scope is not None:
                changes = tuple(
                    change
                    for change in changes
                    if (path := absolute_media_server_path(change[0])) is not None
                    and relative_media_server_parts(path, scope)
                )
            if changes:
                receipts[operation_id] = changes
                kept = {path for path, _kind in changes}
                moves[operation_id] = tuple(
                    move for move in receipt_moves if move[0] in kept and move[1] in kept
                )
                notified.update(dict.fromkeys(changes))
            elif verified and elsewhere is not None:
                elsewhere.add(operation_id)
        return receipts, tuple(notified), moves

    def refresh_receipts(
        self,
        operation_ids: Sequence[str],
        *,
        automatic: bool = False,
        folder: str | None = None,
        queue_only: bool = False,
    ) -> dict[str, Any]:
        """``queue_only`` (a Duplicates removal): JRiver's and Kodi's follow-ups join the
        waiting list and nothing is sent to them, whatever their update mode."""

        ids = _checked_receipts(operation_ids, automatic=automatic)
        send = automatic and not queue_only
        scope = _folder_scope(folder)
        if not automatic and not self.enabled():
            return {"status": "disabled", "servers": {}, "receipt_count": 0}

        receipts, notified, moves = self._project_receipt_moves(ids, scope)
        if not notified:
            return {"status": "no_changes", "servers": {}, "receipt_count": 0}

        ordinary = tuple(change for change in notified if not navidrome_sidecar(change))
        servers = self._refresh.refresh_changes(ordinary) if ordinary else {}
        if self.navidrome is not None and self.navidrome.enabled():
            try:
                servers["navidrome"] = self.navidrome.follow_write()
            except Exception:
                # The write is committed, and the journals keep what Navidrome hasn't read.
                servers["navidrome"] = {"status": "unavailable"}
        if not ordinary:
            return {
                "status": "reported",
                "servers": servers,
                "receipt_count": len(receipts),
                "change_count": len(notified),
            }
        ordinary_set = frozenset(ordinary)
        media_receipts = {
            identifier: filtered
            for identifier, changes in receipts.items()
            if (filtered := tuple(change for change in changes if change in ordinary_set))
        }
        lidarr = self._refresh.check_lidarr(tuple(path for path, _ in ordinary))
        if lidarr["status"] != "disabled":
            servers["lidarr"] = lidarr
        if self.jriver is not None:
            try:
                if self.jriver.enabled():
                    servers["jriver"] = self.jriver.follow_receipts(
                        {
                            operation_id: (changes, moves.get(operation_id, ()))
                            for operation_id, changes in media_receipts.items()
                        },
                        automatic=send,
                    )
            except Exception:
                # The file write is never held back or undone because JRiver is unreachable.
                servers["jriver"] = {"status": "unavailable"}
                # 0.8.63 (T1002): Home and Needs you read the saved health.
                _save_health(self.jriver, "not_answering")
        if self.kodi is not None:
            try:
                if self.kodi.enabled():
                    servers["kodi"] = self.kodi.follow_receipts(
                        {
                            operation_id: (
                                changes,
                                moves.get(operation_id, ()),
                                self._read_covers(operation_id),
                            )
                            for operation_id, changes in media_receipts.items()
                        },
                        automatic=send,
                    )
            except Exception:
                # The file write is never held back or undone because Kodi is unreachable.
                servers["kodi"] = {"status": "unavailable"}
                _save_health(self.kodi, "not_answering")
        return {
            "status": "reported",
            "servers": servers,
            "receipt_count": len(receipts),
            "change_count": len(notified),
        }


def _save_health(program: Any, state: str) -> None:
    """Record a program's health after a failed follow-up; a health file that cannot be
    written never turns the finished write into a failure."""

    try:
        program.save_health(state)
    except Exception:  # nosec B110 # the health file is advisory
        return


def _folder_scope(value: str | None) -> PurePath | None:
    if value is None:
        return None
    scope = (
        absolute_media_server_path(value)
        if isinstance(value, str) and len(value) <= 32767
        else None
    )
    if scope is None:
        raise ValueError("Choose a safe absolute folder for the refresh.")
    return scope


def _folder_count(changes: Sequence[MediaChange]) -> int:
    return len(
        {path.parent for value, _kind in changes if (path := absolute_media_server_path(value))}
    )


def _checked_receipts(operation_ids: Sequence[str], *, automatic: bool = False) -> tuple[str, ...]:
    if not automatic and not 1 <= len(operation_ids) <= MAX_REFRESH_RECEIPTS:
        raise ValueError(f"Name 1 to {MAX_REFRESH_RECEIPTS} exact write receipt IDs.")
    if any(not _RECEIPT_ID.fullmatch(operation_id) for operation_id in operation_ids):
        raise ValueError("Use an exact write receipt ID.")
    return tuple(dict.fromkeys(operation_ids))


class _OperationsOwner(Protocol):
    media_server_operations: MediaServerOperations


@dataclass
class _Capture:
    """The outermost write in progress: its service, the receipts found so far (``None`` while
    media servers are off) and whether any write in it is a Duplicates removal."""

    service: object
    ids: dict[str, None] | None
    queue_only: bool


_active_writes: ContextVar[_Capture | None] = ContextVar("media_server_active_writes", default=None)


def _read_receipt_ids(result: Mapping[str, object], ids: dict[str, None]) -> None:
    """Find identifiers in trusted operation results. The journal decides whether they count."""

    remaining: list[object] = [result]
    while remaining:
        node = remaining.pop()
        if isinstance(node, Mapping):
            for key, value in reversed(tuple(node.items())):
                if key in _RECEIPT_FIELDS:
                    if isinstance(value, str) and _RECEIPT_ID.fullmatch(value):
                        ids[value] = None
                elif key in _RECEIPT_LIST_FIELDS and isinstance(value, (list, tuple)):
                    for item in value:
                        if isinstance(item, str) and _RECEIPT_ID.fullmatch(item):
                            ids[item] = None
                elif isinstance(value, (Mapping, list, tuple)):
                    remaining.append(value)
        elif isinstance(node, (list, tuple)):
            remaining.extend(reversed(node))


def after_media_write[Owner: _OperationsOwner, **Params](
    write: Callable[Concatenate[Owner, Params], dict[str, Any]],
) -> Callable[Concatenate[Owner, Params], dict[str, Any]]:
    """Coalesce nested writes and request refresh after their transactions have finished."""

    return _after_write(write, queue_only=False)


def after_duplicates_write[Owner: _OperationsOwner, **Params](
    write: Callable[Concatenate[Owner, Params], dict[str, Any]],
) -> Callable[Concatenate[Owner, Params], dict[str, Any]]:
    """``after_media_write`` for a Duplicates removal (0.8.64, T1018): a removal never waits
    for JRiver or Kodi, in either update mode. Its follow-ups only join the waiting list (no
    network), as under On request, and go with the next send; Plex and the other refreshes go
    as usual. A restore follows the update mode like any other write."""

    return _after_write(write, queue_only=True)


def _after_write[Owner: _OperationsOwner, **Params](
    write: Callable[Concatenate[Owner, Params], dict[str, Any]], *, queue_only: bool
) -> Callable[Concatenate[Owner, Params], dict[str, Any]]:
    @wraps(write)
    def wrapped(service: Owner, /, *args: Params.args, **kwargs: Params.kwargs) -> dict[str, Any]:
        active = _active_writes.get()
        if active is not None and active.service is service:
            # A Duplicates write nested in another keeps the whole write off JRiver and Kodi.
            active.queue_only = active.queue_only or queue_only
            nested = write(service, *args, **kwargs)
            if active.ids is not None:
                _read_receipt_ids(nested, active.ids)
            return nested

        operations = service.media_server_operations
        try:
            ids: dict[str, None] | None = {} if operations.enabled() else None
        except Exception:
            ids = None  # A failed settings read must never interfere with a media write.
        capture = _Capture(service, ids, queue_only)
        token = _active_writes.set(capture)
        result: dict[str, Any] | None = None
        try:
            result = write(service, *args, **kwargs)
            if ids is not None:
                _read_receipt_ids(result, ids)
            return result
        except BulkMetadataMutationError as error:
            if ids is not None and error.stopped is not None:
                _read_receipt_ids(
                    {"operation_ids": [receipt.operation_id for receipt in error.stopped.kept]},
                    ids,
                )
            raise
        finally:
            _active_writes.reset(token)
            if ids:
                _attach_refresh(operations, tuple(ids), result, queue_only=capture.queue_only)
            prepare = getattr(service, "_prepare_plex_after_write", None)
            if prepare is not None:
                prepare()

    return wrapped


def _attach_refresh(
    operations: MediaServerOperations,
    ids: Sequence[str],
    result: dict[str, Any] | None,
    *,
    queue_only: bool = False,
) -> None:
    try:
        follow_up = operations.refresh_receipts(ids, automatic=True, queue_only=queue_only)
    except Exception:
        follow_up = {"status": "unavailable", "servers": {}}
    if result is not None and follow_up["status"] != "no_changes":
        result["media_server_refresh"] = follow_up
        lidarr = follow_up["servers"].get("lidarr")
        if lidarr is not None and lidarr.get("status") == "warning":
            warnings = result.setdefault("warnings", [])
            if isinstance(warnings, list):
                warnings.append(lidarr["message"])
