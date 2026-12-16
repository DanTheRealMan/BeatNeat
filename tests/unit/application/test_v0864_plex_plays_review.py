"""0.8.64 review (T1011): a Plex plays read publishes only complete data, under its claim.

The review found that a short page could end a read early, a failed history scan could publish
part of the history, a reader that lost its claim could still reset or publish, a refused history
still counted other accounts' old plays, By year played could mix two reads, a decomposed Library
name could miss a multi-part item, a stop could let an opening read start, and two reads in one
second shared a figure's version. Fake Plex servers and synthetic names only.
"""

from __future__ import annotations

import json
import threading
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest
from sqlalchemy import update
from tests.unit.application.genre_history_support import TRACKS, build_library
from tests.unit.application.plex_plays_support import SERVER, FakeHistory, FakePlex, FakeTrack

from beatneat.application import plex_integration, plex_plays
from beatneat.application.genre_history import reads
from beatneat.application.genre_history.cube import CUBES, CubeRules
from beatneat.application.genre_history.plays import PlexPlays
from beatneat.application.plex_integration import PlexClient, PlexPathMapper
from beatneat.application.plex_plays import PlexPlaysSetup, plays_by_path
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plex_plays import PlexPlaysStore
from beatneat.domain.analytics import DEFAULT_JUNK_GENRES

REMOTE = "/test/music"
Y2022 = int(datetime(2022, 6, 15, 12, tzinfo=UTC).timestamp())
Y2024 = int(datetime(2024, 6, 15, 12, tzinfo=UTC).timestamp())
NAME = f"000 {TRACKS[0].title}.mp3"


def _track(key: str, *paths: str, plays: int = 1) -> FakeTrack:
    return FakeTrack(key, [f"{REMOTE}/{path}" for path in paths], plays=plays)


def _read(root: Path, client: Any, store: PlexPlaysStore | None = None, **keywords: Any) -> Any:
    return plex_plays.read_plex_plays(
        PlexPlaysSetup("config", "7", client, PlexPathMapper(str(root / "Music"), REMOTE)),
        store or PlexPlaysStore(root / "cache"),
        owner=keywords.pop("owner", "test"),
        pause=0,
        sleep=lambda _seconds: None,
        **keywords,
    )


def _key(root: Path, name: str = NAME) -> str:
    return normalize_path(root / "Music" / name)


def _rules() -> CubeRules:
    return CubeRules(DEFAULT_JUNK_GENRES, "when_alone", "split", basis="release", plays="sum")


class _Windowed(FakePlex):
    """Names its window (offset, size, totalSize) and returns one entry per page."""

    def __call__(self, method: str, url: str, headers: Any, timeout: float, limit: int) -> bytes:
        container = json.loads(super().__call__(method, url, headers, timeout, limit))[
            "MediaContainer"
        ]
        if "Metadata" in container:
            start = int(headers["X-Plex-Container-Start"])
            rows = container["Metadata"][:1]
            history = urlparse(url).path.endswith("/history/all")
            total = len(self.history) if history else len(self.tracks)
            container.update(offset=start, size=len(rows), totalSize=total, Metadata=rows)
        return json.dumps({"MediaContainer": container}).encode()


# ---- pages ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("stream", ["tracks", "history"])
def test_a_short_page_before_the_total_is_not_the_end(stream: str) -> None:
    server = _Windowed(
        tracks=[_track("1", NAME), _track("2", "Second.mp3")],
        history=[FakeHistory(1, 2, "1", Y2024), FakeHistory(2, 2, "2", Y2022)],
    )
    client = server.client()
    pages = (
        list(client.iter_track_plays("7", page_size=2))
        if stream == "tracks"
        else list(client.iter_play_history("7", page_size=2))
    )
    assert sum(map(len, pages)) == 2
    starts = [headers["X-Plex-Container-Start"] for *_rest, headers in server.requests]
    assert starts == ["0", "1"]


def test_a_window_other_than_asked_for_fails_closed() -> None:
    class Shifted(_Windowed):
        def __call__(self, method: str, url: str, headers: Any, *rest: Any) -> bytes:
            moved = {**headers, "X-Plex-Container-Start": "5"}
            return super().__call__(method, url, moved, *rest)

    server = Shifted(tracks=[_track(str(key), f"{key}.mp3") for key in range(8)])
    with pytest.raises(plex_integration.PlexIntegrationError, match="another part"):
        list(server.client().iter_track_plays("7", page_size=2))


