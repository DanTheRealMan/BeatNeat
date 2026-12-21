"""Full Auto decides a folder for the album before it writes individual songs."""

from pathlib import Path

import pytest
from mutagen.id3 import ID3
from tests.naming_fixtures import YEAR_PATTERN, named_library
from tests.unit.automation.test_v0930_release_folders import (
    OTHER,
    PATTERN,
    PLAIN,
    RELEASE,
    researched,
)
from tests.unit.automation.test_v0950_full_auto_folders import ALL, _album
from tests.unit.automation.test_v0950_full_auto_names import _prepare


def run(library, paths, monkeypatch):
    _prepare(library, monkeypatch)
    service = library.service
    before = {path: path.read_bytes() for path in paths}
    choices = {str(path): {"keep_current": True} for path in paths}
    plan = service.plan_full_auto(paths, artwork_choices=choices)
    preview = service.preview_full_auto(paths, artwork_choices=choices)
    assert before == {path: path.read_bytes() for path in paths}
    result = service.execute_full_auto(
        paths, confirmation_id=preview["confirmation_id"], artwork_choices=choices
    )
    planned = {Path(i["path"]): i for i in plan["items"]}
    actual = {Path(i["path"]): i for i in result["items"]}
    assert set(planned) == set(actual) == set(paths)
    for path, row in planned.items():
        assert row["expected_outcome"] == actual[path]["outcome"], (row, actual[path])
        if (name := row.get("filename")) and name["rename"]:
            assert name["target_path"] == actual[path]["target_path"]
        elif not actual[path].get("target_path"):
            assert path.exists()
    return planned, actual, preview["preview"]


@pytest.mark.parametrize("pattern", [YEAR_PATTERN, PATTERN])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("majority", [True, False])
def test_held_research_never_decides_the_other_songs_folder(
    tmp_path, monkeypatch, pattern, reverse, majority
):
    with named_library(tmp_path, naming_template=pattern) as library:
        songs = [
            library.song(f"Incoming/{n:02} - Song {n}.mp3", title=f"Song {n}", track=n, year="1999")
            for n in range(1, 4 if majority else 3)
        ]
        for i, song in enumerate(songs):
            researched(
                library,
                song,
                year="1969" if i else "1987",
                release=RELEASE if i else OTHER,
                edition="Remastered" if i else "Deluxe",
                approve=False,
                duration=0.7,
            )
        original = [song.read_bytes() for song in songs]
        plan, result, preview = run(library, songs[::-1] if reverse else songs, monkeypatch)
        for i, song in enumerate(songs):
            if not i or not majority:
                assert plan[song]["requires_attention"]
                assert result[song]["outcome"] == "manual_release_review"
                assert song.read_bytes() == original[i]
                assert not result[song].get("metadata_operation_id")
                assert "Coastlines" in result[song]["reason"]
            else:
                folder = (
                    "Coastlines (1969)"
                    if pattern == YEAR_PATTERN
                    else "Coastlines (Remastered) [Live]"
                )
                assert Path(result[song]["target_path"]).parent.name == folder
        assert preview["album_years"]


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    "pattern,own",
    [
        (YEAR_PATTERN, "The Alders/Coastlines"),
        (ALL, "The Alders/Coastlines (1999) (Deluxe) [Live]"),
    ],
)
def test_unresolved_song_keeps_its_album_and_cover_but_not_old_tags(
    tmp_path, monkeypatch, reverse, pattern, own
):
    with named_library(tmp_path, naming_template=pattern) as library:
        songs = _album(library, "new approved", own)
        unknown = library.song(f"{own}/03 - Song 3.mp3", track=3, title="Song 3")
        songs.append(unknown)
        cover = unknown.with_name("cover.jpg")
        cover.write_bytes(b"album")
        before = unknown.read_bytes()
        plan, result, preview = run(library, songs[::-1] if reverse else songs, monkeypatch)
        assert "1 song of Coastlines is unresolved" in str(preview["album_years"])
        assert unknown.read_bytes() == before and cover.read_bytes() == b"album"
        assert "unresolved" in result[unknown]["outcome"]
        for song in songs[:-1]:
            assert not plan[song]["filename"]["rename"]
            assert str(ID3(song)["TDRC"]) == "1969"


