"""The artist changes that Plex artist items makes, not a sync (0.9.10).

A sync gives a song another album artist by filing it again under that name. While Plex shows
every song of an artist under a name of its own (its online match says so, or somebody renamed the
artist there), that doesn't help: Plex finds the same artist again and keeps its name. Only a repair
of the artist item changes it, so a preview names these changes apart (``plex_artist_changes``)
and Sync to Plex neither ticks nor sends them.

A change belongs there when all of this holds; every other album artist is an ordinary change:

* Plex has read the file since it was last written, so the other name is Plex's own;
* every song that Plex lists under the artist is a file of Library with the same album artist;
* Plex has no artist of that name yet, which a sync could file the songs under.

Songs whose own tags agree while their artist item has another name belong there too.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING, Any

from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    PlexTrack,
    _plex_artist_key,
    plex_artist_names_equal,
)
from beatneat.automation.plex_sync_members import SyncMembers
from beatneat.db.inventory_scope import normalize_path

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService


def plex_read_the_file(record: Any, track: PlexTrack | None) -> bool:
    """Whether Plex has read the file, or was told about it, since it was last written."""

    if track is None or track.updated_at is None:
        return False
    return track.updated_at * 1_000_000_000 >= int(record.modified_time_ns)


def artist_item_changes(
    service: AutomationService,
    client: PlexClient,
    mapper: Any,
    *,
    library_key: str,
    items: Sequence[Mapping[str, Any]],
    checks: Sequence[Mapping[str, Any]],
    own_names: Collection[str],
    members: SyncMembers | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> list[dict[str, Any]]:
    """The artists of Plex to repair, with the files whose album artist waits for it.

    ``checks`` are the artists that do not name their songs' album artist (the preview's
    ``artist_container_checks``), ``own_names`` the files for which Plex shows a name of its own
    (:func:`plex_read_the_file`)."""

    differing: dict[str, list[Mapping[str, Any]]] = {}
    for item in items:
        key = item.get("artist_rating_key")
        if "album_artist" in (item.get("differences") or ()) and isinstance(key, str) and key:
            differing.setdefault(key, []).append(item)
    waiting = {_path(item) for held in differing.values() for item in held}
    found = [
        dict(check, paths=agreeing)
        for check in checks
        if (agreeing := [path for path in check["paths"] if path not in waiting])
    ]
    asked = [
        (key, held, name)
        for key, held in differing.items()
        if all(_path(item) in own_names for item in held)
        and (name := _one_name(held)) is not None
        and not service._various_artists_named(name, _in_plex(held))
    ]

    if asked:
        whole = _whole_artists(
            service,
            client,
            mapper,
            members or SyncMembers(library_key, is_cancelled),
            {key: name for key, _held, name in asked},
        )
        found += [
            {
                "artist_rating_key": key,
                "plex_artist": _in_plex(held),
                "expected_album_artist": name,
                "paths": [_path(item) for item in held],
            }
            for key, held, name in asked
            if key in whole
        ]
    return found


def _whole_artists(
    service: AutomationService,
    client: PlexClient,
    mapper: Any,
    members: SyncMembers,
    asked: dict[str, str],
) -> set[str]:
    """Only the preview. A later unmatch must prove membership afresh."""

    from beatneat.application.release_policy import VA_ORIGINAL_MARKER
    from beatneat.automation.service import _plex_album_owner
    from beatneat.db.review_repository import IdentificationReviewRepository

    stopped = members.cancelled
    if stopped and stopped():
        return set()
    if not members.grouped(client, len(asked)):
        return {
            key
            for key, name in asked.items()
            if not (stopped and stopped())
            and service._plex_artist_members_blocker(client, mapper, key, name) is None
            and not (stopped and stopped())
            and _named(client, members.library, name) is False
        }
    if not members.ready or not callable(getattr(client, "list_artists", None)):
        return set()
    try:
        names = {
            _plex_artist_key(artist.title)
            for artist in client.list_artists(members.library, is_cancelled=stopped)
        }
    except (PlexIntegrationError, ValueError):
        return set()
    candidates: set[str] = set()
    owners: dict[Path, set[str]] = {}
    for key, name in asked.items():
        if stopped and stopped():
            return set()
        files = members.artists.get(key)
        if not files or _plex_artist_key(name) in names:
            continue
        for file in files:
            path = mapper.to_windows(file)
            if path is None:
                break
            owners.setdefault(Path(path), set()).add(key)
        else:
            candidates.add(key)
    authority = service._settings().plex_various_artists_tag_authority
    for paths in batched(owners, 500):
        if stopped and stopped():
            return set()
        try:
            records = service._inventory_records(list(paths), maximum=None)
        except ValueError:
            # A missing file disqualifies its artist alone.
            records = [record for _, record in service._library_records(paths, maximum=None)]
        with service.session_factory() as session:
            originals = IdentificationReviewRepository(session).paths_with_applied_marker(
                paths, VA_ORIGINAL_MARKER
            )
        for path, record in zip(paths, records, strict=True):
            if record is None:
                candidates.difference_update(owners[path])
                continue
            owner = _plex_album_owner(
                record.album_artist,
                record.artist,
                various_original=normalize_path(path) in originals,
                compilation=None,
                authority=authority,
            )
            for key in owners[path]:
                if not plex_artist_names_equal(owner, asked[key]):
                    candidates.discard(key)
    return candidates


def fields_without(
    paths: Iterable[Any],
    left_out: Mapping[Any, Collection[str]] | None,
    allowed: Collection[str],
) -> dict[str, set[str]]:
    """{file: the fields that a sync may change}, for a sync that leaves out some of them (empty:
    it leaves out none)."""

    from beatneat.db.inventory_scope import normalize_path

    if not left_out:
        return {}
    without = {normalize_path(path): set(fields) for path, fields in left_out.items()}
    return {
        key: set(allowed) - without.get(key, set())
        for key in (normalize_path(path) for path in paths)
    }


def _path(item: Mapping[str, Any]) -> str:
    return str(item.get("source_path", ""))


def _in_plex(items: Sequence[Mapping[str, Any]]) -> str:
    value = items[0]["differences"]["album_artist"]
    return str(value[1] if isinstance(value, (list, tuple)) and len(value) == 2 else "")


def _one_name(items: Sequence[Mapping[str, Any]]) -> str | None:
    """The album artist that all these files say, or None when they say several."""

    names = {
        str((item.get("effective_expected") or {}).get("album_artist") or "") for item in items
    }
    return names.pop() or None if len(names) == 1 else None


def _named(client: PlexClient, library_key: str, name: str) -> bool | None:
    """Whether Plex lists an artist of this name (None: it doesn't say)."""

    ask = getattr(client, "has_artist_named", None)
    if not callable(ask):
        return None
    try:
        return bool(ask(library_key, name))
    except (PlexIntegrationError, ValueError):
        return None


__all__ = ["artist_item_changes", "fields_without", "plex_read_the_file"]
