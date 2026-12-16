"""0.8.63: the Genre explorer's plays from JRiver Media Center and Kodi.

Plays are a count choice from Plex and the other library managers, shown per
source and in total, and several sources add up by default (Genres over time: Plays from several
programs). JRiver's and Kodi's plays come from the media servers' daily read-only copy (migration
0150: ``media_server_history_copies`` and ``media_server_history_entries``):

* only the connections set up in Settings count (on, with an address and mapped folders), each
  through its newest completed copy;
* only files in a connection's mapped folders count: a copy's row for a file outside them (an
  older mapping), for a file the Library does not hold, or of a connection no longer in Settings
  is ignored;
* each source's plays are shown, and the total follows the combine setting.
"""

from __future__ import annotations

import itertools
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.genre_history_support import TRACKS, add_tracks, build_library

from beatneat.application.genre_history import reads
from beatneat.application.genre_history.cube import CubeRules
from beatneat.application.genre_history.plays import (
    HistoryConnection,
    HistoryCopyPlays,
    plays_sources,
    source_version,
)
from beatneat.application.jriver_follow_up import JRiverSettings
from beatneat.application.kodi_follow_up import kodi_devices
from beatneat.application.media_server_settings import (
    JRiverConnection,
    KodiConnection,
    NetworkPathMapping,
)
from beatneat.config import UserSettings
from beatneat.db.media_server_follow_up import HistoryCopyStore, HistoryRow, server_scope
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.analytics import DEFAULT_JUNK_GENRES

JRIVER_URL = "http://127.0.0.1:52199"
KODI_DEN = "http://127.0.0.1:8080"
KODI_LOFT = "http://127.0.0.1:8081"


def _rules(plays: str = "sum") -> CubeRules:
    return CubeRules(DEFAULT_JUNK_GENRES, "when_alone", "split", plays=plays)


def _settings(music: Path, *, kodi: bool = True, jriver: bool = True) -> UserSettings:
    mapping = NetworkPathMapping(local_root=str(music), server_root="M:\\Music")
    kodi_mapping = NetworkPathMapping(local_root=str(music), server_root="smb://nas/music")
    return UserSettings(
        media_server_jriver=JRiverConnection(enabled=jriver, url=JRIVER_URL, mappings=(mapping,)),
        media_server_kodi=[
            KodiConnection(
                enabled=kodi, url=url, name=name, username="kodi", mappings=(kodi_mapping,)
            )
            for name, url in (("Den", KODI_DEN), ("Loft", KODI_LOFT))
        ],
    )


# Each copy starts a second after the one before: the newest copy is the one started last, and
# two copies begun in a row can read the same clock time on Windows (a few ms resolution).
_STARTS = itertools.count()
_FIRST_START = datetime.now(UTC) - timedelta(hours=1)


def _copy(factory: Any, server: str, url: str, rows: list[tuple[Path, int]]) -> str:
    """One completed daily copy of ``server`` at ``url`` holding ``rows`` (file, plays)."""

    from sqlalchemy import text

    store = HistoryCopyStore(factory)
    scope = server_scope(server, url)
    copy_id = store.begin(server, scope)
    with factory.begin() as session:
        session.execute(
            text("UPDATE media_server_history_copies SET started_at = :at WHERE copy_id = :copy"),
            {"at": _FIRST_START + timedelta(seconds=next(_STARTS)), "copy": copy_id},
        )
    store.add(
        copy_id,
        [
            HistoryRow(
                local_path=str(path),
                # As the program names it under the mapping's server folder (T1002).
                server_path=(
                    f"M:\\Music\\{path.name}"
                    if server == "jriver"
                    else f"smb://nas/music/{path.name}"
                ),
                entry_key=str(index + 1),
                rating=8.0,
                plays=plays,
                last_played=1_793_564_100,
            )
            for index, (path, plays) in enumerate(rows)
        ],
        scope=scope,
    )
    store.finish(copy_id, "completed", scope=scope)
    return copy_id


