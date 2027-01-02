"""The comparison reads real, made-up songs. No player, no share and no library of anybody."""

from dataclasses import replace
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TPE2, TPOS, TRCK, TXXX
from tests.albums_fixtures import SeedTrack, seed_tracks

from beatneat.application import why_split
from beatneat.application.why_split import explain
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.pipeline import ReviewState
from beatneat.domain.player_albums import PLEX_LOCAL

_RELEASES = ["00000000-0000-4000-8000-000000000001", "00000000-0000-4000-8000-000000000002"]


@pytest.fixture
def factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "library.sqlite3"))


def write_song(path: Path, number: int | None = None, **tags: Any) -> Path:
    values = {"title": f"Song {number}", "album": "Glass Park", "owner": "Cloud Loom"} | tags
    values.setdefault("artist", "Cloud Loom")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(mpeg_frames(layer=3, frames=4))
    found = ID3()
    for frame, name in ((TIT2, "title"), (TALB, "album"), (TPE1, "artist"), (TPE2, "owner")):
        if value := values[name]:
            found.add(frame(encoding=3, text=[value] if isinstance(value, str) else value))
    if number:
        found.add(TRCK(encoding=3, text=[str(number)]))
    if disc := values.get("disc"):
        found.add(TPOS(encoding=3, text=[str(disc)]))
    if release := values.get("release"):
        found.add(TXXX(encoding=3, desc="MusicBrainz Album Id", text=[release]))
    found.save(path)
    return path


def _first(value: Any) -> str | None:
    return value if value is None or isinstance(value, str) else str(value[0])


def library(
    factory: SessionFactory, root: Path, songs: list[dict[str, Any]], album: str | None = None
) -> list[Path]:
    """Songs on disk, and the rows that a scan would have saved for them."""

    files, rows = [], []
    for number, song in enumerate(songs, 1):
        tags = dict(song)
        folder, name = tags.pop("folder", "Park"), tags.pop("file", f"{number:02d}.mp3")
        track = tags.pop("number", number)
        files.append(write_song(root / folder / name, track, **tags))
        rows.append(
            SeedTrack(
                album or tags.get("album", "Glass Park"),
                _first(tags.get("owner", "Cloud Loom")),
                f"Song {track}",
                artist=_first(tags.get("artist", "Cloud Loom")),
                track=track,
                disc=tags.get("disc"),
            )
        )
    seed_tracks(factory, root, rows, files=files)
    return files


def split_by(result: dict[str, Any]) -> dict[str, list[str]]:
    return {
        player: shown["reasons"]
        for block in result["splits"]
        for shown in block["shown"]
        for player in shown["players"]
    }


def test_the_songs_themselves_are_read_not_the_last_scan(
    factory: SessionFactory, tmp_path: Path
) -> None:
    """Several album artists of one song are seen as several, without a new scan."""

    files = library(factory, tmp_path / "m", [{}, {}, {}, {"owner": ["Cloud Loom", "Quiet Hills"]}])
    before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in files}
    result = explain(factory, " glass   park ")
    assert [song["title"] for song in result["songs"]] == ["Song 1", "Song 2", "Song 3", "Song 4"]
    assert split_by(result) == {"Navidrome": ["album_artist"]}
    block = result["splits"][0]
    assert (block["songs"], block["beside"], block["leave"]) == ([4], [1, 2, 3], "")
    assert block["cures"] == [{"same": ["album_artist"], "players": ["Navidrome"]}]
    owners = next(item for item in result["differences"] if item["field"] == "album_artist")
    assert owners["splits"] and owners["groups"][1] == {
        "value": "Cloud Loom · Quiet Hills",
        "ids": [4],
    }
    # Never one name where a song of the album has two.
    assert result["suggestion"] is None
    assert result["saved"] == result["away"] == result["changed"] == []
    assert {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in files} == before


def test_the_album_artist_that_differs_in_one_song_is_suggested(
    factory: SessionFactory, tmp_path: Path
) -> None:
    files = library(factory, tmp_path / "m", [{}, {"owner": "Other"}, {}, {}])
    result = explain(factory, "Glass Park")
    assert result["suggestion"] == {
        "field": "album_artist",
        "value": "Cloud Loom",
        "was": ["Other"],
        "players": [PLEX_LOCAL, "Navidrome", "Kodi"],
        "tracks": [
            {
                "inventory_id": 2,
                "path": str(files[1]),
                "actions": [{"action": "set", "field": "album_artist", "value": "Cloud Loom"}],
            }
        ],
    }
    history = UserSettings(backup_strategy="database_history")
    assert explain(factory, "Glass Park", settings=history)["suggestion"] is None
    chosen = UserSettings(artist_name_preferred_spellings="Cloud Loom = Cloudloom")
    assert explain(factory, "Glass Park", settings=chosen)["suggestion"] is None
    with factory() as session:
        row = session.get(InventoryRecordModel, 2)
        assert row
        row.review_state = ReviewState.REQUIRED
        session.commit()
    assert explain(factory, "Glass Park")["suggestion"] is None


