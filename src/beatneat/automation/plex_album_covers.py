"""The comparison's part of "one cover for each album" (0.9.10; ``application/plex_album_covers``).

Only albums with a cover to talk about are looked at: those of which a compared file has another
cover than Plex. The rule needs all files of the album, also those that were not compared: they
come from Library, and Plex says which of them it lists in that album.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import select

from beatneat.application.plex_album_covers import AlbumCover, album_cover
from beatneat.application.plex_integration import PlexClient, PlexIntegrationError, PlexTrack
from beatneat.automation.plex_sync_members import SyncMembers
from beatneat.db.folded_text import folded_name
from beatneat.db.inventory_scope import library_files
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.folder_trust import trusted_folder

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

type _Group = tuple[str, str, str]  # ("plex", its key, "") or ("files", folder, album title)
_TITLES: Final = 400


@dataclass(frozen=True, slots=True)
class _Beside:
    """A file of the album that was not compared."""

    path: Path
    size_bytes: int
    modified_time_ns: int


def settle_album_covers(
    service: AutomationService,
    client: PlexClient,
    mapper: Any,
    *,
    records: Sequence[Any],
    mapped: Mapping[str, str],
    tracks_by_path: Mapping[str, PlexTrack],
    equivalence: MutableMapping[str, bool | None],
    findings: Mapping[str, Mapping[str, Any]],
    trusted_tag_folders: Sequence[str] = (),
    index: SyncMembers | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> dict[str, dict[str, Any]]:
    """{file: what the comparison says} for each compared file whose cover is not its album's.

    ``equivalence`` is corrected for the others: a file that has the album's cover equals Plex as
    soon as one of them does. Two copies of one picture can lie a little apart, and a sync sends
    only one of them."""

    from beatneat.automation.service import _plex_path_key

    groups: dict[_Group, list[Any]] = {}
    for record in records:
        track = tracks_by_path.get(_plex_path_key(mapped[str(record.path)]))
        if record.artwork_count and track is not None and _words(record.album):
            groups.setdefault(_group(record, track), []).append(record)
    open_groups = {
        group: held
        for group, held in groups.items()
        if any(equivalence.get(str(one.path)) is False or str(one.path) in findings for one in held)
    }
    if not open_groups:
        return {}
    others = _files_not_compared(service, open_groups, {str(record.path) for record in records})
    by_path: dict[tuple[str, str], list[_Beside]] = {}
    by_folder: dict[tuple[str, str], list[_Beside]] = {}
    for title, files in others.items():
        for file in files:
            if is_cancelled and is_cancelled():
                return {}
            by_folder.setdefault((title, str(file.path.parent).casefold()), []).append(file)
            if mapper is not None and (path := _plex_path_of(mapper, file.path)):
                by_path.setdefault((title, path), []).append(file)
    needing = sum(
        group[0] == "plex" and _words(held[0].album) in others
        for group, held in open_groups.items()
    )
    grouped = index is not None and index.grouped(client, needing)
    left_out: dict[str, dict[str, Any]] = {}
    newly_read = 0
    for group, held in open_groups.items():
        if is_cancelled is not None and is_cancelled():
            break
        kind, key, _ = group
        title = _words(held[0].album)
        members = list(held)
        if kind == "files":
            members.extend(by_folder.get((title, key), ()))
        elif title in others:
            listed = _album_paths(client, key, index if grouped else None)
            if listed is None:
                for record in held:
                    left_out[str(record.path)] = {"membership_unread": True}
                continue
            for path in listed:
                members.extend(by_path.get((title, path), ()))
        prints, read = service._local_cover_fingerprints(members)
        newly_read += read
        covers = [(path, cover) for path, cover in prints.items() if cover is not None]
        trusted = frozenset(
            path
            for path, _ in covers
            if trusted_tag_folders and trusted_folder(Path(path), trusted_tag_folders)
        )
        found = album_cover(covers, trusted=trusted)
        if found.covers > 1 and not trusted:
            folders = {Path(record.path).parent for record in members}
            first = tracks_by_path[_plex_path_key(mapped[str(held[0].path)])]
            found = album_cover(
                covers,
                cover_files=_cover_files(service, folders),
                poster=service._known_poster_fingerprint(first.artwork_path),
            )
        compared = {str(record.path) for record in held}
        chosen = found.files & compared
        if any(equivalence.get(path) is True for path in chosen) and not any(
            path in findings for path in chosen
        ):
            equivalence.update(dict.fromkeys(chosen, True))
        if found.covers > 1:
            said = _document(found, held[0], len(covers))
            has_cover = {path for path, _cover in covers}
            left_out.update((path, said) for path in (compared & has_cover) - found.files)
    if newly_read:
        service._persist_plex_artwork_fingerprint_cache()
    return left_out


def leave_album_cover(item: dict[str, Any], said: dict[str, Any]) -> None:
    """The file has another cover than its album: that is no difference to Plex, and no sync
    sends it."""

    differences = {key: value for key, value in item["differences"].items() if key != "artwork"}
    item["differences"] = differences
    item.pop("poster_finding", None)
    if said.get("chosen_by") == "trusted_conflict":
        item["status"] = "different"
    elif item["status"] == "different" and not differences:
        item["status"] = "synchronized"
    if said.get("membership_unread"):
        item["artwork_content_status"] = "membership_unread"
        return
    item["artwork_content_status"] = "other_album_cover"
    item["album_cover"] = said


def _document(found: AlbumCover, record: Any, files: int) -> dict[str, Any]:
    return {
        "album": record.album,
        "album_artist": record.album_artist or record.artist,
        "folder": str(Path(record.path).parent),
        "covers": found.covers,
        "files": files,
        "files_with_the_cover": len(found.files),
        "chosen_by": found.chosen_by,
    }


def _words(value: str | None) -> str:
    return folded_name(value or "")


def _group(record: Any, track: PlexTrack) -> _Group:
    """The album of Plex that holds the file; for one that a sync moves, its files' folder."""

    if track.parent_rating_key and _words(track.album) == _words(record.album):
        return ("plex", track.parent_rating_key, "")
    return ("files", str(Path(record.path).parent).casefold(), _words(record.album))