@pytest.fixture
def library(tmp_path: Path) -> tuple[Any, list[int], Path, Path]:
    factory, ids = build_library(tmp_path)
    music, other = tmp_path / "Music", tmp_path / "Other"
    # Two more Library tracks outside the mapped folder (copies of the first two).
    return factory, [*ids, *add_tracks(factory, other, TRACKS[:2])], music, other


def _path(folder: Path, index: int) -> Path:
    return folder / f"{index:03d} {TRACKS[index].title}.mp3"


def test_the_sources_are_the_connections_set_up_in_settings(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    settings = _settings(music)
    jriver, kodi = plays_sources(settings, None)
    assert isinstance(jriver, HistoryCopyPlays) and isinstance(kodi, HistoryCopyPlays)
    assert (jriver.source, jriver.label, kodi.source, kodi.label) == (
        "jriver",
        "JRiver Media Center",
        "kodi",
        "Kodi",
    )
    assert [connection.scope for connection in jriver.connections or ()] == [
        JRiverSettings.of(settings).scope
    ]
    assert [connection.scope for connection in kodi.connections or ()] == [
        view.scope for view in kodi_devices(settings)
    ]
    # A program switched off, or without mapped folders, has no plays source.
    assert [source.source for source in plays_sources(_settings(music, kodi=False), None)] == [
        "jriver"
    ]
    unmapped = settings.model_copy(
        update={"media_server_jriver": JRiverConnection(enabled=True, url=JRIVER_URL)}
    )
    assert [source.source for source in plays_sources(unmapped, None)] == ["kodi"]
    assert plays_sources(UserSettings(), None) == ()
    # Unreadable settings (T1002): no connection is known, so no copy counts.
    assert plays_sources(None, None) == ()


def test_a_mapped_folder_holds_its_files_and_subfolders_only(tmp_path: Path) -> None:
    from beatneat.db.inventory_scope import normalize_path

    root = tmp_path / "Music"
    connection = HistoryConnection("0" * 64, (normalize_path(root),))
    assert connection.holds(normalize_path(root / "Artist" / "song.mp3"))
    assert not connection.holds(normalize_path(tmp_path / "Music Extra" / "song.mp3"))
    assert not connection.holds(normalize_path(tmp_path / "Other" / "song.mp3"))


def test_only_mapped_library_files_of_connected_programs_count(library: Any) -> None:
    factory, ids, music, other = library
    _copy(
        factory,
        "jriver",
        JRIVER_URL,
        [
            (_path(music, 0), 4),
            (_path(music, 2), 3),
            (_path(other, 0), 50),  # a Library track outside the mapped folder: ignored
            (music / "Not in the Library.mp3", 9),  # no such Library track: ignored
        ],
    )
    # A copy of a JRiver address that is no longer in Settings: ignored.
    _copy(factory, "jriver", "http://127.0.0.1:52200", [(_path(music, 0), 100)])
    (jriver,) = plays_sources(_settings(music, kodi=False), None)
    read = jriver.read(factory, ids)
    assert read.plays == {ids[0]: 4, ids[2]: 3}
    assert read.note == ""
    assert read.read_at is not None and read.read_at.tzinfo is not None
    assert read.read_at <= datetime.now(UTC)


def test_each_kodi_device_adds_its_plays_and_only_the_newest_copy_counts(library: Any) -> None:
    factory, ids, music, _other = library
    _copy(factory, "kodi", KODI_DEN, [(_path(music, 0), 1)])
    _copy(factory, "kodi", KODI_DEN, [(_path(music, 0), 2)])  # the Den's newest copy
    _copy(factory, "kodi", KODI_LOFT, [(_path(music, 0), 5)])
    (kodi,) = plays_sources(_settings(music, jriver=False), None)
    assert kodi.read(factory, ids).plays == {ids[0]: 7}


def test_no_copy_yet_says_so(library: Any) -> None:
    factory, ids, music, _other = library
    (jriver,) = plays_sources(_settings(music, kodi=False), None)
    read = jriver.read(factory, ids)
    assert read.plays == {} and "No daily copy" in read.note


@pytest.mark.parametrize(
    ("combine", "rock", "total"), [("sum", 11.0, 16.0), ("highest", 7.0, 10.0)]
)
def test_owned_and_played_shows_each_source_and_the_total(
    library: Any, combine: str, rock: float, total: float
) -> None:
    factory, _ids, music, _other = library
    dreams, big_love = _path(music, 0), _path(music, 2)  # Rock, Pop
    _copy(factory, "jriver", JRIVER_URL, [(dreams, 4), (big_love, 3)])
    _copy(factory, "kodi", KODI_DEN, [(dreams, 7), (big_love, 2)])
    owned = reads.read_owned_played(
        factory, plays_sources=plays_sources(_settings(music), None), rules=_rules(combine)
    )
    assert owned.combine == combine
    assert owned.plays == total
    assert [(info.source, info.tracks, info.plays) for info in owned.sources] == [
        ("jriver", 2, 7),
        ("kodi", 2, 9),
    ]
    rows = {row.key: row for row in owned.rows}
    assert rows["rock"].plays == rock
    assert dict(rows["rock"].by_source) == {"jriver": 4.0, "kodi": 7.0}
    assert dict(rows["pop"].by_source) == {"jriver": 3.0, "kodi": 2.0}


def test_the_series_counts_each_sources_plays_in_its_cells(library: Any) -> None:
    factory, _ids, music, _other = library
    _copy(factory, "jriver", JRIVER_URL, [(_path(music, 0), 4)])
    _copy(factory, "kodi", KODI_DEN, [(_path(music, 0), 7)])
    sources = plays_sources(_settings(music), None)
    series = reads.read_series(
        factory, basis="release", measure="plays", plays_sources=sources, rules=_rules()
    )
    rock = next(cell for cell in series.cells if cell.key == "rock" and cell.period == "1970")
    assert rock.value == 11.0
    assert dict(rock.by_source) == {"jriver": 4.0, "kodi": 7.0}
    assert [(info.source, info.plays) for info in series.plays_sources] == [
        ("jriver", 4),
        ("kodi", 7),
    ]
    one = reads.read_series(
        factory,
        basis="release",
        measure="plays",
        plays_sources=sources,
        plays_source="kodi",
        rules=_rules(),
    )
    assert sum(cell.value for cell in one.cells) == 7.0


def test_the_default_sources_read_the_saved_settings(library: Any) -> None:
    factory, _ids, music, _other = library
    with factory.begin() as session:
        UserSettingsRepository(session).save(_settings(music, kodi=False))
    assert [source.source for source in reads.default_plays_sources(factory, None)] == ["jriver"]


def test_a_new_daily_copy_is_read_again_instead_of_answering_from_memory(library: Any) -> None:
    factory, _ids, music, _other = library
    with factory.begin() as session:
        UserSettingsRepository(session).save(_settings(music, kodi=False))
    _copy(factory, "jriver", JRIVER_URL, [(_path(music, 0), 4)])
    first = reads.read_owned_played(
        factory, plays_sources=reads.default_plays_sources(factory, None), rules=_rules()
    )
    again = reads.read_owned_played(
        factory, plays_sources=reads.default_plays_sources(factory, None), rules=_rules()
    )
    assert first.plays == again.plays == 4.0
    # The next night's copy: the same Library, a new version of JRiver's plays.
    _copy(factory, "jriver", JRIVER_URL, [(_path(music, 0), 9)])
    later = reads.read_owned_played(
        factory, plays_sources=reads.default_plays_sources(factory, None), rules=_rules()
    )
    assert later.plays == 9.0


def test_the_version_names_the_newest_copies_and_the_counted_folders(library: Any) -> None:
    factory, _ids, music, other = library
    (jriver,) = plays_sources(_settings(music, kodi=False), None)
    before = source_version(jriver, factory)
    _copy(factory, "jriver", JRIVER_URL, [(_path(music, 0), 4)])
    after = source_version(jriver, factory)
    assert before != after
    (moved,) = plays_sources(
        _settings(music, kodi=False).model_copy(
            update={
                "media_server_jriver": JRiverConnection(
                    enabled=True,
                    url=JRIVER_URL,
                    mappings=(NetworkPathMapping(local_root=str(other), server_root=r"M:\Music"),),
                )
            }
        ),
        None,
    )
    assert source_version(moved, factory) != after
