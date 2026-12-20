"""A fake Plex Media Server for the 0.8.64 plays read (no network, synthetic data only).

``FakePlex`` answers the requests the read sends: the server's identity (``/``, signed in to
Plex unless ``signed_in`` is False), the music
library's tracks with their play counts and ratings (``/library/sections/<key>/all``, paged by
the ``X-Plex-Container-*`` headers), the play history (``/status/sessions/history/all``, newest
first, filtered by ``viewedAt>``; each page names its ``size`` and the ``totalSize``, as Plex
does), the accounts (``/accounts``) and, when ``admin`` says, whether
the token is the server admin's (``/myplex/account``: True answers, False refuses with HTTP 403,
None: the server does not know the request). Every request is recorded. Account names are
generic.

``name_token_account`` marks the published read's token account as found, for tests about
counting a known account's plays whose few tracks are too few for the plays to name it.

``lock_cache`` makes a plays cache unreadable the way a lock held past the timeout does (review
T1011g: a damaged cache file is set aside instead, so tests of an unreadable cache use a lock).
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from beatneat.application.plex_integration import PlexClient, PlexIntegrationError
from beatneat.db.plex_plays import STORE_NAME, PlexPlaysStore, PlexPlaysUnreadable

SERVER = "http://127.0.0.1:32400"


@dataclass
class FakeTrack:
    rating_key: str
    files: Sequence[str]
    plays: int = 0
    last: int | None = None
    rating: float | None = None


@dataclass
class FakeHistory:
    history_id: int
    account: int
    rating_key: str
    viewed_at: int
    kind: str = "track"


@dataclass
class FakePlex:
    tracks: list[FakeTrack] = field(default_factory=list)
    history: list[FakeHistory] = field(default_factory=list)
    accounts: Mapping[int, str] = field(
        default_factory=lambda: {0: "", 1: "Listener A", 2: "Listener B"}
    )
    machine: str = "machine-1"
    refuse_history: int | None = None
    admin: bool | None = None
    # 0.8.64 (review T1011d): the root reports the server signed in to Plex.
    signed_in: bool = True
    requests: list[tuple[str, str, dict[str, list[str]], dict[str, str]]] = field(
        default_factory=list
    )

    def client(self, **keywords: Any) -> PlexClient:
        return PlexClient(SERVER, token="synthetic-token", transport=self, **keywords)

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], _timeout: float, _limit: int
    ) -> bytes:
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        self.requests.append((method, parsed.path, query, dict(headers)))
        start = int(headers.get("X-Plex-Container-Start", "0"))
        size = int(headers.get("X-Plex-Container-Size", "1000000"))
        if parsed.path in {"", "/"}:
            body: dict[str, Any] = {
                "friendlyName": "Fake",
                "version": "1.0",
                "machineIdentifier": self.machine,
                "myPlex": self.signed_in,
                "myPlexSigninState": "ok" if self.signed_in else "none",
            }
        elif parsed.path.startswith("/library/sections/") and parsed.path.endswith("/all"):
            body = {"Metadata": [self._track(track) for track in self.tracks[start : start + size]]}
        elif parsed.path == "/status/sessions/history/all":
            if self.refuse_history is not None:
                from beatneat.application.plex_integration import _http_error

                raise _http_error(self.refuse_history)
            after = int(query["viewedAt>"][0]) if "viewedAt>" in query else None
            entries = sorted(
                (entry for entry in self.history if after is None or entry.viewed_at > after),
                key=lambda entry: -entry.viewed_at,
            )
            rows = [self._entry(entry) for entry in entries[start : start + size]]
            # 0.8.64 (review T1011e): as Plex does, the page names its size and the total.
            body = {"size": len(rows), "totalSize": len(entries), "Metadata": rows}
        elif parsed.path == "/accounts":
            body = {"Account": [{"id": key, "name": name} for key, name in self.accounts.items()]}
        elif parsed.path == "/myplex/account" and self.admin is not None:
            if not self.admin:
                from beatneat.application.plex_integration import _http_error

                raise _http_error(403)
            body = {"signInState": "ok", "username": "synthetic-admin"}
        else:
            raise PlexIntegrationError(f"Unexpected request {parsed.path}")
        return json.dumps({"MediaContainer": body}).encode("utf-8")

    @staticmethod
    def _track(track: FakeTrack) -> dict[str, Any]:
        item: dict[str, Any] = {
            "ratingKey": track.rating_key,
            "type": "track",
            "Media": [{"Part": [{"file": path}]} for path in track.files],
        }
        if track.plays:
            item["viewCount"] = track.plays
        if track.last is not None:
            item["lastViewedAt"] = track.last
        if track.rating is not None:
            item["userRating"] = track.rating
        return item

    @staticmethod
    def _entry(entry: FakeHistory) -> dict[str, Any]:
        return {
            "historyKey": f"/status/sessions/history/{entry.history_id}",
            "key": f"/library/metadata/{entry.rating_key}",
            "ratingKey": entry.rating_key,
            "type": entry.kind,
            "viewedAt": entry.viewed_at,
            "accountID": entry.account,
        }

    def paths(self, kind: str) -> list[str]:
        return [path for _method, path, _query, _headers in self.requests if kind in path]


def name_token_account(cache: Path, account: int) -> None:
    """Mark the published read's token account as ``account``, found (0.8.64: the plays name
    it only from three tracks on; a test about a known account's plays starts here)."""

    with closing(sqlite3.connect(cache / STORE_NAME)) as db, db:
        db.execute(
            "UPDATE reads SET token_account = ?, token_account_found = 1 "
            "WHERE published_at IS NOT NULL",
            (account,),
        )


def lock_cache(store: PlexPlaysStore, monkeypatch: Any) -> None:
    """The cache locked by another program for longer than the timeout: the claim and every
    read of the cache fail (``sqlite3.OperationalError``, ``PlexPlaysUnreadable``)."""

    def locked(*_args: Any, **_kwargs: Any) -> Any:
        raise sqlite3.OperationalError("database is locked")

    def unreadable(*_args: Any, **_kwargs: Any) -> Any:
        raise PlexPlaysUnreadable("database is locked")

    monkeypatch.setattr(store, "claim", locked)
    monkeypatch.setattr(store, "read_all_again", locked)
    monkeypatch.setattr(store, "summary", unreadable)
    monkeypatch.setattr(store, "published", unreadable)


__all__ = [
    "SERVER",
    "FakeHistory",
    "FakePlex",
    "FakeTrack",
    "lock_cache",
    "name_token_account",
]
