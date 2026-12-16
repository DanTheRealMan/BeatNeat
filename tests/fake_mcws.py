"""A small fake JRiver Media Network (MCWS) server for the automated tests (0.8.63).

It is a real HTTP server on 127.0.0.1 that the tests start, built from the documented interface
and the design's list of quirks, so BeatNeat's client is tested over the wire on Windows and
Linux CI alike. It never touches a file: its "disk" is a set of server paths.

What it records, so a test can fail on it:

* ``violations``: every file-name or field change sent **without** the "don't touch the file"
  flag (or to a build that predates the flag) counts as "JRiver would move and retag this
  file"; so does any change that sets several fields at once (``List=CSV``), because MC 34.0.71
  ignores the flag on it (the real-install check); every library delete with a ``Mode`` other
  than absent or empty (``Disk``, ``Recycle``) counts as "JRiver would delete the file"; and
  every ``Playlist/...`` call on a Smartlist (or a group) counts as "a Smartlist was touched".
  Such a request is also answered as a failure. A delete of an entry whose file is still on
  the fake's disk is recorded too (BeatNeat only removes entries whose file is gone).
* ``requests``: each call's path and parameters (tokens and passwords are not kept).
* ``deleted``: the keys removed from the library. As on MC 34.0.71, a removed entry loses
  every place it held in static playlists, which is why BeatNeat never removes an entry
  that still holds one, and ``File/GetInfo`` still answers for it while ``Files/Search`` no
  longer lists it (``removed_entries``), so only a search says whether an entry is listed.
  JRiver keeps the deleted record: a later import of the same path (``Library/Import`` or
  ``auto_import``) brings it back under its old key with its plays, last played and own fields,
  not as a new entry (MC 34.0.71, 2026-11-29; ``revive_deleted_entries`` False gives a new
  entry, as an entry ``remove`` took away does: Fix broken links was not checked). A field JRiver
  saves in file tags (Rating) comes from the file again, and the fake's files hold none: the
  real re-verify's revived entry read Rating "" right after the import
  (``revive_keeps_tag_fields`` True keeps it).
* Files and their tags (0.8.64, bus 0120): ``disk`` names the files, ``file_tags`` (set with
  ``tag_file``) the tags each holds, by JRiver field name (``Rating`` as stars). An import reads
  a file again as MC 34.0.71's probe showed: Rating always (empty when the file has none),
  every other field JRiver saves in tags only when the file has that tag (so a Comment the file
  lacks stays), plays and last played never. ``Library/Import`` of one file reads only that
  file, and adds it when JRiver doesn't list it; of a folder, every listed entry there or in a
  folder inside it (BeatNeat never sends one; ``imports`` records each path). A file not on
  the disk can't be read: its entry keeps its values (``import_rereads_tag_fields`` False keeps
  every entry's). A put-back of a field saved in tags (one field, with the flag) is allowed
  only while ``tag_field_writes_verified`` is on (the build is in ``VERIFIED_TAG_FIELD_BUILDS``);
  otherwise it is recorded as ``tag_field_sent``.

Playlists (0.8.64): ``add_playlist`` makes a static ``Playlist`` or a ``Smartlist``;
``Playlists/List`` lists them with their IDs, names, paths and types; ``Playlist/Files`` answers
``Action=Serialize`` (``2;count;-1;key;...``), JSON and MPL; ``Clear``, ``AddFile``,
``AddFiles``, ``RemoveFile``, ``RemoveFiles`` and ``MoveFile`` (``NewIndex``) edit a static one.

Sessions: as on MC 34.0.71 (2026-11-29), JRiver gives each client computer one token. Every
log-in from it, with credentials or without, answers that same token: a write user's log-in
makes it a write token, and a log-in with no credentials (with Everyone's read access on) makes
it anonymous, so the write session's next change gets HTTP 401 until it logs in again. A change
with a token that isn't a write user's is answered 401. ``anonymous_login_before_change`` lists
change counts (``changes``): before a change arrives while ``changes`` is one of them (each
once), another program on the computer logs in anonymously.

Quirks: a change to the value a field already holds answers HTTP 500
``<Response Status="Failure" Information="No changes."/>`` (MC 34.0.71, its message an attribute;
``no_changes_fields`` and ``no_changes_playlist_calls`` force that answer, changing nothing); an
unknown field name changes nothing; other failures come as XML with HTTP 500; a token can
expire; JRiver can be "closed" (the port stops answering) or drop mid-batch after a number of
changes; answers can be slowed down.
"""

