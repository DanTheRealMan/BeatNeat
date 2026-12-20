"""0.8.64 review (T1011): a By year played bar selects exactly the tracks it counted.

Three rock tracks: one played with a date, one played before the history (no date), one never
played. A year's bar and the No dates bar each select one track, not the whole family. Fake
Plex server, generic names, the real data layer.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.genre_history_support import TRACKS, build_library
from tests.unit.application.plex_plays_support import FakeHistory, FakePlex, FakeTrack

from beatneat.application.genre_history.cube import CUBES
from beatneat.application.genre_history.plays import PlexPlays
from beatneat.application.plex_integration import PlexPathMapper
from beatneat.application.plex_plays import PlexPlaysSetup, read_plex_plays
from beatneat.db.plex_plays import PlexPlaysStore
from beatneat.ui.genres_extras import OwnedPlayedView
from beatneat.ui.genres_time_data import GenreHistorySource
from beatneat.ui.genres_time_section import GenresTimeSection

REMOTE = "/test/music"
Y2022 = int(datetime(2022, 6, 15, 12, tzinfo=UTC).timestamp())


@pytest.mark.parametrize(("row", "label"), [(1, "played 2022"), (2, "plays without a date")])
def test_a_year_or_no_dates_bar_selects_only_its_tracks(
    tmp_path: Path, qtbot: Any, row: int, label: str
) -> None:
    tracks = (TRACKS[0], TRACKS[1], TRACKS[0])
    factory, _ids = build_library(tmp_path, tracks)
    plex = FakePlex(
        tracks=[
            FakeTrack("1", [f"{REMOTE}/000 {tracks[0].title}.mp3"], plays=1),
            FakeTrack("2", [f"{REMOTE}/001 {tracks[1].title}.mp3"], plays=1),
        ],
        history=[FakeHistory(1, 1, "1", Y2022)],
    )
    result = read_plex_plays(
        PlexPlaysSetup(
            "config", "7", plex.client(), PlexPathMapper(str(tmp_path / "Music"), REMOTE)
        ),
        PlexPlaysStore(tmp_path / "cache"),
        owner="test",
        pause=0,
        sleep=lambda _s: None,
    )
    assert result["status"] == "read"

    class Source(GenreHistorySource):
        def _plays(self, factory: Any, account: str | None = None) -> Any:
            return (PlexPlays(tmp_path / "cache", "config", account or ""),)

    section = GenresTimeSection(Source(lambda: factory), background=lambda: False)
    qtbot.addWidget(section)
    section.resize(1_300, 900)
    section.show()
    qtbot.waitExposed(section)
    section.shown()
    section.show_view("played")
    section.set_basis("played")
    card = section.card("played")
    assert card is not None and isinstance(card.content, OwnedPlayedView)
    target = next(
        target
        for target in card.content.chart.targets()
        if target.row == row and target.pick is not None and target.pick.key[-1] == "rock"
    )
    assert target.pick is not None and label in target.pick.label
    assert target.pick.tracks == 1
    section._picked(target.pick, False)
    qtbot.waitUntil(lambda: section.selection_plan().kind == "marks", timeout=10_000)
    plan = section.selection_plan()
    assert plan.tracks == 1
    assert plan.drill is not None and len(next(iter(plan.drill["played"].values()))) == 1
    CUBES.clear()
