"""Clean copies are found from stored fingerprints and lengths alone (0.9.1)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import insert, text, update

from beatneat.application.audio_trim_copies import (
    ChosenCopy,
    LinedUp,
    Song,
    choose_copy,
    line_up,
    line_up_songs,
    load_songs,
    recording_seconds,
    same_version,
    song_groups,
)
from beatneat.db.compressed_text import MARKER
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel, ProviderCacheEntryModel
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.chromaprint import SECONDS_PER_ITEM, compress_fingerprint

np = pytest.importorskip("numpy")


def _song(track: int, **facts: object) -> Song:
    base = Song(
        track_id=track,
        path=f"M:/Music/{track}.mp3",
        key=f"m:\\music\\{track}.mp3",
        size_bytes=1,
        modified_time_ns=1,
        title="Made Up",
        artist="Nobody",
        album=None,
        track_number=None,
        disc_number=None,
        genre=None,
        seconds=200.0,
        bit_rate=128_000,
        fingerprinted=True,
    )
    return replace(base, **facts)  # type: ignore[arg-type]


def test_two_prints_are_lined_up_in_either_direction() -> None:
    picks = np.random.default_rng(1)
    items = picks.integers(0, 2**32, 2_000, dtype=np.uint32)
    noise = np.uint32(1) << picks.integers(0, 32, 948, dtype=np.uint32)
    late, early = items[200:1_148], items[303:1_251]
    assert line_up(late, early) == (0.0, 103)
    found = line_up(early ^ noise, late)
    assert found is not None
    assert found[1] == -103
    assert found[0] == pytest.approx(1 / 32, abs=0.001)
    other = line_up(late, picks.integers(0, 2**32, 948, dtype=np.uint32))
    assert other is not None and other[0] > 0.4


def test_the_library_is_compared_by_song(tmp_path: Path) -> None:
    """Twelve seconds of another song at the start, nine missing at the end."""

    engine = create_database(tmp_path / "library.sqlite3")
    sessions = create_session_factory(engine)
    items = np.random.default_rng(2).integers(0, 2**32, 2_000, dtype=np.uint32).tolist()
    late = round(12 / SECONDS_PER_ITEM)
    prints = {
        "Radio": (items[500 - late : 500 - late + 948], 203.0, "Made Up"),
        "Album": (items[500:1_448], 200.0, "Made Up (Remastered 2011)"),
        "Other": (items[1_000:1_948], 200.0, "Something Else"),
    }
    with sessions.begin() as session:
        for name, (print_, seconds, title) in prints.items():
            path = tmp_path / f"{name}.mp3"
            repository = InventoryRepository(session)
            repository.upsert_discovered_file(
                path=path, size_bytes=1, modified_time_ns=1, status="ok"
            )
            repository.mark_fingerprint_ready(
                path, fingerprint=compress_fingerprint(print_), duration_seconds=seconds
            )
            session.execute(
                update(InventoryRecordModel)
                .where(InventoryRecordModel.path == str(path))
                .values(title=title, artist="Nobody", duration_seconds=seconds)
            )
    with sessions() as session:
        songs = load_songs(session)
    groups = song_groups(songs, {})
    assert [[songs[index].title for index in group] for group in groups] == [
        ["Made Up (Remastered 2011)", "Made Up"]
    ]
    by_name = {Path(song.path).stem: song for song in songs}
    found = line_up_songs(sessions, songs, groups, processes=1)
    (radio,) = found[by_name["Radio"].track_id]
    assert radio.copy == by_name["Album"].track_id
    assert radio.extra_start == pytest.approx(12, abs=0.07)
    assert radio.extra_end == pytest.approx(-9, abs=0.07)
    (album,) = found[by_name["Album"].track_id]
    assert (album.extra_start, album.extra_end) == (-radio.extra_start, -radio.extra_end)
    only = frozenset({by_name["Radio"].track_id})
    assert set(line_up_songs(sessions, songs, groups, wanted=only, processes=1)) == only
    # A damaged fingerprint leaves out its own file.
    for damaged in (b"\x00odd", MARKER + b"not compressed", "AQAA", "not one"):
        with sessions.begin() as session:
            session.execute(
                text("UPDATE inventory_records SET fingerprint = :odd WHERE id = :id"),
                {"odd": damaged, "id": by_name["Radio"].track_id},
            )
        assert line_up_songs(sessions, songs, groups, processes=1) == {}
    engine.dispose()


def test_a_few_songs_bring_only_what_they_need(tmp_path: Path) -> None:
    """Their folder, and every file that can be a copy of one of them."""

    engine = create_database(tmp_path / "library.sqlite3")
    sessions = create_session_factory(engine)
    files = {
        "Radio/Wanted.mp3": ("Made Up", "The Nobodies"),
        "Radio/Beside.mp3": ("Else", "Somebody"),
        "Radio/Deeper/Below.mp3": ("Below", "Somebody"),
        "Album/Copy.flac": ("Made Up (Remastered 2011)", "nobodies, the"),
        "Album/Other song.flac": ("Another", "The Nobodies"),
        "Guest/Copy.flac": ("Made Up", "The Nobodies feat. Guest"),
        "Cover/Same title.flac": ("Made Up", "Somebody Else"),
        "Away/Gone.flac": ("Made Up", "The Nobodies"),
        "Far/Nothing.mp3": ("Nothing", "None"),
    }
    with sessions.begin() as session:
        for name, (title, artist) in files.items():
            path = tmp_path / name
            InventoryRepository(session).upsert_discovered_file(
                path=path,
                size_bytes=1,
                modified_time_ns=1,
                status="unavailable" if name.startswith("Away") else "ok",
            )
            session.execute(
                update(InventoryRecordModel)
                .where(InventoryRecordModel.path == str(path))
                .values(title=title, artist=artist)
            )
    with sessions() as session:
        everything = load_songs(session)
        wanted = frozenset(song.track_id for song in everything if song.name == "Wanted.mp3")
        few = load_songs(session, wanted)
        by_path = {song.path: song for song in everything}
        assert few == [by_path[song.path] for song in few]
        assert {str(Path(song.path).relative_to(tmp_path).as_posix()) for song in few} == {
            "Radio/Wanted.mp3",
            "Radio/Beside.mp3",
            "Album/Copy.flac",
            "Guest/Copy.flac",
            # The same title can be the same recording under another name.
            "Cover/Same title.flac",
        }
    engine.dispose()


def test_recording_lengths_come_from_the_answers_already_kept(tmp_path: Path) -> None:
    from datetime import UTC, datetime

    engine = create_database(tmp_path / "library.sqlite3")
    sessions = create_session_factory(engine)
    now = datetime.now(UTC)
    with sessions.begin() as session:
        for key, payload in (("known", '{"length": 201500}'), ("without", '{"length": null}')):
            session.execute(
                insert(ProviderCacheEntryModel).values(
                    provider="musicbrainz",
                    cache_key=f"recording:normalized-v7:{key}",
                    payload=payload,
                    retrieved_at=now,
                    expires_at=now,
                )
            )
    with sessions() as session:
        assert recording_seconds(session, ["known", "without", "absent"]) == {"known": 201.5}
    # An answer that is damaged counts as none, and costs no other one.
    with sessions.begin() as session:
        for damaged in (b"\x00odd", MARKER + b"not compressed", "[1", "[]"):
            session.execute(
                text("UPDATE provider_cache_entries SET payload = :odd WHERE cache_key LIKE :key"),
                {"odd": damaged, "key": "%without"},
            )
            assert recording_seconds(session, ["without", "known"]) == {"known": 201.5}
    engine.dispose()


def _choose(*others: tuple[LinedUp, Song], seconds: float | None = None) -> ChosenCopy | None:
    return choose_copy(
        _song(1),
        [one for one, _ in others],
        {song.track_id: song for _, song in others},
        seconds,
    )


def test_the_best_copy_of_several_is_taken() -> None:
    found = _choose(
        (LinedUp(1, 2, 0.05, 12.1, -9.0), _song(2, seconds=196.9)),
        (LinedUp(1, 3, 0.05, 12.0, -9.5), _song(3, seconds=197.0, key="m:\\a\\3.flac")),
        (LinedUp(1, 4, 0.01, 5.0, 0.0), _song(4, seconds=195.0)),
        (LinedUp(1, 5, 0.01, 12.0, -9.0), _song(5, title="Made Up (Live)")),
        seconds=197.0,
    )
    assert found is not None
    # The same version, the right length and the copies that agree come first, then lossless.
    assert (found.track_id, found.agreeing) == (3, 3)


def test_what_two_copies_share_belongs_to_the_song() -> None:
    found = _choose(
        (LinedUp(1, 2, 0.05, 12.0, 0.0), _song(2)),
        (LinedUp(1, 3, 0.05, 0.1, 0.0), _song(3, bit_rate=320_000)),
    )
    assert found is not None
    assert (found.track_id, found.other_copy_start) == (None, True)


def test_the_same_rip_saved_twice_proves_nothing() -> None:
    twin = (LinedUp(1, 3, 0.0, 0.0, 0.0), _song(3))
    assert _choose(twin) is None
    found = _choose((LinedUp(1, 2, 0.05, 12.0, -9.0), _song(2)), twin)
    assert found is not None
    assert (found.track_id, found.other_copy_start) == (2, False)


@pytest.mark.parametrize(
    "label",
    [
        "(Intro)",
        "(Club Version)",
        "(Long Version)",
        "(Album Version)",
        "(Extended Mix)",
        '(12" Version)',
        '(7" Version)',
        "[Full Length]",
        "- Original Version",
        "(Quick Hitter)",
        "(2011)",
        "(feat. Somebody)",
        "Part 2",
        # A bracket that was never closed is a label too.
        "(Intro",
    ],
)
def test_any_label_makes_another_version(label: str) -> None:
    labelled, plain = _song(1, title=f"Made Up {label}"), _song(2, title="Made Up")
    other = _song(3, title="Made Up (Dub)")
    for first, second in ((labelled, plain), (labelled, other)):
        assert not same_version(first, second) and not same_version(second, first)
    assert same_version(labelled, _song(4, title=f"MADE UP {label}"))


def test_one_version_written_in_two_ways() -> None:
    assert same_version(
        _song(1, title="Made Up (12” Version)"), _song(2, title='made up - 12" version')
    )
    # What a file's own name says counts too, also where the title lost it.
    named = _song(1, path="M:/Music/Made Up (Intro).mp3")
    assert not same_version(named, _song(2, path="M:/Music/04 - Made Up.flac"))
    assert same_version(named, _song(2, path="M:/Music/04 Made Up [INTRO].flac"))
    assert not same_version(_song(1, title=None), _song(2))


def test_a_copy_of_the_same_version_is_taken_before_any_other() -> None:
    found = _choose(
        (LinedUp(1, 2, 0.01, 12.0, -9.0), _song(2, title="Made Up (Intro)", bit_rate=900_000)),
        (LinedUp(1, 3, 0.05, 12.1, -9.0), _song(3)),
    )
    assert found is not None and found.track_id == 3