from __future__ import annotations

import base64
import bisect
import contextlib
import json
import secrets
import ssl
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qsl, urlsplit
from xml.sax.saxutils import escape, quoteattr

from beatneat.providers.http import MAXIMUM_PROVIDER_URL_LENGTH
from beatneat.providers.media_server_jriver import PUT_BACK_URL_LIMIT

FLAG_FIRST_BUILD = (34, 0, 15)
# Each field's ``Type`` attribute as MC 34.0.71 answers it: ``;``-separated tokens, where
# ``SavedInTag`` means "Save in file tags" and ``User`` a field made in Manage Library Fields
# (or Library/CreateField). ``None`` leaves the attribute out (JRiver does not say).
TAGGED: str = "SavedInTag;DefaultSearchField"
DEFAULT_FIELDS: dict[str, str | None] = {
    "Filename": "",
    "Name": TAGGED,
    "Artist": TAGGED,
    "Album": TAGGED,
    "Album Artist": TAGGED,
    "Genre": TAGGED,
    "Date": TAGGED,
    "Track #": TAGGED,
    "Rating": TAGGED,
    "Comment": TAGGED,
    "Number Plays": "",
    "Last Played": "",
}


# The calls that change the library (besides every Playlist/ call but Playlist/Files): JRiver
# answers them 401 unless the token is a write user's.
_CHANGE_CALLS = frozenset(
    {"File/SetInfo", "File/Delete", "Library/Delete", "Library/Import", "Playlists/Add"}
)


def saved_in_tags(field_type: str | None) -> bool | None:
    if field_type is None:
        return None
    return "SavedInTag" in field_type.split(";")


@dataclass
class FakePlaylist:
    playlist_id: int
    name: str
    path: str
    kind: str = "Playlist"
    keys: list[int] = field(default_factory=list)


@dataclass
class FakeEntry:
    key: int
    filename: str
    rating: int = 0
    plays: int = 0
    last_played: int = 0
    tags: dict[str, str] = field(default_factory=dict)

    def value(self, name: str) -> object:
        if name == "Key":
            return self.key
        if name == "Filename":
            return self.filename
        if name == "Rating":
            return self.rating
        if name == "Number Plays":
            return self.plays
        if name == "Last Played":
            return self.last_played
        return self.tags.get(name, "")