def test_a_library_past_the_bound_is_never_published_as_complete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(plex_integration, "_MAX_TRACKS", 1_000)
    server = FakePlex(tracks=[_track(str(key + 1), f"{key}.mp3") for key in range(1_001)])
    result = _read(tmp_path, server.client())
    assert result["status"] == "failed" and "stopped before its end" in result["message"]
    assert PlexPlaysStore(tmp_path / "cache").published("config") is None


# ---- a failed history scan ---------------------------------------------------------------------
class _OnePerPage(PlexClient):
    def iter_play_history(self, library_key: str, **keywords: Any) -> Any:
        return super().iter_play_history(library_key, page_size=1, **keywords)


class _RepeatsPageEleven(FakePlex):
    # Its last page (the tenth: the fake names its total, so the read stops there) repeats
    # the ninth.
    def __call__(self, method: str, url: str, headers: Any, *rest: Any) -> bytes:
        if urlparse(url).path.endswith("/history/all") and headers["X-Plex-Container-Start"] == "9":
            headers = {**headers, "X-Plex-Container-Start": "8"}
        return super().__call__(method, url, headers, *rest)


def test_a_failed_history_scan_publishes_nothing_and_keeps_the_checkpoint(
    tmp_path: Path,
) -> None:
    store = PlexPlaysStore(tmp_path / "cache")
    first = FakePlex(tracks=[_track("1", NAME, plays=4)], history=[FakeHistory(1, 1, "1", Y2022)])
    assert _read(tmp_path, first.client(), store)["status"] == "read"
    before = store.published("config")
    later = _RepeatsPageEleven(
        tracks=[_track("1", NAME, plays=12)],
        history=[FakeHistory(key + 2, 2, "1", Y2024 + key) for key in range(10)],
    )
    client = _OnePerPage(SERVER, token="synthetic-token", transport=later)
    result = _read(tmp_path, client, store)
    assert result["status"] == "failed"
    assert store.published("config") == before
    assert store.history_through("config", "machine-1") == Y2022


def test_a_refused_history_after_a_read_counts_only_your_plays(tmp_path: Path) -> None:
    store = PlexPlaysStore(tmp_path / "cache")
    server = FakePlex(tracks=[_track("1", NAME, plays=4)], history=[FakeHistory(1, 2, "1", Y2022)])
    assert _read(tmp_path, server.client(), store)["status"] == "read"
    server.refuse_history = 403
    result = _read(tmp_path, server.client(), store)
    assert result["status"] == "read" and not result["history_read"]
    snapshot = store.snapshot("config")
    assert snapshot is not None and "only your own plays" in snapshot.read.history_note
    assert not snapshot.history and not snapshot.history_plays
    found = plays_by_path(snapshot, "", lambda paths: paths)
    assert found.by_path[_key(tmp_path)].total == 4
    summary = store.summary("config")
    assert summary is not None and summary["history_plays"] == 0
    assert all(plays == 0 for _account, _name, plays, _first, _last in summary["accounts"])
    # The plays stay stored: a later read that lists the history again goes on from them.
    assert store.history_through("config", "machine-1") == Y2022


# ---- the claim -----------------------------------------------------------------------------------
def test_a_reader_that_lost_its_claim_cannot_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = PlexPlaysStore(tmp_path / "cache")
    other = PlexPlaysStore(tmp_path / "cache")
    publish = store.publish

    def late(read: Any, **keywords: Any) -> Any:
        assert other.claim("server", 1_800, now=plex_plays.time.time() + 1_801)
        return publish(read, **keywords)

    monkeypatch.setattr(store, "publish", late)
    result = _read(tmp_path, FakePlex(tracks=[_track("1", NAME)]).client(), store, owner="desktop")
    assert result["status"] == "failed" and "took over" in result["message"]
    holder = other.holder()
    assert holder is not None and holder.owner == "server"
    assert other.published("config") is None


