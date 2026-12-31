"""JRiver static playlist entries that still point to removed duplicate copies (0.8.64, phase 2).

Plex's past-removal repair (``automation/playlist_repair_operations``) has a JRiver twin here.
A JRiver static playlist holds library entries by key, so a removed copy's old entry keeps its
places until they are given to a kept copy. The follow-up after a removal does that for its own
copies; this repair finds the places that past removals left behind (a removal made while JRiver
was off, closed or not yet verified for playlist edits) and gives them to the kept copies:

* ``media_servers.jriver.playlists.repair.preview`` (read-only; by default only the removals
  since the last finished repair, ``all_removals`` every past one): every static playlist is read
  in order (``Playlist/Files`` ``Action=Serialize``); a removed copy (the
  ``duplicate_recovery_events`` journal: a duplicates run's removal, not restored since) whose
  file is gone from its path and whose old JRiver entry sits in a playlist is *stale*. Its target
  is the retained copy ``duplicate_copies_playlist_target`` chooses, still a current Library file
  and in JRiver. Actions: ``replace`` (the kept copy takes the place, at the same position),
  ``remove_stale`` (the playlist already holds the kept copy: no second copy, the place goes),
  ``target_not_in_jriver`` / ``no_retained_copy`` (reported, nothing changes). **Smartlists are
  rules: they are listed and never read or edited.** Every planned playlist (its ID, the digest
  of its ordered keys and its changes) is bound into one confirmation id.
* ``.repair.execute`` re-plans (any change refuses: a playlist changed in JRiver since the
  preview is refused, as Plex's repair refuses a changed playlist), then journals the lines in
  the shared follow-up journal (``media_server_follow_up_events``, kind ``playlist_repair``) and
  sends them: per playlist, read it again and refuse it when its digest changed, store its full
  ordered key list (``media_server_playlist_snapshots``, read back), rebuild it with
  ``Playlist/Clear`` + ``Playlist/AddFiles`` in order and read it back. A long repair stops
  between playlists; Continue picks up at the first unfinished one.
* ``.repair.undo`` (the repair's ``operation_id``) rebuilds each playlist exactly from its
  journaled order with Clear + AddFiles and reads it back, unless the playlist changed in JRiver
  since; ``media_servers.jriver.playlists.journal`` lists the repairs and their playlists.

**Playlist edits wait until the JRiver build is verified on a real install**
(``VERIFIED_PLAYLIST_EDIT_BUILDS`` is empty): until then the preview lists what it would do and
gives no confirmation, and the execute refuses. Media files are never touched.
"""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

from beatneat.application.audio_origins import AudioOrigins
from beatneat.application.batch_planning import plan_digest
from beatneat.application.jriver_follow_up import (
    CONFIRMATION_MINUTES,
    SERVER,
    JRiverFollowUp,
    separator_for,
)
from beatneat.application.jriver_playlists import (
    MAX_CHANGES_PER_PLAYLIST,
    SMARTLIST_NOTE,
    keys_digest,
    plan_changes,
)
from beatneat.application.media_server_follow_up_recovery import (
    RESUMABLE,
    UNDOABLE_HEADS,
    line_backups,
    line_states,
)
from beatneat.application.media_server_settings import NetworkPathMapping, map_network_path
from beatneat.db.plex_repair_journal import JournalEntry, validate_hex_id
from beatneat.db.repositories import normalize_path
from beatneat.domain.duplicate_playlist_target import (
    PLAYLIST_TARGET_LABELS,
    RetainedCopy,
    choose_playlist_target,
)
from beatneat.providers.media_server_jriver import JRiverClient, JRiverError, JRiverPlaylist