@pytest.mark.parametrize(
    "folder",
    [
        "Incoming",
        "Downloads",
        "The Alders/Coastlines Sessions",
        "Other/Coastlines (1999)",
        "Incoming/x",
        "The Alders/Coastlines (1999)",
    ],
)
def test_unresolved_song_in_another_folder_does_not_keep_resolved_songs_there(
    tmp_path, monkeypatch, folder
):
    with named_library(tmp_path) as library:
        if folder in {"Incoming/x", "The Alders/Coastlines (1999)"}:
            intake = library.root / ("Incoming" if folder == "Incoming/x" else folder)
            library.service.update_settings(
                {"intake_folders": [str(intake)], "intake_full_auto": True}
            )
        songs = _album(library, "new approved", folder)
        unknown = library.song(f"{folder}/03 - Song 3.mp3", track=3, title="Song 3")
        if folder == "Incoming":
            unknown.with_name("cover.jpg").write_bytes(b"album")
        original = unknown.read_bytes()
        plan, result, preview = run(library, [unknown, *songs], monkeypatch)
        assert result[unknown]["outcome"] == "unresolved_after_complete_research"
        assert unknown.read_bytes() == original
        assert "album stays in its folder" not in str(preview.get("album_years", ()))
        if folder == "Incoming":
            assert unknown.with_name("cover.jpg").read_bytes() == b"album"
        for song in songs:
            target = library.root / "The Alders/Coastlines (1969)" / song.name
            assert plan[song]["filename"]["rename"]
            assert Path(result[song]["target_path"]) == target
            assert str(ID3(target)["TDRC"]) == "1969"


@pytest.mark.parametrize(
    "folder,stays",
    [("Incoming", False), ("The Alders/Coastlines (1999)", True)],
)
def test_unresolved_song_in_a_split_album_only_keeps_its_own_album_folder(
    tmp_path, monkeypatch, folder, stays
):
    with named_library(tmp_path) as library:
        home = _album(library, "new approved new", "The Alders/Coastlines")
        song = library.song(f"{folder}/04 - Song 4.mp3", title="Song 4", track=4, year="1999")
        researched(library, song, duration=0.7, approve=False)
        unknown = library.song(f"{folder}/05 - Song 5.mp3", track=5, title="Song 5")
        original = unknown.read_bytes()
        plan, result, preview = run(library, [unknown, song, *home], monkeypatch)
        assert result[unknown]["outcome"] == "unresolved_after_complete_research"
        assert unknown.read_bytes() == original
        assert ("in several folders" in str(preview.get("album_years", ()))) is stays
        assert not any(plan[path]["filename"]["rename"] for path in home)
        expected = song if stays else home[0].parent / song.name
        assert Path(result[song]["target_path"]) == expected
        assert str(ID3(expected)["TDRC"]) == "1969"


@pytest.mark.parametrize("approve", [False, True])
def test_settled_album_can_fix_tags_without_a_folder_rename(tmp_path, monkeypatch, approve):
    with named_library(tmp_path) as library:
        songs = _album(
            library, "approved approved" if approve else "new new", "The Alders/Coastlines"
        )
        plan, result, preview = run(library, songs, monkeypatch)
        assert "Rename would move Coastlines to Coastlines (1969)" in str(preview["album_years"])
        for song in songs:
            assert not plan[song]["filename"]["rename"]
            assert Path(result[song]["target_path"]) == song
            assert str(ID3(song)["TDRC"]) == "1969"


def test_arrival_with_correct_tags_and_a_cover_collision_stays_unchanged(tmp_path, monkeypatch):
    with named_library(tmp_path, naming_template=YEAR_PATTERN) as library:
        resident = _album(library, "right right", "The Alders/Coastlines")
        arrival = library.song(
            "Incoming/x/03 - Song 3.mp3",
            title="Song 3",
            track=3,
            year="1969",
        )
        researched(library, arrival, duration=0.7)
        for song in (resident[0], arrival):
            song.with_name("cover.jpg").write_bytes(song.name.encode())
        before = arrival.read_bytes()
        plan, result, _ = run(library, [*resident, arrival], monkeypatch)
        assert not plan[arrival]["filename"]["rename"]
        assert result[arrival]["outcome"] == "no_changes"
        assert "A folder companion destination already exists: cover" in plan[arrival]["warnings"]
        assert arrival.read_bytes() == before
        for song in (resident[0], arrival):
            assert song.with_name("cover.jpg").read_bytes() == song.name.encode()


