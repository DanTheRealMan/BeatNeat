"""Duplicate Plex artist items merged into one, for every automation interface (0.7.63).

``plex.artists.merge.preview`` takes 1-256 artist items the Plex artist audit lists (any item of
an identity with a ``duplicate_items`` item), groups them by artist identity and reads every item
titled for that identity again: title, sort title, guid and field locks, the complete track
membership and the files' tags. ``domain/plex_artist_merge`` chooses the primary (an agent match
titled the canonical spelling first) and the duplicates that merge into it, or why not; the
confirmation id binds each item's state, its exact track rating keys, the plan and the settings.

``plex.artists.merge.execute`` re-plans, refuses on any change, journals each group in the
artist repair journal (migration ``0065_plex_artist_repair_events``, ``kind`` ``merge``) before
its Plex request, reads the artist's items once more just before it (0.9.9: an artist that is no
longer what was confirmed is left out, ``outcome`` ``changed``, and the others go on), sends Plex's
merge (``PUT /library/metadata/{primary}/merge?ids=``: the call of
the artist-name unification's ``plex_artist_merges``) and verifies as the unification does: the
duplicates are gone, the primary keeps its agent match and holds every track with its rating
key. When the primary's title is another spelling, the canonical spelling is then set, locked
(the repair's retitle and its verification).

A merge is not undone by the tool: Plex restores no merged item (Split Apart in Plex Web creates
new items). The journal keeps each merged item's rating key, title, sort title, guid, locks and
track rating keys for a manual reversal; ``plex.artists.repair.undo`` names a merge as not
undoable. Media files and library preferences are never changed.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, ClassVar, Final, cast
from uuid import uuid4

from beatneat.application.home_overview import plural
from beatneat.application.plex_artist_audit import (
    item_facts,
    merge_settings,
    read_inventory_index,
    title_identity,
)
from beatneat.application.plex_integration import (
    PlexArtist,
    PlexArtistDetails,
    PlexClient,
    PlexIntegrationError,
    PlexPathMapper,
    PlexTrackMembership,
)
from beatneat.config import UserSettings
from beatneat.db.plex_artist_repair_repository import PlexArtistRepairEventStore
from beatneat.db.repositories import normalize_path
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.domain.artist_names import PlexArtistItem, artist_spelling_key
from beatneat.domain.plex_artist_merge import (
    MAX_MERGE_ITEMS,
    MERGE_BLOCKER_MESSAGES,
    MERGE_UNDO_NOTE,
    PRIMARY_REASONS,
    MergeMember,
    MergeSettings,
    plan_merge,
)
from beatneat.domain.plex_artist_repair import (
    RepairStep,
    classify,
    rating_key_order,
    uninverted,
)

from .plex_artist_repair_operations import (
    PlexArtistRepairOperations,
    _digest,
    _rating_keys,
    _Snapshot,
    _sort_as_planned,
    _step_from,
    invalidate_plex_artist_cache,
)

MERGE_EFFECTS: Final[dict[str, str]] = {
    "merge": (
        "Plex moves every duplicate item's albums and tracks under the primary item and "
        "removes the duplicates. Tracks keep their rating keys, play counts, ratings, "
        "history and playlist entries. The Plex duplicate-album check can find albums the "
        "merged artists both had."
    ),
    "retitle": (
        "If the primary title uses a different spelling, the repair applies the "
        "artist-name authority's spelling to its title and sort title. The setting to "
        "lock repaired titles keeps the Plex agent from changing it on refresh."
    ),
    "undo": MERGE_UNDO_NOTE,
    "library_preferences": "No library-wide Plex preference is read or changed.",
}
REFUSAL_MESSAGES: Final[dict[str, str]] = {
    "not_a_duplicate": (
        "No other Plex item is titled for this item's artist in the audit (or Plex no longer "
        "lists the item); audit again."
    ),
    "new_item": (
        "Plex added another item for this artist after the audit, and a merge without it would "
        "leave the artist listed twice; audit again."
    ),
    "membership_unreadable": "Plex did not list an item's tracks completely; nothing is merged.",
    "not_mergeable": "The artist's items cannot be merged here (see the blockers and reasons).",
}


# 0.9.9: items added this long before the artist list was read are looked at too: reading the list
# takes minutes, and the Plex server has its own clock. Known items are skipped by their key.
_ADDED_MARGIN_SECONDS: Final = 3_600
_READ_WORKERS: Final = 8


def _titled_for(title: str, key: str) -> bool:
    """The title spells the identity (or, as "Last, First", its name in order)."""

    if artist_spelling_key(title) == key:
        return True
    in_order = uninverted(title)
    return in_order is not None and artist_spelling_key(in_order) == key


def _state(item: PlexArtistDetails, tracks: Sequence[PlexTrackMembership]) -> dict[str, Any]:
    """What a confirmation binds of one artist item."""

    return {
        **item.document(),
        "track_count": len(tracks),
        "track_rating_keys": sorted((track.rating_key for track in tracks), key=rating_key_order),
        "album_rating_keys": sorted(
            {str(track.album_rating_key) for track in tracks if track.album_rating_key},
            key=rating_key_order,
        ),
    }


def _new_items(client: PlexClient, library_key: str, snapshot: _Snapshot) -> list[PlexArtist]:
    """0.9.9: the artist items Plex added after the artist list was read (one small request)."""

    known = {artist.rating_key for artist in snapshot.catalog.artists}
    since = max(0, int(snapshot.listed_at) - _ADDED_MARGIN_SECONDS)
    return [
        artist
        for artist in client.list_artists_added_since(library_key, since_epoch=since)
        if artist.rating_key not in known
    ]


class PlexArtistMergeOperations(PlexArtistRepairOperations):
    """Preview and execute merging an artist's duplicate Plex items (no Undo: see the note)."""

    merge_verify_delays_seconds: ClassVar[tuple[float, ...]] = (0.0, 0.5, 1.0, 2.0, 4.0, 8.0)

    # -- preview --------------------------------------------------------------------------------

    def preview_merge(self, rating_keys: Sequence[str]) -> dict[str, Any]:
        """Read every item of the named items' artists again; bind the merges' state and plans."""

        return self._planned_merges(rating_keys)[0]

    def _planned_merges(
        self, rating_keys: Sequence[str]
    ) -> tuple[dict[str, Any], list[dict[str, Any]], _Snapshot]:
        """The preview, its entries and the audit they come from."""

        keys = _rating_keys(rating_keys, maximum=MAX_MERGE_ITEMS)
        settings, client, mapper = self._context()
        snapshot, _cached = self._snapshot_about(settings, client, mapper, rating_keys=keys)
        planned = merge_settings(settings)
        identity_of = {
            member: identity_key
            for identity_key, plan in snapshot.result.merges.items()
            for member in plan.members
        }
        requested: dict[str, list[str]] = {}
        refused: list[dict[str, Any]] = []
        for key in keys:
            identity_key = identity_of.get(key)
            if identity_key is None:
                refused.append(
                    {
                        "rating_key": key,
                        "reason": "not_a_duplicate",
                        "message": REFUSAL_MESSAGES["not_a_duplicate"],
                    }
                )
                continue
            requested.setdefault(identity_key, []).append(key)
        groups: list[dict[str, Any]] = []
        try:
            # The audit can be ten minutes old: an item added since is no member of any plan.
            added = (
                _new_items(client, str(settings.plex_library_key), snapshot) if requested else []
            )
        except PlexIntegrationError as exc:
            raise ValueError(str(exc) or type(exc).__name__) from exc
        for identity_key, named in requested.items():
            newer = [
                artist.rating_key
                for artist in added
                if artist.title and _titled_for(artist.title, identity_key)
            ]
            if newer:
                refused.append(
                    {
                        "identity_id": f"k:{identity_key}",
                        "canonical": snapshot.result.merges[identity_key].canonical,
                        "rating_keys": named,
                        "requested_rating_keys": named,
                        "reason": "new_item",
                        "new_rating_keys": newer,
                        "message": REFUSAL_MESSAGES["new_item"],
                    }
                )
                continue
            try:
                entry = self._plan_group(client, mapper, snapshot, identity_key, settings=planned)
            except PlexIntegrationError as exc:
                refused.append(
                    {
                        "identity_id": f"k:{identity_key}",
                        "rating_keys": named,
                        "reason": "membership_unreadable",
                        "message": f"{REFUSAL_MESSAGES['membership_unreadable']} ({exc})",
                    }
                )
                continue
            if "refused" in entry:
                refused.append({**entry["refused"], "requested_rating_keys": named})
            else:
                groups.append({**entry, "requested_rating_keys": named})
        authority = {
            "operation": "plex.artists.merge",
            "server": settings.plex_server_url,
            "library_key": settings.plex_library_key,
            "settings": planned.document(),
            "groups": [entry["authority"] for entry in groups],
        }
        confirmation_id = _digest(authority) if groups else None
        document = {
            "confirmation_id": confirmation_id,
            "preview_id": confirmation_id,
            "groups": [
                {name: value for name, value in entry.items() if name != "authority"}
                for entry in groups
            ],
            "group_count": len(groups),
            "duplicate_count": sum(len(entry["duplicates"]) for entry in groups),
            "retitle_count": sum(entry["retitle"] is not None for entry in groups),
            "track_count": sum(entry["track_count"] for entry in groups),
            "refused": refused,
            "refused_count": len(refused),
            "settings": planned.document(),
            "plex_effects": MERGE_EFFECTS,
            "undo": {"available": False, "note": MERGE_UNDO_NOTE},
            "media_files_changed": False,
            "library_preferences_changed": False,
        }
        return document, groups, snapshot

    def _plan_group(
        self,
        client: PlexClient,
        mapper: PlexPathMapper,
        snapshot: _Snapshot,
        identity_key: str,
        *,
        settings: MergeSettings,
    ) -> dict[str, Any]:
        resolver = snapshot.resolver
        identity = resolver.identities[identity_key]
        audited = snapshot.result.merges[identity_key]
        details = {item.rating_key: item for item in client.read_artist_details(audited.members)}
        members: list[MergeMember] = []
        read: dict[str, tuple[PlexArtistDetails, tuple[PlexTrackMembership, ...]]] = {}
        for key in audited.members:
            item = details.get(key)
            if item is None or not item.title or not _titled_for(item.title, identity_key):
                continue  # gone, or retitled since the audit: no longer one of the artist's
            title = item.title
            tracks = client.list_artist_membership(key)
            inventory = read_inventory_index(
                self._service.session_factory,
                normalized_paths=[
                    normalize_path(Path(str(local)))
                    for track in tracks
                    for path in track.file_paths
                    if (local := mapper.to_windows(path)) is not None
                ],
                va_authority=self._service._settings().plex_various_artists_tag_authority,
            )
            catalog_item = next(
                (artist for artist in snapshot.catalog.artists if artist.rating_key == key), None
            )
            facts = item_facts(
                PlexArtistItem(
                    rating_key=key,
                    title=title,
                    guid=item.guid,
                    album_count=catalog_item.album_count if catalog_item else None,
                ),
                tracks,
                inventory=inventory,
                resolver=resolver,
                mapper=mapper,
                title=title,
                guid=item.guid,
            )
            members.append(
                MergeMember(
                    facts=facts,
                    classification=classify(
                        facts,
                        resolver.identities,
                        # 0.7.95 (ruling cg): an act's shorter billing is ok as it is.
                        release_billing=self._service._settings().artist_name_release_billing
                        == "release_credit",
                    ),
                    title_identity=title_identity(resolver, title, identity_key),
                    title_locked=item.title_locked and not self._locked_by_repair(key, title),
                    title_sort=item.title_sort,
                    title_sort_read=True,
                )
            )
            read[key] = (item, tracks)
        plan = plan_merge(identity, members, settings=settings)
        if not plan.mergeable:
            codes = [*plan.blockers, *(str(entry.get("code")) for entry in plan.refused)]
            return {
                "refused": {
                    "identity_id": f"k:{identity_key}",
                    "canonical": plan.canonical,
                    "canonical_source": plan.canonical_source,
                    # 0.7.68: why the two-or-more-agent-matches rule left the spelling.
                    "spelling_review": plan.document()["spelling_review"],
                    "notes": list(plan.notes),
                    "rating_keys": list(plan.members),
                    "reason": "not_mergeable",
                    "blockers": [
                        {"code": code, "message": MERGE_BLOCKER_MESSAGES.get(code, code)}
                        for code in plan.blockers
                    ],
                    "refused_items": list(plan.refused),
                    "message": "; ".join(
                        dict.fromkeys(
                            MERGE_BLOCKER_MESSAGES.get(code)
                            or next(
                                (
                                    str(entry.get("message"))
                                    for entry in plan.refused
                                    if entry.get("code") == code
                                ),
                                code,
                            )
                            for code in codes
                        )
                    ),
                }
            }

        primary = _state(*read[cast(str, plan.primary)])
        duplicates = [_state(*read[key]) for key in plan.duplicates]
        retitle = None if plan.retitle is None else plan.retitle.document()
        return {
            "identity_id": f"k:{identity_key}",
            "canonical": plan.canonical,
            # 0.7.65: the authority's source, or "agent_matched_item"; 0.7.68:
            # "musicbrainz_name" / "most_tracks" (plex_artist_merge_multi_match_spelling).
            "canonical_source": plan.canonical_source,
            "primary": primary,
            "primary_reason": plan.primary_reason,
            "primary_reason_text": PRIMARY_REASONS.get(str(plan.primary_reason)),
            "duplicates": duplicates,
            "refused_items": list(plan.refused),
            "retitle": retitle,
            "notes": list(plan.notes),
            "track_count": primary["track_count"]
            + sum(entry["track_count"] for entry in duplicates),
            "authority": {
                "identity_id": f"k:{identity_key}",
                "canonical": plan.canonical,
                "canonical_source": plan.canonical_source,
                "primary": primary,
                "duplicates": duplicates,
                "retitle": retitle,
            },
        }

    # -- execute --------------------------------------------------------------------------------

    def execute_merge(
        self,
        rating_keys: Sequence[str],
        *,
        confirmation_id: str,
        progress: Callable[[int, int, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Re-plan, refuse on any change, then journal, merge and verify each artist's items.

        0.8.22: ``is_cancelled`` is asked before each artist; a stopped merge says
        ``cancelled`` and lists the artists it did not start (``remaining_rating_keys``).
        0.9.9: an artist that changes while the others are merged is left out (``changed``).
        """

        preview, entries, snapshot = self._planned_merges(rating_keys)
        if preview["confirmation_id"] is None:
            raise ValueError("No selected artist item can be merged; nothing was sent to Plex.")
        if confirmation_id != preview["confirmation_id"]:
            raise ValueError(
                "Plex or the files changed since the preview (an item's title, sort title, guid, "
                "locks or tracks, the plan or the settings); nothing was merged. Preview again."
            )
        settings, client, _mapper = self._context()
        store = self._store()
        activity = WorkflowActivityEventStore(self._service.session_factory)
        batch_id = uuid4().hex
        scope = plural(len(entries), "Plex artist merge")
        activity.append(
            operation_kind="plex_sync",
            event_type="STARTED",
            source_path=scope,
            message=f"Plex artist merge started: {plural(len(entries), 'artist')}.",
            operation_id=batch_id,
        )
        outcomes: list[dict[str, Any]] = []
        remaining: list[dict[str, Any]] = []
        try:
            for index, entry in enumerate(entries, start=1):
                if is_cancelled is not None and is_cancelled():
                    remaining = entries[index - 1 :]
                    break
                outcomes.append(
                    self._still_as_confirmed(
                        client, str(settings.plex_library_key), snapshot, entry
                    )
                    or self._merge(client, store, entry, batch_id=batch_id, settings=settings)
                )
                if progress is not None:
                    progress(index, len(entries), str(entry["canonical"]))
        except Exception:
            activity.append(
                operation_kind="plex_sync",
                event_type="FAILED",
                source_path=scope,
                message="Plex artist merge stopped; media files were unchanged.",
                operation_id=batch_id,
            )
            raise
        finally:
            invalidate_plex_artist_cache()
            from beatneat.automation.artist_name_operations import (
                invalidate_artist_name_model_cache,
            )

            # The artist-name model lists Plex's artist items; merged ones are gone.
            invalidate_artist_name_model_cache()
        counts: dict[str, int] = {}
        for outcome in outcomes:
            counts[outcome["outcome"]] = counts.get(outcome["outcome"], 0) + 1
        activity.append(
            operation_kind="plex_sync",
            event_type="COMPLETED",
            source_path=scope,
            message=(
                f"Plex artist merge: {plural(counts.get('verified', 0), 'artist')} "
                "merged and verified, "
                f"{counts.get('unverified', 0)} not verified, {counts.get('failed', 0)} failed"
                + (
                    f", {counts['changed']} left out (changed since the confirmation)."
                    if "changed" in counts
                    else "."
                )
            ),
            operation_id=batch_id,
        )
        return {
            "batch_id": batch_id,
            "status": "completed" if counts.get("verified", 0) == len(outcomes) else "attention",
            "groups": outcomes,
            "group_count": len(outcomes),
            # Only what Plex merged: not the items of a refused or left-out artist.
            "merged_count": sum(
                len(outcome["merged_rating_keys"])
                for outcome in outcomes
                if outcome.get("steps_done")
            ),
            "outcome_counts": dict(sorted(counts.items())),
            "verified_count": counts.get("verified", 0),
            "unverified_count": counts.get("unverified", 0),
            "failed_count": counts.get("failed", 0),
            "changed_count": counts.get("changed", 0),
            "undo": {"available": False, "note": MERGE_UNDO_NOTE},
            "plex_effects": MERGE_EFFECTS,
            "media_files_changed": False,
            "library_preferences_changed": False,
            "next_action": "plex.artists.audit",
            **(
                {
                    "cancelled": True,
                    "remaining_count": len(remaining),
                    "remaining_rating_keys": [
                        key for entry in remaining for key in entry["requested_rating_keys"]
                    ],
                }
                if remaining
                else {}
            ),
        }

    @staticmethod
    def _outcome_of(entry: dict[str, Any]) -> dict[str, Any]:
        """What every outcome of an artist names."""

        return {
            "identity_id": entry["identity_id"],
            "canonical": entry["canonical"],
            "canonical_source": entry.get("canonical_source"),
            "primary_rating_key": str(entry["primary"]["rating_key"]),
            "operation_id": None,
            "title_before": entry["primary"].get("title"),
            "merged_rating_keys": [str(item["rating_key"]) for item in entry["duplicates"]],
        }

    def _still_as_confirmed(
        self, client: PlexClient, library_key: str, snapshot: _Snapshot, entry: dict[str, Any]
    ) -> dict[str, Any] | None:
        """0.9.9: None when the artist's items are still as they were confirmed, else the outcome:
        a merge has no Undo, and those before it can have taken long.

        Small requests, sent together: these items, the tracks of each, and what Plex added."""

        bound = {str(item["rating_key"]): item for item in (entry["primary"], *entry["duplicates"])}
        try:
            with ThreadPoolExecutor(
                max_workers=min(_READ_WORKERS, len(bound) + 2), thread_name_prefix="plex-artist-now"
            ) as executor:
                details = executor.submit(client.read_artist_details, list(bound))
                newer = executor.submit(_new_items, client, library_key, snapshot)
                tracks = {key: executor.submit(client.list_artist_membership, key) for key in bound}
                now = {item.rating_key: item for item in details.result()}
                same = now.keys() >= bound.keys() and not any(
                    artist.title
                    and _titled_for(artist.title, entry["identity_id"].partition(":")[2])
                    for artist in newer.result()
                )
                # The tracks of an item that is gone cannot be read, and don't matter.
                same = same and all(
                    _state(now[key], tracks[key].result()) == item for key, item in bound.items()
                )
        except (PlexIntegrationError, ValueError) as exc:
            message = str(exc) or type(exc).__name__
            return self._outcome_of(entry) | {
                "outcome": "failed",
                "message": "Plex did not list the artist's items just before the merge, so nothing "
                f"was merged: {message}",
            }
        if same:
            return None
        return self._outcome_of(entry) | {
            "outcome": "changed",
            "message": "Plex lists other items, titles or tracks than were confirmed; not merged.",
        }

    def _merge(
        self,
        client: PlexClient,
        store: PlexArtistRepairEventStore,
        entry: dict[str, Any],
        *,
        batch_id: str,
        settings: UserSettings,
    ) -> dict[str, Any]:
        primary = cast(dict[str, Any], entry["primary"])
        key = str(primary["rating_key"])
        duplicates = cast(list[dict[str, Any]], entry["duplicates"])
        duplicate_keys = [str(item["rating_key"]) for item in duplicates]
        expected = sorted(
            {
                *cast(list[str], primary["track_rating_keys"]),
                *(track for item in duplicates for track in item["track_rating_keys"]),
            },
            key=rating_key_order,
        )
        before = {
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
        }
        retitle = None if entry.get("retitle") is None else _step_from(entry["retitle"])
        operation_id = uuid4().hex
        label = str(entry["canonical"])
        outcome = self._outcome_of(entry) | {"operation_id": operation_id}
        steps = [{"kind": "merge", "duplicate_rating_keys": duplicate_keys}]
        if retitle is not None:
            steps.append(retitle.document())
        try:
            store.append(
                operation_id=operation_id,
                event_type="STARTED",
                artist_rating_key=key,
                message=(
                    f"Merging {plural(len(duplicate_keys), 'duplicate Plex artist item')} "
                    f"into {key} ({label})."
                ),
                details={
                    "kind": "merge",
                    "batch_id": batch_id,
                    "library_key": settings.plex_library_key,
                    "class": "duplicate_items",
                    "identity_id": entry["identity_id"],
                    "canonical": entry["canonical"],
                    "canonical_source": entry.get("canonical_source"),
                    "before": before,
                    "track_rating_keys": primary["track_rating_keys"],
                    "album_rating_keys": primary.get("album_rating_keys", []),
                    "duplicates": duplicates,
                    "expected_track_rating_keys": expected,
                    "primary_reason": entry.get("primary_reason"),
                    "steps": steps,
                    "settings": merge_settings(settings).document(),
                    "undo": MERGE_UNDO_NOTE,
                },
            )
        except ValueError as exc:  # no durable intent, so no request either
            return outcome | {
                "operation_id": None,
                "outcome": "failed",
                "message": f"Not journaled, so not merged: {exc}",
            }
        try:
            self._service._run_plex_mutation(client.merge_metadata_items, key, duplicate_keys)
        except (PlexIntegrationError, ValueError) as exc:
            message = str(exc) or type(exc).__name__
            store.append(
                operation_id=operation_id,
                event_type="FAILED",
                artist_rating_key=key,
                message=f"Plex refused the artist merge into {key}: {message}",
                details={"error": message, "steps_done": []},
            )
            return outcome | {"outcome": "failed", "message": message}
        record = {
            "kind": "merge",
            "primary_rating_key": key,
            "merged_rating_keys": duplicate_keys,
            "merged_items": [
                {name: value for name, value in item.items() if name != "track_rating_keys"}
                for item in duplicates
            ],
            "expected_track_count": len(expected),
        }
        store.append(
            operation_id=operation_id,
            event_type="STEP",
            artist_rating_key=key,
            message=f"Plex accepted merging {', '.join(duplicate_keys)} into {key}.",
            details={"step": record},
        )
        merged, findings = self._verify_merge(
            client,
            key,
            guid=primary.get("guid"),
            duplicate_keys=duplicate_keys,
            expected=expected,
        )
        done: list[dict[str, Any]] = [record]
        if merged and retitle is not None:
            try:
                done.append(
                    self._retitle(
                        client,
                        store,
                        operation_id,
                        key,
                        str(settings.plex_library_key),
                        retitle,
                        before,
                    )
                )
            except (PlexIntegrationError, ValueError) as exc:
                message = str(exc) or type(exc).__name__
                store.append(
                    operation_id=operation_id,
                    event_type="FAILED",
                    artist_rating_key=key,
                    message=f"Merged; Plex refused setting the title {retitle.title!r}: {message}",
                    details={"error": message, "steps_done": ["merge"], "merge": findings},
                )
                return outcome | {
                    "outcome": "failed",
                    "message": f"Merged and verified, but the title was not set: {message}",
                    "steps_done": done,
                    "verification": {"merge": findings},
                }
            title_ok, title_findings = self._verify_title(client, key, retitle, before)
            findings = {"merge": findings, "title": title_findings}
            verified = title_ok
        else:
            verified = merged
            findings = {"merge": findings}
            if not merged and retitle is not None:
                findings["title"] = {"skipped": "The merge was not verified; the title is left."}
        store.append(
            operation_id=operation_id,
            event_type="VERIFIED" if verified else "UNVERIFIED",
            artist_rating_key=key,
            message=(
                f"{label!r}: one artist item ({key}) holds all "
                f"{plural(len(expected), 'track')} with unchanged rating keys."
                if verified
                else f"{label!r}: Plex accepted the merge; a fresh read does not show all of it."
            ),
            details={"verification": findings},
        )
        return outcome | {
            "outcome": "verified" if verified else "unverified",
            "steps_done": done,
            "verification": findings,
        }

    def _verify_merge(
        self,
        client: PlexClient,
        primary: str,
        *,
        guid: object,
        duplicate_keys: Sequence[str],
        expected: Sequence[str],
    ) -> tuple[bool, dict[str, Any]]:
        """The duplicates are gone; the primary keeps its guid and holds every track."""

        findings: dict[str, Any] = {}
        verified = False
        for delay in type(self).merge_verify_delays_seconds:
            if delay > 0:
                time.sleep(delay)
            try:
                present = {
                    item.rating_key: item
                    for item in client.read_artist_details([primary, *duplicate_keys])
                }
                held = (
                    {track.rating_key for track in client.list_artist_membership(primary)}
                    if primary in present
                    else set()
                )
            except (PlexIntegrationError, ValueError) as exc:
                findings = {"error": str(exc) or type(exc).__name__}
                continue
            current = present.get(primary)
            missing = sorted(set(expected) - held, key=rating_key_order)
            findings = {
                "primary_present": current is not None,
                "primary_title": None if current is None else current.title,
                "primary_guid_unchanged": current is not None and current.guid == guid,
                "duplicates_remaining": [key for key in duplicate_keys if key in present],
                "track_count": len(held),
                "expected_track_count": len(expected),
                "missing_track_rating_keys": missing[:100],
                "tracks_kept_rating_keys": not missing,
            }
            verified = bool(
                findings["primary_present"]
                and findings["primary_guid_unchanged"]
                and not findings["duplicates_remaining"]
                and not missing
            )
            if verified:
                break
        return verified, findings

    def _verify_title(
        self, client: PlexClient, key: str, step: RepairStep, before: dict[str, Any]
    ) -> tuple[bool, dict[str, Any]]:
        findings: dict[str, Any] = {}
        verified = False
        for delay in type(self).verify_delays_seconds:
            if delay > 0:
                time.sleep(delay)
            try:
                item = next(iter(client.read_artist_details([key])), None)
            except (PlexIntegrationError, ValueError) as exc:
                findings = {"error": str(exc) or type(exc).__name__}
                continue
            title_ok = item is not None and item.title == step.title
            lock_ok = item is not None and item.title_locked == step.lock
            sort_ok, omitted = _sort_as_planned(item, step, before)
            findings = {
                "item": None if item is None else item.document(),
                "title_set": title_ok,
                "title_lock_set": lock_ok,
                "sort_title_set": sort_ok,
                "sort_title_omitted_equal_to_title": omitted,
            }
            verified = title_ok and lock_ok and sort_ok
            if verified:
                break
        return verified, findings


__all__ = ["MERGE_EFFECTS", "MERGE_UNDO_NOTE", "PlexArtistMergeOperations"]
