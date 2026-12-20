"""0.8.64 (review T1011e): Read all plays again drops a play only on lists that prove it gone.

* Both lists of Read all plays again must name their ``totalSize``, and each page's ``size``
  must be its rows; an answer without ``Metadata`` is an empty page only with an explicit size
  or total of 0. Otherwise the list doesn't show the whole history, and the plays are kept,
  saying why. A daily read doesn't need the total, but an answer without its rows fails it.
* Unless the server says the token is its admin's, the rebuild drops only plays of accounts the
  lists named: a history narrowed to the token's own plays keeps everyone else's.
* Why it kept the plays: a refused second list says Plex refused; a first list that keeps
  changing ends ``kept`` with "Plex kept changing while it was read", not ``failed``.
* A play the rebuild keeps takes the facts the lists gave it (its item, account and time).
* The admin check takes HTTP 200 only (a 204 says nothing).
* A history entry counts as listed by its id: one with its id but without its item, account or
  time is listed (it protects that id's stored play) but neither stored nor counted, and it
  doesn't stop the rebuild; only an entry without an id does. Naming the token's account still
  needs every field (such an entry could be the play that contradicts it).

Fake Plex server and synthetic names only.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import urlparse

import pytest
from tests.unit.application.plex_plays_support import SERVER, FakeHistory, FakePlex, FakeTrack
from tests.unit.application.test_v0864_plex_plays_library import DAY, NOW, PLEX_ROOT, _read

from beatneat.application import plex_integration, plex_plays
from beatneat.application.plex_integration import PlexClient
from beatneat.application.plex_plays import (
    KEPT_BUSY,
    KEPT_PAGE_MISMATCH,
    KEPT_REFUSED_AGAIN,
    KEPT_UNPROVEN,
    KEPT_UNREADABLE,
)
from beatneat.db.plex_plays import PlexPlaysStore

HISTORY = "/status/sessions/history/all"
ONE = FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"])


def _plays(count: int, *, account: int = 1, oldest_days: int = 60) -> list[FakeHistory]:
    """``count`` plays of track 1, from ``oldest_days`` ago to a day ago (ids 1 to count)."""

    step = (oldest_days - 1) * DAY // max(1, count - 1)
    return [FakeHistory(i + 1, account, "1", NOW - DAY - i * step) for i in range(count)]


def _stored(store: PlexPlaysStore) -> dict[str, int]:
    """The published plays: history id -> account."""

    with store._read() as db:
        assert db is not None
        return {
            str(row[0]): int(row[1])
            for row in db.execute("SELECT history_id, account_id FROM history WHERE staged IS NULL")
        }


def _starts(plex: FakePlex) -> list[int]:
    return [
        int(headers.get("X-Plex-Container-Start", "0"))
        for _method, path, _query, headers in plex.requests
        if path == HISTORY
    ]


class _Served(FakePlex):
    """History answers shaped by the test: ``cap`` rows a page and no ``totalSize`` (a server
    sending fewer rows than asked for without a total), or ``envelope`` as the whole
    container; ``strip`` removes these fields from the entries of these history ids."""

    cap: int | None = None
    envelope: dict[str, Any] | None = None
    strip: dict[int, tuple[str, ...]] | None = None

    def __call__(self, method: str, url: str, headers: Any, *rest: Any) -> bytes:
        if urlparse(url).path == HISTORY and self.envelope is not None:
            self.requests.append((method, HISTORY, {}, dict(headers)))
            return json.dumps({"MediaContainer": self.envelope}).encode()
        result = super().__call__(method, url, headers, *rest)
        if urlparse(url).path != HISTORY:
            return result
        body = json.loads(result)
        container = body["MediaContainer"]
        for row in container["Metadata"]:
            entry = int(str(row["historyKey"]).rsplit("/", 1)[1])
            for name in (self.strip or {}).get(entry, ()):
                row.pop(name, None)
        if self.cap is not None:
            rows = container["Metadata"][: self.cap]
            body["MediaContainer"] = {"size": len(rows), "Metadata": rows}
        return json.dumps(body).encode()


class _PagedBy2(PlexClient):
    def iter_play_history(self, library_key: str, **keywords: Any) -> Any:
        return super().iter_play_history(library_key, page_size=2, **keywords)


class _BusyServer(FakePlex):
    """Someone keeps listening: each history page after a listing's first records a new play
    at the top (newest first)."""

    busy = False
    next_id = 1000

    def client(self, **keywords: Any) -> PlexClient:
        return _PagedBy2(SERVER, token="synthetic-token", transport=self, **keywords)

    def __call__(self, method: str, url: str, headers: Any, *rest: Any) -> bytes:
        later = int(headers.get("X-Plex-Container-Start", "0")) > 0
        if self.busy and urlparse(url).path == HISTORY and later:
            self.next_id += 1
            self.history.append(FakeHistory(self.next_id, 1, "1", NOW))
        return super().__call__(method, url, headers, *rest)


class _SecondListRefused(FakePlex):
    """Read all plays again's first full list is answered, the second refused (HTTP 403)."""

    listings = 0
    refuse_second = False

    def __call__(self, method: str, url: str, headers: Any, *rest: Any) -> bytes:
        if urlparse(url).path == HISTORY and int(headers.get("X-Plex-Container-Start", "0")) == 0:
            self.listings += 1
            if self.refuse_second and self.listings == 2:
                self.refuse_history = 403
        return super().__call__(method, url, headers, *rest)


