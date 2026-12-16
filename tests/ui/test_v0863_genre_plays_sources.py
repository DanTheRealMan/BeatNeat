"""0.8.63: the Genre explorer shows JRiver's and Kodi's plays per program and in total.

From the media servers' daily copy (migration 0150) through the data layer's figures to the
views: Owned & played names each program's plays in its tooltip and has a column per program in
its table, and with Count = Plays the streams' tooltips list each program's plays in the hovered
year beside the combined count.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.unit.application.genre_history_support import TRACKS, build_library

from beatneat.application.genre_history import reads
from beatneat.application.genre_history.cube import CubeRules
from beatneat.application.genre_history.plays import plays_sources
from beatneat.application.media_server_settings import (
    JRiverConnection,
    KodiConnection,
    NetworkPathMapping,
)
from beatneat.config import UserSettings
from beatneat.db.media_server_follow_up import HistoryCopyStore, HistoryRow, server_scope
from beatneat.domain.analytics import DEFAULT_JUNK_GENRES
from beatneat.ui.genres_extras import OwnedPlayedChart
from beatneat.ui.genres_time_charts import StreamChart, prepare_stream
from beatneat.ui.genres_time_data import owned_from, timeline_from

RULES = CubeRules(DEFAULT_JUNK_GENRES, "when_alone", "split")
JRIVER = "http://127.0.0.1:52199"
KODI = "http://127.0.0.1:8080"


def _copy(factory: Any, server: str, url: str, rows: list[tuple[Path, int]]) -> None:
    store = HistoryCopyStore(factory)
    scope = server_scope(server, url)
    copy_id = store.begin(server, scope)
    store.add(
        copy_id,
        [
            HistoryRow(
                str(path),
                # As the program names it under the mapping's server folder (T1002).
                f"M:\\Music\\{path.name}" if server == "jriver" else f"smb://nas/m/{path.name}",
                str(index + 1),
                None,
                plays,
                None,
            )
            for index, (path, plays) in enumerate(rows)
        ],
        scope=scope,
    )
    store.finish(copy_id, "completed", scope=scope)


def _library(tmp_path: Path) -> tuple[Any, Any]:
    factory, _ids = build_library(tmp_path)
    music = tmp_path / "Music"
    dreams = music / f"000 {TRACKS[0].title}.mp3"  # Rock, 1977
    big_love = music / f"002 {TRACKS[2].title}.mp3"  # Pop, 1987
    _copy(factory, "jriver", JRIVER, [(dreams, 4), (big_love, 3)])
    _copy(factory, "kodi", KODI, [(dreams, 7)])
    settings = UserSettings(
        media_server_jriver=JRiverConnection(
            enabled=True,
            url=JRIVER,
            mappings=(NetworkPathMapping(local_root=str(music), server_root="M:\\Music"),),
        ),
        media_server_kodi=[
            KodiConnection(
                enabled=True,
                url=KODI,
                username="kodi",
                mappings=(NetworkPathMapping(local_root=str(music), server_root="smb://nas/m"),),
            )
        ],
    )
    return factory, plays_sources(settings, None)


def test_owned_and_played_names_each_program(qtbot: Any, tmp_path: Path) -> None:
    factory, sources = _library(tmp_path)
    figure = owned_from(reads.read_owned_played(factory, plays_sources=sources, rules=RULES))
    chart = OwnedPlayedChart()
    qtbot.addWidget(chart)
    chart.resize(900, 500)
    chart.set_figure(figure)
    rock = next(index for index, row in enumerate(figure.rows) if row.key == "rock")
    target = next(i for i, item in enumerate(chart.targets()) if item.row == rock)
    text = chart.tooltip_html(target)
    assert "11 plays" in text
    assert "JRiver Media Center: 4 plays" in text and "Kodi: 7 plays" in text
    table = chart.table_model()
    assert table.headings[-2:] == ("JRiver Media Center", "Kodi")
    assert "JRiver Media Center 7 plays" in figure.note and "Kodi 7 plays" in figure.note


def test_the_streams_list_each_programs_plays(qtbot: Any, tmp_path: Path) -> None:
    factory, sources = _library(tmp_path)
    series = reads.read_series(
        factory, basis="release", measure="plays", plays_sources=sources, rules=RULES
    )
    timeline = timeline_from(series)
    rock = next(item for item in timeline.series if item.key == "rock")
    period = next(i for i, p in enumerate(timeline.periods) if p.key == "1970")
    assert rock.values[period] == 11.0
    assert dict(rock.source_plays(period)) == {"JRiver Media Center": 4.0, "Kodi": 7.0}
    stream = StreamChart("wiggle")
    qtbot.addWidget(stream)
    stream.resize(800, 400)
    stream.set_figure(prepare_stream(timeline, "wiggle"))
    texts = [stream.tooltip_html(index) for index in range(len(stream.targets()))]
    assert any("JRiver Media Center: 4 plays" in t and "Kodi: 7 plays" in t for t in texts)
