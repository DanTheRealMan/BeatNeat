"""A Full Auto album keeps one destination through planning, confirmation and writing."""

from pathlib import Path

import pytest
from sqlalchemy import event
from tests.naming_fixtures import YEAR_PATTERN, NamedLibrary, named_library
from tests.unit.automation.test_v0930_release_folders import OTHER, PATTERN, PLAIN, researched
from tests.unit.automation.test_v0950_full_auto_names import _prepare, _run, _saved_research

LABELS = "Coastlines (2012 remaster) [Live]"
ALL = PATTERN.replace("{album}", "{album}< ({year})>")


def _album(
    library: NamedLibrary, states: str, folder: str = "Incoming", album: str = "Coastlines"
) -> list[Path]:
    songs = []
    for number, state in enumerate(states.split(), 1):
        title = f"Song {number}" if album == "Coastlines" else f"{album} Song {number}"
        song = library.song(
            f"{folder}/{number:02} - {title}.mp3",
            title=title,
            album=album,
            track=number,
            year="1969" if state == "right" else "1999",
        )
        researched(library, song, duration=0.7, approve=state != "new")
        songs.append(song)
    return songs


@pytest.mark.parametrize("companion", ["cover.jpg", "02 - Song 2.lrc", "booklet.pdf"])
def test_new_approval_confirms_the_companion_in_the_planned_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, companion: str
) -> None:
    with named_library(tmp_path) as library:
        old = "The Alders/Coastlines" if companion == "booklet.pdf" else "Incoming"
        songs = _album(library, "new new new", old)
        extra = songs[0].with_name(companion)
        extra.write_bytes(b"companion")
        _prepare(library, monkeypatch)
        service = library.service
        plan = service.plan_full_auto(songs)
        preview = service.preview_full_auto(songs)
        assert extra.read_bytes() == b"companion"
        result = service.execute_full_auto(songs, confirmation_id=preview["confirmation_id"])
        folder = library.root / "The Alders" / "Coastlines (1969)"
        assert result["applied_count"] == len(songs), [row["outcome"] for row in result["items"]]
        assert {row["filename"]["target_path"] for row in plan["items"]} == {
            row["target_path"] for row in result["items"]
        }
        if companion == "booklet.pdf":
            assert extra.read_bytes() == b"companion"
            assert not folder.exists()
            assert all(Path(row["target_path"]).parent == extra.parent for row in result["items"])
            assert not preview["preview"].get("folder_rests")
            return
        assert (folder / companion).read_bytes() == b"companion"
        assert not extra.exists()
        rows = [
            *preview["preview"].get("companion_moves", []),
            *preview["preview"].get("folder_rests", []),
        ]
        assert any(Path(row["target_path"]).parent == folder for row in rows)


def test_full_auto_leaves_an_unrelated_booklet_in_the_incoming_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(tmp_path) as library:
        songs = _album(library, "new new")
        extra = songs[0].with_name("booklet.pdf")
        extra.write_bytes(b"unrelated")
        _, result = _run(library, songs, monkeypatch)
        assert result["applied_count"] == len(songs)
        assert extra.read_bytes() == b"unrelated"


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        (PATTERN, LABELS),
        (YEAR_PATTERN, "Coastlines (1969)"),
        (ALL, "Coastlines (1969) (2012 remaster) [Live]"),
    ],
)
@pytest.mark.parametrize("reverse", [False, True])
def test_one_folder_even_when_only_some_songs_need_tags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pattern: str, expected: str, reverse: bool
) -> None:
    with named_library(tmp_path, naming_template=pattern) as library:
        songs = _album(library, "right new approved", "The Alders/Coastlines")
        first = songs[0].read_bytes()
        cover = songs[0].with_name("cover.jpg")
        cover.write_bytes(b"Coastlines")
        plan, result = _run(library, songs[::-1] if reverse else songs, monkeypatch)
        assert f"Rename would move Coastlines to {expected}." in str(plan["album_years"])
        assert {Path(item["filename"]["target_path"]) for item in plan["items"]} == set(songs)
        assert result["applied_count"] == 2
        assert {Path(row.get("target_path") or row["path"]) for row in result["items"]} == set(
            songs
        )
        assert songs[0].read_bytes() == first
        assert cover.read_bytes() == b"Coastlines"
        rename = library.service.preview_filename_rename(songs)
        assert {Path(row["target"]).parent.name for row in rename["changes"]} == {expected}


