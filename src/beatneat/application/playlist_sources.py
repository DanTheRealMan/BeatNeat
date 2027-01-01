"""The playlists of Plex and the playlist files, as the Playlists page reads them (0.9.11).

Both sources only read. They follow ``application/playlist_contract``: a playlist that can't be
read or changed comes back with a block, never as an error or an empty list.

* **Plex:** an entry's ID is Plex's own entry number. A song's file, found through the folder
  mapping, leads to its Library number. A song the Library doesn't hold keeps Plex's names.
* **Files:** an entry's ID is its line number. The list comes from the last check for playlist
  files, with what BeatNeat itself made or took away since then; a playlist itself is always read
  as it is now.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from sqlalchemy import select

from beatneat.application.batch_planning import plan_digest
from beatneat.application.gui_yield import giving_way, pause_for_gui
from beatneat.application.m3u_import import read_playlist
from beatneat.application.playlist_contract import (
    FactReader,
    PlaylistControls,
    PlaylistEntry,
    PlaylistNotice,
    PlaylistReading,
    PlaylistRef,
    PlaylistSummary,
    Program,
    SongFacts,
    SourceListing,
    SpreadBy,
    blocked,
)
from beatneat.application.playlist_file_updates import _saved_playlist_roots, playlist_library_root
from beatneat.application.playlist_index import playlist_index_for
from beatneat.application.playlist_recipe_files import PlaylistFilePlan
from beatneat.application.playlist_song_facts import reading_facts
from beatneat.application.plex_integration import (
    PlexAccessRefusedError,
    PlexClient,
    PlexIntegrationError,
    PlexPathMapper,
    PlexPlaylist,
    PlexPlaylistItem,
)
from beatneat.db.engine import SessionFactory
from beatneat.db.genre_history_expressions import UNKNOWN_GROUP, mood_value
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plex_nfo_repository import playlist_file_heads
from beatneat.db.plex_playlist_recipe_repository import PlaylistRecipeRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.genre_values import genres_from_document
from beatneat.domain.playlist_files import (
    IMPORT_SUFFIXES,
    OTHER_PLAYLISTS,
    NoSongLinesError,
    imported_lines,
    local_playlist_entries,
)
from beatneat.filesystem.path_identity import drive_spelling

_TRACK = InventoryRecordModel
_BATCH = 400
# How many of the newest changes of playlist files the list looks at.
_NEWEST = 200


# ---- the Library --------------------------------------------------------------------------------
def _library_songs(factory: SessionFactory, paths: Iterable[str]) -> dict[str, Any]:
    """The Library's rows of these files, by their path key."""

    keys = sorted({normalize_path(path) for path in giving_way(paths)})
    columns = (
        _TRACK.normalized_path,
        _TRACK.id,
        _TRACK.path,
        _TRACK.title,
        _TRACK.artist,
        _TRACK.album,
        _TRACK.album_artist,
        _TRACK.duration_seconds,
    )
    with factory() as session:
        return {
            row.normalized_path: row
            for start in range(0, len(keys), _BATCH)
            for row in session.execute(
                select(*columns).where(_TRACK.normalized_path.in_(keys[start : start + _BATCH]))
            )
        }


def library_facts(factory: SessionFactory) -> FactReader:
    """What the entries of a reading are spread by. Genre, decade and mood come from the Library,
    so a song it doesn't hold counts as unknown there."""

    def values(numbers: Sequence[int], spread_by: SpreadBy) -> dict[int, tuple[str, ...]]:
        found: dict[int, tuple[str, ...]] = {}
        with factory() as session:
            for start in range(0, len(numbers), _BATCH):
                chosen = _TRACK.id.in_(numbers[start : start + _BATCH])
                if spread_by == "genre":
                    for number, genres, genre in session.execute(
                        select(_TRACK.id, _TRACK.genres, _TRACK.genre).where(chosen)
                    ):
                        found[number] = genres_from_document(genres, genre)
                elif spread_by == "decade":
                    for number, year in session.execute(
                        select(_TRACK.id, _TRACK.year).where(chosen)
                    ):
                        found[number] = (f"{year // 10 * 10}s",) if year else ()
                else:
                    for number, mood in session.execute(
                        select(_TRACK.id, mood_value(_TRACK)).where(chosen)
                    ):
                        found[number] = () if mood == UNKNOWN_GROUP else (mood.capitalize(),)
        return found

    def read(reading: PlaylistReading, spread_by: SpreadBy) -> SongFacts:
        if spread_by in {"artist", "album"}:
            return reading_facts(reading, spread_by)
        numbers = sorted({e.song for e in reading.entries if isinstance(e.song, int)})
        return reading_facts(reading, spread_by, values(numbers, spread_by))

    return read