PREVIEW_OPERATION: Final = "media_servers.jriver.playlists.repair.preview"
EXECUTE_OPERATION: Final = "media_servers.jriver.playlists.repair.execute"
UNDO_OPERATION: Final = "media_servers.jriver.playlists.repair.undo"
JOURNAL_OPERATION: Final = "media_servers.jriver.playlists.journal"
KIND: Final = "playlist_repair"
MAX_LISTED: Final = 5_000
_CONTINUES: Final = frozenset({"PREVIEWED", *RESUMABLE})
_UNDOING: Final = frozenset({"UNDONE", "UNDO_STARTED", "ENTRY_UNDONE", "ENTRY_UNDO_SKIPPED"})
# A repair journals its playlists in follow-ups of at most this many, so each exact preview
# stays inside one journal event.
PLAYLISTS_PER_FOLLOW_UP: Final = 10
_LINE_BUDGET: Final = 48_000
ACTION_MESSAGES: Final[Mapping[str, str]] = {
    "replace": "The kept copy takes the removed copy's place, at the same position.",
    "remove_stale": "The playlist already holds the kept copy, so the removed copy's place goes "
    "(no playlist gets a second copy).",
    "target_not_in_jriver": "The kept copy has no JRiver entry yet (JRiver: Check, or import its "
    "folder); nothing changes.",
    "no_retained_copy": "No copy the removal kept is a current Library file any more; nothing "
    "changes.",
    "too_many_changes": "The playlist needs more changes than one repair takes; nothing changes.",
}
UNDO_NOTE: Final = (
    "Undo rebuilds each repaired playlist exactly from the order journaled just before the "
    "change (Clear, then AddFiles in that order) and reads it back. A playlist changed in JRiver "
    "since is left alone and reported."
)
SINCE_NOTE: Final = (
    "Only the removals since the last repair are checked. Check all past removals to look at "
    "older ones again (a kept copy JRiver lacked then, or a playlist refused then)."
)
VERIFY_NOTE: Final = (
    "Playlist edits wait until this JRiver build is verified on a real install. The preview "
    "shows what the repair would do; it can't be started yet."
)

type Removals = Callable[[], Mapping[str, Any]]
type CurrentFiles = Callable[[Sequence[str]], Mapping[str, Any]]


def _cancelled(is_cancelled: Callable[[], bool] | None) -> bool:
    return is_cancelled is not None and bool(is_cancelled())


@dataclass(slots=True)
class _Stale:
    playlist: JRiverPlaylist
    position: int
    old_key: int
    removal: Any
    target: str | None = None
    target_reason: str | None = None
    target_key: int | None = None
    action: str = "replace"

    def document(self) -> dict[str, Any]:
        return {
            "playlist_id": self.playlist.playlist_id,
            "playlist_name": self.playlist.name,
            "position": self.position + 1,
            "stale_key": self.old_key,
            "removed_path": self.removal.path,
            "removal_operation_id": self.removal.operation_id,
            "target_path": self.target,
            "target_reason": self.target_reason,
            "target_key": self.target_key,
            "action": self.action,
            "message": ACTION_MESSAGES[self.action],
        }


def _mapping_for(local: str, mappings: Sequence[NetworkPathMapping]) -> NetworkPathMapping | None:
    for mapping in sorted(mappings, key=lambda item: len(item.local_root), reverse=True):
        if map_network_path(local, (mapping,)) is not None:
            return mapping
    return None


def _same_name(left: str, right: str, separator: str) -> bool:
    return left.casefold() == right.casefold() if separator == "\\" else left == right


