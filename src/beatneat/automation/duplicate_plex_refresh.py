"""Refresh Plex observations for the stable inventory records in a saved comparison."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from beatneat.application.plex_integration import PlexClient, PlexPathMapper, plex_path_match_key
from beatneat.automation.duplicate_plex_snapshot import (
    PlexFact,
    PlexFactIdentity,
    PlexFactsScope,
    PlexFactsStore,
)
from beatneat.automation.duplicate_user_data_operations import _rating_keys
from beatneat.config import UserSettings
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.settings_repository import (
    plex_configuration_digest,
    plex_configuration_signature,
)
from beatneat.domain.library import LibraryPlexSource

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

OPERATION = "library.duplicates.plex_facts.refresh"
_CHUNK = 64
_TITLE = "Reading Plex ratings, plays and playlists"


@dataclass(frozen=True, slots=True)
class _Candidate:
    identity: PlexFactIdentity
    path: str


def configuration_key(settings: UserSettings) -> str | None:
    if not settings.plex_enabled:
        return None
    try:
        return plex_configuration_digest(plex_configuration_signature(settings))
    except ValueError:
        return None


def library_plex_source(settings: UserSettings, data_dir: Path | None) -> LibraryPlexSource | None:
    if data_dir is None:
        return None
    configuration = configuration_key(settings)
    return LibraryPlexSource(data_dir, configuration) if configuration is not None else None


def _require_comparison(page: dict[str, Any], comparison_id: str) -> None:
    if page.get("comparison_id") != comparison_id or page.get("stale"):
        raise ValueError("Compare copies again before reading Plex facts for these groups.")


def _require_cache_writer(service: AutomationService) -> None:
    if not service.derived_writes_allowed():
        raise ValueError("The active database writer is required to store a Plex snapshot.")


def _saved_targets(
    service: AutomationService, comparison_id: str, stopped: Callable[[], bool]
) -> tuple[dict[int, _Candidate], dict[int, set[str]]] | None:
    candidates: dict[int, _Candidate] = {}
    groups: dict[int, set[str]] = {}
    offset: int | None = 0
    while offset is not None:
        if stopped():
            return None
        page = service.audit_duplicate_copies(patterns="saved", limit=1000, offset=offset)
        _require_comparison(page, comparison_id)
        for group in page["items"]:
            for member in group["members"]:
                member_id = member["record_id"]
                path = member["path"]
                identity = PlexFactIdentity(
                    member_id,
                    normalize_path(Path(path)),
                    member["size_bytes"],
                    member["modified_time_ns"],
                )
                target = _Candidate(identity, path)
                if member_id in candidates and candidates[member_id] != target:
                    raise ValueError("The saved comparison contains inconsistent track identities.")
                candidates[member_id] = target
                groups.setdefault(member_id, set()).add(group["group_id"])
        offset = page["next_offset"]
    return candidates, groups


def _valid(service: AutomationService, targets: Sequence[_Candidate]) -> list[_Candidate]:
    model = InventoryRecordModel
    with service.session_factory() as session:
        rows = session.execute(
            select(model.id, model.normalized_path, model.size_bytes, model.modified_time_ns).where(
                model.id.in_(target.identity.inventory_id for target in targets)
            )
        )
        current = {row.id: PlexFactIdentity(*row) for row in rows}
    return [
        target for target in targets if current.get(target.identity.inventory_id) == target.identity
    ]


def _fetch(
    service: AutomationService,
    client: PlexClient,
    mapper: PlexPathMapper,
    library_key: str,
    targets: Sequence[_Candidate],
) -> tuple[PlexFact, ...]:
    current = _valid(service, targets)
    keys = _rating_keys(client, mapper, library_key, [target.path for target in current])
    if not keys:
        return ()
    evidence = {
        item.rating_key: (item, frozenset(plex_path_match_key(path) for path in paths))
        for item, paths in client.read_user_data_with_parts(sorted(set(keys.values())))
    }
    facts = []
    for target in _valid(service, current):
        key = keys.get(target.identity.normalized_path)
        saved = evidence.get(key)
        if key is None or saved is None:
            continue
        item, paths = saved
        if plex_path_match_key(mapper.to_plex(target.path)) in paths:
            facts.append(
                PlexFact(target.identity, key, item.guid, item.user_rating, item.view_count)
            )
    return tuple(facts)


def read_copy_facts(
    service: AutomationService,
    configuration: str,
    copies: Sequence[tuple[PlexFactIdentity, str]],
) -> tuple[PlexFact, ...]:
    """Current ratings and plays for the visible copies. No cache or playlist changes."""
    if not copies:
        return ()
    settings, client, mapper = service._configured_plex()
    if configuration_key(settings) != configuration:
        return ()
    status = client.status()
    if (
        not status.authenticated
        or not status.machine_identifier
        or status.machine_identifier == "unknown"
    ):
        return ()
    facts: list[PlexFact] = []
    for chunk in batched(copies, _CHUNK):
        candidates = [
            _Candidate(identity, path)
            for identity, path in chunk
            if normalize_path(Path(path)) == identity.normalized_path
        ]
        facts.extend(_fetch(service, client, mapper, str(settings.plex_library_key), candidates))
    final = client.status()
    if (
        not final.authenticated
        or final.machine_identifier != status.machine_identifier
        or configuration_key(service._settings()) != configuration
    ):
        return ()
    return tuple(facts)


def refresh_duplicate_plex_facts(
    service: AutomationService,
    comparison_id: str,
    *,
    progress: Callable[[int, int, str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> dict[str, int | str | bool]:
    """Read from Plex in bounded chunks. Neither filtering nor draft reads contact it."""

    def stopped() -> bool:
        return is_cancelled is not None and is_cancelled()

    _require_cache_writer(service)
    targets_and_groups = _saved_targets(service, comparison_id, stopped)
    if targets_and_groups is None or stopped():
        return {"stopped": True, "read": 0, "total": 0}
    candidates, groups_by_track = targets_and_groups
    settings, client, mapper = service._configured_plex()
    status = client.status()
    if not status.authenticated or status.machine_identifier == "unknown":
        raise ValueError("Verify the configured Plex server before refreshing these facts.")
    library = str(settings.plex_library_key)
    configuration = configuration_key(settings)
    if configuration is None:
        raise ValueError("Finish setting up Plex before reading these facts.")
    scope = PlexFactsScope(comparison_id, status.machine_identifier, library, configuration)
    store = PlexFactsStore(service.paths.cache_dir)
    refresh = store.open_refresh(scope)
    targets = sorted(candidates)
    position = bisect_right(targets, refresh.cursor)
    playlist_keys = {playlist.rating_key for playlist in client.list_static_audio_playlists()}
    total = len(targets) + len(playlist_keys) + 1

    def report(done: int) -> None:
        if progress is not None:
            progress(done, total, _TITLE)

    report(position)
    for batch in batched(targets[position:], _CHUNK):
        if stopped():
            return {"stopped": True, "read": position, "total": total}
        facts = _fetch(service, client, mapper, library, [candidates[key] for key in batch])
        _require_cache_writer(service)
        refresh = store.checkpoint(refresh, facts, batch[-1])
        position += len(batch)
        report(position)

    staged = store.staged(refresh)
    member_keys: dict[tuple[str, tuple[str, ...]], list[PlexFact]] = {}
    for fact in staged:
        inventory_id = fact.identity.inventory_id
        match_key = plex_path_match_key(mapper.to_plex(candidates[inventory_id].path))
        member_keys.setdefault((fact.rating_key, match_key), []).append(fact)
    observed_playlists = store.staged_playlist_keys(refresh).intersection(playlist_keys)
    position += len(observed_playlists)
    report(position)
    for playlist_key in sorted(playlist_keys - observed_playlists):
        if stopped():
            return {"stopped": True, "read": position, "total": total}
        found: set[int] = set()
        for entry in client.list_playlist_items(playlist_key):
            for entry_path in entry.file_paths:
                found.update(
                    fact.identity.inventory_id
                    for fact in member_keys.get(
                        (entry.rating_key, plex_path_match_key(entry_path)), ()
                    )
                    if entry.guid is None or entry.guid == fact.guid
                )
        _require_cache_writer(service)
        store.checkpoint_playlist(refresh, playlist_key, found)
        position += 1
        report(position)

    if stopped():
        return {"stopped": True, "read": position, "total": total}
    _require_comparison(service.audit_duplicate_copies(patterns="saved", limit=1), comparison_id)
    if configuration_key(service._settings()) != scope.configuration:
        raise ValueError("Plex settings changed while reading these facts. Refresh again.")
    final_status = client.status()
    if not final_status.authenticated or final_status.machine_identifier != scope.server_id:
        raise ValueError("The Plex server changed while reading these facts. Refresh again.")
    playlist_counts = store.staged_playlist_counts(refresh, playlist_keys)
    marked = {
        group
        for fact in staged
        if (fact.rating or 0) > 0 or playlist_counts.get(fact.identity.inventory_id, 0) > 0
        for group in groups_by_track[fact.identity.inventory_id]
    }
    _require_cache_writer(service)
    store.publish(refresh, playlist_counts, marked)
    report(total)
    return {
        "comparison_id": comparison_id,
        "stopped": False,
        "read": len(staged),
        "total": total,
        "matching": len(marked),
    }