def _saved_rules(factory: SessionFactory) -> tuple[dict[str, str], dict[str, str]]:
    """The names of the saved rules, by the Plex playlist and by the file they fill."""

    plex: dict[str, str] = {}
    files: dict[str, str] = {}
    for rule in PlaylistRecipeRepository(factory).listing(500):
        if rule.data.playlist_key is not None:
            plex[str(rule.data.playlist_key)] = rule.data.name
        if rule.data.file_path is not None:
            files[normalize_path(rule.data.file_path)] = rule.data.name
    return plex, files


def saved_playlist_rule(factory: SessionFactory, path: Path) -> str | None:
    """The name of the saved rule that writes this file."""

    return _saved_rules(factory)[1].get(normalize_path(path))


# ---- Plex ---------------------------------------------------------------------------------------
class PlexPlaylistSource:
    program: Program = "plex"

    def __init__(
        self,
        factory: SessionFactory,
        connect: Callable[[], tuple[Any, PlexClient, PlexPathMapper]],
    ) -> None:
        """``connect`` raises ValueError when Plex isn't set up."""

        self.factory, self.connect = factory, connect

    def listing(self, controls: PlaylistControls) -> SourceListing:
        controls.progress("Reading the playlists in Plex.")
        try:
            _settings, client, _mapper = self.connect()
        except ValueError:
            return SourceListing(problem=blocked("not_set_up", program="Plex"))
        try:
            found = client.list_playlists()
        except PlexAccessRefusedError:
            return SourceListing(problem=blocked("access_refused"))
        except (PlexIntegrationError, OSError, ValueError):
            return SourceListing(problem=blocked("unreachable", program="Plex"))
        rules, _files = _saved_rules(self.factory)
        return SourceListing(
            tuple(
                PlaylistSummary(
                    PlaylistRef("plex", item.rating_key),
                    item.title,
                    item.leaf_count,
                    blocked=_plex_block(item, rules),
                )
                for item in found
            )
        )

    def read(self, key: str, controls: PlaylistControls) -> PlaylistReading:
        ref = PlaylistRef("plex", key)

        def stopped(block: PlaylistNotice, name: str = "", songs: int = 0) -> PlaylistReading:
            return PlaylistReading(ref, name, (), "", songs, block)

        controls.progress("Reading the playlist from Plex.")
        try:
            _settings, client, mapper = self.connect()
        except ValueError:
            return stopped(blocked("not_set_up", program="Plex"))
        try:
            found = next((row for row in client.list_playlists() if row.rating_key == key), None)
            if found is None:
                return stopped(blocked("gone"))
            items = client.list_playlist_items(key)
        except PlexAccessRefusedError:
            return stopped(blocked("access_refused"))
        except (PlexIntegrationError, OSError, ValueError) as exc:
            detail = str(exc) if isinstance(exc, PlexIntegrationError) else "Plex did not answer."
            return stopped(blocked("unreadable", detail=detail))
        if found.leaf_count not in {None, len(items)}:
            return stopped(blocked("changed"), found.title, found.leaf_count or 0)
        rules, _files = _saved_rules(self.factory)
        identity = [(item.playlist_item_id, item.rating_key) for item in items]
        return PlaylistReading(
            ref,
            found.title,
            self._entries(items, mapper),
            plan_digest(["plex", client.server_url, key, found.title, identity]),
            len(items),
            _plex_block(found, rules),
            origin=found.guid or "",
        )

    def server(self) -> str:
        """0.9.12: what tells this Plex server from another ("": it doesn't say)."""

        try:
            _settings, client, _mapper = self.connect()
            found = str(client.status().machine_identifier)
        except (PlexIntegrationError, OSError, ValueError):
            return ""
        return "" if found == "unknown" else found

    def _entries(
        self, items: Sequence[PlexPlaylistItem], mapper: PlexPathMapper
    ) -> tuple[PlaylistEntry, ...]:
        # Only one unambiguous file can identify a Library song. Even an unmapped
        # alternative rules out picking the other file as the song or its export.
        places = [
            mapper.to_windows(item.file_paths[0]) if len(item.file_paths) == 1 else None
            for item in giving_way(items)
        ]
        library = _library_songs(self.factory, (str(path) for path in places if path is not None))
        entries = []
        for item, path in giving_way(zip(items, places, strict=True)):
            song = library.get(normalize_path(str(path))) if path is not None else None
            entries.append(
                _entry(
                    str(item.playlist_item_id),
                    item.rating_key,
                    song,
                    PlaylistEntry(
                        "",
                        f"plex:{item.rating_key}",
                        "",
                        item.title,
                        item.artist,
                        item.album,
                        item.album_artist,
                        item.seconds,
                        str(path) if path is not None else None,
                    ),
                )
            )
        return tuple(entries)