def test_the_release_note_survives_filename_only_moves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        songs = _album(library, "right")
        other = library.song("Incoming/02 - Song 2.mp3", title="Song 2", track=2, year="1999")
        researched(library, other, release=OTHER, edition="Deluxe", duration=0.7)
        plan, result = _run(library, [*songs, other], monkeypatch)
        assert plan["album_years"][0]["folder_notice"] == "tie"
        assert all(row["outcome"] == "manual_release_review" for row in result["items"])
        assert plan["album_years"] == result["album_years"]


@pytest.mark.parametrize("arrivals_first", [False, True])
def test_one_cover_collision_holds_both_albums_before_any_song_moves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, arrivals_first: bool
) -> None:
    with named_library(tmp_path, naming_template=PLAIN) as library:
        departures = _album(library, "approved approved", "The Alders/Piers")
        arrivals = _album(library, "approved approved", album="Piers")
        old_cover = departures[0].with_name("cover.jpg")
        old_cover.write_bytes(b"old")
        occupied = library.root / "The Alders" / "Coastlines" / "cover.jpg"
        occupied.parent.mkdir()
        occupied.write_bytes(b"occupied")
        before = {p: p.read_bytes() for p in library.root.rglob("*") if p.is_file()}
        order = arrivals + departures if arrivals_first else departures + arrivals
        plan, result = _run(library, order, monkeypatch)
        assert result["applied_count"] == 0
        assert before == {p: p.read_bytes() for p in library.root.rglob("*") if p.is_file()}
        assert all(item["requires_attention"] for item in result["items"])
        assert all(not (item.get("filename") or {}).get("rename") for item in plan["items"])
        assert result["companion_review_count"] == len(order)
        assert all(
            "Piers waits because Coastlines" in item["path_change_hold"]
            for item in result["items"]
            if Path(item["path"]) in arrivals
        )


@pytest.mark.parametrize("states", ["right", "new", "right new approved"])
def test_a_collision_in_the_confirmation_never_grants_companion_permission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, states: str
) -> None:
    with named_library(tmp_path, naming_template=PLAIN) as library:
        departures = _album(library, states, "The Alders/Piers")
        arrivals = _album(library, "new", album="Piers")
        departures[0].with_name("front.jpg").write_bytes(b"old")
        occupied = library.root / "The Alders/Coastlines/front.png"
        occupied.parent.mkdir()
        occupied.write_bytes(b"occupied")
        before = {p: p.read_bytes() for p in library.root.rglob("*") if p.is_file()}
        _prepare(library, monkeypatch)
        service = library.service
        paths = arrivals + departures
        plan = service.plan_full_auto(paths)
        preview = service.preview_full_auto(paths)
        assert all(i["expected_outcome"] == "companion_review_required" for i in plan["items"])
        assert len(preview["folder_image_holds"]) == len(paths)
        assert not preview["preview"].get("companion_moves")
        result = service.execute_full_auto(paths, confirmation_id=preview["confirmation_id"])
        assert result["companion_review_count"] == len(paths)
        assert result["applied_count"] == 0
        assert before == {p: p.read_bytes() for p in library.root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("disc", [False, True])
def test_an_unselected_album_with_a_cover_gets_one_warning_and_no_hold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, disc: bool
) -> None:
    with named_library(tmp_path, naming_template=PLAIN) as library:
        folder = "The Alders/Piers"
        if disc:
            _album(library, "right", f"{folder}/CD1")
            _album(library, "right", f"{folder}/CD2")
        else:
            _album(library, "right", folder)
        cover = library.root / folder / "cover.jpg"
        cover.write_bytes(b"Coastlines")
        arrivals = _album(library, "approved approved", album="Piers")
        plan, result = _run(library, arrivals, monkeypatch)
        assert result["applied_count"] == 2
        assert cover.read_bytes() == b"Coastlines"
        (note,) = plan["folder_image_notes"]
        assert "cover.jpg in Piers" in note and "Coastlines" in note
        assert result["folder_image_notes"] == [note]


