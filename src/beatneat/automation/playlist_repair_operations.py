"""Plex playlist entries that still point to removed duplicate copies (0.7.89).

When duplicates are removed, every playlist entry that points to a removed copy is repaired to
point to the retained copy: by default the highest-quality (lossless) copy, optionally the
smaller lossy one. The removal itself carries the entries (0.7.45; the target is chosen by
``duplicate_copies_playlist_target`` since 0.7.89). This module finds the entries past removals
left behind and repairs them:

* ``plex.playlists.duplicate_removals.audit`` (read-only): every static Plex playlist is read
  once; an entry is *stale* when its item's file is a copy a duplicates run removed (the
  ``duplicate_recovery_events`` journal: ``library_delete`` / ``duplicate_remove`` with a
  ``duplicate_run_id``, not restored since) and that file is gone from its path (moved to managed
  recovery or the Recycle Bin), or, for an item Plex already emptied of its file, when the
  playlist carry captured that item for such a removal. Its target is the retained copy
  ``duplicate_copies_playlist_target`` chooses among the copies the run kept
  (``duplicate_retained_paths`` since 0.7.89, else the kept copies the group's removals name),
  still a current Library file and in Plex. Actions: ``replace`` (the target takes the stale
  entry's place), ``remove_stale`` (the playlist already holds the target: no second copy, the
  stale entry goes), ``target_not_in_plex`` / ``no_retained_copy`` (reported, nothing changes).
  The tool manages no local playlist files (it only exports M3U8 reports), so only Plex
  playlists are read.
* ``.repair.preview`` binds every planned change (playlist, entry, item, target, action) into a
  confirmation id and lists each one; ``.repair.execute`` re-plans (any change refuses), then per
  entry journals ``STARTED`` (the entry, its position and neighbours), adds the target and moves it
  right after the stale entry before removing it (the position is kept), reads the playlist back
  and journals ``EDITED`` or ``FAILED`` (``plex_playlist_repair_events``, migration 0074).
* ``.repair.undo`` (the run's ``operation_id``) removes each added entry and puts the stale item
  back at its place when Plex still has it (``UNDONE`` / ``UNDO_FAILED``); ``.journal`` lists the
  runs and their edits.

Smart playlists are rules and never edited; media files are never touched. Edits are serialized
with the playlist carry (one process-wide lock).
"""

from __future__ import annotations

import contextlib
import json
import os
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4

from sqlalchemy import select, text

from beatneat.application.audio_origins import AudioOrigins
from beatneat.application.batch_planning import plan_digest
from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    PlexPlaylist,
    PlexPlaylistItem,
    plex_path_match_key,
)
from beatneat.application.plex_playlist_writer import (
    Items,
    RecordedEntries,
    append_verified,
    identities,
)
from beatneat.automation.playlist_settlements import PlaylistSettlements, paused_repair
from beatneat.automation.plex_playlist_hold import playlist_hold, require_free
from beatneat.automation.plex_playlist_operations import _APPLY_LOCK
from beatneat.db.models import DuplicateRecoveryEventModel
from beatneat.db.plex_repair_journal import (
    PLAYLIST_REPAIR_SPEC,
    JournalEntry,
    NewJournalEvent,
    RepairJournal,
    validate_hex_id,
)
from beatneat.db.repositories import normalize_path
from beatneat.domain.duplicate_playlist_target import (
    PLAYLIST_TARGET_LABELS,
    RetainedCopy,
    choose_playlist_target,
)
from beatneat.ui.messages_tools_plex import PLAYLIST_ADD_UNCONFIRMED, PLAYLIST_ENTRY_ADDED

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

AUDIT_OPERATION: Final = "plex.playlists.duplicate_removals.audit"
PREVIEW_OPERATION: Final = "plex.playlists.duplicate_removals.repair.preview"
EXECUTE_OPERATION: Final = "plex.playlists.duplicate_removals.repair.execute"
UNDO_OPERATION: Final = "plex.playlists.duplicate_removals.repair.undo"
JOURNAL_OPERATION: Final = "plex.playlists.duplicate_removals.journal"
MAX_REPAIR_EDITS: Final = 2_000
MAX_LISTED: Final = 5_000
ACTIONS: Final = ("replace", "remove_stale")
ACTION_MESSAGES: Final[Mapping[str, str]] = {
    "unconfirmed_add": PLAYLIST_ADD_UNCONFIRMED.text,
    "replace": "The retained copy takes the stale entry's place (added, moved there, the stale "
    "entry removed).",
    "remove_stale": "The playlist already holds the retained copy; the stale entry is removed "
    "(no playlist gets a second copy).",
    "target_not_in_plex": (
        "The retained copy is not in Plex yet (synchronize it with Plex); nothing changes."
    ),
    "no_retained_copy": "No copy the removal kept is a current Library file any more; nothing "
    "changes.",
}
UNDO_NOTE: Final = (
    "Undo the playlist repair for this run. Undo removes each entry the repair added and "
    "puts the stale item back at its place when Plex still has it (a removed copy's item "
    "Plex already deleted cannot come back)."
)