def test_a_reader_that_lost_its_claim_cannot_reset_another_readers_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = PlexPlaysStore(tmp_path / "cache")
    other = PlexPlaysStore(tmp_path / "cache")
    open_read = store.open_read
    current: list[Any] = []

    def late(*arguments: Any) -> Any:
        assert other.claim("server", 1_800, now=plex_plays.time.time() + 1_801)
        current.append(other.open_read(*arguments))
        return open_read(*arguments)

    monkeypatch.setattr(store, "open_read", late)
    result = _read(tmp_path, FakePlex(tracks=[_track("1", NAME)]).client(), store, owner="desktop")
    assert result["status"] == "failed"
    published = other.publish(current[0], tracks=0, outside=0, accounts={}, history_read=True)
    found = other.published("config")
    assert found is not None and found.key == published.key


def test_a_stop_while_a_read_opens_keeps_it_from_starting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    keeper = plex_plays.PlexPlaysKeeper(tmp_path / "cache")
    entered, finish, started = threading.Event(), threading.Event(), threading.Event()
    monkeypatch.setattr(plex_plays, "read_plex_plays", lambda *_a, **_k: started.set() or {})

    def opener() -> PlexPlaysSetup:
        entered.set()
        assert finish.wait(10)
        return PlexPlaysSetup(
            "config", "7", FakePlex().client(), PlexPathMapper(str(tmp_path / "Music"), REMOTE)
        )

    outcome: list[dict[str, Any]] = []
    starter = threading.Thread(target=lambda: outcome.append(keeper.read_now(opener)))
    starter.start()
    assert entered.wait(10)
    try:
        keeper.stop(timeout=0.1)
    finally:
        finish.set()
        starter.join(10)
    assert not starter.is_alive() and keeper.wait(10)
    assert not started.is_set() and outcome[0]["status"] == "stopped"


# ---- the Genre explorer --------------------------------------------------------------------------
def _decompose(factory: Any, record: int, root: Path) -> None:
    name = "Café.mp3"
    path = root / "Music" / name
    with factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.id == record)
            .values(path=str(path), filename=name, normalized_path=normalize_path(path))
        )


def test_a_decomposed_library_name_is_the_part_that_counts(tmp_path: Path) -> None:
    factory, ids = build_library(tmp_path, TRACKS[:1])
    _decompose(factory, ids[0], tmp_path)
    composed = unicodedata.normalize("NFC", "Café.mp3")
    # 0.8.64 (review T1011c): a two-part item counts on its first file (was: its first file
    # in the Library), so the composed name comes first here.
    server = FakePlex(tracks=[_track("1", composed, "Absent.mp3", plays=4)])
    assert _read(tmp_path, server.client())["status"] == "read"
    assert PlexPlays(tmp_path / "cache", "config").read(factory, ids).plays == {ids[0]: 4}
    CUBES.clear()


def test_two_reads_in_one_second_are_two_copies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, _ids = build_library(tmp_path, TRACKS[:1])
    monkeypatch.setattr(plex_plays.time, "time", lambda: float(Y2024))
    source = PlexPlays(tmp_path / "cache", "config")
    server = FakePlex(tracks=[_track("1", NAME, plays=3)])
    assert _read(tmp_path, server.client())["status"] == "read"
    first = reads.read_owned_played(factory, plays_sources=[source], rules=_rules())
    server.tracks = [_track("1", NAME, plays=8)]
    assert _read(tmp_path, server.client())["status"] == "read"
    second = reads.read_owned_played(factory, plays_sources=[source], rules=_rules())
    assert (first.plays, second.plays) == (3, 8)
    CUBES.clear()


def test_by_year_played_takes_totals_and_dates_from_one_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, _ids = build_library(tmp_path, TRACKS[:1])
    source = PlexPlays(tmp_path / "cache", "config")
    server = FakePlex(tracks=[_track("1", NAME, plays=3)])
    assert _read(tmp_path, server.client())["status"] == "read"
    dated = PlexPlays.read_dated

    def newer_meanwhile(self: PlexPlays, factory: Any, ids: Any) -> Any:
        server.tracks = [_track("1", NAME, plays=8)]
        server.history = [FakeHistory(key, 1, "1", Y2024) for key in range(1, 9)]
        assert _read(tmp_path, server.client())["status"] == "read"
        return dated(self, factory, ids)

    monkeypatch.setattr(PlexPlays, "read_dated", newer_meanwhile)
    found = reads.read_played_by_year(factory, plays_sources=[source], rules=_rules())
    assert (found.plays, found.undated, dict(found.year_totals)) == (8, 0, {2024: 8})
    CUBES.clear()