def _plex_block(playlist: PlexPlaylist, rules: Mapping[str, str]) -> PlaylistNotice | None:
    if playlist.smart:
        return blocked("smart")
    rule = rules.get(playlist.rating_key)
    return None if rule is None else blocked("saved_rule", rule=rule)


def _entry(entry_id: str, key: str, song: Any, otherwise: PlaylistEntry) -> PlaylistEntry:
    """The entry with the Library's facts, or with the program's own when it has no such song."""

    if song is None:
        return replace(otherwise, entry_id=entry_id, key=key)
    return PlaylistEntry(
        entry_id,
        song.id,
        key,
        song.title or None,
        song.artist or None,
        song.album or None,
        song.album_artist or None,
        song.duration_seconds,
        song.path,
    )


# ---- playlist files -----------------------------------------------------------------------------
class PlaylistFileSource:
    program: Program = "file"

    def __init__(self, factory: SessionFactory) -> None:
        self.factory = factory

    def listing(self, controls: PlaylistControls) -> SourceListing:
        controls.progress("Reading the list of playlist files.")
        checked, found = playlist_index_for(self.factory).listed_playlists()
        made, removed = _files_since(self.factory, checked)
        known = {normalize_path(path) for path, _readable in found}
        found = (
            *(row for row in found if normalize_path(row[0]) not in removed),
            *((path, True) for key, path in made.items() if key not in known),
        )
        _plex, rules = _saved_rules(self.factory)
        return SourceListing(
            tuple(
                PlaylistSummary(
                    PlaylistRef("file", path),
                    Path(path).stem,
                    None,
                    str(Path(path).parent),
                    _file_block(path, rules)
                    or (None if readable else blocked("unreadable", detail="")),
                )
                for path, readable in ((drive_spelling(path), ok) for path, ok in found)
            ),
            blocked("not_checked") if checked is None else None,
        )

    def _in_a_known_folder(self, path: Path) -> bool:
        """Whether ``path`` is in a saved music folder, also one whose drive is away now, or
        directly in a Kodi playlist folder: the folders where BeatNeat changes playlists."""

        path = Path(os.path.abspath(path))
        roots = [
            replace(root, path=Path(drive_spelling(root.path)))
            for available in (True, False)
            for root in _saved_playlist_roots(self.factory, available=available)
        ]
        if playlist_library_root(path, roots) is not None:
            return True
        with self.factory() as session:
            devices = UserSettingsRepository(session).load().media_server_kodi
        folder = normalize_path(path.parent)
        return any(
            folder == normalize_path(drive_spelling(device.playlist_folder))
            for device in devices
            if device.playlist_folder
        )

    def read(self, key: str, controls: PlaylistControls) -> PlaylistReading:
        controls.progress("Reading the playlist file.")
        _checked, listed = playlist_index_for(self.factory).listed_playlists()
        # One spelling for one file: the one the list has, else the full path.
        known = {normalize_path(name): name for name in (drive_spelling(row[0]) for row in listed)}
        spelled = drive_spelling(key)
        path = Path(known.get(normalize_path(spelled), spelled))
        ref, name = PlaylistRef("file", str(path)), path.stem

        def stopped(block: PlaylistNotice, songs: int = 0) -> PlaylistReading:
            return PlaylistReading(ref, name, (), "", songs, block)

        if not self._in_a_known_folder(path):
            return stopped(blocked("outside"))
        try:
            _snapshot, data = read_playlist(
                path, known=normalize_path(path) in known, importing=True
            )
            original = data
            if path.suffix.lower() in IMPORT_SUFFIXES:
                data = "\n".join(imported_lines(path, data).values()).encode()
            try:
                _encoding, lines = local_playlist_entries(
                    path, data, pause=pause_for_gui, playback=True
                )
            except NoSongLinesError:
                lines = ()  # an empty playlist is not a broken one
        except ValueError as exc:
            if not os.path.isdir(path.parent):
                return stopped(blocked("folder_off", folder=str(path.parent)))
            if not os.path.lexists(path):
                return stopped(blocked("gone"))
            return stopped(blocked("unreadable", detail=str(exc)))
        library = _library_songs(self.factory, (str(row.path) for row in lines if row.path))
        entries = []
        for index, row in enumerate(giving_way(lines)):
            if index % 1000 == 0:
                if controls.is_cancelled():
                    return stopped(blocked("unreadable", detail=""))
                controls.position(index, len(lines), path.name)
            entry = _entry(
                str(row.line),
                row.text,
                None if row.path is None else library.get(normalize_path(row.path)),
                PlaylistEntry(
                    "",
                    # A link can't be compared, so it is never a repeat of another line.
                    f"line:{row.line}" if row.path is None else f"file:{normalize_path(row.path)}",
                    "",
                    row.text if row.path is None else row.path.stem,
                    path=None if row.path is None else str(row.path),
                ),
            )
            playback = row.playback
            entries.append(replace(entry, title=playback.title or entry.title, playback=playback))
        _plex, rules = _saved_rules(self.factory)
        return PlaylistReading(
            ref,
            name,
            tuple(entries),
            playlist_file_digest(path, original),
            len(entries),
            _file_block(str(path), rules),
        )