# ---- F1: a list proves it is whole ---------------------------------------------------------------
def test_a_list_without_its_total_keeps_every_play_and_says_why(tmp_path: Path) -> None:
    plex = _Served(tracks=[ONE], history=_plays(6))
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["new_plays"] == 6
    everything = _stored(store)
    plex.cap = 2  # two rows a page, no total: a short page proves nothing
    result = _read(plex, tmp_path, store, again=True)
    assert result["status"] == "kept" and result["message"] == KEPT_UNPROVEN, result
    assert _stored(store) == everything
    # A daily read needs no total (it only adds plays).
    assert _read(plex, tmp_path, store)["status"] == "read"
    assert _stored(store) == everything


@pytest.mark.parametrize(
    "envelope",
    [
        {},
        {"size": 3},
        {"offset": 0, "size": 3},
        {"offset": 0, "size": 3, "totalSize": 3},
        {"offset": 0, "size": 1, "Metadata": "one"},
        {"offset": 0, "size": 3, "totalSize": 3, "Metadata": "one"},
    ],
    ids=["empty", "size", "offset", "total", "short-no-total", "size-not-rows"],
)
def test_an_answer_that_does_not_show_its_rows_keeps_every_play(
    tmp_path: Path, envelope: dict[str, Any]
) -> None:
    plex = _Served(tracks=[ONE], history=_plays(3))
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["new_plays"] == 3
    published = store.published("config-1")
    if envelope.get("Metadata") == "one":
        envelope = {**envelope, "Metadata": [plex._entry(plex.history[0])]}
    plex.envelope = envelope
    result = _read(plex, tmp_path, store, again=True)
    # Review T1011g: only a page without its total is one that can't finish on this server; a
    # page that doesn't hold the plays it names tries again the next night.
    expected = (
        KEPT_UNPROVEN
        if "totalSize" not in envelope and "Metadata" in envelope
        else (KEPT_PAGE_MISMATCH)
    )
    assert result["status"] == "kept" and result["message"] == expected, result
    assert _stored(store) == {"1": 1, "2": 1, "3": 1}
    assert store.published("config-1") == published and store.holder() is None


@pytest.mark.parametrize("admin", [True, None])
def test_an_explicitly_empty_history_drops_every_play_for_the_admin_only(
    tmp_path: Path, admin: bool | None
) -> None:
    plex = _Served(tracks=[ONE], history=_plays(3), admin=admin)
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["new_plays"] == 3
    plex.envelope = {"offset": 0, "size": 0, "totalSize": 0}
    result = _read(plex, tmp_path, store, again=True)
    # Whole and empty: the admin's history drops every play; another token's empty history
    # names no account, so none of its plays may go (it may see only its own).
    assert result["status"] == "read" and result["dropped_plays"] == (3 if admin else 0)
    assert _stored(store) == ({} if admin else {"1": 1, "2": 1, "3": 1})