def test_plan_shows_a_later_pattern_change_on_already_applied_songs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(tmp_path) as library:
        songs = _album(library, "new new")
        _, first = _run(library, songs, monkeypatch)
        paths = sorted(Path(item["target_path"]) for item in first["items"])
        service = library.service
        service.update_settings({"naming_template": PLAIN})
        plan = service.plan_full_auto(paths)
        preview = service.preview_full_auto(paths)
        result = service.execute_full_auto(paths, confirmation_id=preview["confirmation_id"])
        assert result["applied_count"] == 2
        assert all(item["expected_outcome"] == "applied" for item in plan["items"])
        assert {row["filename"]["target_path"] for row in plan["items"]} == {
            row["target_path"] for row in result["items"]
        }


@pytest.mark.parametrize(
    "folder",
    [
        "Incoming",
        "The Alders/Coastlines (1975)",
        "The Alders/Coastlines (Rock)",
        "The Alders/Coastlines (1)",
    ],
)
def test_plain_pattern_keeps_the_plan_and_result_of_0_9_4(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, folder: str
) -> None:
    """The two approved paths and the unresolved outcome were recorded on 0.9.4."""
    with named_library(tmp_path, naming_template=PLAIN) as library:
        songs = []
        for n in range(1, 4):
            song = library.song(
                f"{folder}/{n:02} - Song {n}.mp3", title=f"Song {n}", track=n, year="1999"
            )
            songs.append(song)
            if n != 3:
                researched(
                    library, song, year="1969" if n == 1 else "1987", duration=0.7, approve=True
                )
        before = songs[2].read_bytes()
        plan, result = _run(library, songs, monkeypatch)
        planned = {Path(item["path"]): item for item in plan["items"]}
        actual = {Path(item["path"]): item for item in result["items"]}
        for song in songs[:2]:
            target = library.root / "The Alders/Coastlines" / song.name
            assert planned[song]["expected_outcome"] == actual[song]["outcome"] == "applied"
            assert planned[song]["filename"]["rename"]
            assert Path(planned[song]["filename"]["target_path"]) == target
            assert Path(actual[song]["target_path"]) == target
            assert target.is_file()
        unresolved = "unresolved_after_complete_research"
        assert planned[songs[2]]["expected_outcome"] == actual[songs[2]]["outcome"] == unresolved
        assert not (planned[songs[2]].get("filename") or {}).get("rename")
        assert not actual[songs[2]].get("target_path")
        assert songs[2].read_bytes() == before


def test_preview_reuses_the_album_reads_for_unapproved_songs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(tmp_path) as library:
        songs = [
            path
            for index in range(2)
            for path in _album(library, "new " * 10, f"Incoming/{index}", f"Album {index}")
        ]
        _prepare(library, monkeypatch)
        reads = []

        def count(_connection, _cursor, sql, *_args):
            if sql.split()[0].upper() in {"SELECT", "WITH", "PRAGMA"}:
                reads.append(sql)

        service = library.service
        event.listen(service.engine, "before_cursor_execute", count)
        try:
            service.preview_full_auto(songs)
        finally:
            event.remove(service.engine, "before_cursor_execute", count)
        # 264 reads for this selection before the whole-album path preview.
        assert len(reads) <= 290


def test_saved_proposal_with_cover_in_a_confirmed_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(tmp_path) as library:
        songs = _album(library, "new new")
        cover = songs[0].with_name("cover.jpg")
        cover.write_bytes(b"cover")
        _prepare(library, monkeypatch)
        service = library.service
        preview = service.preview_full_auto_batches(songs)
        assert all(service.get_inventory(song)["review_state"] == "required" for song in songs)
        result = service.execute_full_auto_batches(
            preview["batches"], confirmation_id=preview["confirmation_id"]
        )
        assert result["applied_count"] == 2
        assert (library.root / "The Alders/Coastlines (1969)/cover.jpg").read_bytes() == b"cover"


