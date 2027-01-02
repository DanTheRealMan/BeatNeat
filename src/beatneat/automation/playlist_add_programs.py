"""Bind the reviewed playlist service to the same programs as Playlists and Settings."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from beatneat.application.media_server_refresh import MediaServerRefresh
from beatneat.application.media_server_settings import map_server_path
from beatneat.application.playlist_add_files import FilePlaylists
from beatneat.application.playlist_additions import (
    Blocked,
    Interrupted,
    Program,
    RecordedRemoval,
    Target,
    changed,
)
from beatneat.application.playlist_contract import PlaylistControls
from beatneat.application.playlist_copy_state import CopiesStore
from beatneat.application.playlist_file_writer import PlaylistFiles
from beatneat.application.playlist_jriver_copies import _file, _keys_of
from beatneat.application.plex_integration import PlexIntegrationError, PlexTrack
from beatneat.application.plex_playlist_writer import (
    Items,
    Order,
    RecordedEntries,
    SongsNotAdded,
    append_verified,
    identities,
)
from beatneat.automation.playlist_arrange_operations import playlist_file_settings, playlist_jriver
from beatneat.automation.plex_playlist_hold import require_free
from beatneat.db.playlist_additions import Document, Entries, digest
from beatneat.providers.media_server_jellyfin_emby import UserPlaylists, identifier
from beatneat.ui import messages_playlist_additions as words
from beatneat.ui.messages_tools_plex import PLAYLIST_ADD_UNCONFIRMED

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService


def _checking(controls: PlaylistControls) -> None:
    if controls.is_cancelled():
        raise Blocked("stopped")
    controls.progress(words.ADD_CHECK())


class Plex(RecordedRemoval):
    def __init__(self, service: AutomationService, controls: PlaylistControls) -> None:
        self.controls = controls
        self._recorded: tuple[str, RecordedEntries] | None = None
        self._before: tuple[str, Order] | None = None
        self.reading: Items = ()
        self.factory = service.session_factory
        settings, self.client, self.mapper = service._configured_plex()
        self.library = settings.plex_library_key or ""
        self.machine = self.client.status().machine_identifier
        if not self.machine or self.machine == "unknown" or not self.library:
            raise changed()
        self.scope = digest(dict(machine=self.machine, library=self.library))

    def playlists(self) -> list[Target]:
        return [
            Target(
                row.rating_key,
                row.title,
                row.count,
                not row.static_audio,
                identity=row.stable_digest,
            )
            for row in self.client.playlist_inventory()
        ]

    def read(self, key: str) -> Entries:
        require_free(self.factory, self.client, key)
        self.reading = tuple(self.client.list_playlist_items(key))
        before = identities(self.reading)
        self._before = key, before
        return [(str(entry), item) for entry, item in before]

    def resolve(self, paths: list[str]) -> dict[str, str]:
        # Read each library page once, so two tracks at the same path remain ambiguous.
        wanted: dict[str, str] = {}
        for path in paths:
            try:
                wanted[path] = self.mapper.to_plex(path)
            except PlexIntegrationError:
                continue
        matches: dict[str, set[str]] = {value: set() for value in wanted.values()}

        def page(rows: list[PlexTrack], last: bool) -> None:
            _checking(self.controls)
            for row in rows:
                for p in row.file_paths or (row.file_path,):
                    if p in matches:
                        matches[p].add(row.rating_key)

        if matches:
            self.client.list_tracks(self.library, catalog_page=page)
        return {p: next(iter(matches[v])) for p, v in wanted.items() if len(matches[v]) == 1}

    def create(self, name: str) -> str:
        return self.client.create_static_audio_playlist(name).rating_key

    def append(self, key: str, items: list[str]) -> None:
        if not self._before or self._before[0] != key:
            raise changed()

        # The engine saved what it wants to add, and saves the entries once all have arrived.
        try:
            rows = append_verified(
                self.client,
                key,
                self.machine,
                self._before[1],
                tuple(items),
                lambda _rows: None,
                page=True,
            )
        except SongsNotAdded:
            # Plex no longer has some of them. The others go on.
            rows = self.client.list_playlist_items(key)
        except PlexIntegrationError as error:
            if error.args != (PLAYLIST_ADD_UNCONFIRMED.text,):
                raise
            raise Interrupted from None
        self._before = key, identities(rows)

    def authorize_removal(self, key: str, entries: Entries) -> None:
        recorded = [(int(entry), item) for entry, item in entries]
        if any(
            str(number) != entry for (number, _), (entry, _) in zip(recorded, entries, strict=True)
        ):
            raise changed()
        self._recorded = key, RecordedEntries(recorded)

    def remove(self, key: str, entries: Entries) -> None:
        if not self._recorded or self._recorded[0] != key:
            raise changed()
        for entry, _ in entries:
            self._recorded[1].remove(self.client, key, int(entry))


class Media:
    def __init__(
        self,
        service: AutomationService,
        server: Literal["emby", "jellyfin"],
        controls: PlaylistControls,
    ) -> None:
        self.controls = controls
        settings = service._settings()
        connection = (
            settings.media_server_emby if server == "emby" else settings.media_server_jellyfin
        )
        if not connection.enabled or not connection.url or not connection.playlist_user_id:
            raise Blocked("blocked", words.ADD_OWNER())
        refresh = service.media_server_operations._refresh
        if not isinstance(refresh, MediaServerRefresh):
            raise changed()
        requests = refresh._requester_for_playlists(server, connection.url)
        if requests is None:
            raise Blocked("missing_key", words.ADD_KEY())
        self.client = UserPlaylists(requests, connection.playlist_user_id)
        self.scope = digest(
            dict(
                server=server,
                machine=self.client.machine(),
                url=connection.url,
                user=connection.playlist_user_id,
            )
        )
        self.mappings = connection.mappings

    def playlists(self) -> list[Target]:
        return [
            Target(
                identifier(row["Id"]),
                row["Name"],
                row.get("ChildCount"),
                smart=bool(row.get("IsSmartPlaylist") or row.get("IsDynamic")),
            )
            for row in self.client.rows("Playlist")
            if row.get("MediaType") in ("Audio", None)
        ]

    def read(self, key: str) -> Entries:
        return [
            (identifier(row["PlaylistItemId"]), identifier(row["Id"]))
            for row in self.client.rows("Audio", key)
        ]

    def resolve(self, paths: list[str]) -> dict[str, str]:
        mapped = {p: map_server_path(p, self.mappings) for p in paths}
        matches: dict[str, set[str]] = {v: set() for v in mapped.values() if v}
        if matches:
            for number, row in enumerate(self.client.rows("Audio")):
                if number % 250 == 0:
                    _checking(self.controls)
                path = row.get("Path")
                if path in matches:
                    matches[path].add(identifier(row["Id"]))
        return {p: next(iter(matches[v])) for p, v in mapped.items() if v and len(matches[v]) == 1}

    def create(self, name: str) -> str:
        return self.client.create(name)

    def append(self, key: str, items: list[str]) -> None:
        self.client.change(key, items, remove=False)

    def remove(self, key: str, entries: Entries) -> None:
        self.client.change(key, [entry for entry, _song in entries], remove=True)


class JRiver:
    def __init__(self, service: AutomationService, controls: PlaylistControls) -> None:
        self.controls = controls
        copies = playlist_jriver(service)
        if copies is None:
            raise changed()
        ticked = CopiesStore(service.session_factory).load().ticked
        self.nightly = {c.playlist_id for c in copies.written() if c.copy_id in ticked}
        self.follow_up = copies.follow_up
        self.session = copies._connect()
        self.client = self.session.client
        self.scope = digest(dict(scope=self.session.view.scope, library=self.session.library))

    def playlists(self) -> list[Target]:
        listed = self.client.playlists()
        pending = self.follow_up.unfinished_playlists(self.client, listed, self.session.library)
        return [
            Target(
                str(p.playlist_id),
                p.name,
                None,
                not p.static,
                identity=p.path,
                busy=p.playlist_id in pending,
                kept=p.playlist_id in self.nightly,
            )
            for p in listed
        ]

    def read(self, key: str) -> Entries:
        self.keys = self.client.playlist_keys(int(key))
        return [(str(n), str(v)) for n, v in enumerate(self.keys)]

    def resolve(self, paths: list[str]) -> dict[str, str]:
        mappings = self.session.view.connection.mappings
        files = {p: f for p in paths if (f := _file(p, mappings))}
        found = _keys_of(self.client, files, self.controls, words.ADD_CHECK())
        return {path: str(key) for path, key in found.items() if isinstance(key, int)}

    def create(self, name: str) -> str:
        raise changed()

    def append(self, key: str, items: list[str]) -> None:
        with self.follow_up.locked():
            if self.client.playlist_keys(int(key)) != self.keys:
                raise changed()
            self.client.rebuild_playlist(
                int(key), [int(i) for i in items], self.session.support, clear=False
            )

    def remove(self, key: str, entries: Entries) -> None:
        positions = {entry for entry, _song in entries}
        keep = [k for i, k in enumerate(self.keys) if str(i) not in positions]
        with self.follow_up.locked():
            if self.client.playlist_keys(int(key)) != self.keys:
                raise changed()
            self.client.rebuild_playlist(int(key), keep, self.session.support)


def program(service: AutomationService, request: Document, controls: PlaylistControls) -> Program:
    name = request["program"]
    _checking(controls)
    if name == "plex":
        return Plex(service, controls)
    if name == "jriver":
        return JRiver(service, controls)
    if name in {"emby", "jellyfin"}:
        return Media(service, name, controls)
    return FilePlaylists(
        PlaylistFiles(service.session_factory, playlist_file_settings(service)), request
    )