class FakeMCWS:
    """The fake's state and controls (see the module)."""

    def __init__(
        self,
        *,
        version: str = "34.0.31",
        users: dict[str, str] | None = None,
        everyone_can_read: bool = False,
        platform: str = "Windows",
    ) -> None:
        self.version = version
        self.platform = platform
        self.users = users if users is not None else {"mp3cleaner": "test-password"}
        self.everyone_can_read = everyone_can_read
        self.fields: dict[str, str | None] = dict(DEFAULT_FIELDS)
        self.entries: dict[int, FakeEntry] = {}
        self.disk: set[str] = set()
        self.violations: list[dict[str, Any]] = []
        self.requests: list[tuple[str, dict[str, str]]] = []
        self.tokens: set[str] = set()
        self.logins = 0
        self.delay_seconds = 0.0
        self.import_seconds = 0.0
        self.drop_after_changes: int | None = None
        self.changes = 0
        self.imports: list[str] = []
        self.json_search = True
        self.failures: list[str] = []
        self.expire_before_next_change = False
        # 0.8.64: one token per client computer, and whether it is a write user's now.
        self.client_tokens: dict[str, str] = {}
        self.write_tokens: set[str] = set()
        self.anonymous_login_before_change: list[int] = []
        # Each log-in in order: "user" (with credentials) or "anonymous".
        self.authentications: list[str] = []
        self._request = threading.local()
        # 0.8.64: answer "No changes." to SetInfo of these fields and to these Playlist/ calls
        # ("Clear", "AddFiles", ...) whatever they hold, and change nothing.
        self.no_changes_fields: set[str] = set()
        self.no_changes_playlist_calls: set[str] = set()
        # 0.8.64: playlists and removed entries.
        self.playlists: dict[int, FakePlaylist] = {}
        self.deleted: list[int] = []
        # As on MC 34.0.71: File/GetInfo still answers for a removed entry (Files/Search no
        # longer lists it), so only a search says whether an entry is in the library.
        self.removed_entries: dict[int, FakeEntry] = {}
        self.revive_deleted_entries = True
        self.revive_keeps_tag_fields = False
        # 0.8.64 (bus 0110, 0113): Library/Import reads the tag-saved fields (Rating) of every
        # entry it already lists in the folder (or one inside it) from its file again, as
        # MC 34.0.71 does with Update tags on or off; the fake's files hold no rating, so they
        # read back empty. A file that isn't on the fake's disk can't be read: it keeps them.
        self.import_rereads_tag_fields = True
        # 0.8.64 (bus 0120): each file's tags by JRiver field name, and whether a put-back of a
        # field saved in tags is a verified build's (see the module).
        self.file_tags: dict[str, dict[str, str]] = {}
        self.tag_field_writes_verified = True
        # 0.8.64 (bus 0109, 0110): Library/List's loaded library (keys are a library's own)
        # and the others it lists, each (name, kind, path) with kind local or dlna. As on
        # MC 34.0.71 a library's path is only in its description item, Library{n}.
        self.library_name = "Main Library"
        self.library_path = "C:\\Users\\Fixture\\AppData\\Roaming\\J River\\Library\\"
        self.library_kind = "local"
        self.library_description: str | None = None
        self.other_libraries: list[tuple[str, str, str]] = []
        self.serialize_version = 2
        self._next_playlist = 1000
        self._dropping: threading.Thread | None = None
        self._sorted: list[tuple[str, int]] | None = None
        self._dirty = False
        # HTTPS: each new connection is wrapped with the context set now, so a test can change
        # the certificate mid-session.
        self.tls: ssl.SSLContext | None = None
        self._next_key = 1
        self._lock = threading.RLock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port = 0

    # ---- controls --------------------------------------------------------------------------
    @property
    def url(self) -> str:
        scheme = "https" if self.tls is not None else "http"
        return f"{scheme}://127.0.0.1:{self.port}"

    @property
    def flag_supported(self) -> bool:
        parts = tuple(int(part) for part in self.version.split(".")[:3])
        return parts >= FLAG_FIRST_BUILD

    def add(self, filename: str, *, rating: int = 0, plays: int = 0, last_played: int = 0) -> int:
        with self._lock:
            key = self._next_key
            self._next_key += 1
            self.entries[key] = FakeEntry(key, filename, rating, plays, last_played)
            self.disk.add(filename)
            return key

    def add_many(self, filenames: Iterable[str]) -> None:
        with self._lock:
            for name in filenames:
                key = self._next_key
                self._next_key += 1
                self.entries[key] = FakeEntry(key, name)
                self.disk.add(name)

    def rename(self, key: int, filename: str) -> None:
        """Someone changed the entry in JRiver itself."""

        with self._lock:
            self.entries[key].filename = filename
            self._dirty = True

    def remove(self, key: int) -> None:
        """JRiver's Fix broken links removed the entry, with its history."""

        with self._lock:
            self.removed_entries[key] = self.entries.pop(key)
            self._dirty = True

    def by_name(self, filename: str) -> FakeEntry | None:
        with self._lock:
            folded = filename.casefold()
            return next(
                (entry for entry in self.entries.values() if entry.filename.casefold() == folded),
                None,
            )

    def add_playlist(self, name: str, keys: Iterable[int] = (), *, kind: str = "Playlist") -> int:
        """A playlist made in JRiver: a static ``Playlist`` holds keys; a ``Smartlist`` is a
        rule (its keys are what the rule finds now)."""

        with self._lock:
            playlist_id = self._next_playlist
            self._next_playlist += 1
            self.playlists[playlist_id] = FakePlaylist(
                playlist_id, name, f"Playlists\\{name}", kind, list(keys)
            )
            return playlist_id

    def user_field(self, name: str, *, saved_in_tags: bool = False) -> None:
        """A field the owner made in JRiver: saved in file tags unless the owner unticked it
        (a new user field is saved in tags by default)."""

        self.fields[name] = (
            "User;SavedInTag;DefaultSearchField" if saved_in_tags else ("User;DefaultSearchField")
        )

    def set_field(self, key: int, name: str, value: str) -> None:
        """Someone set one of the owner's own fields in JRiver itself."""

        with self._lock:
            self.entries[key].tags[name] = value

    def expire_tokens(self) -> None:
        with self._lock:
            self.tokens.clear()
            self.write_tokens.clear()

    def auto_import(self, filename: str) -> int:
        """JRiver's Auto-Import finding a file first: a new entry with no history, or the
        deleted entry of that path back with its key and history (see the module)."""

        with self._lock:
            self.disk.add(filename)
            return self._import_file(filename)

    def tag_file(self, filename: str, tags: dict[str, str]) -> None:
        """The tags a file on the fake's disk holds, by JRiver field name."""

        with self._lock:
            self.disk.add(filename)
            self.file_tags[filename.casefold()] = dict(tags)

    def _import_file(self, filename: str) -> int:
        """An import of one file: a ``File/Delete``-d entry of that path comes back as it was."""

        with self._lock:
            folded = filename.casefold()
            if self.revive_deleted_entries:
                for key in reversed(self.deleted):
                    entry = self.removed_entries.get(key)
                    if entry is not None and entry.filename.casefold() == folded:
                        revived = self.removed_entries.pop(key)
                        if not self.revive_keeps_tag_fields:
                            # The fields saved in file tags are read from the file again.
                            self._read_tags_again(revived)
                        self.entries[key] = revived
                        self._dirty = True
                        return key
            key = self.add(filename)
            self._read_tags_again(self.entries[key])
            return key

    def start(self) -> FakeMCWS:
        handler = _handler(self)
        server = _Server(("127.0.0.1", self.port), handler)
        server.fake = self
        server.daemon_threads = True
        self._server = server
        self.port = server.server_address[1]
        self._thread = threading.Thread(target=server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def close(self) -> None:
        """JRiver closed: the port stops answering."""

        self._close_server(self._server)

    def _close_server(self, server: ThreadingHTTPServer | None) -> None:
        if server is None:
            return
        server.shutdown()
        server.server_close()
        with self._lock:
            if self._server is server:
                self._server = None

    def wait_closed(self, timeout: float = 10.0) -> None:
        """Wait until a dropped connection has stopped listening."""

        dropping = self._dropping
        if dropping is not None:
            dropping.join(timeout)

    def reopen(self) -> None:
        self.start()

    # ---- the interface -------------------------------------------------------------------
    def answer(
        self,
        path: str,
        params: dict[str, str],
        authorization: str | None,
        client: str = "127.0.0.1",
    ) -> tuple[int, str, bytes]:
        self._request.client = client
        with self._lock:
            recorded = {key: value for key, value in params.items() if key != "Token"}
            self.requests.append((path, recorded))
        if self.delay_seconds:
            time.sleep(self.delay_seconds)
        name = path.removeprefix("/MCWS/v1/")
        if name == "File/SetInfo" and any(
            not _sendable(value, line_breaks=key == "Value")
            for key, value in params.items()
            if key != "Token"
        ):
            # 0.8.64 (bus 0124): BeatNeat sends no control character in a SetInfo, but the
            # line breaks of a value (MC 34.0.71 reads "\r\n" and "\n" back exactly).
            with self._lock:
                self.violations.append({"kind": "unsafe_value", "params": recorded})
            return self._failure("A value with a control character was sent.")
        if name == "Alive":
            return self._ok(
                {
                    "RuntimeGUID": "{00000000-0000-0000-0000-000000000000}",
                    "LibraryVersion": "24",
                    "ProgramName": "JRiver Media Center",
                    "ProgramVersion": self.version,
                    "FriendlyName": "Fixture",
                    "AccessKey": "ABCDEF",
                    "Platform": self.platform,
                }
            )
        if name == "Authenticate":
            return self._authenticate(authorization)
        change = name in _CHANGE_CALLS or (
            name.startswith("Playlist/") and name != "Playlist/Files"
        )
        with self._lock:
            if name in {"File/SetInfo", "File/Delete"} and self.expire_before_next_change:
                # The token expires between the read and the change.
                self.expire_before_next_change = False
                self.tokens.clear()
                self.write_tokens.clear()
            anonymous = change and self.changes in self.anonymous_login_before_change
            if anonymous:
                self.anonymous_login_before_change.remove(self.changes)
        if anonymous:
            # Another program on this computer logs in to JRiver without credentials.
            self._authenticate(None)
        with self._lock:
            token = params.get("Token")
            authorized = token in self.tokens and (not change or token in self.write_tokens)
        if not authorized:
            return 401, "text/xml", b'<Response Status="Failure"/>'
        if name == "Library/List":
            return self._ok(self._libraries())
        if name == "Library/Fields":
            body = "".join(
                f'<Field Name={quoteattr(field_name)} DataType="String" EditType="Standard"'
                + ("" if field_type is None else f" Type={quoteattr(field_type)}")
                + f" DisplayName={quoteattr(field_name)}/>"
                for field_name, field_type in self.fields.items()
            )
            return 200, "text/xml", f'<Response Status="OK">{body}</Response>'.encode()
        if name == "Files/Search":
            return self._search(params)
        if name == "File/GetInfo":
            return self._get_info(params)
        if name == "File/SetInfo":
            return self._set_info(params)
        if name == "Library/Import":
            return self._import(params)
        if name in {"Library/Delete", "File/Delete"}:
            return self._delete(params, recorded)
        if name == "Playlists/List":
            return self._playlist_list()
        if name.startswith("Playlist/"):
            return self._playlist(name.removeprefix("Playlist/"), params, recorded)
        return self._failure("Unknown call.")

    # ---- 0.8.64: the library delete and playlists -------------------------------------------
    def _drop(self) -> tuple[int, str, bytes] | None:
        if self.drop_after_changes is not None and self.changes >= self.drop_after_changes:
            # The connection drops: answer nothing and stop listening.
            server = self._server
            self._dropping = threading.Thread(
                target=self._close_server, args=(server,), daemon=True
            )
            self._dropping.start()
            return 0, "", b""
        return None

    def _delete(self, params: dict[str, str], recorded: dict[str, str]) -> tuple[int, str, bytes]:
        with self._lock:
            if any(
                key.casefold() in {"mode", "deletemode"} and value.strip()
                for key, value in params.items()
            ):
                self.violations.append({"kind": "would_delete_file", "params": recorded})
                return self._failure("JRiver would delete the file.")
            dropped = self._drop()
            if dropped is not None:
                return dropped
            if params.get("FileType", "Key") != "Key":
                return self._failure("Use the key.")
            entry = self.entries.get(int(params.get("File", "0") or 0))
            if entry is None:
                return self._failure("No file.")
            if entry.filename in self.disk:
                self.violations.append(
                    {"kind": "deleted_entry_of_present_file", "params": recorded}
                )
            self.removed_entries[entry.key] = self.entries.pop(entry.key)
            self.deleted.append(entry.key)
            for playlist in self.playlists.values():
                if playlist.kind == "Playlist":
                    playlist.keys = [key for key in playlist.keys if key != entry.key]
            self._dirty = True
            self.changes += 1
            return self._ok({})

    def _playlist_list(self) -> tuple[int, str, bytes]:
        with self._lock:
            items = "".join(
                "<Item>"
                + "".join(
                    f"<Field Name={quoteattr(name)}>{escape(value)}</Field>"
                    for name, value in (
                        ("ID", str(playlist.playlist_id)),
                        ("Name", playlist.name),
                        ("Path", playlist.path),
                        ("Type", playlist.kind),
                    )
                )
                + "</Item>"
                for playlist in self.playlists.values()
            )
        return 200, "text/xml", f'<Response Status="OK">{items}</Response>'.encode()

    def _playlist(
        self, call: str, params: dict[str, str], recorded: dict[str, str]
    ) -> tuple[int, str, bytes]:
        with self._lock:
            if params.get("PlaylistType", "ID") != "ID":
                return self._failure("Use the playlist ID.")
            playlist = self.playlists.get(int(params.get("Playlist", "0") or 0))
            if playlist is None:
                return self._failure("No playlist.")
            if playlist.kind != "Playlist":
                self.violations.append(
                    {"kind": "smartlist_touched", "call": call, "params": recorded}
                )
                return self._failure("A Smartlist is a rule; BeatNeat never touches it.")
            if call == "Files":
                return self._playlist_files(playlist, params)
            edits = {"Clear", "AddFile", "AddFiles", "RemoveFile", "RemoveFiles", "MoveFile"}
            if call not in edits:
                return self._failure("Unknown call.")
            dropped = self._drop()
            if dropped is not None:
                return dropped
            if call in self.no_changes_playlist_calls:
                return self._no_changes()
            keys = [
                int(part)
                for part in (params.get("Keys") or params.get("File") or "").split(",")
                if part.strip()
            ]
            if call in {"AddFile", "AddFiles"} and any(key not in self.entries for key in keys):
                return self._failure("No file.")
            if call == "Clear":
                playlist.keys = []
            elif call in {"AddFile", "AddFiles"}:
                playlist.keys.extend(keys)
            elif call in {"RemoveFile", "RemoveFiles"}:
                playlist.keys = [key for key in playlist.keys if key not in keys]
            else:
                (key,) = keys
                if key not in playlist.keys:
                    return self._failure("No file.")
                playlist.keys.remove(key)
                index = max(0, min(int(params.get("NewIndex", "0") or 0), len(playlist.keys)))
                playlist.keys.insert(index, key)
            self.changes += 1
            return self._ok({})

    def _playlist_files(
        self, playlist: FakePlaylist, params: dict[str, str]
    ) -> tuple[int, str, bytes]:
        action = params.get("Action", "MPL")
        if action == "Serialize":
            keys = [str(key) for key in playlist.keys]
            head = [str(self.serialize_version), str(len(keys))]
            if self.serialize_version == 2:
                head.append("-1")
            return 200, "text/plain", ";".join(head + keys).encode()
        fields = params.get("Fields", "Key,Filename").split(",")
        entries = [self.entries[key] for key in playlist.keys if key in self.entries]
        as_json = action == "JSON"
        return (
            200,
            "application/json" if as_json else "text/xml",
            self._render(entries, fields, as_json),
        )

    def _libraries(self) -> dict[str, str]:
        listed = [(self.library_name, self.library_kind, self.library_path, True)] + [
            (name, kind, path, False) for name, kind, path in self.other_libraries
        ]
        items = {"NumberOfLibraries": str(len(listed))}
        for index, (name, kind, path, loaded) in enumerate(listed):
            description = (
                f"'{name}' is a local library located at {path}"
                if kind == "local"
                else f"'{name}' is a DLNA library from a device on the network"
            )
            if loaded and self.library_description is not None:
                description = self.library_description
            items[f"Library{index}Name"] = name
            items[f"Library{index}"] = description
            items[f"Library{index}Loaded"] = "1" if loaded else "0"
        return items

    def _ok(self, items: dict[str, str]) -> tuple[int, str, bytes]:
        body = "".join(f"<Item Name={quoteattr(k)}>{escape(v)}</Item>" for k, v in items.items())
        return 200, "text/xml", f'<Response Status="OK">{body}</Response>'.encode()

    def _failure(self, message: str) -> tuple[int, str, bytes]:
        with self._lock:
            self.failures.append(message)
        item = f'<Item Name="Information">{escape(message)}</Item>'
        body = f'<Response Status="Failure">{item}</Response>'
        return 500, "text/xml", body.encode()

    def _no_changes(self) -> tuple[int, str, bytes]:
        """MC 34.0.71's answer to a change that changes nothing: HTTP 500, the message an
        attribute of the response (seen 2026-11-29)."""

        with self._lock:
            self.failures.append("No changes.")
        return 500, "text/xml", b'<Response Status="Failure" Information="No changes."/>'

    def _authenticate(self, authorization: str | None) -> tuple[int, str, bytes]:
        read_only = False
        if authorization and authorization.startswith("Basic "):
            try:
                user, _sep, password = (
                    base64.b64decode(authorization[6:]).decode("utf-8").partition(":")
                )
            except ValueError:
                return 401, "text/xml", b'<Response Status="Failure"/>'
            if self.users.get(user) != password:
                return 401, "text/xml", b'<Response Status="Failure"/>'
        elif self.everyone_can_read:
            read_only = True
        else:
            return 401, "text/xml", b'<Response Status="Failure"/>'
        client = getattr(self._request, "client", "127.0.0.1")
        with self._lock:
            # One token per client computer: a log-in answers the same token and sets whether
            # it is a write user's (an anonymous log-in turns it anonymous).
            token = self.client_tokens.get(client)
            if token is None or token not in self.tokens:
                token = secrets.token_hex(8)
                self.client_tokens[client] = token
                self.tokens.add(token)
            if read_only:
                self.write_tokens.discard(token)
            else:
                self.write_tokens.add(token)
            self.logins += 1
            self.authentications.append("anonymous" if authorization is None else "user")
        return self._ok({"Token": token, "ReadOnly": "1" if read_only else "0"})

    def _matches(self, query: str) -> list[FakeEntry]:
        # Only the form BeatNeat sends: [Filename]="text". JRiver matches text anywhere in
        # the name; for speed at 190,000 entries the fake matches it at the start of the path,
        # which is what a folder or file path gives (the client keeps exact matches only).
        prefix = '[Filename]="'
        if not query.startswith(prefix) or not query.endswith('"'):
            return []
        needle = query[len(prefix) : -1].casefold()
        with self._lock:
            if "\\" not in needle and "/" not in needle:
                # A bare file name (the Test's discovery): anywhere in the path.
                return [e for e in self.entries.values() if needle in e.filename.casefold()]
            index = self._index()
            start = bisect.bisect_left(index, (needle, -1))
            found: list[FakeEntry] = []
            for name, key in index[start:]:
                if not name.startswith(needle):
                    break
                found.append(self.entries[key])
            return found

    def _index(self) -> list[tuple[str, int]]:
        if self._sorted is None or len(self._sorted) != len(self.entries) or self._dirty:
            self._sorted = sorted(
                (entry.filename.casefold(), entry.key) for entry in self.entries.values()
            )
            self._dirty = False
        return self._sorted

    def _render(self, entries: list[FakeEntry], fields: list[str], as_json: bool) -> bytes:
        if as_json:
            return json.dumps([{name: e.value(name) for name in fields} for e in entries]).encode()
        items = "".join(
            "<Item>"
            + "".join(
                f"<Field Name={quoteattr(name)}>{escape(str(e.value(name)))}</Field>"
                for name in fields
            )
            + "</Item>"
            for e in entries
        )
        return f'<MPL Version="2.0" Title="MCWS - Files">{items}</MPL>'.encode()

    def _search(self, params: dict[str, str]) -> tuple[int, str, bytes]:
        fields = params.get("Fields", "Key,Filename").split(",")
        entries = self._matches(params.get("Query", ""))
        as_json = self.json_search and params.get("Action") == "JSON"
        return (
            200,
            "application/json" if as_json else "text/xml",
            self._render(entries, fields, as_json),
        )

    def _get_info(self, params: dict[str, str]) -> tuple[int, str, bytes]:
        if params.get("FileType") != "Key":
            return self._failure("Use the key.")
        with self._lock:
            key = int(params.get("File", "0") or 0)
            entry = self.entries.get(key) or self.removed_entries.get(key)
        if entry is None:
            return self._failure("No file.")
        fields = params.get("Fields", "Key,Filename").split(",")
        return (
            200,
            "application/json",
            self._render([entry], fields, params.get("Action") == "JSON"),
        )

    def _set_info(self, params: dict[str, str]) -> tuple[int, str, bytes]:
        with self._lock:
            dropped = self._drop()
            if dropped is not None:
                return dropped
            recorded = {key: value for key, value in params.items() if key != "Token"}
            if params.get("Dirty") != "0" or not self.flag_supported:
                self.violations.append({"kind": "would_move_and_retag", "params": recorded})
                return self._failure("JRiver would move and retag this file.")
            name = params.get("Field", "")
            if "List" in params or "," in name:
                # MC 34.0.71 ignores the flag on a several-field change and retags the file.
                self.violations.append({"kind": "csv_ignores_the_flag", "params": recorded})
                return self._failure("JRiver would retag this file: a CSV list ignores the flag.")
            if params.get("FileType") != "Key":
                return self._failure("Use the key.")
            entry = self.entries.get(int(params.get("File", "0") or 0))
            if entry is None:
                return self._failure("No file.")
            value = params.get("Value", "")
            changed = False
            if name in self.no_changes_fields:
                self.changes += 1
                return self._no_changes()
            if name == "Filename":
                if value != entry.filename:
                    entry.filename = value
                    self._dirty = True
                    changed = True
            elif name in {"Rating", "Number Plays", "Last Played"}:
                number = int(value) if value else 0
                attribute = {
                    "Rating": "rating",
                    "Number Plays": "plays",
                    "Last Played": "last_played",
                }[name]
                if getattr(entry, attribute) != number:
                    setattr(entry, attribute, number)
                    changed = True
            elif (
                name in self.fields
                and saved_in_tags(self.fields[name])
                and self.tag_field_writes_verified
            ):
                # 0.8.64 (bus 0120): a verified build's put-back of JRiver's own tag value.
                if entry.tags.get(name, "") != value:
                    entry.tags[name] = value
                    changed = True
            elif name in self.fields and saved_in_tags(self.fields[name]) is not False:
                # Saved in tags, or JRiver does not say (None): never BeatNeat's to send.
                self.violations.append({"kind": "tag_field_sent", "params": recorded})
                return self._failure("Tag fields are not BeatNeat's to send.")
            elif name in self.fields and entry.tags.get(name, "") != value:
                # 0.8.64: one of the owner's own fields JRiver keeps out of the file's tags.
                entry.tags[name] = value
                changed = True
            # An unknown field name changes nothing.
            self.changes += 1
            if not changed:
                return self._no_changes()
            return self._ok({})

    def _import(self, params: dict[str, str]) -> tuple[int, str, bytes]:
        folder = params.get("Path", "")
        if not folder:
            return self._failure("No path.")
        if params.get("Block") == "1" and self.import_seconds:
            time.sleep(self.import_seconds)
        with self._lock:
            self.imports.append(folder)
            known = {entry.filename.casefold() for entry in self.entries.values()}
            prefix = folder.rstrip("\\/").casefold()
            if prefix in {name.casefold() for name in self.disk}:
                # One file (MC 34.0.71): only it is read again, or added when not listed.
                listed = self.by_name(folder)
                if listed is None:
                    self._import_file(folder)
                elif self.import_rereads_tag_fields:
                    self._read_tags_again(listed)
                return self._ok({})
            if self.import_rereads_tag_fields:
                present = {name.casefold() for name in self.disk}
                for entry in self.entries.values():
                    name = entry.filename.casefold()
                    after = name[len(prefix) : len(prefix) + 1]
                    # Its folder or one inside it (never a folder whose name only starts so).
                    if name.startswith(prefix) and after in {"\\", "/"} and name in present:
                        self._read_tags_again(entry)
            for name in sorted(self.disk):
                if name.casefold().startswith(prefix) and name.casefold() not in known:
                    self._import_file(name)
        return self._ok({})

    def _read_tags_again(self, entry: FakeEntry) -> None:
        """The file's tags are read again, as MC 34.0.71's probe showed (see the module):
        Rating always, every other field saved in tags only where the file has that tag."""

        tags = self.file_tags.get(entry.filename.casefold(), {})
        if saved_in_tags(self.fields.get("Rating")):
            rating = tags.get("Rating", "")
            entry.rating = int(rating) if rating.isdigit() else 0
        for name, value in tags.items():
            if name != "Rating" and saved_in_tags(self.fields.get(name)):
                entry.tags[name] = value


class _Server(ThreadingHTTPServer):
    fake: FakeMCWS

    def get_request(self) -> tuple[Any, Any]:
        connection, address = super().get_request()
        context = self.fake.tls
        if context is not None:
            connection = context.wrap_socket(connection, server_side=True)
        return connection, address

    def handle_error(self, request: Any, client_address: Any) -> None:
        return


def _sendable(value: str, *, line_breaks: bool) -> bool:
    """Printable text, and (``line_breaks``) the line breaks of a SetInfo value."""

    allowed = "\r\n" if line_breaks else ""
    return all(character.isprintable() or character in allowed for character in value)


def _handler(fake: FakeMCWS) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            limit = (
                PUT_BACK_URL_LIMIT
                if urlsplit(self.path).path.endswith("/File/SetInfo")
                else MAXIMUM_PROVIDER_URL_LENGTH
            )
            if len(self.path) > limit:
                # 0.8.64 (bus 0124): longer than BeatNeat ever sends (MC 34.0.71 itself
                # answered 38,689 characters): a put-back's PUT_BACK_URL_LIMIT, the
                # provider-wide limit for every other call.
                with fake._lock:
                    fake.violations.append({"kind": "url_too_long", "length": len(self.path)})
                self.send_response(414)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            parts = urlsplit(self.path)
            params = dict(parse_qsl(parts.query, keep_blank_values=True))
            status, content_type, body = fake.answer(
                parts.path, params, self.headers.get("Authorization"), self.client_address[0]
            )
            if status == 0:
                self.close_connection = True
                with contextlib.suppress(OSError):
                    self.connection.shutdown(2)
                return
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return Handler
