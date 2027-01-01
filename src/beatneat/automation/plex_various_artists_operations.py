"""Plex's Various Artists items merged into one "Various Artists" (0.7.85).

``plex.artists.various.consolidate.preview`` reads the library's artist items and plans
(``domain/various_artists.plan_consolidation``): every item titled with a Various Artists name
(any language) or matched to MusicBrainz's Various Artists merges into one primary, the
agent-matched item titled "Various Artists" first; an item matched by Plex's agent to another
artist is refused. It reads each item again (title, sort title, guid, field locks) and every
duplicate's tracks, and binds them, the plan and the settings into a confirmation id.

``plex.artists.various.consolidate.execute`` re-plans, refuses on any change, journals the
merge in the artist repair journal (``kind`` ``merge``, class ``various_artists``) before its
Plex request, sends Plex's merge (``PUT /library/metadata/{primary}/merge?ids=``, as
``plex.artists.merge`` does) and verifies: the duplicates are gone, the primary keeps its
agent match, and every track the duplicates held is now under the primary. When the primary is
titled otherwise (a localized "Vários artistas"), "Various Artists" is then set as its title
and sort title (locked with ``plex_artist_repair_lock_titles``) and verified.

0.7.86 (after a consolidation the primary can be titled "Various Artists" while its sort title
is another, e.g. "Destiny's Child", so Various Artists sorts under D): when the primary is titled
"Various Artists" and its sort title is another, the preview reports ``retitle_sort`` and execute
sets the sort title "Various Artists", locked, journaled and verified like the title. A
consolidation runs with nothing to merge too: only the primary's title or sort title is fixed
(the preview's ``kind`` ``title_only``; journaled as a consolidation, ``kind`` ``merge`` with
``consolidation`` ``title_only``, class ``various_artists``, never undone by the tool). Plex
omits ``titleSort`` when it equals the title, so an absent sort title with its lock set reads
back as the sort title "Various Artists".

:meth:`PlexVariousArtistsOperations.after_sync` is the cause's fix: with
``plex_various_artists_after_sync`` (default on) a Plex sync that left a new Various Artists
item (Plex creates an unmatched artist when a sync sets the album artist "Various Artists" on a
new album container) merges it into the primary at once, journaled and verified the same way.

Not undoable by the tool (Plex restores no merged item); media files and library preferences
are never changed.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from typing import Any, ClassVar, Final, cast
from uuid import uuid4

from beatneat.application.home_overview import plural
from beatneat.application.plex_fields import recording
from beatneat.application.plex_integration import (
    PlexArtist,
    PlexArtistDetails,
    PlexClient,
    PlexIntegrationError,
)
from beatneat.config import UserSettings
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.domain.plex_artist_merge import MERGE_UNDO_NOTE
from beatneat.domain.plex_artist_repair import rating_key_order
from beatneat.domain.various_artists import (
    VARIOUS_ARTISTS_TITLE,
    ConsolidationPlan,
    VariousArtistsItem,
    is_various_artists_name,
    names_musicbrainz_various_artists,
    plan_consolidation,
)

from .plex_artist_merge_operations import PlexArtistMergeOperations
from .plex_artist_repair_operations import (
    _digest,
    _sort_title_shown,
    invalidate_plex_artist_cache,
)

# One Plex merge request names at most 255 items (PlexClient.merge_metadata_items).
MAX_DUPLICATES: Final = 255
CONSOLIDATION_EFFECTS: Final[dict[str, str]] = {
    "merge": (
        "Plex moves other Various Artists items' albums and tracks under the primary item "
        "and removes the other items. The tracks keep their rating keys, play counts, "
        "ratings, history and playlist entries. Check for duplicate albums where both "
        "items had the same album."
    ),
    "retitle": (
        "If the primary item has a different title, the repair names it Various Artists "
        "and updates its sort title. The setting to lock repaired titles protects the "
        "name during a Plex refresh."
    ),
    "retitle_sort": (
        "When the primary is titled 'Various Artists' but sorted under another name (e.g. "
        "'Destiny's Child'), its sort title is set to 'Various Artists' and locked, so the "
        "agent keeps it; the title and its lock are unchanged."
    ),
    "undo": MERGE_UNDO_NOTE,
    "library_preferences": "No library-wide Plex preference is read or changed.",
}


def _item(artist: PlexArtist) -> VariousArtistsItem:
    return VariousArtistsItem(
        rating_key=artist.rating_key,
        title=artist.title,
        guid=artist.guid,
        agent_matched=artist.agent_matched,
        album_count=artist.album_count or 0,
    )


def is_various_artists_item(artist: PlexArtist) -> bool:
    """A Plex artist item titled for, or matched to, Various Artists."""

    return is_various_artists_name(artist.title) or names_musicbrainz_various_artists(artist.guid)


class PlexVariousArtistsOperations(PlexArtistMergeOperations):
    """Preview and execute consolidating Plex's Various Artists items (no Undo)."""

    various_verify_delays_seconds: ClassVar[tuple[float, ...]] = (0.0, 0.5, 1.0, 2.0, 4.0, 8.0)

    # -- preview --------------------------------------------------------------------------------

    def preview_consolidation(self) -> dict[str, Any]:
        """Read the library's artist items; plan and bind the Various Artists merge."""

        settings, client, _mapper = self._context()
        library_key = str(settings.plex_library_key or "")
        try:
            artists = client.list_artists(library_key)
        except PlexIntegrationError as exc:
            raise ValueError(f"Plex did not list the library's artists: {exc}") from exc
        plan = plan_consolidation([_item(artist) for artist in artists])
        return self._bound_preview(settings, client, plan)

    def _bound_preview(
        self, settings: UserSettings, client: PlexClient, plan: ConsolidationPlan
    ) -> dict[str, Any]:
        base: dict[str, Any] = {
            "plan": plan.document(),
            "candidates": [item.document() for item in plan.candidates],
            "candidate_count": len(plan.candidates),
            "refused": list(plan.refused),
            "plex_effects": CONSOLIDATION_EFFECTS,
            "undo": {"available": False, "note": MERGE_UNDO_NOTE},
            "media_files_changed": False,
            "library_preferences_changed": False,
            "settings": self._consolidation_settings(settings),
        }
        nothing = base | {
            "status": "nothing_to_consolidate",
            "message": (
                "Plex lists no Various Artists item to merge"
                + (
                    f" (the primary is {plan.primary.rating_key}, titled and sorted "
                    f"{VARIOUS_ARTISTS_TITLE!r})."
                    if plan.primary is not None
                    else "."
                )
            ),
            "confirmation_id": None,
            "preview_id": None,
            "primary": None if plan.primary is None else plan.primary.document(),
            "duplicates": [],
            "duplicate_count": 0,
            "track_count": 0,
            "retitle": None,
            "retitle_sort": None,
            "kind": None,
        }
        if plan.primary is None:
            return nothing
        if len(plan.duplicates) > MAX_DUPLICATES:
            raise ValueError(
                f"{len(plan.duplicates)} Various Artists items: one Plex merge takes at most "
                f"{MAX_DUPLICATES}; merge them with plex.artists.merge in parts."
            )
        keys = [plan.primary.rating_key, *(item.rating_key for item in plan.duplicates)]
        try:
            details = {item.rating_key: item for item in client.read_artist_details(keys)}
            duplicates = []
            for item in plan.duplicates:
                tracks = client.list_artist_membership(item.rating_key)
                duplicates.append(self._state(details.get(item.rating_key), item, tracks=tracks))
        except PlexIntegrationError as exc:
            raise ValueError(f"Plex did not read the Various Artists items: {exc}") from exc
        primary_details = details.get(plan.primary.rating_key)
        if primary_details is None:
            raise ValueError(
                "Plex no longer lists the primary Various Artists item; preview again."
            )
        primary = self._state(primary_details, plan.primary, tracks=None)
        gone = [entry["rating_key"] for entry in duplicates if not entry["present"]]
        if gone:
            raise ValueError(f"Plex no longer lists the item(s) {', '.join(gone)}; preview again.")
        retitle = (
            {
                "title": VARIOUS_ARTISTS_TITLE,
                "title_sort": VARIOUS_ARTISTS_TITLE,
                "lock": settings.plex_artist_repair_lock_titles,
                "from": primary_details.title,
            }
            if primary_details.title != VARIOUS_ARTISTS_TITLE
            else None
        )
        # 0.7.86: titled Various Artists but sorted under another name ("Destiny's Child").
        retitle_sort = (
            {
                "title_sort": VARIOUS_ARTISTS_TITLE,
                "title_sort_lock": True,
                "title_lock": primary_details.title_locked,
                "from": primary_details.title_sort,
            }
            if retitle is None
            and primary_details.title_sort is not None
            and primary_details.title_sort != VARIOUS_ARTISTS_TITLE
            else None
        )
        if not duplicates and retitle is None and retitle_sort is None:
            return nothing | {"primary": primary}
        authority = {
            "operation": "plex.artists.various.consolidate",
            "server": settings.plex_server_url,
            "library_key": settings.plex_library_key,
            "settings": self._consolidation_settings(settings),
            "primary": primary,
            "duplicates": duplicates,
            "retitle": retitle,
            # 0.7.86: present only when planned, so every other confirmation id is unchanged.
            **({"retitle_sort": retitle_sort} if retitle_sort is not None else {}),
        }
        confirmation_id = _digest(authority)
        return base | {
            "status": "ready",
            "confirmation_id": confirmation_id,
            "preview_id": confirmation_id,
            "primary": primary,
            "primary_reason": plan.primary_reason,
            "duplicates": duplicates,
            "duplicate_count": len(duplicates),
            "track_count": sum(int(entry["track_count"]) for entry in duplicates),
            "retitle": retitle,
            "retitle_sort": retitle_sort,
            "kind": "merge" if duplicates else "title_only",
        }

    @staticmethod
    def _consolidation_settings(settings: UserSettings) -> dict[str, Any]:
        return {
            "plex_artist_repair_lock_titles": settings.plex_artist_repair_lock_titles,
            "plex_various_artists_after_sync": settings.plex_various_artists_after_sync,
        }

    @staticmethod
    def _state(
        details: PlexArtistDetails | None,
        item: VariousArtistsItem,
        *,
        tracks: Sequence[Any] | None,
    ) -> dict[str, Any]:
        state: dict[str, Any] = {
            **(
                details.document()
                if details is not None
                else {"rating_key": item.rating_key, "title": item.title, "guid": item.guid}
            ),
            "present": details is not None,
            "reason": item.reason,
            "album_count": item.album_count,
        }
        if tracks is not None:
            state["track_count"] = len(tracks)
            state["track_rating_keys"] = sorted(
                (str(track.rating_key) for track in tracks), key=rating_key_order
            )
            state["album_rating_keys"] = sorted(
                {str(track.album_rating_key) for track in tracks if track.album_rating_key},
                key=rating_key_order,
            )
        return state

    # -- execute --------------------------------------------------------------------------------

    def execute_consolidation(
        self,
        *,
        confirmation_id: str,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Re-plan, refuse on any change, then journal, merge, verify and retitle."""

        preview = self.preview_consolidation()
        if preview["confirmation_id"] is None:
            raise ValueError(
                "Plex lists no Various Artists item to merge and the primary's title and sort "
                "title are 'Various Artists'; nothing was sent."
            )
        if confirmation_id != preview["confirmation_id"]:
            raise ValueError(
                "Plex changed since the preview (an item's title, sort title, guid, locks or "
                "tracks, the plan or the settings); nothing was merged. Preview again."
            )
        settings, client, _mapper = self._context()
        outcome = self._consolidate(
            settings, client, preview, origin="plex.artists.various.consolidate.execute"
        )
        if progress is not None:
            progress(1, 1, VARIOUS_ARTISTS_TITLE)
        return outcome

    def _consolidate(
        self,
        settings: UserSettings,
        client: PlexClient,
        preview: dict[str, Any],
        *,
        origin: str,
    ) -> dict[str, Any]:
        store = self._store()
        activity = WorkflowActivityEventStore(self._service.session_factory)
        primary = cast(dict[str, Any], preview["primary"])
        duplicates = cast(list[dict[str, Any]], preview["duplicates"])
        key = str(primary["rating_key"])
        duplicate_keys = [str(entry["rating_key"]) for entry in duplicates]
        moved = sorted(
            {track for entry in duplicates for track in entry["track_rating_keys"]},
            key=rating_key_order,
        )
        retitle = cast(dict[str, Any] | None, preview.get("retitle"))
        retitle_sort = cast(dict[str, Any] | None, preview.get("retitle_sort"))
        merging = bool(duplicate_keys)
        batch_id = uuid4().hex
        operation_id = uuid4().hex
        client = recording(client, self._service.session_factory, batch_id)
        scope = (
            f"Various Artists: {plural(len(duplicate_keys), 'item')} into {key}"
            if merging
            else f"Various Artists: the title of {key}"
        )
        activity.append(
            operation_kind="plex_sync",
            event_type="STARTED",
            source_path=scope,
            message=f"Plex Various Artists consolidation started ({origin}).",
            operation_id=batch_id,
        )
        result: dict[str, Any] = {
            "batch_id": batch_id,
            "operation_id": operation_id,
            "primary_rating_key": key,
            "merged_rating_keys": duplicate_keys,
            "moved_track_count": len(moved),
            "title_before": primary.get("title"),
            "plex_effects": CONSOLIDATION_EFFECTS,
            "undo": {"available": False, "note": MERGE_UNDO_NOTE},
            "media_files_changed": False,
            "library_preferences_changed": False,
            "next_action": "plex.artists.audit",
        }
        steps: list[dict[str, Any]] = (
            [{"kind": "merge", "duplicate_rating_keys": duplicate_keys}] if merging else []
        )
        if retitle is not None:
            steps.append({"kind": "retitle", **retitle})
        if retitle_sort is not None:
            steps.append({"kind": "retitle_sort", **retitle_sort})
        try:
            try:
                store.append(
                    operation_id=operation_id,
                    event_type="STARTED",
                    artist_rating_key=key,
                    message=(
                        f"Merging {plural(len(duplicate_keys), 'Various Artists item')} into {key} "
                        f"({origin})."
                        if merging
                        else f"Setting the Various Artists title of {key} ({origin})."
                    ),
                    details={
                        # A consolidation is never undone by the tool (Undo reports
                        # not_undoable); 0.7.86 names a title-only one.
                        "kind": "merge",
                        "consolidation": "merge" if merging else "title_only",
                        "class": "various_artists",
                        "batch_id": batch_id,
                        "origin": origin,
                        "library_key": settings.plex_library_key,
                        "before": {
                            name: primary.get(name)
                            for name in (
                                "rating_key",
                                "title",
                                "title_sort",
                                "guid",
                                "agent_matched",
                                "title_locked",
                                "title_sort_locked",
                            )
                        },
                        "duplicates": duplicates,
                        "expected_moved_track_rating_keys": moved,
                        "steps": steps,
                        "undo": MERGE_UNDO_NOTE,
                    },
                )
            except ValueError as exc:  # no durable intent, so no request either
                return result | {
                    "status": "failed",
                    "operation_id": None,
                    "outcome": "failed",
                    "message": f"Not journaled, so not merged: {exc}",
                }
            verification: dict[str, Any] = {}
            merged = True
            findings: dict[str, Any] = {}
            if merging:
                try:
                    self._service._run_plex_mutation(
                        client.merge_metadata_items, key, duplicate_keys
                    )
                except (PlexIntegrationError, ValueError) as exc:
                    message = str(exc) or type(exc).__name__
                    store.append(
                        operation_id=operation_id,
                        event_type="FAILED",
                        artist_rating_key=key,
                        message=f"Plex refused the Various Artists merge into {key}: {message}",
                        details={"error": message, "steps_done": []},
                    )
                    return result | {"status": "failed", "outcome": "failed", "message": message}
                store.append(
                    operation_id=operation_id,
                    event_type="STEP",
                    artist_rating_key=key,
                    message=f"Plex accepted merging {', '.join(duplicate_keys)} into {key}.",
                    details={"step": {"kind": "merge", "merged_rating_keys": duplicate_keys}},
                )
                merged, findings = self._verify_consolidation(
                    client,
                    key,
                    guid=primary.get("guid"),
                    duplicate_keys=duplicate_keys,
                    moved=moved,
                )
                verification["merge"] = findings
            verified = merged
            if merged and retitle is not None:
                try:
                    self._service._run_plex_mutation(
                        client.edit_artist_title,
                        str(settings.plex_library_key),
                        key,
                        title=VARIOUS_ARTISTS_TITLE,
                        lock=bool(retitle["lock"]),
                        title_sort=VARIOUS_ARTISTS_TITLE,
                    )
                except (PlexIntegrationError, ValueError) as exc:
                    message = str(exc) or type(exc).__name__
                    store.append(
                        operation_id=operation_id,
                        event_type="FAILED",
                        artist_rating_key=key,
                        message=(
                            ("Merged; " if merging else "")
                            + f"Plex refused the title Various Artists: {message}"
                        ),
                        details={
                            "error": message,
                            "steps_done": ["merge"] if merging else [],
                            "merge": findings,
                        },
                    )
                    return result | {
                        "status": "attention" if merging else "failed",
                        "outcome": "failed",
                        "message": (
                            f"Merged and verified, but the title was not set: {message}"
                            if merging
                            else f"Plex refused the title: {message}"
                        ),
                        "verification": verification,
                    }
                store.append(
                    operation_id=operation_id,
                    event_type="STEP",
                    artist_rating_key=key,
                    message=f"Plex accepted the title {VARIOUS_ARTISTS_TITLE!r} for {key}.",
                    details={"step": {"kind": "retitle", **retitle}},
                )
                title_ok, title_findings = self._verify_various_title(
                    client, key, lock=bool(retitle["lock"])
                )
                verification["title"] = title_findings
                verified = title_ok
            if verified and retitle_sort is not None:
                # 0.7.86: the sort title; the title and its lock are sent unchanged.
                try:
                    self._service._run_plex_mutation(
                        client.edit_artist_title,
                        str(settings.plex_library_key),
                        key,
                        title=VARIOUS_ARTISTS_TITLE,
                        lock=bool(retitle_sort["title_lock"]),
                        title_sort=VARIOUS_ARTISTS_TITLE,
                        title_sort_lock=True,
                    )
                except (PlexIntegrationError, ValueError) as exc:
                    message = str(exc) or type(exc).__name__
                    store.append(
                        operation_id=operation_id,
                        event_type="FAILED",
                        artist_rating_key=key,
                        message=f"Plex refused the sort title Various Artists: {message}",
                        details={
                            "error": message,
                            "steps_done": ["merge"] if merging else [],
                            "merge": findings,
                        },
                    )
                    return result | {
                        "status": "attention" if merging else "failed",
                        "outcome": "failed",
                        "message": f"The sort title was not set: {message}",
                        "verification": verification,
                    }
                store.append(
                    operation_id=operation_id,
                    event_type="STEP",
                    artist_rating_key=key,
                    message=f"Plex accepted the sort title {VARIOUS_ARTISTS_TITLE!r} for {key}.",
                    details={"step": {"kind": "retitle_sort", **retitle_sort}},
                )
                sort_ok, sort_findings = self._verify_various_sort(
                    client, key, title_lock=bool(retitle_sort["title_lock"])
                )
                verification["title_sort"] = sort_findings
                verified = sort_ok
            store.append(
                operation_id=operation_id,
                event_type="VERIFIED" if verified else "UNVERIFIED",
                artist_rating_key=key,
                message=(
                    (
                        f"One Various Artists item ({key}) holds the "
                        f"{plural(len(moved), 'track')} of the merged items with "
                        "unchanged rating keys."
                        if merging
                        else f"Plex's Various Artists item {key} is titled and sorted "
                        f"{VARIOUS_ARTISTS_TITLE!r}."
                    )
                    if verified
                    else "Plex accepted the change; a fresh read does not show all of it."
                ),
                details={"verification": verification},
            )
        finally:
            invalidate_plex_artist_cache()
            from beatneat.automation.artist_name_operations import (
                invalidate_artist_name_model_cache,
            )

            invalidate_artist_name_model_cache()
        activity.append(
            operation_kind="plex_sync",
            event_type="COMPLETED",
            source_path=scope,
            message=(
                (
                    "Plex Various Artists consolidation: "
                    f"{plural(len(duplicate_keys), 'item')} merged into {key}"
                    if merging
                    else f"Plex Various Artists: the title of {key} fixed"
                )
                + ("" if verified else "; not verified")
                + "."
            ),
            operation_id=batch_id,
        )
        return result | {
            "status": "completed" if verified else "attention",
            "outcome": "verified" if verified else "unverified",
            "verification": verification,
            "kind": "merge" if merging else "title_only",
            "retitle_sort": retitle_sort,
        }

    def _verify_consolidation(
        self,
        client: PlexClient,
        primary: str,
        *,
        guid: object,
        duplicate_keys: Sequence[str],
        moved: Sequence[str],
    ) -> tuple[bool, dict[str, Any]]:
        """The duplicates are gone; the primary keeps its guid; the moved tracks are under it."""

        findings: dict[str, Any] = {}
        verified = False
        for delay in type(self).various_verify_delays_seconds:
            if delay > 0:
                time.sleep(delay)
            try:
                present = {
                    item.rating_key: item
                    for item in client.read_artist_details([primary, *duplicate_keys])
                }
                tracks = client.list_tracks_by_rating_keys(moved) if moved else ()
            except (PlexIntegrationError, ValueError) as exc:
                findings = {"error": str(exc) or type(exc).__name__}
                continue
            current = present.get(primary)
            elsewhere = sorted(
                (track.rating_key for track in tracks if track.artist_rating_key != primary),
                key=rating_key_order,
            )
            missing = sorted(
                set(moved) - {track.rating_key for track in tracks}, key=rating_key_order
            )
            findings = {
                "primary_present": current is not None,
                "primary_title": None if current is None else current.title,
                "primary_guid_unchanged": current is not None and current.guid == guid,
                "duplicates_remaining": [key for key in duplicate_keys if key in present],
                "moved_track_count": len(moved),
                "tracks_not_under_primary": elsewhere[:100],
                "tracks_missing": missing[:100],
            }
            verified = bool(
                findings["primary_present"]
                and findings["primary_guid_unchanged"]
                and not findings["duplicates_remaining"]
                and not elsewhere
                and not missing
            )
            if verified:
                break
        return verified, findings

    def _verify_various_title(
        self, client: PlexClient, key: str, *, lock: bool
    ) -> tuple[bool, dict[str, Any]]:
        findings: dict[str, Any] = {}
        verified = False
        for delay in type(self).various_verify_delays_seconds:
            if delay > 0:
                time.sleep(delay)
            try:
                item = next(iter(client.read_artist_details([key])), None)
            except (PlexIntegrationError, ValueError) as exc:
                findings = {"error": str(exc) or type(exc).__name__}
                continue
            findings = {
                "item": None if item is None else item.document(),
                "title_set": item is not None and item.title == VARIOUS_ARTISTS_TITLE,
                "title_lock_set": item is not None and item.title_locked == lock,
            }
            verified = bool(findings["title_set"] and findings["title_lock_set"])
            if verified:
                break
        return verified, findings

    def _verify_various_sort(
        self, client: PlexClient, key: str, *, title_lock: bool
    ) -> tuple[bool, dict[str, Any]]:
        """The primary's sort title is "Various Artists" and locked; its title is unchanged."""

        findings: dict[str, Any] = {}
        verified = False
        for delay in type(self).various_verify_delays_seconds:
            if delay > 0:
                time.sleep(delay)
            try:
                item = next(iter(client.read_artist_details([key])), None)
            except (PlexIntegrationError, ValueError) as exc:
                findings = {"error": str(exc) or type(exc).__name__}
                continue
            # Plex omits titleSort when it equals the title (see _sort_title_shown).
            shown, omitted = _sort_title_shown(item, VARIOUS_ARTISTS_TITLE, lock=True)
            findings = {
                "item": None if item is None else item.document(),
                "title_sort_set": shown,
                "title_sort_omitted_as_title": omitted,
                "title_sort_lock_set": item is not None and item.title_sort_locked,
                "title_unchanged": item is not None
                and item.title == VARIOUS_ARTISTS_TITLE
                and item.title_locked == title_lock,
            }
            verified = bool(
                findings["title_sort_set"]
                and findings["title_sort_lock_set"]
                and findings["title_unchanged"]
            )
            if verified:
                break
        return verified, findings

    # -- after a sync: the cause ----------------------------------------------------------------

    def after_sync(self, *, since_epoch: int) -> dict[str, Any]:
        """Merge the Various Artists items Plex created since ``since_epoch`` into the primary.

        Plex creates an unmatched artist item when a sync sets the album artist "Various
        Artists" on a new album container. Only items Plex added since the sync started are
        merged, into the library's primary (never a new item); journaled and verified as the
        execute is. Read-only when no such item exists (one listing of the new artists).
        """

        settings, client, _mapper = self._context()
        if not settings.plex_various_artists_after_sync:
            return {"status": "off"}
        library_key = str(settings.plex_library_key or "")
        try:
            added = [
                artist
                for artist in client.list_artists_added_since(
                    library_key, since_epoch=max(int(since_epoch), 0)
                )
                if is_various_artists_item(artist)
            ]
        except PlexIntegrationError as exc:
            return {"status": "unavailable", "message": str(exc) or type(exc).__name__}
        if not added:
            return {"status": "none"}
        try:
            artists = client.list_artists(library_key)
        except PlexIntegrationError as exc:
            return {"status": "unavailable", "message": str(exc) or type(exc).__name__}
        items = [_item(artist) for artist in artists]
        new_keys = {artist.rating_key for artist in added}
        # The primary is chosen among the items that existed before the sync when there are
        # any, so a sync's new item never becomes the primary.
        settled = plan_consolidation([item for item in items if item.rating_key not in new_keys])
        plan = plan_consolidation(items, primary=settled.primary, only=sorted(new_keys))
        if not plan.mergeable:
            return {
                "status": "none",
                "new_items": [_item(artist).document() for artist in added],
                "plan": plan.document(),
            }
        preview = self._bound_preview(settings, client, plan)
        if preview.get("confirmation_id") is None:
            return {"status": "none", "plan": plan.document()}
        outcome = self._consolidate(settings, client, preview, origin="plex.sync")
        return {
            "status": outcome.get("status"),
            "new_items": [_item(artist).document() for artist in added],
            "consolidation": outcome,
        }


__all__ = [
    "CONSOLIDATION_EFFECTS",
    "MAX_DUPLICATES",
    "PlexVariousArtistsOperations",
    "is_various_artists_item",
]