def test_a_missing_album_artist_that_splits_nowhere_needs_nothing(
    factory: SessionFactory, tmp_path: Path
) -> None:
    library(factory, tmp_path / "m", [{}, {}, {"owner": None}])
    result = explain(factory, "Glass Park")
    assert result["splits"] == [] and result["suggestion"] is None
    assert [(item["field"], item["splits"]) for item in result["differences"]] == [
        ("album_artist", False)
    ]


def test_two_wrong_values_are_cured_together_where_one_is_not_enough(
    factory: SessionFactory, tmp_path: Path
) -> None:
    songs = [{}, {}, {}, {}, {"owner": "Other"}, {"owner": None, "artist": "Guest"}]
    library(factory, tmp_path / "m", songs)
    change = explain(factory, "Glass Park")["suggestion"]
    assert change["was"] == ["Other", None]
    assert [track["inventory_id"] for track in change["tracks"]] == [5, 6]


def test_the_album_title_is_suggested_only_within_one_edition(
    factory: SessionFactory, tmp_path: Path
) -> None:
    library(factory, tmp_path / "a", [{}, {}, {}, {"album": "Glass-Park"}])
    change = explain(factory, "Glass Park")["suggestion"]
    assert (change["field"], change["value"], change["was"]) == (
        "album",
        "Glass Park",
        ["Glass-Park"],
    )
    library(
        factory,
        tmp_path / "b",
        [{"album": "Tall Tree"}] * 3 + [{"album": "Tall Tree (Deluxe Edition)"}],
    )
    result = explain(factory, "Tall Tree")
    assert result["suggestion"] is None
    assert [block["leave"] for block in result["splits"]] == ["edition"]
    assert result["splits"][0]["cures"] == []


@pytest.mark.parametrize(
    "other",
    [
        {"folder": "Park 2"},
        {"disc": 2},
        {"release": _RELEASES[1]},
        {"album": "Glass Park (Live)"},
        {"album": "Glass Park (Disc 2)"},
    ],
)
def test_no_value_crosses_a_folder_a_disc_a_release_or_an_edition(
    factory: SessionFactory, tmp_path: Path, other: dict[str, Any]
) -> None:
    library(
        factory,
        tmp_path / "m",
        [{"release": _RELEASES[0]}] * 3
        + [{"release": _RELEASES[0], "owner": "Other", "artist": "Other"} | other],
    )
    result = explain(factory, "Glass Park")
    assert result["suggestion"] is None


def test_the_same_song_numbers_in_two_folders(factory: SessionFactory, tmp_path: Path) -> None:
    songs = [{"number": n, "folder": folder} for folder in ("Park", "Park 2") for n in (1, 2)]
    library(factory, tmp_path / "copies", songs)
    result = explain(factory, "Glass Park")
    assert split_by(result) == {
        "Plex": ["folder", "number"],
        PLEX_LOCAL: ["folder", "number"],
        "Jellyfin": ["folder"],
    }
    assert [(block["leave"], block["cures"]) for block in result["splits"]] == [("copies", [])]
    discs = [
        {"number": n, "folder": folder, "title": f"{folder} {n}", "album": "Tall Tree"}
        for folder in ("CD 1", "CD 2")
        for n in (1, 2)
    ]
    library(factory, tmp_path / "discs", discs)
    result = explain(factory, "Tall Tree")
    assert split_by(result) == {"Plex": ["folder", "number"], PLEX_LOCAL: ["folder", "number"]}
    # A folder for each disc is right, so the way is a disc number.
    assert result["splits"][0]["cures"] == [{"same": ["number"], "players": ["Plex", PLEX_LOCAL]}]


def test_saved_values_only_for_songs_that_cannot_be_read(
    factory: SessionFactory, tmp_path: Path
) -> None:
    files = library(
        factory,
        tmp_path / "m",
        [{"release": _RELEASES[0]}] * 3 + [{"release": _RELEASES[0], "owner": "Other"}],
    )
    files[0].unlink()
    result = explain(factory, "Glass Park")
    assert result["saved"] == [1] and result["away"] == []
    # What the Library doesn't keep is no difference: the release ID of song 1 is not known.
    assert "release_id" not in {item["field"] for item in result["differences"]}
    assert "Navidrome" not in split_by(result)
    assert split_by(result)[PLEX_LOCAL] == ["album_artist"]
    assert result["suggestion"] is None


def test_no_release_id_is_reported_for_an_unreadable_song(
    factory: SessionFactory, tmp_path: Path
) -> None:
    files = library(factory, tmp_path, [{}, {"release": _RELEASES[0]}, {"release": _RELEASES[1]}])
    files[0].unlink()
    result = explain(factory, "Glass Park")
    ids = next(item for item in result["differences"] if item["field"] == "release_id")
    assert {key for group in ids["groups"] for key in group["ids"]} == {2, 3}
    assert all(not block["cures"] for block in result["splits"])