class JRiverPlaylistRepair:
    """The past-removal JRiver playlist repair, its undo and its journal (see the module)."""

    def __init__(
        self,
        follow_up: JRiverFollowUp,
        *,
        removals: Removals,
        current_files: CurrentFiles,
        group_retained: Callable[[Mapping[str, Any]], Mapping[tuple[str, str], list[Any]]],
        policy: Callable[[], str],
        file_exists: Callable[[str], bool] = os.path.exists,
        origins: AudioOrigins | None = None,
    ) -> None:
        self.follow_up = follow_up
        self._removals = removals
        self._current_files = current_files
        self._group_retained = group_retained
        self._origins = origins or AudioOrigins(None)
        self._policy = policy
        self._file_exists = file_exists

    # -- the plan ----------------------------------------------------------------------------
    def last_repaired_through(self, scope: str) -> int | None:
        """The newest removal-journal position a finished repair (every one of its follow-ups
        completed with nothing refused or failed, none undone) looked at; ``None`` before the
        first repair. 0.8.64 (T1018): a repair of chosen playlists records no position, so the
        playlists it didn't look at stay in the next default preview."""

        repairs: dict[str, list[JournalEntry]] = {}
        for entry in self.follow_up.journal.entries_of_kind(KIND, scope=scope, limit=1_000):
            repairs.setdefault(str(entry.started.get("repair_id") or ""), []).append(entry)
        found: int | None = None
        for entries in repairs.values():
            through = entries[0].started.get("removals_through")
            if type(through) is not int or not all(self._all_applied(entry) for entry in entries):
                continue
            found = through if found is None else max(found, through)
        return found

    def _all_applied(self, entry: JournalEntry) -> bool:
        """Whether a repair follow-up completed with every playlist line applied."""

        if entry.state != "COMPLETED":
            return False
        completed = [
            event
            for event in self.follow_up.journal.events(entry.entry_id)
            if event.event_type == "COMPLETED"
        ]
        counts = completed[-1].details if completed else {}
        # 0.9.9: a repair that was cancelled didn't look after every place either.
        return not (counts.get("cancelled") or counts.get("refused") or counts.get("failed"))

    def _plan(
        self,
        *,
        playlist_ids: Sequence[int] | None,
        is_cancelled: Callable[[], bool] | None,
        progress: Callable[[int, int, str], None] | None,
        all_removals: bool = False,
    ) -> dict[str, Any]:
        view = self.follow_up.view()
        client = self.follow_up.client(view)
        support = self.follow_up.support(client)
        # 0.8.64 (bus 0110): playlist IDs and keys are a library's own: the repair is bound to
        # the library it was previewed in (its confirmation, then each send and Undo).
        library = client.library_identity()
        policy = self._policy()
        wanted = None if playlist_ids is None else {int(value) for value in playlist_ids}
        listed = client.playlists()
        static = [
            playlist
            for playlist in listed
            if playlist.static and (wanted is None or playlist.playlist_id in wanted)
        ]
        smartlists = [playlist for playlist in listed if playlist.kind == "Smartlist"]
        # 0.9.9: a playlist that BeatNeat itself left short is for the change that did it, also when
        # JRiver had another address then.
        short = self.follow_up.unfinished_playlists(client, static, library)
        unfinished = [playlist.name for playlist in static if playlist.playlist_id in short]
        removals = self._removals()
        # By default only the removals since the last finished repair are checked (each removal
        # carries its journal position); all_removals looks at every past removal again.
        through = max((int(removal.sequence) for removal in removals.values()), default=0)
        since = None if all_removals else self.last_repaired_through(view.scope)
        by_folder: dict[tuple[str, str], dict[str, Any]] = {}
        not_mapped = 0
        for removal in removals.values():
            if since is not None and int(removal.sequence) <= since:
                continue
            mapping = _mapping_for(removal.path, view.connection.mappings)
            server = None if mapping is None else map_network_path(removal.path, (mapping,))
            if mapping is None or server is None:
                not_mapped += 1  # 0.9.9: JRiver's name for it is not known, so no place is found
                continue
            if self._file_exists(removal.path):
                continue
            separator = separator_for(mapping)
            folder = server.rsplit(separator, 1)[0]
            by_folder.setdefault((folder, separator), {})[server] = removal
        total = len(static) + len(by_folder)
        done = 0
        keys: dict[int, tuple[int, ...]] = {}
        unreadable: list[str] = []
        for playlist in static if by_folder else ():
            if _cancelled(is_cancelled):
                return {"cancelled": True}
            try:
                if playlist.playlist_id not in short:
                    keys[playlist.playlist_id] = client.playlist_keys(playlist.playlist_id)
            except JRiverError:
                unreadable.append(playlist.name)
            done += 1
            if progress is not None:
                progress(done, total, f"Playlist {playlist.name}")
        held = {key for found in keys.values() for key in found}
        old_key_of: dict[int, Any] = {}
        old_paths: dict[int, list[str]] = {}
        for (folder, separator), removed in by_folder.items():
            if _cancelled(is_cancelled):
                return {"cancelled": True}
            if held:
                for entry in client.folder_entries(folder, separator):
                    for server, removal in removed.items():
                        if entry.key in held and _same_name(entry.filename, server, separator):
                            old_key_of[entry.key] = removal
                            old_paths[entry.key] = [server, separator]
            done += 1
            if progress is not None:
                progress(done, total, f"Folder {folder}")
        by_playlist = {playlist.playlist_id: playlist for playlist in static}
        stale = [
            _Stale(by_playlist[playlist_id], position, key, old_key_of[key])
            for playlist_id, found in keys.items()
            for position, key in enumerate(found)
            if key in old_key_of
        ]
        targets = self._targets(client, view.connection.mappings, policy, removals, stale)
        lines: list[dict[str, Any]] = []
        too_many: list[str] = []
        for playlist_id, found in keys.items():
            items = [item for item in stale if item.playlist.playlist_id == playlist_id]
            if not items:
                continue
            for item in items:
                item.target, item.target_reason, item.target_key = targets[item.old_key]
                if item.target is None:
                    item.action = "no_retained_copy"
                elif item.target_key is None:
                    item.action = "target_not_in_jriver"
            changes = plan_changes(
                found, {item.old_key: item.target_key for item in items if item.target_key}
            )
            by_position = {change[0]: change for change in changes}
            for item in items:
                change = by_position.get(item.position)
                if change is not None:
                    item.action = "replace" if change[2] is not None else "remove_stale"
            if not changes:
                continue
            if len(changes) > MAX_CHANGES_PER_PLAYLIST:
                too_many.append(by_playlist[playlist_id].name)
                for item in items:
                    if item.action in {"replace", "remove_stale"}:
                        item.action = "too_many_changes"  # 0.9.9: no repair takes them
                continue
            lines.append(
                {
                    "action": "playlist",
                    "file": by_playlist[playlist_id].name,
                    "playlist_id": playlist_id,
                    "name": by_playlist[playlist_id].name,
                    "count": len(found),
                    "sha256": keys_digest(found),
                    "changes": [list(change) for change in changes],
                    "paths": {
                        str(change[1]): old_paths[change[1]]
                        for change in changes
                        if change[1] in old_paths
                    },
                }
            )
        authority = {
            "operation": "media_servers.jriver.playlists.repair",
            "scope": view.scope,
            "library": library,
            "policy": policy,
            "removals_since": since,
            "playlists": [
                [line["playlist_id"], line["sha256"], line["count"], line["changes"]]
                for line in lines
            ],
        }
        by_action = Counter(item.action for item in stale)
        return {
            "view": view,
            "library": library,
            "support": support,
            "policy": policy,
            "stale": stale,
            "lines": lines,
            "smartlists": smartlists,
            "unreadable": unreadable,
            "too_many": too_many,
            "unfinished": unfinished,
            "confirmation_id": plan_digest(authority)[:32] if lines else None,
            "since": since,
            "through": through,
            # T1018s: whether every place the plan found gets fixed by its lines (none reported:
            # no kept copy, a kept copy not in JRiver, an unreadable or unfinished playlist, too
            # many changes).
            "complete": not (unreadable or too_many or unfinished)
            and all(item.action in {"replace", "remove_stale"} for item in stale),
            "counts": {
                "playlists": len(static),
                "smartlists": len(smartlists),
                "entries": sum(len(found) for found in keys.values()),
                "removals_not_restored": len(removals),
                "removals_not_mapped": not_mapped,
                "stale_entries": len(stale),
                **{action: int(by_action.get(action, 0)) for action in ACTION_MESSAGES},
                "playlists_to_repair": len(lines),
            },
        }

    def _targets(
        self,
        client: JRiverClient,
        mappings: Sequence[NetworkPathMapping],
        policy: str,
        removals: Mapping[str, Any],
        stale: Sequence[_Stale],
    ) -> dict[int, tuple[str | None, str | None, int | None]]:
        """Each stale key's retained copy (``duplicate_copies_playlist_target``), its reason
        and its JRiver key (``None`` when JRiver has no entry for it)."""

        group_retained = self._group_retained(removals)
        candidates = sorted(
            {
                copy.path
                for item in stale
                for copy in group_retained.get((item.removal.run_id, item.removal.group_id), [])
            },
            key=str.casefold,
        )
        current = self._current_files(candidates) if candidates else {}
        found: dict[int, tuple[str | None, str | None, int | None]] = {}
        keys_by_path: dict[str, int | None] = {}
        for item in stale:
            if item.old_key in found:
                continue
            removal = item.removal
            retained: list[RetainedCopy] = [
                copy
                for copy in group_retained.get((removal.run_id, removal.group_id), [])
                if normalize_path(Path(copy.path)) in current and self._file_exists(copy.path)
            ]
            successor = removal.kept_path
            if successor and normalize_path(Path(successor)) not in current:
                successor = None
            choice = choose_playlist_target(
                policy,
                successor=successor,
                retained=retained,
                removed_class=self._origins.format_class(removal.path),
            )
            target_key: int | None = None
            if choice.path is not None:
                if choice.path not in keys_by_path:
                    mapping = _mapping_for(choice.path, mappings)
                    server = None if mapping is None else map_network_path(choice.path, (mapping,))
                    entry = (
                        None
                        if mapping is None or server is None
                        else client.entry_by_path(server, separator_for(mapping))
                    )
                    keys_by_path[choice.path] = None if entry is None else entry.key
                target_key = keys_by_path[choice.path]
            found[item.old_key] = (choice.path, choice.reason, target_key)
        return found

    # -- the preview ---------------------------------------------------------------------------
    def preview(
        self,
        *,
        playlist_ids: Sequence[int] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        all_removals: bool = False,
    ) -> dict[str, Any]:
        """Every planned change, bound into one confirmation id (read-only). By default only
        the removals since the last finished repair are checked; ``all_removals`` checks every
        past removal again."""

        plan = self._plan(
            playlist_ids=playlist_ids,
            is_cancelled=is_cancelled,
            progress=progress,
            all_removals=all_removals,
        )
        if plan.get("cancelled"):
            return {"cancelled": True, "read_only": True}
        support = plan["support"]
        verified = support.playlist_edits
        lines = plan["lines"]
        confirmation = plan["confirmation_id"] if verified else None
        stale = plan["stale"]
        changed = [item.document() for item in stale if item.action in {"replace", "remove_stale"}]
        status = (
            "nothing_to_repair" if not lines else "ready" if verified else "waits_for_verification"
        )
        return {
            "read_only": True,
            "status": status,
            "confirmation_id": confirmation,
            "preview_id": confirmation,
            "removals": "since_last_repair" if plan["since"] is not None else "all",
            "removals_note": None if plan["since"] is None else SINCE_NOTE,
            "policy": plan["policy"],
            "policy_label": PLAYLIST_TARGET_LABELS[plan["policy"]],
            "counts": plan["counts"],
            "items": changed[:MAX_LISTED],
            "not_changed": [
                item.document() for item in stale if item.action not in {"replace", "remove_stale"}
            ][:MAX_LISTED],
            "truncated": len(changed) > MAX_LISTED,
            "playlists": [
                {
                    "playlist_id": line["playlist_id"],
                    "name": line["name"],
                    "count": line["count"],
                    "changes": len(line["changes"]),
                }
                for line in lines
            ],
            "smartlists": [playlist.document() for playlist in plan["smartlists"]],
            "smartlist_note": SMARTLIST_NOTE if plan["smartlists"] else None,
            "unreadable_playlists": plan["unreadable"],
            "too_many_changes": plan["too_many"],
            "unfinished_playlists": plan["unfinished"],
            "version": support.document(),
            "edits_verified": verified,
            "actions": dict(ACTION_MESSAGES),
            "effects": (
                "Per playlist: it is read again and refused when it changed since this preview; "
                "its full order is journaled and read back; it is rebuilt with JRiver's Clear "
                "and AddFiles in the new order (each removed copy's place given to the kept copy "
                "at the same position, never a second copy) and read back. Smartlists are rules "
                "and are never edited; media files are not touched. " + UNDO_NOTE
            ),
            "attention": None if verified or not lines else VERIFY_NOTE,
            "next_step": (
                "Confirm the repair preview for the same playlists."
                if confirmation
                else VERIFY_NOTE
                if lines
                else None
            ),
            "undo": {"operation": UNDO_OPERATION, "note": UNDO_NOTE},
        }

    # -- the repair ----------------------------------------------------------------------------
    def execute(
        self,
        *,
        confirmation_id: str,
        playlist_ids: Sequence[int] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        continuing: bool = False,
        all_removals: bool = False,
    ) -> dict[str, Any]:
        """Re-plan (any change refuses), journal the lines and send them; a repair that
        stopped continues at its first unfinished playlist (see the module)."""

        validate_hex_id(confirmation_id, "confirmation_id")
        follow_up = self.follow_up
        with follow_up.locked(), follow_up.saving_state():
            view = follow_up.view()
            former = follow_up.former_repairs()
            confirmed = [
                entry
                for entry in follow_up.journal.confirmed_entries(confirmation_id)
                if entry.started.get("kind") == KIND
            ]
            existing = [
                entry
                for entry in confirmed
                if entry.scope == view.scope or entry.started.get("repair_id") in former
            ]
            if existing:
                repair_id = str(existing[0].started.get("repair_id") or "")
                if not any(entry.state in _CONTINUES for entry in existing):
                    undone = any(entry.state in _UNDOING for entry in existing)
                    return {
                        "status": "completed",
                        "operation_id": repair_id,
                        "message": "This repair was undone. Nothing was changed."
                        if undone
                        else "This repair was already sent.",
                        "undo": {"operation": UNDO_OPERATION, "operation_id": repair_id},
                    }
                sent = follow_up.send(
                    confirmation_id, is_cancelled=is_cancelled, progress=progress, continuing=True
                )
                self._queue_old_entries(repair_id, sent)
                return self._result(sent, repair_id, confirmation_id)
            if continuing:
                raise ValueError(
                    "That JRiver playlist repair is not in the journal."
                    if confirmed  # sent under another address of JRiver
                    else "Nothing was changed in JRiver yet. Check the playlists again."
                )
            plan = self._plan(
                playlist_ids=playlist_ids,
                is_cancelled=is_cancelled,
                progress=None,
                all_removals=all_removals,
            )
            if plan.get("cancelled"):
                return {"cancelled": True, "status": "cancelled"}
            if not plan["lines"]:
                raise ValueError(
                    "Nothing to repair; no JRiver playlist holds a removed copy's place now."
                )
            support = plan["support"]
            if not support.playlist_edits:
                raise ValueError(VERIFY_NOTE)
            if plan["confirmation_id"] != confirmation_id:
                raise ValueError(
                    "The playlists, the removed copies' places or the playlist target changed "
                    "since the preview; nothing was changed. Preview again."
                )
            repair_id = uuid4().hex
            expires = follow_up.now() + timedelta(minutes=CONFIRMATION_MINUTES)
            for chunk in _chunks(plan["lines"]):
                count = len(chunk)
                started = follow_up.journal.start(
                    view.scope,
                    f"JRiver: repair {count:,} {'playlist' if count == 1 else 'playlists'}.",
                    {
                        "server": SERVER,
                        "kind": KIND,
                        "repair_id": repair_id,
                        "receipts": [],
                        "changes": [],
                        # The removed copies these playlists hold: once every playlist that held
                        # one is repaired, its old entry goes back on the waiting list.
                        "removed_copies": _removed_copies(plan["stale"], chunk),
                        # The removal journal's position this repair looked at: the next
                        # preview checks only the removals after it (unless all_removals). A
                        # repair of chosen playlists looked at only those (T1018), and one that
                        # reported a place it couldn't fix (T1018s): none.
                        "removals_through": plan["through"]
                        if playlist_ids is None and plan["complete"]
                        else None,
                    },
                )
                follow_up.journal.append(
                    started.entry_id,
                    view.scope,
                    "PREVIEWED",
                    f"JRiver: give removed copies' places in {count:,} "
                    f"{'playlist' if count == 1 else 'playlists'} to the kept copies.",
                    {
                        "confirmation_id": confirmation_id,
                        "expires_at": expires.isoformat(),
                        "lines": [{**line, "n": number} for number, line in enumerate(chunk)],
                        "version": support.document(),
                        "kind": KIND,
                        "policy": plan["policy"],
                        "library": plan["library"],
                    },
                )
            sent = follow_up.send(
                confirmation_id, is_cancelled=is_cancelled, progress=progress, continuing=True
            )
            self._queue_old_entries(repair_id, sent)
        return self._result(sent, repair_id, confirmation_id)

    def _queue_old_entries(self, repair_id: str, sent: Mapping[str, Any]) -> None:
        """After a repair, each removed copy whose every playlist place was given to a kept
        copy goes back on the waiting list, so the same previewed, separately confirmed step
        can remove its old entry (only under JRiver: Old entries of removed copies = Remove;
        a Recycle Bin copy keeps its entry). Nothing is removed here."""

        # 0.9.9: "waiting": nothing was sent, perhaps because it is another library now.
        if sent.get("status") in {"paused", "waiting"}:
            return
        applied: set[int] = set()
        copies: dict[str, dict[str, Any]] = {}
        for entry in self._repair_entries(repair_id):
            events = self.follow_up.journal.events(entry.entry_id)
            preview = next(
                (event for event in reversed(events) if event.event_type == "PREVIEWED"), None
            )
            if preview is None:
                continue
            numbers = {
                event.details.get("n")
                for event in events
                if event.event_type == "ENTRY_APPLIED" and event.event_index > preview.event_index
            }
            for line in preview.details.get("lines") or ():
                if line.get("n") in numbers:
                    applied.add(int(line["playlist_id"]))
            for copy in entry.started.get("removed_copies") or ():
                record = copies.setdefault(str(copy["path"]), {**copy, "playlists": []})
                record["playlists"] = sorted({*record["playlists"], *copy["playlists"]})
        ready = [
            copy
            for copy in copies.values()
            if copy.get("destination") == "managed_recovery" and set(copy["playlists"]) <= applied
        ]
        if ready:
            self.follow_up.queue_removed_copies(ready)

    def _result(
        self, sent: Mapping[str, Any], repair_id: str, confirmation_id: str
    ) -> dict[str, Any]:
        follow_ups = list(sent.get("follow_ups") or ())
        applied = sum(int(item.get("applied") or 0) for item in follow_ups)
        return {
            **sent,
            "operation_id": repair_id,
            "repair_id": repair_id,
            "confirmation_id": confirmation_id,
            "repaired_count": applied,
            "counts": {
                "repaired": applied,
                "refused": sum(int(item.get("refused") or 0) for item in follow_ups),
                "failed": sum(int(item.get("failed") or 0) for item in follow_ups),
            },
            "undo": {
                # 0.9.9: also when JRiver stopped inside a playlist: Undo fills it again.
                "available": applied > 0
                or any(
                    line_backups(self.follow_up.journal.events(entry.entry_id))
                    for entry in self._repair_entries(repair_id)
                ),
                "operation": UNDO_OPERATION,
                "operation_id": repair_id,
                "note": UNDO_NOTE,
            },
        }

    # -- the undo ------------------------------------------------------------------------------
    def _repair_entries(self, repair_id: str) -> list[JournalEntry]:
        # 0.9.9: also a repair of JRiver's former address (``former_repairs``).
        scope = None if repair_id in self.follow_up.former_repairs() else self._scope()
        return [
            entry
            for entry in self.follow_up.journal.entries_of_kind(KIND, scope=scope)
            if entry.started.get("repair_id") == repair_id
        ]

    def _scope(self) -> str:
        return self.follow_up.view().scope

    def undo(self, operation_id: str) -> dict[str, Any]:
        """Rebuild each repaired playlist from its journaled order (newest first). 0.9.9: a
        playlist that the repair cleared and didn't fill is rebuilt too, and while one is still
        short the repair stays open (``stopped``, ``unfinished``). The playlists it never reached
        are taken off the plan, so nothing repairs them later."""

        validate_hex_id(operation_id, "operation_id")
        entries = self._repair_entries(operation_id)
        if not entries:
            raise ValueError("No JRiver playlist repair has this operation_id.")
        results = []
        with self.follow_up.saving_state():
            for entry in sorted(entries, key=lambda value: value.sequence, reverse=True):
                if entry.state not in UNDOABLE_HEADS:
                    continue
                results.append(self.follow_up.undo(entry.entry_id))
            if results:
                for entry in entries:
                    if entry.state == "PREVIEWED":
                        self.follow_up.journal.cancel_open(entry)
        unfinished = [item for result in results for item in result.get("unfinished") or ()]
        undone = sum(int(item.get("undone_count") or 0) for item in results)
        left_alone = [item for result in results for item in result.get("left_alone") or ()]
        statuses = {str(result.get("status")) for result in results}
        return {
            "status": (
                "already_undone"
                if not results and any(entry.state == "UNDONE" for entry in entries)
                else "nothing_to_undo"
                if not results
                else "stopped"
                if "stopped" in statuses
                else "partial"
                if left_alone
                else "undone"
            ),
            "operation_id": operation_id,
            "undone_count": undone,
            "left_alone": left_alone,
            **({"unfinished": unfinished} if unfinished else {}),
            "follow_up_ids": [str(result.get("follow_up_id")) for result in results],
        }

    # -- the journal -----------------------------------------------------------------------------
    def journal(self, *, operation_id: str | None = None, limit: int = 50) -> dict[str, Any]:
        """The repairs and their playlists (read-only). 0.9.9: a playlist's state is ``cut_off``
        when JRiver stopped inside its rebuild, ``short`` when the repair or its Undo left it
        without some of its songs, ``undo`` says that Undo puts it back, and a repair that can go on
        has ``continue``. ``former_address``: it began when JRiver had another address, and left a
        playlist short then or went on under this one."""

        if operation_id is not None:
            validate_hex_id(operation_id, "operation_id")
        if isinstance(limit, bool) or not 1 <= int(limit) <= 500:
            raise ValueError("limit is 1-500.")
        scope, former = self._scope(), self.follow_up.former_repairs()
        short = self.follow_up.short_lines()
        repairs: dict[str, dict[str, Any]] = {}
        for entry in self.follow_up.journal.entries_of_kind(
            KIND, scope=None if former else scope, limit=1_000
        ):
            repair_id = str(entry.started.get("repair_id") or "")
            if (operation_id is not None and repair_id != operation_id) or (
                entry.scope != scope and repair_id not in former
            ):
                continue
            events = self.follow_up.journal.events(entry.entry_id)
            playlists = []
            confirmation = None
            for event in events:
                if event.event_type == "PREVIEWED":
                    confirmation = event.details.get("confirmation_id")
                    playlists = [
                        {
                            "n": line.get("n"),
                            "playlist_id": line.get("playlist_id"),
                            "name": line.get("name"),
                            "changes": len(line.get("changes") or ()),
                        }
                        for line in event.details.get("lines") or ()
                    ]
            outcome, backups = line_states(events), line_backups(events)
            for item in playlists:
                state = outcome.get(item["n"], "waiting")
                item["state"] = "cut_off" if state == "ENTRY_BACKUP" else state
                item["short"] = item["n"] in short.get(entry.entry_id, ())
                item["undo"] = (
                    entry.state in UNDOABLE_HEADS
                    and item["n"] in backups
                    and state not in {"ENTRY_UNDONE", "ENTRY_UNDO_SKIPPED"}
                )
            record = repairs.setdefault(
                repair_id,
                {
                    "operation_id": repair_id,
                    "started_at": entry.started_at.isoformat(),
                    "follow_ups": [],
                    "playlists": [],
                    "continue": None,
                    "former_address": repair_id in former,
                },
            )
            if entry.state in RESUMABLE and confirmation is not None:
                record["continue"] = {
                    "operation": EXECUTE_OPERATION,
                    "confirmation_id": confirmation,
                }
            record["follow_ups"].append({"follow_up_id": entry.entry_id, "state": entry.state})
            record["playlists"].extend(playlists)
        listed = sorted(repairs.values(), key=lambda item: item["started_at"], reverse=True)
        return {
            "read_only": True,
            "repairs": listed[: int(limit)],
            "count": min(len(listed), int(limit)),
            "operation_id": operation_id,
            "undo": {"operation": UNDO_OPERATION, "note": UNDO_NOTE},
        }


