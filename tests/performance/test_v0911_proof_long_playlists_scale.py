"""0.9.11 proof: Plex playlists of 10,000 and 100,000 songs that stop in the middle.

The same as ``tests/unit/automation/test_v0911_proof_long_playlists.py`` at the size where parts
matter, one stop for each part. A new order takes 10,000 songs here: BeatNeat reads the whole list
again after every page of 250 songs, so 100,000 songs would read some 40 million entries. Repeats
are taken out one by one, so their playlist has 100,000 entries too."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest
from tests.fake_plex_server import Crash, Fault
from tests.unit.automation.test_v0911_proof_long_playlists import (
    Long,
    PartsPlex,
    Repeats,
    new_long,
    number_of,
    somebody,
    whole,
)
from tests.unit.automation.test_v0911_proof_long_rules import ADDS, TAKES, Rule, stop_in

from beatneat.application.plex_playlist_refill import song_pages

pytestmark = pytest.mark.performance
TEN, HUNDRED = 10_000, 100_000
STOPPED: tuple[tuple[str, Fault, str], ...] = (
    ("first", "crash_before", "nobody"),
    ("middle", "lost", "adds"),
    ("last", "crash_after", "moves"),
)


class CountingPlex(PartsPlex):
    """It counts the entries that BeatNeat reads."""

    read = 0

    def _do(self, method: str, path: str, query: dict[str, list[str]], headers: Any) -> Any:
        found = super()._do(method, path, query, headers)
        if method == "GET" and path.endswith("/items"):
            self.read += len(found["Metadata"])
        return found


def _new(folder: Path, monkeypatch: pytest.MonkeyPatch) -> Long:
    made = new_long(folder, monkeypatch, TEN)
    made.world.plex = CountingPlex()
    return made


@pytest.mark.parametrize(("part", "how", "what"), STOPPED)
def test_a_long_new_order_that_stops_goes_on_or_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, part: str, how: Fault, what: str
) -> None:
    long = _new(tmp_path, monkeypatch)
    plan = long.begin()
    long.stop_at(part, how, long.wanted)
    long.run(lambda: long.apply(plan), how)
    assert whole(long.plex, long.old)
    long.start_anew()
    came = somebody(long.plex, long.world.key, what)
    result = long.choose("continue")
    if result.status != "applied":
        assert what != "nobody" and "put_back" in result.choices, result
        result = long.choose("put_back")
        assert result.status == "undone", result
        assert long.world.songs == [*long.old, *came]
        return
    assert long.world.songs == [*long.wanted, *came], result


@pytest.mark.parametrize(("part", "how", "what"), STOPPED)
def test_the_undo_of_a_long_new_order_that_stops_ends_in_the_old_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, part: str, how: Fault, what: str
) -> None:
    long = _new(tmp_path, monkeypatch)
    plan = long.begin()
    assert long.apply(plan).status == "applied" and long.world.songs == long.wanted
    long.stop_at(part, how, long.old)
    from beatneat.application.playlist_contract import PlaylistControls

    long.run(lambda: long.world.writer().settle(long.change, "undo", PlaylistControls()), how)
    assert whole(long.plex, long.old)
    long.start_anew()
    came = somebody(long.plex, long.world.key, what)
    result = long.choose("put_back")
    assert result.status == "undone" and long.world.songs == [*long.old, *came], result


def test_a_long_new_order_reads_the_whole_list_once_for_each_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The time a long list takes on a real server is the reading. It grows with the square of the
    list: a whole reading for each page of 250 songs. No limit is promised for it, so this only
    keeps today's figure, some 48 whole readings for 10,000 songs in 40 pages."""

    long = _new(tmp_path, monkeypatch)
    plex = long.plex
    assert isinstance(plex, CountingPlex)
    plan = long.begin()
    start = plex.read
    assert long.apply(plan).status == "applied"
    pages = len(list(song_pages(long.wanted)))
    assert plex.read - start < TEN * (pages + 15), (plex.read - start, pages)


@pytest.fixture
def opened() -> Iterator[list[Any]]:
    made: list[Any] = []
    yield made
    for one in made:
        with suppress(Exception):
            one.service.close()


@pytest.mark.parametrize("size", (TEN, HUNDRED))
@pytest.mark.parametrize(("part", "how"), [(part, how) for part, how, _what in STOPPED])
def test_repeats_of_a_long_playlist_that_stop_come_back_in_their_places(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    opened: list[Any],
    size: int,
    part: str,
    how: Fault,
) -> None:
    repeats = Repeats(tmp_path, monkeypatch, size)
    opened.append(repeats)
    repeats.open()
    places: Sequence[int] = (3, size // 2, size - 1)
    repeats.fresh(places)
    repeats.prove()
    token = repeats.confirm()
    repeats.plex.watch(repeats.key, ("DELETE", ""), (number_of(part, len(places)), how))
    if how == "lost":
        assert repeats.tool.execute(repeats.key, token)["status"] == "removed"
    else:
        with pytest.raises(Crash):
            repeats.tool.execute(repeats.key, token)
    assert repeats.plex.stop is None
    repeats.start_anew()
    assert repeats.tool.undo(token.partition(".")[0])["status"] == "undone"
    assert repeats.songs == [song for _entry, song in repeats.old]


@pytest.mark.parametrize(("kind", "part"), ((TAKES, "middle"), (ADDS, "first"), (ADDS, "last")))
def test_a_long_saved_rule_that_stops_is_undone_exactly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    opened: list[Any],
    kind: tuple[str, str],
    part: str,
) -> None:
    rule = Rule(tmp_path, monkeypatch, 1_000)
    opened.append(rule)
    rule.open()
    rule.fill()
    token = rule.fresh()
    number = number_of(part, 1_000 if kind == TAKES else 4)
    change = stop_in(rule, token, kind, number, "crash_after")
    rule.start_anew()
    if rule.undo(change):
        rule.restore()
    assert rule.songs == rule.before