def _files_not_compared(
    service: AutomationService, groups: Mapping[_Group, Sequence[Any]], compared: set[str]
) -> dict[str, list[_Beside]]:
    """{album title: the files of Library that carry it and a cover, and were not compared}."""

    row = InventoryRecordModel
    fields = (row.album, row.path, row.size_bytes, row.modified_time_ns)
    beside: dict[str, list[_Beside]] = {}
    with service.session_factory() as session:
        eligible = library_files(session)
        for some in batched(sorted({r.album for held in groups.values() for r in held}), _TITLES):
            of_the_album = select(*fields).where(
                row.album.in_(some), row.artwork_count > 0, *eligible
            )
            for album, path, size, modified in session.execute(of_the_album):
                if path not in compared:
                    beside.setdefault(_words(album), []).append(_Beside(Path(path), size, modified))
    return beside


def _album_paths(
    client: PlexClient,
    key: str,
    index: SyncMembers | None,
) -> set[str] | None:
    """None means that Plex could not tell us, distinct from a successful empty listing."""

    from beatneat.automation.service import _plex_path_key

    if index is not None:
        if not index.ready or key not in index.albums:
            return None
        return {_plex_path_key(path) for path in index.albums[key]}
    list_tracks = getattr(client, "list_album_tracks", None)
    if not callable(list_tracks):
        return None
    try:
        return {_plex_path_key(track.file_path) for track in list_tracks(key)}
    except (PlexIntegrationError, ValueError):
        return None


def _plex_path_of(mapper: Any, path: Path) -> str:
    from beatneat.automation.service import _plex_path_key

    try:
        return _plex_path_key(mapper.to_plex(path))
    except ValueError:
        return ""  # outside the mapped folder: not in this library


def _cover_files(service: AutomationService, folders: Iterable[Path]) -> list[str]:
    """The fingerprints of the cover files beside an album that has its folder for itself."""

    art = service._folder_art()
    images = [
        image
        for _key, analysis in sorted(art._cached_analyses(folders).items())
        if analysis is not None and analysis.classification == "single_album"
        for image in analysis.art_files
        if image.kind == "plex_poster"
    ]
    prints = art._folder_image_fingerprints(images)
    return [prints[str(image.path)][0] for image in images if str(image.path) in prints]


__all__ = ["leave_album_cover", "settle_album_covers"]