def test_a_daily_read_of_an_answer_without_its_rows_fails_and_keeps_the_last_read(
    tmp_path: Path,
) -> None:
    plex = _Served(tracks=[ONE], history=_plays(2))
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["status"] == "read"
    published = store.published("config-1")
    plex.envelope = {"size": 2}
    assert _read(plex, tmp_path, store)["status"] == "failed"
    assert store.published("config-1") == published
    # An explicit empty page (no total) is a daily read with no new play.
    plex.envelope = {"size": 0}
    result = _read(plex, tmp_path, store)
    assert result["status"] == "read" and result["new_plays"] == 0


# ---- F2: a narrowed history --------------------------------------------------------------------
def test_a_narrowed_history_keeps_the_other_accounts_plays(tmp_path: Path) -> None:
    plex = FakePlex(
        admin=True,
        tracks=[ONE],
        history=[*_plays(3, account=1), FakeHistory(50, 2, "1", NOW - 60 * DAY)],
    )
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["new_plays"] == 4
    # The token is no longer known as the admin's, and Plex lists only its own plays now; one of
    # them was deleted in Plex.
    plex.admin = None
    plex.history = [play for play in plex.history if play.account == 1 and play.history_id != 3]
    result = _read(plex, tmp_path, store, again=True)
    assert result["status"] == "read" and result["dropped_plays"] == 1, result
    assert _stored(store) == {"1": 1, "2": 1, "50": 2}


def test_the_admins_whole_history_drops_another_accounts_deleted_play(tmp_path: Path) -> None:
    plex = FakePlex(
        admin=True,
        tracks=[ONE],
        history=[*_plays(2, account=1), FakeHistory(50, 2, "1", NOW - 60 * DAY)],
    )
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["new_plays"] == 3
    plex.history = [play for play in plex.history if play.history_id != 50]
    result = _read(plex, tmp_path, store, again=True)
    assert result["status"] == "read" and result["dropped_plays"] == 1, result
    assert _stored(store) == {"1": 1, "2": 1}


# ---- F4: why it kept the plays -------------------------------------------------------------------
def test_a_refused_second_list_says_plex_refused(tmp_path: Path) -> None:
    plex = _SecondListRefused(tracks=[ONE], history=_plays(3))
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["status"] == "read"
    plex.listings, plex.refuse_second = 0, True
    result = _read(plex, tmp_path, store, again=True)
    # Review T1011g: its own reason (the first list was shared), tried again the next night.
    assert result["status"] == "kept" and result["message"] == KEPT_REFUSED_AGAIN, result
    assert result["reason"] == "refused_again"
    assert set(_stored(store)) == {"1", "2", "3"}


def test_a_first_list_that_keeps_changing_ends_kept_with_its_reason(tmp_path: Path) -> None:
    plex = _BusyServer(tracks=[ONE], history=_plays(6))
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["status"] == "read"
    published = store.published("config-1")
    plex.requests.clear()
    plex.busy = True
    result = _read(plex, tmp_path, store, again=True)
    assert result["status"] == "kept" and result["message"] == KEPT_BUSY, result
    assert "kept changing while it was read" in KEPT_BUSY
    assert _starts(plex).count(0) == plex_plays.HISTORY_ATTEMPTS
    assert store.published("config-1") == published and store.holder() is None
    assert set(_stored(store)) == {str(i) for i in range(1, 7)}


def test_a_daily_read_that_keeps_changing_still_fails(tmp_path: Path) -> None:
    plex = _BusyServer(tracks=[ONE], history=_plays(6))
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["status"] == "read"
    plex.busy = True  # the last 30 days hold three plays: two pages
    result = _read(plex, tmp_path, store)
    assert result["status"] == "failed" and "changed while it was read" in result["message"]


# ---- F5: a kept play takes its new facts ---------------------------------------------------
def test_read_all_plays_again_refreshes_a_kept_plays_facts(tmp_path: Path) -> None:
    plex = FakePlex(
        tracks=[ONE, FakeTrack("2", [f"{PLEX_ROOT}/two.mp3"])],
        history=[FakeHistory(1, 1, "1", NOW - DAY)],
    )
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["status"] == "read"
    # Plex gives the same play another item and account (an item added again).
    plex.history = [FakeHistory(1, 2, "2", NOW - DAY)]
    assert _read(plex, tmp_path, store, again=True)["status"] == "read"
    snapshot = store.snapshot("config-1")
    assert snapshot is not None and dict(snapshot.history_plays) == {2: 1}
    with store._read() as db:
        assert db is not None
        row = db.execute("SELECT rating_key, path_key FROM history").fetchone()
    assert row[0] == "2" and str(row[1]).endswith("two.mp3")