def _files_since(factory: SessionFactory, checked: int | None) -> tuple[dict[str, str], set[str]]:
    """The playlist files that BeatNeat made since the last check began (by their path key), and
    the ones its Undo took away again. The check itself finds them only the next time."""

    made: dict[str, str] = {}
    removed: set[str] = set()
    for event in playlist_file_heads(factory, limit=_NEWEST):
        if checked is not None and event.occurred_at < checked // 1_000_000_000:
            continue
        plan = PlaylistFilePlan.deserialize(event.plan_document)
        key = normalize_path(plan.target)
        if plan.purpose not in {"new", "recipe"} or key in made or key in removed:
            continue
        if event.phase in {"COMMITTED", "UNDO_ABORTED"}:
            made[key] = str(plan.target)
        elif event.phase == "UNDONE" and plan.existing is None:
            removed.add(key)
    return made, removed


def playlist_file_digest(path: Path, data: bytes) -> str:
    """What a reading of this file is bound to: its place and every byte."""

    return plan_digest(["file", normalize_path(path), hashlib.sha256(data).hexdigest()])


def _file_block(path: str, rules: Mapping[str, str]) -> PlaylistNotice | None:
    suffix = Path(path).suffix.lower()
    if suffix in IMPORT_SUFFIXES | OTHER_PLAYLISTS:
        return blocked(
            "import_only" if suffix in IMPORT_SUFFIXES else "unsupported_file",
            kind=suffix[1:].upper(),
        )
    rule = rules.get(normalize_path(path))
    return None if rule is None else blocked("saved_rule", rule=rule)


__all__ = [
    "PlaylistFileSource",
    "PlexPlaylistSource",
    "library_facts",
    "playlist_file_digest",
    "saved_playlist_rule",
]
