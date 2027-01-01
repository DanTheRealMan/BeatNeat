"""A made-up Plex that keeps ordinary playlists, for the real ``PlexClient`` (0.9.11).

It answers the client's requests one by one. A fault can hit any of them: Plex is not there, does
the command and its answer gets lost, does it only ``after`` that many more requests (``late``), or
BeatNeat itself ends (:class:`Crash`) just before or just after it. ``between`` changes a playlist
from outside just before a request."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Literal
from urllib.parse import parse_qs, urlsplit

from beatneat.application.plex_integration import (
    PlexAccessRefusedError,
    PlexClient,
    PlexIntegrationError,
    PlexNotFoundError,
    PlexUnavailableError,
    _http_error,
)

type Fault = Literal["crash_before", "crash_after", "refused", "lost", "down", "failed", "late"]


class Crash(BaseException):
    """BeatNeat ended here: no handler runs, as after a power cut."""


@dataclass
class ListInPlex:
    title: str
    rows: list[tuple[int, str]] = field(default_factory=list)
    smart: bool = False

    @property
    def songs(self) -> list[str]:
        return [song for _entry, song in self.rows]


@dataclass
class FakePlexServer:
    machine: str = "server-1"
    version: str = "1.42.0"
    lists: dict[str, ListInPlex] = field(default_factory=dict)
    library: dict[str, str] = field(default_factory=dict)  # song: title
    requests: list[tuple[str, str]] = field(default_factory=list)
    # The request (counted from 1 since ``arm``) that the fault hits.
    fault: tuple[int, Fault] | None = None
    between: dict[int, Callable[[], None]] = field(default_factory=dict)
    # Plex removes a playlist once its last entry leaves (what the trial must find out).
    drops_empty: bool = False
    # The names of all playlists that were ever made through the API.
    made: list[str] = field(default_factory=list)
    # Songs that Plex lists, but takes into no playlist (any more).
    unwilling: set[str] = field(default_factory=set)
    # Playlists that belong to another user: they can be read, but not changed.
    foreign: set[str] = field(default_factory=set)
    # A page with a song that Plex doesn't take fails as a whole, instead of leaving it out.
    all_or_nothing: bool = False
    # How emptying goes wrong: how many entries leave, and after how many more requests the rest
    # of it happens (None: never). The answer to it is lost when it comes late.
    empties: int | None = None
    late: int | None = None
    fails: bool = False  # Plex says that the emptying failed
    cannot_empty: int | None = None  # the answer of a Plex that can't empty a playlist
    after: int = 10_000  # when a ``late`` command is done
    # Called after every request that was carried out.
    check: Callable[[], None] = lambda: None
    _count: int = 0
    _waiting: tuple[int, str] | None = None
    _held: tuple[int, Callable[[], Any]] | None = None
    _next: int = 1_000

    # ---- setting up ------------------------------------------------------------------------------
    def add(self, title: str, songs: Iterable[str], *, smart: bool = False) -> str:
        key = self._number()
        self.lists[key] = ListInPlex(title, smart=smart)
        for song in songs:
            self.library.setdefault(song, f"Song {song}")
            self.lists[key].rows.append((int(self._number()), song))
        return key

    def client(self) -> PlexClient:
        return PlexClient("https://plex.example.test:32400", token="t", transport=self.answer)

    def arm(self, fault: tuple[int, Fault] | None = None) -> None:
        """Count requests from here. The fault hits once, but ``down`` stays."""

        self._count, self.fault, self.between = 0, fault, {}

    def _number(self) -> str:
        self._next += 1
        return str(self._next)

    def writes_since(self, start: int) -> list[tuple[str, str]]:
        return [request for request in self.requests[start:] if request[0] != "GET"]

    @property
    def writes(self) -> list[tuple[str, str]]:
        return [request for request in self.requests if request[0] != "GET"]

    def finish_emptying(self) -> None:
        """Do what a late emptying, or another late command, still had to do."""

        waiting, self._waiting = self._waiting, None
        if waiting is not None and waiting[1] in self.lists:
            self.lists[waiting[1]].rows.clear()
            self.check()
        held, self._held = self._held, None
        if held is not None:
            # What was armed since is for the next emptying, not for this one.
            armed, self.empties, self.late = (self.empties, self.late), None, None
            with suppress(PlexIntegrationError):
                held[1]()
            self.empties, self.late = armed
            self.check()

    # ---- answering -------------------------------------------------------------------------------
    def answer(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float, limit: int
    ) -> bytes:
        self._count += 1
        if any(some is not None and some[0] <= self._count for some in (self._waiting, self._held)):
            self.finish_emptying()
        if (change := self.between.pop(self._count, None)) is not None:
            change()
        fault = None
        if self.fault is not None:
            number, kind = self.fault
            if number == self._count or (kind == "down" and self._count > number):
                fault = kind
        if fault == "crash_before":
            raise Crash
        if fault in {"refused", "down"}:
            raise PlexUnavailableError("Plex server is unavailable.", cause="connection_refused")
        if fault == "failed":
            raise PlexIntegrationError("Plex rejected the request with HTTP 500.")
        parts = urlsplit(url)
        self.requests.append((method, parts.path))
        ask = partial(self._do, method, parts.path, parse_qs(parts.query), headers)
        if fault == "late":
            if method != "GET":
                self._held = (self._count + self.after, ask)
            raise PlexUnavailableError("Plex server is unavailable (timeout).", cause="timeout")
        body = ask()
        self.check()
        if fault == "crash_after":
            raise Crash
        if fault == "lost":
            raise PlexUnavailableError("Plex server is unavailable (timeout).", cause="timeout")
        return json.dumps({"MediaContainer": body}).encode()

    def _do(
        self, method: str, path: str, query: dict[str, list[str]], headers: Mapping[str, str]
    ) -> dict[str, Any]:
        if path == "/":
            return {"machineIdentifier": self.machine, "version": self.version}
        if path == "/playlists":
            if method == "POST":
                assert query["smart"] == ["0"] and query["type"] == ["audio"]
                self.made.append(query["title"][0])
                return self._listing([self.add(query["title"][0], ())])
            return self._listing(list(self.lists))
        if match := re.fullmatch(r"/library/metadata/([0-9,]+)", path):
            found = [song for song in match[1].split(",") if song in self.library]
            if not found:
                raise PlexNotFoundError("Plex rejected the request with HTTP 404.")
            return {"Metadata": [self._song(song) for song in found]}
        match = re.fullmatch(r"/playlists/(\d+)(/items(?:/(\d+)(/move)?)?)?", path)
        assert match, (method, path)
        key, items, entry, move = match.groups()
        if key not in self.lists:
            raise PlexNotFoundError("Plex rejected the request with HTTP 404.")
        held = self.lists[key]
        if items is None:
            if method == "DELETE":
                del self.lists[key]
                return {}
            return self._listing([key])
        assert method == "GET" or not held.smart
        if method != "GET" and key in self.foreign:
            raise PlexAccessRefusedError("Plex refused the request.", status=403)
        if method == "GET":
            start = int(headers["X-Plex-Container-Start"])
            size = int(headers["X-Plex-Container-Size"])
            page = held.rows[start : start + size]
            return {
                "offset": start,
                "size": len(page),
                "totalSize": len(held.rows),
                "Metadata": [{**self._song(song), "playlistItemID": row} for row, song in page],
            }
        if entry is None and method == "PUT":
            songs = query["uri"][0].rpartition("/")[2].split(",")
            assert len(set(songs)) == len(songs) <= 250, "Plex needs distinct songs in a page"
            assert self.machine in query["uri"][0]
            takes = [song for song in songs if song in self.library.keys() - self.unwilling]
            if self.all_or_nothing and takes != songs:
                raise _http_error(500)
            held.rows += [(int(self._number()), song) for song in takes]
            return {}
        if entry is None:
            assert method == "DELETE"
            if self.cannot_empty is not None:
                raise _http_error(self.cannot_empty)
            if self.late is not None or self.empties is not None:
                del held.rows[: self.empties or 0]
                if self.late is not None:
                    if not held.rows:
                        self.late = None
                        raise PlexUnavailableError("Plex server is unavailable.", cause="timeout")
                    self._waiting = (self._count + self.late, key)
                    raise PlexUnavailableError("Plex server is unavailable.", cause="timeout")
                if self.fails:
                    raise PlexIntegrationError("Plex rejected the request with HTTP 500.")
                return {}
            held.rows.clear()
            if self.drops_empty:
                del self.lists[key]
            return {}
        place = next((n for n, row in enumerate(held.rows) if row[0] == int(entry)), None)
        if place is None:
            raise PlexNotFoundError("Plex rejected the request with HTTP 404.")
        after = int(query["after"][0]) if "after" in query else None
        if after is not None and all(number != after for number, _song in held.rows):
            raise PlexNotFoundError("Plex rejected the request with HTTP 404.")
        row = held.rows.pop(place)
        if move:
            entries = [number for number, _song in held.rows]
            held.rows.insert(0 if after is None else entries.index(after) + 1, row)
        else:
            assert method == "DELETE"
        return {}

    def _listing(self, keys: list[str]) -> dict[str, Any]:
        return {
            "offset": 0,
            "size": len(keys),
            "Metadata": [
                {
                    "ratingKey": key,
                    "title": self.lists[key].title,
                    "playlistType": "audio",
                    "smart": self.lists[key].smart,
                    "leafCount": len(self.lists[key].rows),
                }
                for key in keys
            ],
        }

    def _song(self, song: str) -> dict[str, Any]:
        return {
            "ratingKey": song,
            "type": "track",
            "title": self.library.get(song, ""),
            "grandparentTitle": "The Lanterns",
            "parentTitle": "Harbour",
            "Media": [{"Part": [{"file": f"/music/{song}.flac"}]}],
        }


__all__ = ["Crash", "FakePlexServer", "Fault", "ListInPlex"]