# ---- F6: the admin check takes HTTP 200 only -----------------------------------------------------
class _Answer(io.BytesIO):
    headers: ClassVar[dict[str, str]] = {}

    def __init__(self, status: int, body: bytes) -> None:
        super().__init__(body)
        self.status = self.code = status

    def getcode(self) -> int:
        return self.code

    def geturl(self) -> str:
        return "https://plex.example/myplex/account"


@pytest.mark.parametrize(("status", "body", "admin"), [(204, b"", None), (200, b"{}", True)])
def test_the_admin_check_takes_only_http_200(
    monkeypatch: pytest.MonkeyPatch, status: int, body: bytes, admin: bool | None
) -> None:
    class Opener:
        def open(self, _request: Any, timeout: float) -> _Answer:
            return _Answer(status, body)

    monkeypatch.setattr(plex_integration, "build_opener", lambda *_arguments: Opener())
    monkeypatch.setattr(plex_integration.CREDENTIALS, "accepted", lambda *_arguments: None)
    client = plex_integration.PlexClient("https://plex.example", token="synthetic")
    assert client.token_is_admin() is admin


def test_an_admin_answer_without_a_status_is_not_taken(monkeypatch: pytest.MonkeyPatch) -> None:
    # A reply that names no HTTP status (no ``status``, no ``getcode``) doesn't prove a 200.
    class _Bare(io.BytesIO):
        headers: ClassVar[dict[str, str]] = {}

        def geturl(self) -> str:
            return "https://plex.example/myplex/account"

    class Opener:
        def open(self, _request: Any, timeout: float) -> _Bare:
            return _Bare(b"{}")

    monkeypatch.setattr(plex_integration, "build_opener", lambda *_arguments: Opener())
    monkeypatch.setattr(plex_integration.CREDENTIALS, "accepted", lambda *_arguments: None)
    client = plex_integration.PlexClient("https://plex.example", token="synthetic")
    assert client.token_is_admin() is None


# ---- F7: an entry is listed by its id ------------------------------------------------------------
def test_an_entry_with_its_id_but_no_account_is_listed_and_not_counted(tmp_path: Path) -> None:
    plex = _Served(tracks=[ONE], history=_plays(3))
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["new_plays"] == 3
    # Plex now sends play 2 without its account, and a new play 9 without its time.
    plex.history = [*plex.history, FakeHistory(9, 1, "1", NOW - 2 * DAY)]
    plex.strip = {2: ("accountID",), 9: ("viewedAt",)}
    daily = _read(plex, tmp_path, store, clock=lambda: NOW + DAY)
    # Naming the token's account still needs every field.
    assert daily["status"] == "read" and not daily["history_complete"]
    assert set(_stored(store)) == {"1", "2", "3"}
    # The rebuild goes on: play 2 is listed (kept), play 9 neither stored nor counted.
    again = _read(plex, tmp_path, store, again=True)
    assert again["status"] == "read" and again["dropped_plays"] == 0, again
    assert set(_stored(store)) == {"1", "2", "3"}
    # A play deleted in Plex still goes.
    plex.history = [play for play in plex.history if play.history_id != 3]
    again = _read(plex, tmp_path, store, again=True)
    assert again["status"] == "read" and again["dropped_plays"] == 1, again
    assert set(_stored(store)) == {"1", "2"}


def test_an_entry_without_its_id_keeps_the_plays(tmp_path: Path) -> None:
    plex = _Served(tracks=[ONE], history=_plays(3))
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["new_plays"] == 3
    plex.history = [play for play in plex.history if play.history_id != 3]
    plex.strip = {2: ("historyKey",)}
    result = _read(plex, tmp_path, store, again=True)
    assert result["status"] == "kept" and result["message"] == KEPT_UNREADABLE, result
    assert set(_stored(store)) == {"1", "2", "3"}