@pytest.mark.parametrize("pattern", [PLAIN, YEAR_PATTERN], ids=["plain", "year"])
@pytest.mark.parametrize("home", ["The Alders/Coastlines", "Incoming/a"], ids=["settled", "moving"])
@pytest.mark.parametrize("state", ["new", "approved"])
def test_cover_collision_keeps_the_arrival_in_place_and_writes_its_tags(
    tmp_path, monkeypatch, pattern, home, state
):
    with named_library(tmp_path, naming_template=pattern) as library:
        resident = _album(library, f"{state} {state}", home)
        arrival = library.song("Incoming/x/03 - Song 3.mp3", title="Song 3", track=3, year="1999")
        researched(library, arrival, duration=0.7, approve=state == "approved")
        resident[0].with_name("cover.jpg").write_bytes(b"album")
        cover = arrival.with_name("cover.jpg")
        cover.write_bytes(b"arrival")
        _prepare(library, monkeypatch)
        service = library.service
        paths = [*resident, arrival]
        plan = service.plan_full_auto(paths)
        preview = service.preview_full_auto(paths)
        result = service.execute_full_auto(paths, confirmation_id=preview["confirmation_id"])
        expected = next(row for row in plan["items"] if Path(row["path"]) == arrival)
        written = next(row for row in result["items"] if Path(row["path"]) == arrival)
        assert written["outcome"] == "applied", (written, expected)
        assert expected["expected_outcome"] == "applied" and expected["fields"]["write"]
        assert expected["filename"]["target_path"] == written["target_path"] == str(arrival)
        assert not expected["filename"]["rename"]
        reason = "A folder companion destination already exists: cover"
        assert reason in expected["warnings"]
        assert written["path_change_hold"] == reason and reason in written["warnings"]
        assert not any(
            row["path"] == str(arrival) and row["companions"]
            for row in preview["preview"].get("companion_moves", ())
        )
        assert reason in preview["warning"] and "must wait" not in preview["warning"]
        assert str(ID3(arrival)["TDRC"]) == "1969"
        assert cover.read_bytes() == b"arrival"
        album = {Path(row["target_path"]).parent for row in result["items"] if row is not written}
        assert len(album) == 1 and (album.pop() / "cover.jpg").read_bytes() == b"album"


def test_unresolved_arrival_with_cover_has_no_move_to_block(tmp_path, monkeypatch):
    with named_library(tmp_path, naming_template=YEAR_PATTERN) as library:
        song = library.song("Incoming/01 - Song 1.mp3", title="Song 1", track=1, year="1969")
        other = library.root / "The Alders/Coastlines (1969)/cover.jpg"
        other.parent.mkdir(parents=True)
        other.write_bytes(b"existing")
        song.with_name("cover.jpg").write_bytes(b"incoming")
        plan, result, _ = run(library, [song], monkeypatch)
        assert "unresolved" in plan[song]["expected_outcome"]
        assert result[song]["outcome"] == plan[song]["expected_outcome"]
        assert other.read_bytes() == b"existing"
        assert song.with_name("cover.jpg").read_bytes() == b"incoming"


@pytest.mark.parametrize("reverse", [False, True])
def test_unresolved_song_in_a_tie_keeps_its_own_outcome(tmp_path, monkeypatch, reverse):
    with named_library(tmp_path) as library:
        songs = [
            library.song(f"Incoming/{n:02} - Song {n}.mp3", title=f"Song {n}", track=n, year="1999")
            for n in (1, 2, 3)
        ]
        for song, year in zip(songs[:2], ("1969", "1987"), strict=True):
            researched(library, song, duration=0.7, year=year, approve=False)
        before = [song.read_bytes() for song in songs]
        plan, result, preview = run(library, songs[::-1] if reverse else songs, monkeypatch)
        for song in songs[:2]:
            assert result[song]["outcome"] == "manual_release_review"
        unknown = songs[2]
        assert result[unknown]["outcome"] == "unresolved_after_complete_research"
        assert not (plan[unknown].get("filename") or {}).get("rename")
        assert str(unknown) not in preview["album_review_holds"]
        assert [song.read_bytes() for song in songs] == before