def _chunks(lines: Sequence[Mapping[str, Any]]) -> list[list[dict[str, Any]]]:
    """Lines in follow-ups of at most :data:`PLAYLISTS_PER_FOLLOW_UP`, each within a budget so
    its preview fits one journal event."""

    import json

    chunks: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    size = 0
    for line in lines:
        weight = len(json.dumps(line))
        if current and (len(current) >= PLAYLISTS_PER_FOLLOW_UP or size + weight > _LINE_BUDGET):
            chunks.append(current)
            current, size = [], 0
        current.append(dict(line))
        size += weight
    if current:
        chunks.append(current)
    return chunks


def _removed_copies(
    stale: Sequence[_Stale], chunk: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """The removed copies whose places these lines give away, with their playlists."""

    playlists = {int(line["playlist_id"]) for line in chunk}
    found: dict[str, dict[str, Any]] = {}
    for item in stale:
        if item.playlist.playlist_id not in playlists or item.action not in {
            "replace",
            "remove_stale",
        }:
            continue
        removal = item.removal
        record = found.setdefault(
            removal.path,
            {
                "path": removal.path,
                "kept_path": removal.kept_path,
                "playlist_target": item.target,
                "destination": removal.destination,
                "operation_id": removal.operation_id,
                "playlists": [],
            },
        )
        if item.playlist.playlist_id not in record["playlists"]:
            record["playlists"].append(item.playlist.playlist_id)
    # A copy held by a playlist that keeps it (no target) stays out: its old entry still
    # holds a place there.
    for item in stale:
        if item.action not in {"replace", "remove_stale"}:
            found.pop(item.removal.path, None)
    return list(found.values())


__all__ = [
    "ACTION_MESSAGES",
    "EXECUTE_OPERATION",
    "JOURNAL_OPERATION",
    "KIND",
    "PREVIEW_OPERATION",
    "UNDO_NOTE",
    "UNDO_OPERATION",
    "VERIFY_NOTE",
    "JRiverPlaylistRepair",
]