def _cancelled(is_cancelled: Callable[[], bool] | None) -> bool:
    return is_cancelled is not None and bool(is_cancelled())


def _details(payload: object) -> dict[str, Any]:
    try:
        document = json.loads(str(payload))
    except (TypeError, ValueError):
        return {}
    details = document.get("details") if isinstance(document, dict) else None
    return details if isinstance(details, dict) else {}


@dataclass(frozen=True, slots=True)
class Removal:
    """One journaled duplicate removal (not restored)."""

    operation_id: str
    path: str
    run_id: str
    group_id: str
    kept_path: str | None
    destination: str | None
    recovery_path: str | None
    retained: tuple[RetainedCopy, ...] = ()
    playlist_target: str | None = None
    sequence: int = 0
    # 0.7.98 part A: the planned run of its batch (None outside one).
    batch_run_id: str | None = None

    def document(self) -> dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "path": self.path,
            "run_id": self.run_id,
            "group_id": self.group_id,
            "kept_path": self.kept_path,
            "destination": self.destination,
            "recovery_path": self.recovery_path,
            "retained": [copy.document() for copy in self.retained],
            "playlist_target": self.playlist_target,
        }


@dataclass(slots=True)
class _Stale:
    playlist: PlexPlaylist
    entry: PlexPlaylistItem
    position: int
    removal: Removal
    matched_by: str
    target: str | None = None
    target_reason: str | None = None
    target_key: str | None = None
    action: str = "replace"
    before_ids: tuple[int, ...] = ()
    after_ids: tuple[int, ...] = ()
    retained: list[dict[str, Any]] = field(default_factory=list)

    def document(self) -> dict[str, Any]:
        return {
            "playlist_key": self.playlist.rating_key,
            "playlist_title": self.playlist.title,
            "position": self.position,
            "playlist_item_id": self.entry.playlist_item_id,
            "stale_rating_key": self.entry.rating_key,
            "stale_guid": self.entry.guid,
            "title": self.entry.title,
            "artist": self.entry.artist,
            "removed_path": self.removal.path,
            "removal_operation_id": self.removal.operation_id,
            "removal_run_id": self.removal.run_id,
            "removal_destination": self.removal.destination,
            "matched_by": self.matched_by,
            "target_path": self.target,
            "target_reason": self.target_reason,
            "target_rating_key": self.target_key,
            "retained": self.retained,
            "action": self.action,
            "message": ACTION_MESSAGES[self.action],
        }

    def authority(self) -> list[Any]:
        return [
            self.playlist.rating_key,
            self.entry.playlist_item_id,
            self.entry.rating_key,
            self.target,
            self.target_key,
            self.action,
        ]


