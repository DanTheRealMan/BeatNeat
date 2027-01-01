"""Repeat audits, explicit server verification, and precisely journaled playlist edits."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from sqlalchemy.exc import IntegrityError

from beatneat.application.batch_planning import plan_digest
from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    PlexPlaylist,
    PlexPlaylistItem,
)
from beatneat.application.plex_playlist_repeat_writer import (
    REPEAT_PAGE_SIZE,
    PlaylistOrder,
    RepeatStep,
)
from beatneat.application.plex_playlist_repeats import (
    OrderedOccurrence,
    exact_entry_id,
    exact_order,
    exact_rating_key,
    ordered_occurrences,
    repeat_groups,
)
from beatneat.automation.playlist_settlements import PlaylistSettlements, repeat_backup
from beatneat.automation.plex_playlist_hold import playlist_hold, require_free
from beatneat.automation.plex_playlist_operations import playlist_writer
from beatneat.db.plex_playlist_repeats import PlaylistRepeatRepository, RepeatAction
from beatneat.db.plex_repair_journal import JournalEntry, NewJournalEvent, validate_hex_id
from beatneat.db.writer_lease import WriterLease, WriterLeaseUnavailableError
from beatneat.ui.messages_tools_plex import (
    PLAYLIST_ADD_UNCONFIRMED,
    PLEX_REPEATS_INCOMPLETE,
    PLEX_REPEATS_STOPPED,
)

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService


UNVERIFIED = (
    "Repeat removal is unavailable until this Plex server passes the check that "
    "re-adding a repeat restores its original position."
)
WRITE_DISABLED = "Turn on Allow removing repeats from Plex playlists in Plex settings first."


@dataclass(frozen=True, slots=True)
class _Server:
    machine: str
    scope: str
    fingerprint: str


@dataclass(frozen=True, slots=True)
class _Removal:
    client: PlexClient
    server: _Server | None
    playlist: PlexPlaylist
    before: PlaylistOrder
    removed: tuple[int, ...]
    report: dict[str, Any]
    plan_id: str | None


@dataclass(frozen=True, slots=True)
class _Verification:
    client: PlexClient
    server: _Server
    tracks: tuple[str, str]
    track_details: tuple[OrderedOccurrence, OrderedOccurrence]
    entry_count: int
    title: str
    confirmation_id: str


def _server(client: PlexClient) -> _Server:
    status = client.status()
    if (
        not status.authenticated
        or status.machine_identifier in ("", "unknown")
        or status.version in ("", "unknown")
    ):
        raise ValueError("Plex did not identify the connected server and its version.")
    scope = plan_digest(("plex-repeat-server-v1", status.machine_identifier, client.server_url))
    return _Server(
        status.machine_identifier, scope, plan_digest((scope, status.version, "exact-re-add-v1"))
    )


def _snapshot(
    client: PlexClient, playlist_key: str
) -> tuple[PlexPlaylist, tuple[PlexPlaylistItem, ...]]:
    if not exact_rating_key(playlist_key):
        raise ValueError("Choose an existing static Plex music playlist by its exact rating key.")
    playlist = next(
        (row for row in client.list_static_audio_playlists() if row.rating_key == playlist_key),
        None,
    )
    if playlist is None or playlist.smart:
        raise ValueError("Choose an existing static Plex music playlist.")
    entries = client.list_playlist_items(playlist_key)
    if playlist.leaf_count is not None and playlist.leaf_count != len(entries):
        raise ValueError("Plex returned a different playlist item count. Read the playlist again.")
    return playlist, entries


def _require_same_playlist(client: PlexClient, key: str, title: str) -> PlaylistOrder:
    playlist, entries = _snapshot(client, key)
    if playlist.title != title:
        raise ValueError("The exact Plex playlist is no longer available under its original title.")
    return exact_order(entries)


def _require_tracks(client: PlexClient, rating_keys: tuple[str, ...]) -> None:
    tracks = client.list_tracks_by_rating_keys(rating_keys)
    if len(tracks) != len(rating_keys) or set(rating_keys) != {row.rating_key for row in tracks}:
        raise ValueError("Plex could not verify every track needed to restore the original order.")


def _nonce(confirmation_id: str) -> str:
    nonce, separator, digest = confirmation_id.partition(".")
    validate_hex_id(nonce, "A Plex repeat confirmation nonce")
    if not separator or len(digest) != 64:
        raise ValueError("Use the full confirmation ID from a current preview.")
    return nonce


def _confirmation(nonce: str, plan_id: str) -> str:
    return f"{nonce}.{plan_digest((nonce, plan_id))}"


def _saved_order(value: object) -> PlaylistOrder:
    if not isinstance(value, list):
        raise ValueError("The saved Plex playlist order is invalid.")
    order: list[tuple[int, str]] = []
    ids: set[int] = set()
    for row in value:
        if not isinstance(row, list) or len(row) != 2:
            raise ValueError("The saved Plex playlist order is invalid.")
        entry_id, key = row
        if not exact_entry_id(entry_id) or entry_id in ids or not exact_rating_key(key):
            raise ValueError("The saved Plex playlist order contains invalid entry identities.")
        ids.add(entry_id)
        order.append((entry_id, key))
    return tuple(order)


def _saved_step(details: dict[str, Any]) -> RepeatStep:
    kind = details.get("kind")
    index = details.get("index")
    key = details.get("rating_key")
    if (
        kind not in ("remove", "append", "move_tail")
        or type(index) is not int
        or not exact_rating_key(key)
    ):
        raise ValueError("The saved Plex repeat intent is invalid.")
    return RepeatStep(kind, _saved_order(details.get("before")), index, key)


def _compact_step(step: RepeatStep) -> dict[str, Any]:
    return {
        "kind": step.kind,
        "index": step.index,
        "rating_key": step.rating_key,
        "before_digest": plan_digest(step.before),
    }


def _undo_selection(removed: list[int], missing: dict[int, str]) -> str:
    """One bit per approved occurrence in the backup, saved once before restoration."""
    selected = bytearray((len(removed) + 7) // 8)
    for index, item in enumerate(removed):
        if item in missing:
            selected[index // 8] |= 1 << (index % 8)
    return selected.hex()


def _expand_receipt(repo: PlaylistRepeatRepository, entry: JournalEntry) -> JournalEntry:
    """Rebuild just the pending step, using only the saved order and confirmed Add IDs."""
    order, removed = repeat_backup(repo.journal, entry)
    started = {**entry.started, "before": [list(row) for row in order], "removed": removed}
    head = dict(entry.outcome)
    if "backup" in head:
        # The complete backup committed but no removal intent followed.
        return replace(entry, started=started, state="STARTED")
    undo = entry.state in {"UNDO_STARTED", "UNDO_STEP"}
    count = head.get("removed_count")
    if type(count) is not int or not 0 <= count <= len(removed):
        raise ValueError(PLEX_REPEATS_INCOMPLETE.text)
    gone = set(removed[:count])
    if undo:
        events = repo.journal.events(entry.entry_id)
        start = next((e.details for e in events if e.event_type == "UNDO_STARTED"), None)
        if start is None or start.get("base_digest") != head.get("base_digest"):
            raise ValueError(PLEX_REPEATS_INCOMPLETE.text)
        # Earlier receipts recorded just the count and digest. Keep checking both.
        if "missing_bits" in start:
            encoded = start["missing_bits"]
            if not isinstance(encoded, str) or len(encoded) != 2 * ((len(removed) + 7) // 8):
                raise ValueError(PLEX_REPEATS_INCOMPLETE.text)
            bits = bytes.fromhex(encoded)
            if bits.hex() != encoded:
                raise ValueError(PLEX_REPEATS_INCOMPLETE.text)
            gone = {item for i, item in enumerate(removed) if bits[i // 8] & (1 << (i % 8))}
            if len(gone) != count or sum(byte.bit_count() for byte in bits) != count:
                raise ValueError(PLEX_REPEATS_INCOMPLETE.text)
    before = [list(row) for row in order if row[0] not in gone]
    if undo:
        if plan_digest(before) != head.get("base_digest"):
            raise ValueError(PLEX_REPEATS_INCOMPLETE.text)
        head["base"] = before
        if entry.state == "UNDO_STEP":
            aliases = {
                event.details["origin_id"]: event.details["added_id"]
                for event in events
                if event.event_type == "UNDO_STEP" and "added_id" in event.details
            }
            origin = head["origin_id"]
            replacement = aliases.pop(origin, None)
            head["aliases"] = [list(pair) for pair in aliases.items()]
            before = [
                [aliases.get(item, item), song]
                for item, song in order
                if item not in gone or item in aliases
            ]
            if head["kind"] == "move_tail":
                before.append([replacement, head["rating_key"]])
    if entry.state in {"EDIT_STEP", "UNDO_STEP"}:
        if plan_digest(before) != head.get("before_digest"):
            raise ValueError(PLEX_REPEATS_INCOMPLETE.text)
        head["before"] = before
    elif entry.state == "EDITED":
        if count != len(removed) or plan_digest(before) != head.get("after_digest"):
            raise ValueError(PLEX_REPEATS_INCOMPLETE.text)
        head["after"] = before
    return replace(entry, started=started, outcome=head)


class PlexPlaylistRepeats:
    def __init__(self, service: AutomationService) -> None:
        self.service = service

    def _repository(self) -> PlaylistRepeatRepository:
        return PlaylistRepeatRepository(self.service.session_factory)

    def _require_write_opt_in(self) -> None:
        if not self.service._settings().plex_playlist_repeat_write_enabled:
            raise ValueError(WRITE_DISABLED)

    @contextmanager
    def _writer(self, operation: str) -> Iterator[WriterLease]:
        """Hold the same process lock and database lease used to protect app writes."""
        with playlist_writer(self.service, operation, "Plex repeat action") as lease:
            yield lease

    def audit(self, playlist_key: str | None = None) -> dict[str, Any]:
        _, client, _ = self.service._configured_plex()
        if playlist_key is None:
            return {"playlists": [asdict(row) for row in client.list_static_audio_playlists()]}
        playlist, entries = _snapshot(client, playlist_key)
        groups = repeat_groups(entries)
        return {
            "playlist": asdict(playlist),
            "entries": ordered_occurrences(entries),
            "repeat_groups": groups,
            "repeat_count": sum(len(group["occurrences"]) - 1 for group in groups),
        }

    def preview(self, playlist_key: str) -> dict[str, Any]:
        return self._removal(playlist_key).report

    def _removal(self, playlist_key: str) -> _Removal:
        settings, client, _ = self.service._configured_plex()
        playlist, entries = _snapshot(client, playlist_key)
        before = exact_order(entries)
        keep = settings.plex_playlist_repeat_keep
        decisions = []
        removed: set[int] = set()
        for group in repeat_groups(entries):
            occurrences = group["occurrences"]
            kept = occurrences[0] if keep == "first" else occurrences[-1]
            removals = [item for item in occurrences if item != kept]
            removed.update(item["playlist_item_id"] for item in removals)
            decisions.append({"rating_key": group["rating_key"], "kept": kept, "removed": removals})
        removal_ids = tuple(entry_id for entry_id, _ in reversed(before) if entry_id in removed)
        rows = ordered_occurrences(entries)
        server = None
        plan_id = None
        proof = None
        reason: str | None
        if not removed:
            reason = "This playlist has no repeated Plex tracks."
        elif not settings.plex_playlist_repeat_write_enabled:
            reason = WRITE_DISABLED
        else:
            reason = UNVERIFIED
            try:
                server = _server(client)
            except (ValueError, PlexIntegrationError):
                reason = (
                    "Repeat removal needs the identity and version of the connected Plex server."
                )
            if server is not None:
                proof = self._repository().verified_receipt(server.scope, server.fingerprint)
                if proof is not None:
                    held = playlist_hold(
                        self.service.session_factory, client, [playlist_key], read_only=True
                    )
                    reason = (
                        f"{held.reason} {held.help}"
                        if held is not None
                        else PlaylistSettlements(self.service).blocked_reason(
                            server.machine, client.server_url, playlist_key
                        )
                    )
                if proof is not None and reason is None:
                    plan_id = plan_digest(
                        (
                            "remove repeats",
                            proof,
                            server.fingerprint,
                            playlist_key,
                            playlist.title,
                            keep,
                            before,
                            removal_ids,
                        )
                    )
        report = {
            "playlist": asdict(playlist),
            "keep": keep,
            "before": rows,
            "after": [
                {**row, "original_position": row["position"], "position": position}
                for position, row in enumerate(
                    (row for row in rows if row["playlist_item_id"] not in removed), start=1
                )
            ],
            "decisions": decisions,
            "remove_count": len(removed),
            "removal_available": plan_id is not None,
            "reason": reason,
            "plan_id": plan_id,
            "verification_id": proof,
            "review_id": plan_digest(
                (
                    server.scope,
                    server.fingerprint,
                    playlist_key,
                    playlist.title,
                    keep,
                    before,
                    removal_ids,
                )
            )
            if server
            else None,
        }
        return _Removal(client, server, playlist, before, removal_ids, report, plan_id)

    def prepare(self, playlist_key: str, plan_id: str) -> dict[str, Any]:
        self._require_write_opt_in()
        with self._writer("plex.playlists.repeats.prepare"):
            removal = self._removal(playlist_key)
            server, current_plan_id = self._verified_plan(removal)
            if plan_id != current_plan_id:
                raise ValueError(
                    "The playlist repeat preview changed. Preview its exact order again."
                )
            confirmation = _confirmation(uuid4().hex, plan_id)
            self._repository().issue("remove", server.scope, playlist_key, confirmation)
        return {**removal.report, "confirmation_id": confirmation, "expires_in_seconds": 3600}

    @staticmethod
    def _verified_plan(removal: _Removal) -> tuple[_Server, str]:
        if removal.server is None or removal.plan_id is None:
            raise ValueError(removal.report["reason"] or UNVERIFIED)
        return removal.server, removal.plan_id

    def execute(
        self,
        playlist_key: str,
        confirmation_id: str,
        *,
        progress: Callable[[int, int, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        self._require_write_opt_in()
        nonce = _nonce(confirmation_id)
        with self._writer("plex.playlists.repeats.execute") as lease:
            removal = self._removal(playlist_key)
            server, plan_id = self._verified_plan(removal)
            if confirmation_id != _confirmation(nonce, plan_id):
                raise ValueError(
                    "The playlist repeat preview changed. Preview its exact order again."
                )
            client = removal.client
            title = removal.playlist.title
            removed = set(removal.removed)
            _require_tracks(
                client,
                tuple(dict.fromkeys(key for entry, key in removal.before if entry in removed)),
            )
            self._require_write_opt_in()
            if is_cancelled is not None and is_cancelled():
                return {
                    "status": "stopped",
                    "removed_count": 0,
                    "reason": "Stopped before removing any repeats. Preview again to continue.",
                }
            self._begin(
                "remove",
                playlist_key,
                confirmation_id,
                server,
                {
                    "playlist_key": playlist_key,
                    "title": title,
                    "before": removal.before,
                    "removed": removal.removed,
                },
            )

            paged = len(removal.before) > REPEAT_PAGE_SIZE
            current = removal.before
            completed = 0
            if progress is not None:
                progress(0, len(removed), "Removing verified repeat occurrences")
            try:
                for index in range(len(removal.before) - 1, -1, -1):
                    entry_id, rating_key = removal.before[index]
                    if entry_id in removed:
                        if is_cancelled is not None and is_cancelled():
                            return {
                                "status": "stopped",
                                "change_id": nonce,
                                "removed_count": completed,
                                "reason": PLEX_REPEATS_STOPPED.text,
                            }
                        step = RepeatStep("remove", current, index, rating_key)
                        self._record(
                            nonce,
                            server,
                            "EDIT_STEP",
                            "Remove the exact repeated entry.",
                            {**_compact_step(step), "removed_count": completed}
                            if paged
                            else asdict(step),
                        )
                        current = self._run_step(client, server, playlist_key, step, lease)
                        completed += 1
                        if progress is not None:
                            progress(completed, len(removed), "Verified removal")
                if (
                    _server(client) != server
                    or _require_same_playlist(client, playlist_key, title) != current
                ):
                    raise PlexIntegrationError("Plex changed the playlist during final read-back.")
            except (PlexIntegrationError, ValueError):
                return {
                    "status": "interrupted",
                    "change_id": nonce,
                    "removed_count": completed,
                    "reason": "Plex did not verify the exact edit. "
                    "Open this receipt to review Undo.",
                }
            self._record(
                nonce,
                server,
                "EDITED",
                "Verified every removed occurrence.",
                {"after_digest": plan_digest(current), "removed_count": completed}
                if paged
                else {"after": current},
            )
            return {"status": "removed", "change_id": nonce, "removed_count": len(removed)}

    def _verify_plan(self, playlist_key: str, nonce: str) -> _Verification:
        _, client, _ = self.service._configured_plex()
        server = _server(client)
        playlist, entries = _snapshot(client, playlist_key)
        order = exact_order(entries)
        keys = tuple(dict.fromkeys(key for _, key in order))
        if len(keys) < 2:
            raise ValueError(
                "Choose a static music playlist with at least two distinct Plex tracks."
            )
        tracks = keys[0], keys[1]
        occurrences = ordered_occurrences(entries)
        first = next(row for row in occurrences if row["rating_key"] == tracks[0])
        second = next(row for row in occurrences if row["rating_key"] == tracks[1])
        title = f"BeatNeat repeat verification {nonce}"
        plan_id = plan_digest(
            (
                "verify repeats",
                server.fingerprint,
                playlist_key,
                playlist.title,
                order,
                tracks,
                title,
            )
        )
        return _Verification(
            client,
            server,
            tracks,
            (first, second),
            len(entries),
            title,
            _confirmation(nonce, plan_id),
        )

    def verify_preview(self, playlist_key: str) -> dict[str, Any]:
        with self._writer("plex.playlists.repeats.verify.preview"):
            plan = self._verify_plan(playlist_key, uuid4().hex)
            self._repository().issue(
                "verify", plan.server.scope, playlist_key, plan.confirmation_id
            )
        return {
            "playlist_key": playlist_key,
            "scratch_title": plan.title,
            "track_rating_keys": plan.tracks,
            "tracks": plan.track_details,
            "source_entry_count": plan.entry_count,
            "write_blocked_reason": (
                None
                if self.service._settings().plex_playlist_repeat_write_enabled
                else WRITE_DISABLED
            ),
            "actions": [
                "Create one empty static music playlist with the exact scratch title.",
                "Add both tracks and add the first track a second time.",
                "Move the repeat to the middle, remove that exact occurrence and "
                "re-add it in the middle.",
                "Remove the first occurrence and re-add it at the beginning.",
                "Compare the complete order and check all surviving entry IDs.",
                "Delete only the scratch playlist created for this check and verify it is gone.",
            ],
            "confirmation_id": plan.confirmation_id,
            "expires_in_seconds": 3600,
        }

    def verify_execute(self, playlist_key: str, confirmation_id: str) -> dict[str, Any]:
        self._require_write_opt_in()
        nonce = _nonce(confirmation_id)
        with self._writer("plex.playlists.repeats.verify.execute") as lease:
            plan = self._verify_plan(playlist_key, nonce)
            if plan.confirmation_id != confirmation_id:
                raise ValueError(
                    "The server or source playlist changed. Preview the verification again."
                )
            client, server = plan.client, plan.server
            _require_tracks(client, plan.tracks)
            existing = client.list_static_audio_playlists()
            if any(row.title == plan.title for row in existing):
                raise ValueError(
                    "The proposed scratch title is already in use. Preview a fresh check."
                )
            self._require_write_opt_in()
            self._begin(
                "verify",
                playlist_key,
                confirmation_id,
                server,
                {
                    "source_playlist_key": playlist_key,
                    "scratch_title": plan.title,
                    "track_rating_keys": plan.tracks,
                },
            )
            try:
                self._check_lease(lease)
                scratch = client.create_static_audio_playlist(plan.title)
                if (
                    scratch.title != plan.title
                    or scratch.smart
                    or scratch.rating_key in {row.rating_key for row in existing}
                    or _require_same_playlist(client, scratch.rating_key, plan.title)
                ):
                    raise PlexIntegrationError(
                        "Plex did not identify a new, empty scratch playlist."
                    )
            except (PlexIntegrationError, ValueError):
                self._record(
                    nonce,
                    server,
                    "VERIFY_FAILED",
                    "Plex did not prove which scratch playlist it created.",
                    {},
                )
                return {
                    "status": "failed",
                    "verification_id": nonce,
                    "scratch_title": plan.title,
                    "reason": "Plex did not confirm the new scratch playlist. "
                    "Check the exact scratch title in Plex.",
                }
            self._record(
                nonce,
                server,
                "SCRATCH_CREATED",
                "Plex identified the new empty scratch playlist.",
                {
                    "scratch_key": scratch.rating_key,
                    "scratch_title": plan.title,
                },
            )
            return self._exercise_scratch(nonce, plan, scratch.rating_key, lease)

    def _exercise_scratch(
        self, nonce: str, plan: _Verification, scratch_key: str, lease: WriterLease
    ) -> dict[str, Any]:
        client, server = plan.client, plan.server
        current: PlaylistOrder = ()
        pending: RepeatStep | None = None
        first, second = plan.tracks

        def perform(kind: Literal["remove", "append", "move_tail"], index: int, key: str) -> None:
            nonlocal current, pending
            if _require_same_playlist(client, scratch_key, plan.title) != current:
                raise PlexIntegrationError("The exact scratch playlist changed during the check.")
            pending = RepeatStep(kind, current, index, key)
            self._record(
                nonce,
                server,
                "VERIFY_STEP",
                "Test one exact scratch playlist command.",
                {**asdict(pending), "scratch_key": scratch_key},
            )

            def received(entry_id: int) -> None:
                self._record(
                    nonce,
                    server,
                    "VERIFY_STEP",
                    "Test one exact scratch playlist command.",
                    {"scratch_key": scratch_key, "added_id": entry_id, "rating_key": key},
                )

            current = self._run_step(client, server, scratch_key, pending, lease, received)
            pending = None

        restored = False
        try:
            perform("append", 0, first)
            perform("append", 1, second)
            perform("append", 2, first)
            perform("move_tail", 1, first)
            for index in (1, 0):
                perform("remove", index, first)
                perform("append", 2, first)
                perform("move_tail", index, first)
            restored = tuple(key for _, key in current) == (first, first, second)
        except (PlexIntegrationError, ValueError):
            pass

        deleted = False
        try:
            observed = _require_same_playlist(client, scratch_key, plan.title)
            if pending and pending.kind == "append":
                raise PlexIntegrationError(PLAYLIST_ADD_UNCONFIRMED.text)
            if observed != current and (pending is None or not pending.matches_after(observed)):
                raise PlexIntegrationError("The scratch playlist changed unexpectedly.")
            if _server(client) != server:
                raise ValueError("The connected Plex server changed during verification.")
            self._record(
                nonce,
                server,
                "SCRATCH_DELETE",
                "Delete only the verified scratch playlist.",
                {
                    "scratch_key": scratch_key,
                    "scratch_title": plan.title,
                    "before": observed,
                },
            )
            self._check_lease(lease)
            if _require_same_playlist(client, scratch_key, plan.title) != observed:
                raise PlexIntegrationError("The scratch playlist changed before its deletion.")
            try:
                client.delete_static_audio_playlist(scratch_key)
            except PlexIntegrationError:
                if client.playlist_exists(scratch_key):
                    raise
            deleted = not client.playlist_exists(scratch_key)
        except (PlexIntegrationError, ValueError):
            pass
        verified = restored and deleted
        result = {
            "scratch_key": scratch_key,
            "scratch_title": plan.title,
            "scratch_deleted": deleted,
            "order_restored": restored,
        }
        self._record(
            nonce,
            server,
            "VERIFIED" if verified else "VERIFY_FAILED",
            "Plex restored the exact test order and removed the scratch playlist."
            if verified
            else "Plex did not prove repeat restoration and exact scratch cleanup.",
            result,
        )
        return {"status": "verified" if verified else "failed", "verification_id": nonce, **result}

    def history(self) -> dict[str, Any]:
        _, client, _ = self.service._configured_plex()
        server = _server(client)
        repo = self._repository()
        entries = [repo.journal.entry(receipt) for receipt in repo.scoped_history(server.scope)]
        return {"changes": [entry.document() for entry in entries if entry is not None]}

    def undo(self, change_id: str) -> dict[str, Any]:
        with self._writer("plex.playlists.repeats.undo") as lease:
            repo = self._repository()
            entry = repo.journal.entry(change_id)
            if entry is None or entry.started.get("kind") != "remove":
                raise ValueError("Choose a repeat removal receipt to undo.")
            _, client, _ = self.service._configured_plex()
            server = _server(client)
            if entry.scope != server.scope:
                raise ValueError("This repeat removal belongs to a different Plex server.")
            if repo.verified_receipt(server.scope, server.fingerprint) is None:
                raise ValueError(
                    "Run Verify repeat restoration for the current Plex version, "
                    "then choose Restore repeats again."
                )
            if entry.state not in {"STARTED", "EDIT_STEP", "EDITED", "UNDO_STARTED", "UNDO_STEP"}:
                raise ValueError("This repeat removal has already been undone.")
            key, title = entry.started.get("playlist_key"), entry.started.get("title")
            if not isinstance(key, str) or not isinstance(title, str):
                raise ValueError("The receipt is missing its exact playlist identity.")
            require_free(self.service.session_factory, client, key)
            if entry.outcome.get("manual") or (
                entry.state == "UNDO_STEP"
                and (
                    not entry.started.get("entry_receipts")
                    or (
                        entry.outcome.get("kind") == "append"
                        and not exact_entry_id(entry.outcome.get("added_id"))
                    )
                )
            ):
                raise ValueError(PLAYLIST_ADD_UNCONFIRMED.text)
            if entry.started.get("paged"):
                entry = _expand_receipt(repo, entry)
            original = _saved_order(entry.started.get("before"))
            current = _require_same_playlist(client, key, title)
            if entry.state in {"UNDO_STARTED", "UNDO_STEP"}:
                base = _saved_order(entry.outcome.get("base"))
            else:
                self._check_undo_start(entry, original, current)
                base = current
            base_ids = {entry_id for entry_id, _ in base}
            missing = {
                entry_id: rating for entry_id, rating in original if entry_id not in base_ids
            }
            _require_tracks(client, tuple(dict.fromkeys(missing.values())))
            if entry.state not in {"UNDO_STARTED", "UNDO_STEP"}:
                self._record(
                    change_id,
                    server,
                    "UNDO_STARTED",
                    "Start restoring exact original positions.",
                    {
                        "base_digest": plan_digest(base),
                        "removed_count": len(missing),
                        "missing_bits": _undo_selection(entry.started["removed"], missing),
                    }
                    if entry.started.get("paged")
                    else {"base": base},
                )
            self._restore(
                entry, client, server, key, title, original, base, current, missing, lease
            )
            return {"status": "undone", "change_id": change_id, "restored_count": len(missing)}

    @staticmethod
    def _check_undo_start(
        entry: JournalEntry, original: PlaylistOrder, current: PlaylistOrder
    ) -> None:
        if entry.state == "EDIT_STEP":
            step = _saved_step(entry.outcome)
            matches = current == step.before or step.matches_after(current)
        else:
            matches = current == (
                original if entry.state == "STARTED" else _saved_order(entry.outcome.get("after"))
            )
        if not matches:
            raise ValueError(
                "The Plex playlist changed after the journaled edit. Undo cannot safely continue."
            )
        allowed = entry.started.get("removed")
        if not isinstance(allowed, list) or not all(exact_entry_id(value) for value in allowed):
            raise ValueError("The receipt is missing its exact removal identities.")
        allowed_ids = set(allowed)
        present = {entry_id for entry_id, _ in current}
        if current != tuple(item for item in original if item[0] in present) or any(
            entry_id not in present and entry_id not in allowed_ids for entry_id, _ in original
        ):
            raise ValueError("The playlist contains changes outside this repeat removal.")

    def _restore(
        self,
        entry: JournalEntry,
        client: PlexClient,
        server: _Server,
        key: str,
        title: str,
        original: PlaylistOrder,
        base: PlaylistOrder,
        current: PlaylistOrder,
        missing: dict[int, str],
        lease: WriterLease,
    ) -> None:
        aliases: dict[int, int] = {}
        pending: RepeatStep | None = None
        pending_origin = None
        if entry.state == "UNDO_STEP":
            pending = _saved_step(entry.outcome)
            pending_origin = entry.outcome.get("origin_id")
            if not exact_entry_id(pending_origin) or pending_origin not in missing:
                raise ValueError("The saved Undo step does not identify a removed occurrence.")
            raw_aliases = entry.outcome.get("aliases")
            if not isinstance(raw_aliases, list) or len(raw_aliases) > len(missing):
                raise ValueError("The saved Undo history contains invalid replacement IDs.")
            for row in raw_aliases:
                if (
                    not isinstance(row, list)
                    or len(row) != 2
                    or not exact_entry_id(row[0])
                    or row[0] not in missing
                    or not exact_entry_id(row[1])
                    or row[0] in aliases
                ):
                    raise ValueError("The saved Undo history contains invalid replacement IDs.")
                aliases[row[0]] = row[1]
        base_ids = {entry_id for entry_id, _ in base}

        paged = entry.started.get("paged")
        base_digest = plan_digest(base) if paged else None

        def run(step: RepeatStep, origin: int) -> PlaylistOrder:
            details = (
                {
                    **_compact_step(step),
                    "base_digest": base_digest,
                    "removed_count": len(missing),
                    "origin_id": origin,
                }
                if paged
                else {
                    **asdict(step),
                    "base": base,
                    "origin_id": origin,
                    "aliases": list(aliases.items()),
                }
            )

            def save() -> None:
                self._record(
                    entry.entry_id,
                    server,
                    "UNDO_STEP",
                    "Restore the exact occurrence position.",
                    details,
                )

            def received(entry_id: int) -> None:
                details["added_id"] = entry_id
                save()

            save()
            return self._run_step(client, server, key, step, lease, received)

        expected = tuple(
            (aliases.get(origin, origin), rating)
            for origin, rating in original
            if origin in base_ids or origin in aliases
        )
        if pending is None:
            if current != expected:
                raise ValueError("The playlist changed after Undo began.")
        else:
            if pending_origin is None:
                raise ValueError("The saved Undo step does not identify a removed occurrence.")
            position = next(i for i, row in enumerate(original) if row[0] == pending_origin)
            valid = pending.rating_key == missing[pending_origin] and pending_origin not in aliases
            if pending.kind == "append":
                valid = valid and pending.before == expected
            elif pending.kind == "move_tail":
                valid = valid and pending.before[:-1] == expected and pending.index == position
            else:
                valid = False
            if not valid:
                raise ValueError("The saved Undo step does not match the original playlist order.")
            if pending.kind == "append":
                added_id = entry.outcome.get("added_id")
                if not exact_entry_id(added_id) or current != (
                    *pending.before,
                    (added_id, pending.rating_key),
                ):
                    raise ValueError(PLAYLIST_ADD_UNCONFIRMED.text)
            elif current == pending.before:
                current = self._run_step(client, server, key, pending, lease)
            elif not pending.matches_after(current):
                raise ValueError("The playlist changed after the last journaled Undo step.")
            replacement = current[-1][0] if pending.kind == "append" else pending.before[-1][0]
            if pending.kind == "append" and position < len(current) - 1:
                current = run(
                    RepeatStep("move_tail", current, position, pending.rating_key), pending_origin
                )
            aliases[pending_origin] = replacement

        for position, (origin, rating) in enumerate(original):
            if origin not in missing or origin in aliases:
                continue
            current = run(RepeatStep("append", current, len(current), rating), origin)
            replacement = current[-1][0]
            if position < len(current) - 1:
                current = run(RepeatStep("move_tail", current, position, rating), origin)
            aliases[origin] = replacement

        expected = tuple((aliases.get(origin, origin), rating) for origin, rating in original)
        if (
            current != expected
            or _server(client) != server
            or _require_same_playlist(client, key, title) != expected
        ):
            raise PlexIntegrationError("Plex did not verify the exact restored playlist order.")
        self._record(
            entry.entry_id,
            server,
            "UNDONE",
            "Verified the restored playlist order.",
            {"after_digest": plan_digest(current), "restored_count": len(aliases)}
            if paged
            else {
                "after": current,
                "replacement_entry_ids": list(aliases.items()),
            },
        )

    @staticmethod
    def _check_lease(lease: WriterLease) -> None:
        if not lease.renew():
            raise WriterLeaseUnavailableError("The BeatNeat writer lease was lost.")

    def _run_step(
        self,
        client: PlexClient,
        server: _Server,
        key: str,
        step: RepeatStep,
        lease: WriterLease,
        record: Callable[[int], None] | None = None,
    ) -> PlaylistOrder:
        self._check_lease(lease)
        if _server(client) != server:
            raise ValueError("The connected Plex server changed since this action was confirmed.")
        return step.run(client, key, server.machine, record)

    def _begin(
        self,
        kind: RepeatAction,
        playlist_key: str,
        confirmation_id: str,
        server: _Server,
        details: dict[str, Any],
    ) -> None:
        nonce = _nonce(confirmation_id)
        parts: tuple[NewJournalEvent, ...] = ()
        if kind == "remove" and len(details["before"]) > REPEAT_PAGE_SIZE:
            before, removed = details.pop("before"), details.pop("removed")
            details.update(
                paged=True,
                before_count=len(before),
                remove_count=len(removed),
                backup_digest=plan_digest((before, removed)),
            )
            parts = tuple(
                NewJournalEvent(
                    nonce,
                    "EDIT_STEP",
                    nonce,
                    server.scope,
                    "Saving the old playlist order",
                    {
                        "backup": before[i : i + REPEAT_PAGE_SIZE],
                        "removed": removed[i : i + REPEAT_PAGE_SIZE],
                    },
                )
                for i in range(0, len(before), REPEAT_PAGE_SIZE)
            )
        start = NewJournalEvent(
            nonce,
            "STARTED",
            nonce,
            server.scope,
            "Begin the confirmed Plex repeat action.",
            {**details, "kind": kind, "fingerprint": server.fingerprint, "entry_receipts": True},
        )
        try:
            repo = self._repository()
            repo.begin_confirmed(kind, playlist_key, confirmation_id, start, parts)
            if parts:
                saved = repo.journal.entry(nonce)
                if saved is None or repeat_backup(repo.journal, saved) != (
                    list(before),
                    list(removed),
                ):
                    raise ValueError(PLEX_REPEATS_INCOMPLETE.text)
        except IntegrityError as exc:
            raise ValueError(
                "Resolve the interrupted repeat removal on this Plex server first."
            ) from exc

    def _record(
        self, nonce: str, server: _Server, state: str, message: str, details: dict[str, Any]
    ) -> None:
        self._repository().journal.append(
            NewJournalEvent(nonce, state, nonce, server.scope, message, details)
        )