def test_cancel_after_reading_stops_the_analysis(
    factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library(factory, tmp_path, [{}, {}])
    cancel = Event()

    def progress(done: int, total: int, stage: str) -> None:
        if stage == "songs" and done == total:
            cancel.set()

    monkeypatch.setattr(why_split, "splits", lambda songs: pytest.fail("analysed after Cancel"))
    with pytest.raises(InterruptedError):
        explain(factory, "Glass Park", progress=progress, cancel=cancel)


def test_limit_stops_before_opening_any_of_five_thousand_songs(
    factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import text

    with factory() as session:
        session.execute(
            text("""
            WITH RECURSIVE songs(i) AS (
                SELECT 1 UNION ALL SELECT i + 1 FROM songs WHERE i < 5000
            )
            INSERT INTO inventory_records (
                path, normalized_path, filename, size_bytes, modified_time_ns, status,
                discovered_at, artwork_count, metadata_state, fingerprint_state,
                provider_lookup_state, identification_state,
                recording_confidence_band, release_confidence_band,
                review_state, candidate_count, album
            ) SELECT i || '.mp3', i || '.mp3', i || '.mp3', 1, i, 'ok', '2026-01-01', 0, 'read',
                'not_started', 'not_started', 'not_started', 'unmatched', 'unmatched',
                'not_ready', 0, 'Glass Park' FROM songs
            """)
        )
        session.commit()
    monkeypatch.setattr(why_split, "_read", lambda *args: pytest.fail("opened an oversized album"))
    assert explain(factory, "Glass Park")["limited"]


def test_a_drive_that_is_off_is_named_and_not_read(
    factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library(factory, tmp_path / "m", [{}, {"owner": "Other"}])
    monkeypatch.setattr(why_split, "volume_answers_cached", lambda root: False)
    monkeypatch.setattr(why_split, "volume_root", lambda path: Path("M:/"))
    monkeypatch.setattr(
        why_split, "read_album_tags", lambda path: pytest.fail("no reading on a drive that is off")
    )
    result = explain(factory, "Glass Park")
    assert result["away"] == [str(Path("M:/"))] and result["saved"] == [1, 2]
    assert "Navidrome" in split_by(result)


def test_a_song_whose_file_names_another_album_now_is_left_out(
    factory: SessionFactory, tmp_path: Path
) -> None:
    library(factory, tmp_path / "m", [{}, {}, {"album": "New"}], album="Glass Park")
    result = explain(factory, "Glass Park")
    assert [song["id"] for song in result["songs"]] == [1, 2]
    assert result["changed"] == [{"id": 3, "file": "03.mp3", "album": "New"}]


def test_letters_that_nobody_sees(factory: SessionFactory, tmp_path: Path) -> None:
    library(factory, tmp_path / "m", [{}, {}, {}, {"owner": "Cloud\u200b Loom"}])
    result = explain(factory, "Glass Park")
    assert result["hidden"] and split_by(result)["Navidrome"] == ["album_artist"]
    assert result["suggestion"]["was"] == ["Cloud\u200b Loom"]


def test_the_last_groups_of_plex(factory: SessionFactory, tmp_path: Path) -> None:
    library(factory, tmp_path / "m", [{}, {}, {}])
    result = explain(factory, "Glass Park", observed=lambda rows: {1: "a", 2: "b", 3: "a"})
    assert result["plex"] == [[1, 3], [2]]


def test_progress_and_cancel(factory: SessionFactory, tmp_path: Path) -> None:
    library(factory, tmp_path / "m", [{}] * 5)
    seen: list[tuple[int, int, str]] = []
    explain(factory, "Glass Park", progress=lambda *step: seen.append(step))
    assert seen[0] == (5, 5, "titles")
    assert seen[1:] == [(n, 5, "songs") for n in range(6)]
    cancel = Event()

    def stop(done: int, total: int, stage: str) -> None:
        if (done, stage) == (2, "songs"):
            cancel.set()
        assert stage == "titles" or done <= 2

    with pytest.raises(InterruptedError):
        explain(factory, "Glass Park", progress=stop, cancel=cancel)


def test_limits_and_titles(factory: SessionFactory, tmp_path: Path) -> None:
    rows = [SeedTrack("Glass Park", "Cloud Loom", str(n)) for n in range(257)]
    seed_tracks(factory, tmp_path, [*rows, replace(rows[0], album="Glass Parks")])
    result = explain(factory, "Glass Park")
    assert result["limited"] and not result["songs"] and result["suggestion"] is None
    assert explain(factory, "Glass")["songs"] == []
    for wrong in ("  ", "\u200b", "x" * 513):
        with pytest.raises(ValueError):
            explain(factory, wrong)
