"""Read the places an Inbox Undo would leave pointing at songs outside the library."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from beatneat.application.intake_inbox import is_manual_lane
from beatneat.application.playlist_add_files import FilePlaylists
from beatneat.application.playlist_additions import InboxUndo
from beatneat.application.plex_integration import PlexIntegrationError, plex_path_match_key
from beatneat.automation.playlist_add_programs import Plex

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.config import UserSettings

type Doc = dict[str, Any]


def departing(service: AutomationService, tracks: Sequence[Doc]) -> dict[Path, str]:
    """Only moves back out of music. A restored copy at the same name keeps its places."""
    songs = {}
    roots = None
    for track in tracks:
        move = track["done"].get("file")
        current, original = Path(track["current"]), Path(track["original"])
        if not move or current == original or move.get("copy") == "leave":
            continue
        if move.get("copy") == "replace" and current == Path(track["copy_choice"]["library_path"]):
            continue
        if roots is None:
            roots = service._library_root_paths()
        if not is_manual_lane(original, roots):
            songs[current] = track.get("tags_read", {}).get("title") or current.stem
    return songs


def _places(
    program: str, key: str, name: str, counts: Counter[Path], songs: dict[Path, str]
) -> list[Doc]:
    return [
        dict(
            program=program,
            playlist_id=key,
            playlist=name,
            path=str(path),
            title=songs[path],
            count=count,
        )
        for path, count in counts.items()
        if count > 0
    ]


def _plex(
    service: AutomationService,
    songs: dict[Path, str],
    readings: Sequence[InboxUndo],
    entries: list[Doc],
    unchecked: set[str],
) -> None:
    # The removal preview already has the exact playlist entries, even for repeated songs.
    # Reuse that connection and reading. A matching song ID alone never identifies a removal.
    saved = {
        r.plan["key"]: (r.program, r.plan)
        for r in readings
        if r.plan and isinstance(r.program, Plex)
    }
    program = next((item[0] for item in saved.values()), None)
    if program:
        client, mapper = program.client, program.mapper
    else:
        _, client, mapper = service._configured_plex()
    paths = {}
    for song in songs:
        try:
            paths[plex_path_match_key(mapper.to_plex(song))] = song
        except PlexIntegrationError:
            unchecked.add("plex")
    for playlist in client.list_playlists():
        if playlist.smart:
            continue
        key = playlist.rating_key
        removed: set[str] = set()
        if program and key in saved and saved[key][0].scope == program.scope:
            source, plan = saved[key]
            rows = source.reading
            removed = set(plan["remove"])
        else:
            rows = client.list_playlist_items(key)
        if playlist.leaf_count is not None and playlist.leaf_count != len(rows):
            unchecked.add("plex")
        counts: Counter[Path] = Counter()
        for item in rows:
            if str(item.playlist_item_id) in removed:
                continue
            if not item.file_paths:
                unchecked.add("plex")
            counts.update(
                {paths[k] for p in item.file_paths if (k := plex_path_match_key(p)) in paths}
            )
        entries.extend(_places("plex", key, playlist.title, counts, songs))


def _server(
    service: AutomationService,
    name: str,
    songs: dict[Path, str],
    readings: Sequence[InboxUndo],
    entries: list[Doc],
    unchecked: set[str],
) -> None:
    from beatneat.automation.playlist_add_operations import additions

    saved = {
        r.plan["key"]: (r.program, r.plan)
        for r in readings
        if r.program and r.plan and r.plan["request"]["program"] == name
    }
    program = (
        next(iter(saved.values()))[0]
        if saved
        else additions(service, {}).connect({"program": name})
    )
    targets = program.playlists()
    resolved = program.resolve([str(p) for p in songs])
    paths = {item: Path(path) for path, item in resolved.items()}
    if len(paths) != len(songs):
        unchecked.add(name)
    for target in targets:
        if target.smart:
            continue
        removed: set[str] = set()
        if target.key in saved and saved[target.key][0].scope == program.scope:
            plan = saved[target.key][1]
            rows = plan["before"]
            removed = set(plan["remove"])
        else:
            rows = program.read(target.key)
        if target.count is not None and target.count != len(rows):
            unchecked.add(name)
        counts = Counter(paths[item] for key, item in rows if key not in removed and item in paths)
        entries.extend(_places(name, target.key, target.name, counts, songs))


def _files(
    service: AutomationService,
    settings: UserSettings,
    songs: dict[Path, str],
    readings: Sequence[InboxUndo],
    entries: list[Doc],
    unchecked: set[str],
) -> None:
    from beatneat.application.inbox_rules import InboxRules
    from beatneat.application.playlist_file_updates import library_search, plan_playlist_review
    from beatneat.db.repositories import RootRepository
    from beatneat.domain.playlist_files import playlist_path_key
    from beatneat.domain.scope import ScanRoot

    sessions = service.session_factory
    with sessions() as session:
        roots = RootRepository(session).list_roots()
    if any(not root.available for root in roots):
        unchecked.add("playlist_file")
    music = [ScanRoot(root.path, root.recursive) for root in roots if root.available]
    paths = {playlist_path_key(song): song for song in songs}
    changes = {path: None for path in songs}
    # Check new lists too, including a list the listener just saved in another album.
    search = replace(library_search(sessions, settings), check_mode="each_apply")
    review = plan_playlist_review(music, changes, search=search, limit_edits=False)
    if review.notes or any(d.enabled and not d.mappings for d in settings.media_server_kodi):
        unchecked.add("kodi")
    if review.problems:
        unchecked.add("playlist_file")
        if search.kodi:
            unchecked.add("kodi")

    folders = {
        f.choices.playlist_folder
        for f in InboxRules(sessions).folders()
        if f.choices.playlist_folder and "playlist_file" in f.choices.playlist_programs
    }
    navidrome = settings.media_server_navidrome
    mapped = [Path(m.local_root) for m in navidrome.mappings] if navidrome.enabled else []
    if navidrome.enabled:
        # Imported M3Us are visible. No reader for the person's server-only playlists.
        unchecked.add("navidrome")
        folders.update(mapped)
    removed: dict[tuple[Path, str], set[int]] = {}
    for reading in readings:
        if reading.plan and isinstance(reading.program, FilePlaylists):
            path, digest, lines = reading.program.previewed_lines(reading.plan)
            removed[path, digest] = lines
            if reading.program.program == "file":
                folders.add(path.parent)
    # Keep extra playlist folders outside the library index and never descend into them.
    extra = [
        ScanRoot(folder, False)
        for folder in folders
        if not any(
            folder == r.path or (r.recursive and folder.is_relative_to(r.path)) for r in music
        )
        and not any(folder == source.folder for source in search.kodi)
    ]
    outside = plan_playlist_review(extra, changes, limit_edits=False)
    if outside.problems:
        unchecked.add("playlist_file")
    for edit in (*review.edits, *outside.edits):
        name = (
            "kodi"
            if edit.kodi
            else (
                "navidrome"
                if any(edit.path.is_relative_to(root) for root in mapped)
                else "playlist_file"
            )
        )
        drop = removed.get((edit.path, edit.original.identity.sha256_hex), set())
        counts = Counter(
            paths[key]
            for line in edit.entries
            if line.line not in drop and (key := edit.source_key(line)) is not None and key in paths
        )
        entries.extend(_places(name, str(edit.path), edit.path.stem, counts, songs))


def playlist_warnings(
    service: AutomationService,
    songs: dict[Path, str],
    readings: Sequence[InboxUndo],
    away: set[str] | None = None,
) -> Doc:
    entries: list[Doc] = []
    unchecked = set(away or ()) if songs else set()
    if not songs:
        return dict(playlist_entries=[], playlists_unchecked=[])
    settings = service._settings()
    if "plex" not in unchecked and settings.plex_enabled:
        try:
            _plex(service, songs, readings, entries, unchecked)
        except Exception:
            # A provider error can include private connection details. Keep other findings.
            unchecked.add("plex")
    for name, connection in (
        ("jellyfin", settings.media_server_jellyfin),
        ("emby", settings.media_server_emby),
        ("jriver", settings.media_server_jriver),
    ):
        if connection.enabled and name not in unchecked:
            try:
                _server(service, name, songs, readings, entries, unchecked)
            except Exception:
                unchecked.add(name)
    try:
        _files(service, settings, songs, readings, entries, unchecked)
    except Exception:
        unchecked.add("playlist_file")
        if any(d.enabled for d in settings.media_server_kodi):
            unchecked.add("kodi")
        if settings.media_server_navidrome.enabled:
            unchecked.add("navidrome")
    return dict(playlist_entries=entries, playlists_unchecked=sorted(unchecked))