def test_late_research_changing_the_folder_names_the_companion_to_confirm_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(tmp_path) as library:
        song = library.song("Incoming/01 - Song 1.mp3", title="Song 1", year="1999")
        cover = song.with_name("cover.jpg")
        cover.write_bytes(b"old")
        before = song.read_bytes()
        _prepare(library, monkeypatch)
        service = library.service

        def identify(paths, **_options):
            researched(library, song, approve=False, duration=0.7, proposed_album="Piers")
            _saved_research(library)
            return {"requested": len(paths)}

        monkeypatch.setattr(service, "process_library", identify)
        preview = service.preview_full_auto([song])
        result = service.execute_full_auto([song], confirmation_id=preview["confirmation_id"])
        (item,) = result["items"]
        assert item["outcome"] == "companion_review_required"
        assert song.read_bytes() == before and cover.read_bytes() == b"old"
        assert "New research changed the folder." in item["path_change_hold"]
        assert "Run Full Auto again to take cover.jpg along." in item["path_change_hold"]


@pytest.mark.parametrize("pattern", [YEAR_PATTERN, PATTERN])
@pytest.mark.parametrize("extra", ["cover.jpg", "02 - Song 2.lrc", None])
def test_only_new_release_details_keep_the_confirmed_folder_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pattern: str, extra: str | None
) -> None:
    from mutagen.id3 import ID3

    with named_library(tmp_path, naming_template=pattern) as library:
        songs = [
            library.song(f"Incoming/{n:02} - Song {n}.mp3", title=f"Song {n}", track=n, year="1999")
            for n in range(1, 4)
        ]
        if extra:
            songs[0].with_name(extra).write_bytes(b"companion")
        _prepare(library, monkeypatch)
        service = library.service

        def identify(paths, **_options):
            for path in paths:
                researched(library, Path(path), approve=False, duration=0.7)
            _saved_research(library)
            return {"requested": len(paths)}

        monkeypatch.setattr(service, "process_library", identify)
        preview = service.preview_full_auto(songs)
        result = service.execute_full_auto(songs, confirmation_id=preview["confirmation_id"])
        assert result["companion_review_count"] == 0
        assert result["applied_count"] == len(songs)
        latest = "Coastlines (1969)" if pattern == YEAR_PATTERN else LABELS
        confirmed = "Coastlines (1999)" if pattern == YEAR_PATTERN else "Coastlines"
        folder = library.root / "The Alders" / (confirmed if extra else latest)
        assert {Path(row["target_path"]).parent for row in result["items"]} == {folder}
        for song in songs:
            assert str(ID3(folder / song.name)["TDRC"]) == "1969"
        if extra:
            assert (folder / extra).read_bytes() == b"companion"
            (note,) = result["album_years"]
            if pattern == YEAR_PATTERN:
                assert "New research gives the year 1969." in note["message"]
            assert f"Rename the album to move it to {latest}." in note["message"]
            rename = service.preview_filename_rename(sorted(folder.glob("*.mp3")))
            assert len(rename["changes"]) == len(songs)
            assert {Path(row["target"]).parent.name for row in rename["changes"]} == {latest}


def test_cover_leaves_before_another_album_can_use_its_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(tmp_path, naming_template=PLAIN) as library:
        departures = _album(library, "approved approved", "The Alders/Piers")
        arrivals = _album(library, "approved approved", album="Piers")
        cover = departures[0].with_name("cover.jpg")
        cover.write_bytes(b"Coastlines")
        _, result = _run(library, arrivals + departures, monkeypatch)
        assert result["applied_count"] == 4
        assert not cover.exists()
        assert (library.root / "The Alders/Coastlines/cover.jpg").read_bytes() == b"Coastlines"