class DuplicatePlaylistRepair:
    """The past-removal playlist audit, its confirmed repair, its undo and its journal."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _journal(self) -> RepairJournal:
        return RepairJournal(self._service.session_factory, PLAYLIST_REPAIR_SPEC)

    # -- what past removals left ---------------------------------------------------------------

    def removals(self) -> dict[str, Removal]:
        """Each removed copy not restored since, by normalized original path (the latest)."""

        model = DuplicateRecoveryEventModel
        found: dict[str, Removal] = {}
        restored: set[str] = set()
        with self._service.session_factory() as session:
            for operation_id, sequence, payload in session.execute(
                select(model.operation_id, model.sequence, model.payload_document).where(
                    model.transaction_kind.in_(("library_delete", "duplicate_remove")),
                    model.event_type == "COMPLETED",
                )
            ):
                details = _details(payload)
                run = details.get("duplicate_run_id")
                group = details.get("duplicate_group_id")
                path = details.get("path")
                if not isinstance(run, str) or not isinstance(group, str):
                    continue
                if not isinstance(path, str) or not path:
                    continue
                retained = tuple(
                    RetainedCopy(
                        path=str(item.get("path")),
                        format_class=str(item.get("format_class") or "lossy"),
                        rank=item.get("rank") if isinstance(item.get("rank"), int) else None,
                    )
                    for item in details.get("duplicate_retained_paths") or []
                    if isinstance(item, dict) and isinstance(item.get("path"), str)
                )
                removal = Removal(
                    operation_id=str(operation_id),
                    path=path,
                    run_id=run,
                    group_id=group,
                    kept_path=details.get("duplicate_kept_path")
                    if isinstance(details.get("duplicate_kept_path"), str)
                    else None,
                    destination=details.get("destination")
                    if isinstance(details.get("destination"), str)
                    else None,
                    recovery_path=details.get("recovery_path")
                    if isinstance(details.get("recovery_path"), str)
                    else None,
                    retained=retained,
                    playlist_target=details.get("duplicate_playlist_target")
                    if isinstance(details.get("duplicate_playlist_target"), str)
                    else None,
                    sequence=int(sequence),
                    batch_run_id=details.get("duplicate_batch_run_id")
                    if isinstance(details.get("duplicate_batch_run_id"), str)
                    else None,
                )
                key = normalize_path(Path(path))
                previous = found.get(key)
                if previous is None or previous.sequence < removal.sequence:
                    found[key] = removal
            for (payload,) in session.execute(
                select(model.payload_document).where(
                    model.transaction_kind == "duplicate_restore",
                    model.event_type == "COMPLETED",
                )
            ):
                parent = _details(payload).get("parent_operation_id")
                if isinstance(parent, str):
                    restored.add(parent)
        return {
            key: removal for key, removal in found.items() if removal.operation_id not in restored
        }

    def _captured(self, removals: Mapping[str, Removal]) -> dict[str, str]:
        """Plex item rating key -> the removed copy's normalized path, from the carry journal's
        captured memberships (for an entry whose item no longer names a file)."""

        found: dict[str, str] = {}
        with self._service.session_factory() as session:
            rows = session.execute(
                text(
                    "SELECT source_path, payload_document FROM plex_playlist_carry_events "
                    "WHERE event_type = 'CAPTURED'"
                )
            ).all()
        for source_path, payload in rows:
            key = normalize_path(Path(str(source_path)))
            if key not in removals:
                continue
            membership = _details(payload).get("membership")
            if isinstance(membership, dict) and isinstance(membership.get("rating_key"), str):
                found[str(membership["rating_key"])] = key
        return found

    def _current_files(self, paths: Sequence[str]) -> dict[str, dict[str, Any]]:
        """The current Library rows (status not unavailable) of these paths, by normalized path."""

        keys = list(dict.fromkeys(normalize_path(Path(path)) for path in paths))
        found: dict[str, dict[str, Any]] = {}
        with self._service.session_factory() as session:
            for start in range(0, len(keys), 500):
                chunk = keys[start : start + 500]
                names = ",".join(f":p{index}" for index in range(len(chunk)))
                for normalized, path, status in session.execute(
                    text(
                        "SELECT normalized_path, path, status FROM inventory_records "
                        f"WHERE normalized_path IN ({names})"  # nosec B608 # bound names only
                    ),
                    {f"p{index}": value for index, value in enumerate(chunk)},
                ):
                    if str(status) in {"unavailable", "error"}:
                        continue
                    found[str(normalized)] = {"path": str(path), "status": str(status)}
        return found

    @staticmethod
    def _group_retained(
        removals: Mapping[str, Removal],
        origins: AudioOrigins | None = None,
    ) -> dict[tuple[str, str], list[RetainedCopy]]:
        """Per run and group, the copies the group's removals name as kept (before 0.7.89 the
        journal named only the copy each removed copy was removed for). 0.9.9: a kept file made
        from a lossy one is a lossy copy, also in a journal that called it lossless."""

        origins = origins or AudioOrigins(None)
        groups: dict[tuple[str, str], dict[str, RetainedCopy]] = {}
        for removal in removals.values():
            bucket = groups.setdefault((removal.run_id, removal.group_id), {})
            for copy in removal.retained:
                if copy.format_class == "lossless" and origins.at(copy.path) is not None:
                    copy = replace(copy, format_class="lossy")
                bucket.setdefault(normalize_path(Path(copy.path)), copy)
            if removal.kept_path:
                bucket.setdefault(
                    normalize_path(Path(removal.kept_path)),
                    RetainedCopy(
                        path=removal.kept_path,
                        format_class=origins.format_class(removal.kept_path),
                        rank=None,
                    ),
                )
        return {key: list(value.values()) for key, value in groups.items()}

    # -- the plan ------------------------------------------------------------------------------

    def _plan(
        self,
        *,
        playlist_keys: Sequence[str] | None,
        is_cancelled: Callable[[], bool] | None,
        progress: Callable[[int, int, str], None] | None,
    ) -> dict[str, Any]:
        started = time.monotonic()
        settings, client, mapper = self._service._configured_plex(validate_connection=True)
        policy = self._service._settings().duplicate_copies_playlist_target
        removals = self.removals()
        captured = self._captured(removals) if removals else {}
        origins = AudioOrigins(self._service.session_factory)
        group_retained = self._group_retained(removals, origins)
        wanted = None if playlist_keys is None else {str(key) for key in playlist_keys}
        try:
            playlists = [
                playlist
                for playlist in client.list_playlists()
                if not playlist.smart and (wanted is None or playlist.rating_key in wanted)
            ]
        except PlexIntegrationError as exc:
            raise ValueError(f"Plex did not return the playlists: {exc}") from exc
        to_local = getattr(mapper, "to_windows", None)
        stale: list[_Stale] = []
        entries_by_playlist: dict[str, tuple[PlexPlaylistItem, ...]] = {}
        entry_count = 0
        for number, playlist in enumerate(playlists, start=1):
            if _cancelled(is_cancelled):
                return {"cancelled": True}
            try:
                entries = client.list_playlist_items(playlist.rating_key)
            except PlexIntegrationError as exc:
                raise ValueError(f"Plex did not return playlist {playlist.title!r}: {exc}") from exc
            entries_by_playlist[playlist.rating_key] = entries
            entry_count += len(entries)
            for index, entry in enumerate(entries):
                removal: Removal | None = None
                matched_by = "path"
                present = False
                for part in entry.file_paths:
                    local = None if to_local is None else to_local(part)
                    if local is None:
                        continue
                    found = removals.get(normalize_path(Path(str(local))))
                    if found is not None:
                        removal = found
                        present = present or os.path.exists(str(local))
                if removal is None and not entry.file_paths and entry.rating_key in captured:
                    removal = removals.get(captured[entry.rating_key])
                    matched_by = "captured_item"
                if removal is None or present:
                    continue
                stale.append(
                    _Stale(
                        playlist=playlist,
                        entry=entry,
                        position=index + 1,
                        removal=removal,
                        matched_by=matched_by,
                        before_ids=tuple(
                            entries[position].playlist_item_id
                            for position in range(index - 1, max(-1, index - 9), -1)
                        ),
                        after_ids=tuple(
                            entries[position].playlist_item_id
                            for position in range(index + 1, min(len(entries), index + 9))
                        ),
                    )
                )
            if progress is not None:
                progress(number, len(playlists), f"Playlist {playlist.title}")
        # Each stale entry's target among the copies its removal kept, still Library files.
        candidates = sorted(
            {
                copy.path
                for item in stale
                for copy in group_retained.get((item.removal.run_id, item.removal.group_id), [])
            },
            key=str.casefold,
        )
        current = self._current_files(candidates) if candidates else {}
        for item in stale:
            retained = [
                copy
                for copy in group_retained.get((item.removal.run_id, item.removal.group_id), [])
                if normalize_path(Path(copy.path)) in current and os.path.exists(copy.path)
            ]
            item.retained = [copy.document() for copy in retained]
            successor = item.removal.kept_path
            if successor and normalize_path(Path(successor)) not in current:
                successor = None
            choice = choose_playlist_target(
                policy,
                successor=successor,
                retained=retained,
                removed_class=origins.format_class(item.removal.path),
            )
            item.target, item.target_reason = choice.path, choice.reason
            if item.target is None:
                item.action = "no_retained_copy"
        targets = sorted({item.target for item in stale if item.target}, key=str.casefold)
        target_keys = self._rating_keys(
            client, mapper, str(settings.plex_library_key or ""), targets
        )
        blocked = (
            PlaylistSettlements(self._service).blocked(
                client.status().machine_identifier, client.server_url
            )
            if stale
            else set()
        )
        # Plan per playlist in order: never a second copy of the target.
        for key, entries in entries_by_playlist.items():
            present_keys = {entry.rating_key for entry in entries}
            for item in sorted(
                (item for item in stale if item.playlist.rating_key == key),
                key=lambda value: value.position,
            ):
                if key in blocked:
                    item.action = "unconfirmed_add"
                    continue
                if item.action == "no_retained_copy":
                    continue
                item.target_key = target_keys.get(normalize_path(Path(cast(str, item.target))))
                if item.target_key is None:
                    item.action = "target_not_in_plex"
                elif item.target_key in present_keys:
                    item.action = "remove_stale"
                else:
                    item.action = "replace"
                    present_keys.add(item.target_key)
        actionable = [item for item in stale if item.action in ACTIONS]
        bound = actionable[:MAX_REPAIR_EDITS]
        authority = {
            "operation": "plex.playlists.duplicate_removals.repair",
            "policy": policy,
            "items": [item.authority() for item in bound],
        }
        by_action = Counter(item.action for item in stale)
        return {
            "policy": policy,
            "policy_label": PLAYLIST_TARGET_LABELS[policy],
            "stale": stale,
            "bound": bound,
            "confirmation_id": plan_digest(authority) if bound else None,
            "counts": {
                "playlists": len(playlists),
                "entries": entry_count,
                "removals_not_restored": len(removals),
                "stale_entries": len(stale),
                **{action: int(by_action.get(action, 0)) for action in ACTION_MESSAGES},
                "actionable": len(actionable),
                "bound": len(bound),
            },
            "open_duplicate_carries": self._open_carries(removals),
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }

    def _open_carries(self, removals: Mapping[str, Removal]) -> int:
        """Open playlist carries of removed copies (waiting or failed): plex.playlists.carry.*"""

        store = self._service._plex_playlists()._store()
        return sum(
            1
            for carry in store.open_carries()
            if normalize_path(Path(carry.source_path)) in removals
        )

    @staticmethod
    def _rating_keys(
        client: PlexClient, mapper: Any, library_key: str, paths: Sequence[str]
    ) -> dict[str, str]:
        """Each target's Plex item (exact path; no catalog fallback), by normalized path."""

        wanted: dict[str, str] = {}
        for path in paths:
            try:
                wanted[mapper.to_plex(path)] = normalize_path(Path(path))
            except (PlexIntegrationError, ValueError):
                continue
        if not wanted or not library_key:
            return {}
        try:
            tracks = client.list_tracks_for_paths(
                library_key,
                path_titles=dict.fromkeys(wanted),
                allow_catalog_fallback=False,
            )
        except PlexIntegrationError:
            return {}
        by_match = {plex_path_match_key(path): key for path, key in wanted.items()}
        found: dict[str, str] = {}
        for track in tracks:
            for path in track.file_paths or (track.file_path,):
                key = by_match.get(plex_path_match_key(path))
                if key is not None:
                    found.setdefault(key, track.rating_key)
        return found

    def _document(self, plan: Mapping[str, Any], *, items: Sequence[_Stale]) -> dict[str, Any]:
        return {
            "read_only": True,
            "policy": plan["policy"],
            "policy_label": plan["policy_label"],
            "counts": plan["counts"],
            "items": [item.document() for item in items],
            "actions": dict(ACTION_MESSAGES),
            "open_duplicate_carries": plan["open_duplicate_carries"],
            "local_playlists": (
                "The tool manages no local playlist files (it only exports M3U8 reports); only "
                "Plex playlists are audited."
            ),
            "elapsed_seconds": plan["elapsed_seconds"],
        }

    def audit(
        self,
        *,
        playlist_keys: Sequence[str] | None = None,
        limit: int = 500,
        offset: int = 0,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """The stale entries past removals left and what a repair would do (read-only)."""

        if isinstance(limit, bool) or not 1 <= int(limit) <= MAX_LISTED:
            raise ValueError(f"limit is 1-{MAX_LISTED:,}.")
        if isinstance(offset, bool) or int(offset) < 0:
            raise ValueError("offset is 0 or more.")
        plan = self._plan(playlist_keys=playlist_keys, is_cancelled=is_cancelled, progress=progress)
        if plan.get("cancelled"):
            return {"cancelled": True, "read_only": True, "items": []}
        stale = cast(list[_Stale], plan["stale"])
        listed = stale[int(offset) : int(offset) + int(limit)]
        document = self._document(plan, items=listed)
        document.update(
            count=len(listed),
            offset=int(offset),
            limit=int(limit),
            truncated=int(offset) + int(limit) < len(stale),
            next_step=("Preview the playlist repair, then confirm it." if plan["bound"] else None),
        )
        if plan["open_duplicate_carries"]:
            document["attention"] = (
                f"Playlist transfers for removed copies still open: "
                f"{plan['open_duplicate_carries']}. "
                "Preview and confirm the remaining transfers to retry them."
            )
        return document

    def preview(
        self,
        *,
        playlist_keys: Sequence[str] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Bind every planned change into a confirmation id; each change is listed."""

        plan = self._plan(playlist_keys=playlist_keys, is_cancelled=is_cancelled, progress=progress)
        if plan.get("cancelled"):
            return {"cancelled": True, "read_only": True}
        bound = cast(list[_Stale], plan["bound"])
        document = self._document(plan, items=bound)
        not_changed = [
            item.document()
            for item in cast(list[_Stale], plan["stale"])
            if item.action not in ACTIONS
        ]
        document.update(
            confirmation_id=plan["confirmation_id"],
            preview_id=plan["confirmation_id"],
            change_count=len(bound),
            truncated=int(plan["counts"]["actionable"]) > len(bound),
            not_changed=not_changed[:MAX_LISTED],
            effects=(
                "Per change: replace adds the retained copy's Plex item to the playlist, moves it "
                "right after the stale entry and removes the stale entry (the position is kept); "
                "remove_stale removes the stale entry of a playlist that already holds the "
                "retained copy. Never a second copy of an item; smart playlists and media files "
                "are not changed; every edit is journaled. " + UNDO_NOTE
            ),
            next_step=("Confirm the repair preview for the same playlists." if bound else None),
        )
        return document

    # -- the repair ----------------------------------------------------------------------------

    def execute(
        self,
        *,
        confirmation_id: str,
        playlist_keys: Sequence[str] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Re-plan (any change refuses), then edit each playlist, journaled; see the module."""

        started = time.monotonic()
        plan = self._plan(playlist_keys=playlist_keys, is_cancelled=is_cancelled, progress=None)
        if plan.get("cancelled"):
            return {"cancelled": True, "status": "cancelled"}
        if not plan["bound"]:
            raise ValueError("Nothing to repair; no playlist entry points to a removed copy now.")
        if plan["confirmation_id"] != confirmation_id:
            raise ValueError(
                "The playlists, the stale entries or the playlist target changed since the "
                "preview; nothing was changed. Preview again."
            )
        _settings, client, _mapper = self._service._configured_plex(validate_connection=True)
        machine_identifier = client.status().machine_identifier
        run_id = uuid4().hex
        journal = self._journal()
        bound = cast(list[_Stale], plan["bound"])
        by_playlist: dict[str, list[_Stale]] = {}
        for item in bound:
            by_playlist.setdefault(item.playlist.rating_key, []).append(item)
        results: list[dict[str, Any]] = []
        tally = Counter[str]()
        stopped: str | None = None
        done = 0
        with _APPLY_LOCK:
            for key, items in by_playlist.items():
                if _cancelled(is_cancelled):
                    stopped = "cancelled"
                    break
                try:
                    require_free(self._service.session_factory, client, key)
                    current = client.list_playlist_items(key)
                except (PlexIntegrationError, ValueError) as exc:
                    for item in items:
                        tally["failed"] += 1
                        results.append(
                            {
                                **item.document(),
                                "result": "playlist_unreadable"
                                if isinstance(exc, PlexIntegrationError)
                                else "held",
                                "message": str(exc),
                            }
                        )
                    continue
                for item in sorted(items, key=lambda value: value.position):
                    current, result = self._edit(
                        client,
                        journal,
                        run_id,
                        item,
                        current,
                        machine_identifier=machine_identifier,
                    )
                    tally[result["result"]] += 1
                    results.append(result)
                    done += 1
                    if result["result"] == "failed":
                        break
                    if progress is not None:
                        progress(done, len(bound), f"Playlist {item.playlist.title}")
        edited = int(tally.get("replaced", 0)) + int(tally.get("removed_stale", 0))
        return {
            "status": (
                "cancelled"
                if stopped
                else "failed"
                if not edited and tally.get("failed")
                else "partial"
                if tally.get("failed") or tally.get("changed")
                else "completed"
            ),
            "stop_reason": stopped,
            "run_id": run_id,
            "operation_id": run_id,
            "confirmation_id": confirmation_id,
            "policy": plan["policy"],
            "counts": dict(tally),
            "edited_count": edited,
            "items": results,
            "undo": {
                "available": edited > 0 or any(row.get("new_playlist_item_id") for row in results),
                "operation": UNDO_OPERATION,
                "operation_id": run_id,
                "note": UNDO_NOTE,
            },
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }

    def _edit(
        self,
        client: PlexClient,
        journal: RepairJournal,
        run_id: str,
        item: _Stale,
        current: tuple[PlexPlaylistItem, ...],
        *,
        machine_identifier: str,
    ) -> tuple[tuple[PlexPlaylistItem, ...], dict[str, Any]]:
        key = item.playlist.rating_key
        document = item.document()
        order = [entry.playlist_item_id for entry in current]
        stale = next(
            (entry for entry in current if entry.playlist_item_id == item.entry.playlist_item_id),
            None,
        )
        if stale is None or stale.rating_key != item.entry.rating_key:
            return current, {**document, "result": "changed", "message": "The entry changed."}
        if item.action == "replace" and any(
            entry.rating_key == item.target_key for entry in current
        ):
            return current, {
                **document,
                "result": "changed",
                "message": "The playlist holds the retained copy now; preview again.",
            }
        index = order.index(stale.playlist_item_id)
        edit_id = uuid4().hex
        backup_id = None
        if len(current) > 1000:
            backup_id = PlaylistSettlements(self._service).repair_backup(
                edit_id, key, item.playlist.title, machine_identifier, list(identities(current))
            )
        journal.append(
            NewJournalEvent(
                entry_id=edit_id,
                event_type="STARTED",
                run_id=run_id,
                scope=key,
                message=(
                    f'Entry {index + 1} of "{item.playlist.title}" points to the removed copy '
                    f"{Path(item.removal.path).name}; {item.action}."
                ),
                details={
                    **document,
                    "position": index + 1,
                    "machine": machine_identifier,
                    "entry_receipts": True,
                    "adding": item.action == "replace",
                    "before": identities(current) if len(current) <= 1000 else None,
                    "before_digest": plan_digest(identities(current)),
                    "backup_id": backup_id,
                    "before_item_ids": order[max(0, index - 8) : index][::-1],
                    "after_item_ids": order[index + 1 : index + 9],
                },
            )
        )
        run = self._service._run_plex_mutation
        new_entry: int | None = None

        def received(rows: Items) -> None:
            nonlocal new_entry
            # EDITED makes this append undoable even if the very next move is interrupted.
            added = rows[-1]
            journal.append(
                NewJournalEvent(
                    edit_id,
                    "EDITED",
                    run_id,
                    key,
                    PLAYLIST_ENTRY_ADDED.text,
                    {
                        "new_playlist_item_id": added.playlist_item_id,
                        "new_rating_key": added.rating_key,
                        "position": index + 1,
                        "result": "added",
                    },
                )
            )
            new_entry = added.playlist_item_id

        try:
            reviewed = (item.entry.playlist_item_id, item.entry.rating_key)
            recorded = RecordedEntries([reviewed])
            if item.action == "replace":
                current = append_verified(
                    client,
                    key,
                    machine_identifier,
                    identities(current),
                    (cast(str, item.target_key),),
                    received,
                    run=run,
                )
                if new_entry is None:
                    raise PlexIntegrationError(PLAYLIST_ADD_UNCONFIRMED.text)
                recorded = RecordedEntries([reviewed, (new_entry, cast(str, item.target_key))])
                recorded.move(client, key, new_entry, stale.playlist_item_id, run)
            recorded.remove(client, key, stale.playlist_item_id, run)
            current = client.list_playlist_items(key)
            after = [entry.playlist_item_id for entry in current]
            position = after.index(new_entry) + 1 if new_entry in after else None
            verified = stale.playlist_item_id not in after and (
                item.action != "replace" or position == index + 1
            )
            if not verified:
                raise PlexIntegrationError(PLAYLIST_ADD_UNCONFIRMED.text)
        except (PlexIntegrationError, ValueError) as exc:
            message = str(exc) or type(exc).__name__
            if item.action == "replace":
                # Leave the Add intent open if the reply or its read-back was lost.
                return current, {
                    **document,
                    "result": "failed",
                    "edit_id": edit_id,
                    "message": PLAYLIST_ADD_UNCONFIRMED.text if new_entry is None else message,
                    "new_playlist_item_id": new_entry,
                }
            journal.append(
                NewJournalEvent(
                    entry_id=edit_id,
                    event_type="FAILED",
                    run_id=run_id,
                    scope=key,
                    message=f"Plex refused the playlist change: {message}",
                    details={"error": message, "new_playlist_item_id": new_entry},
                )
            )
            with contextlib.suppress(PlexIntegrationError):
                current = client.list_playlist_items(key)
            return current, {**document, "result": "failed", "edit_id": edit_id, "message": message}
        result = "replaced" if item.action == "replace" else "removed_stale"
        if item.action != "replace":
            journal.append(
                NewJournalEvent(
                    edit_id,
                    "EDITED",
                    run_id,
                    key,
                    f'"{item.playlist.title}": the stale entry was removed.',
                    {
                        "result": result,
                        "new_playlist_item_id": None,
                        "new_rating_key": None,
                        "position": position,
                        "verified": verified,
                    },
                )
            )
        return current, {
            **document,
            "result": result,
            "edit_id": edit_id,
            "new_playlist_item_id": new_entry,
            "new_position": position,
            "verified": verified,
        }

    # -- the undo ------------------------------------------------------------------------------

    def undo(self, operation_id: str) -> dict[str, Any]:
        """Undo one repair run's edits (newest first); see the module."""

        validate_hex_id(operation_id, "operation_id")
        journal = self._journal()
        entries = [
            entry
            for entry in journal.run_entries(operation_id)
            if entry.state in {"STARTED", "EDITED", "UNDO_FAILED"}
        ]
        if not entries and not journal.run_entries(operation_id):
            raise ValueError("No playlist repair run has this operation_id.")
        _settings, client, _mapper = self._service._configured_plex(validate_connection=True)
        machine_identifier = client.status().machine_identifier
        results: list[dict[str, Any]] = []
        tally = Counter[str]()
        with _APPLY_LOCK:
            blocked: set[str] = set()
            for entry in sorted(entries, key=lambda value: value.sequence, reverse=True):
                if entry.scope in blocked:
                    continue
                result = self._undo_one(client, journal, entry, machine_identifier)
                if result["result"] == "undo_failed":
                    blocked.add(entry.scope)
                tally[result["result"]] += 1
                results.append(result)
        return {
            "status": "failed"
            if tally.get("undo_failed") and not tally.get("undone")
            else (
                "partial"
                if tally.get("undo_failed")
                else "completed"
                if results
                else "nothing_to_undo"
            ),
            "operation_id": operation_id,
            "counts": dict(tally),
            "items": results,
        }

    def _undo_one(
        self,
        client: PlexClient,
        journal: RepairJournal,
        entry: JournalEntry,
        machine_identifier: str,
    ) -> dict[str, Any]:
        key = entry.scope
        started = entry.started
        new_entry = entry.outcome.get("new_playlist_item_id")
        stale_key = started.get("stale_rating_key")
        run = self._service._run_plex_mutation
        held = playlist_hold(self._service.session_factory, client, [key])
        if held is not None:
            # Nothing is noted, so this Undo can be made again later.
            return {
                "edit_id": entry.entry_id,
                "playlist_key": key,
                "result": "undo_failed",
                "message": f"{held.reason} {held.help}",
            }
        problem = PLAYLIST_ADD_UNCONFIRMED.text

        def failure(reason: str) -> dict[str, Any]:
            return {
                "edit_id": entry.entry_id,
                "playlist_key": key,
                "result": "undo_failed",
                "message": reason,
            }

        if paused_repair(entry) or started.get("machine") != machine_identifier:
            return failure(problem)

        removed_new = False
        restored = False
        stale_gone = False
        stale_id = started["playlist_item_id"]
        restored_id = entry.outcome.get("restored_id")
        pending = False

        def checkpoint(adding: bool, returned: int | None, error: str = problem) -> None:
            # This journal permits repeated UNDO_FAILED checkpoints until Undo is verified.
            journal.append(
                NewJournalEvent(
                    entry.entry_id,
                    "UNDO_FAILED",
                    entry.run_id,
                    key,
                    error,
                    {"adding": adding, "new_playlist_item_id": new_entry, "restored_id": returned},
                )
            )

        def received(rows: Items) -> None:
            nonlocal restored_id, pending
            restored_id = rows[-1].playlist_item_id
            checkpoint(False, restored_id)
            pending = False

        try:
            current = client.list_playlist_items(key)
            ids = dict(identities(current))
            RecordedEntries(identities(current))
            if new_entry in ids and ids[new_entry] != started.get("target_rating_key"):
                return failure(problem)
            if stale_id in ids and ids[stale_id] != stale_key:
                return failure(problem)
            if not isinstance(stale_key, str) or not stale_key:
                return failure(problem)
            if stale_id not in ids:
                if restored_id is not None:
                    if ids.get(restored_id) != stale_key:
                        return failure(problem)
                elif any(
                    row.rating_key == stale_key
                    for row in client.list_tracks_by_rating_keys([stale_key])
                ):
                    checkpoint(True, None)
                    pending = True
                    current = append_verified(
                        client,
                        key,
                        machine_identifier,
                        identities(current),
                        (stale_key,),
                        received,
                        run=run,
                    )
                else:
                    stale_gone = True
                if restored_id is not None:
                    anchor = next(
                        (value for value in started["before_item_ids"] if value in ids), None
                    )
                    if anchor is not None or started["position"] == 1:
                        targets = [(restored_id, stale_key)]
                        if anchor is not None:
                            targets.append((anchor, ids[anchor]))
                        RecordedEntries(targets).move(client, key, restored_id, anchor, run)
                    restored = True
            if isinstance(new_entry, int) and new_entry in ids:
                RecordedEntries([(new_entry, ids[new_entry])]).remove(client, key, new_entry, run)
                removed_new = True
            live = dict(identities(client.list_playlist_items(key)))
            if new_entry in live or (
                not stale_gone and live.get(restored_id or stale_id) != stale_key
            ):
                raise PlexIntegrationError(problem)
        except (PlexIntegrationError, ValueError) as exc:
            message = problem if pending else str(exc) or type(exc).__name__
            checkpoint(pending, restored_id, message)
            return failure(message)
        journal.append(
            NewJournalEvent(
                entry_id=entry.entry_id,
                event_type="UNDONE",
                run_id=entry.run_id,
                scope=key,
                message=(
                    "The added entry was removed"
                    + ("; the stale item is back at its place." if restored else ".")
                    + (" Plex no longer has the stale item." if stale_gone else "")
                ),
                details={
                    "removed_new_entry": removed_new,
                    "restored_stale_entry": restored,
                    "stale_item_gone": stale_gone,
                },
            )
        )
        return {
            "edit_id": entry.entry_id,
            "playlist_key": key,
            "playlist_title": started.get("playlist_title"),
            "result": "undone",
            "removed_new_entry": removed_new,
            "restored_stale_entry": restored,
            "stale_item_gone": stale_gone,
        }

    # -- the journal ---------------------------------------------------------------------------

    def journal(
        self, *, run_id: str | None = None, states: Sequence[str] | None = None, limit: int = 200
    ) -> dict[str, Any]:
        """The repair runs and their edits (read-only)."""

        if run_id is not None:
            validate_hex_id(run_id, "run_id")
        store = self._journal()
        entries = store.list_recent(limit=int(limit), run_id=run_id, states=states)
        return {
            "read_only": True,
            "runs": store.runs(limit=50) if run_id is None else [],
            "entries": [entry.document() for entry in entries],
            "count": len(entries),
            "run_id": run_id,
            "states": None if states is None else list(states),
            "undo": {"operation": UNDO_OPERATION, "note": UNDO_NOTE},
        }


__all__ = [
    "ACTIONS",
    "ACTION_MESSAGES",
    "AUDIT_OPERATION",
    "EXECUTE_OPERATION",
    "JOURNAL_OPERATION",
    "PREVIEW_OPERATION",
    "UNDO_OPERATION",
    "DuplicatePlaylistRepair",
    "Removal",
]
