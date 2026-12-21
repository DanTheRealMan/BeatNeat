"""Full Auto's next selection includes songs it has already finished."""

from pathlib import Path

import pytest
from mutagen.id3 import ID3, TALB
from sqlalchemy import select
from tests.naming_fixtures import YEAR_PATTERN, NamedLibrary, named_library
from tests.unit.automation.test_v0837rp_field_policies import _proposal
from tests.unit.automation.test_v0930_release_folders import OTHER, PATTERN, researched
from tests.unit.automation.test_v0950_full_auto_folders import ALL
from tests.unit.automation.test_v0950_full_auto_names import _run

from beatneat.application.full_auto_albums import _songs
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.review_repository import IdentificationReviewRepository

NO_ARTIST = "{album}< ({year})>< ({edition})>/{title}.mp3"
FIELDS = frozenset({"year", "edition", "release_type"})


def _incoming(
    library: NamedLibrary, number: int, *, year: str = "1969", approved: bool = False
) -> Path:
    song = library.song(
        f"Incoming/{number:02} - Co Song {number}.mp3",
        title=f"Co Song {number}",
        track=number,
        year="1999",
    )
    researched(library, song, year=year, approve=approved, secondary=(), duration=0.7)
    return song


@pytest.mark.parametrize(
    ("first", "second", "third_year", "approved"),
    [
        (YEAR_PATTERN, YEAR_PATTERN, "1969", False),
        (YEAR_PATTERN, YEAR_PATTERN, "1987", False),
        (YEAR_PATTERN, ALL, "1969", False),
        (NO_ARTIST, YEAR_PATTERN, "1969", False),
        (NO_ARTIST, ALL, "1969", False),
        (YEAR_PATTERN, YEAR_PATTERN, "1969", True),
    ],
    ids=["same", "minority", "add-labels", "add-artist", "all", "approved-first"],
)
def test_two_written_songs_still_vote_when_a_third_arrives(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    first: str,
    second: str,
    third_year: str,
    approved: bool,
) -> None:
    with named_library(tmp_path, naming_template=first) as library:
        pair = [_incoming(library, n, approved=approved) for n in (1, 2)]
        _, written = _run(library, pair, monkeypatch)
        paths = [Path(item["target_path"]) for item in written["items"]]
        service = library.service
        with service.session_factory() as session:
            assert (
                list(session.scalars(select(InventoryRecordModel.review_state)))
                == ["not_ready"] * 2
            )
            assert (
                list(session.scalars(select(IdentificationCandidateModel.status)))
                == ["applied"] * 2
            )
        service.update_settings({"naming_template": second})
        third = _incoming(library, 3, year=third_year)
        plan, result = _run(library, [*paths, third], monkeypatch)
        for report in (plan, result):
            notices = {row.get("folder_notice") for row in report.get("album_years", [])}
            assert not notices & {"unresolved", "split", "tie"}
            assert ("minority" in notices) == (third_year == "1987")
        planned = {Path(row["path"]): row for row in plan["items"]}
        actual = {Path(row["path"]): row for row in result["items"]}
        for path, row in planned.items():
            target = (row.get("filename") or {}).get("target_path") or str(path)
            assert target == (actual[path].get("target_path") or str(path))
        if third_year == "1987":
            assert actual[third]["outcome"] == "manual_release_review"
            assert third.is_file()
        else:
            folders = {p.parent for p in library.root.rglob("*.mp3")}
            assert len(folders) == 1
        with service.session_factory() as session:
            songs = list(_songs(session, sorted(library.root.rglob("*.mp3")), FIELDS))
        assert len(songs) == 3
        for song in songs:
            if song.source != third:
                assert song.resolved
                assert song.values == {
                    "year": "1969",
                    "edition": "2012 remaster",
                    "release_type": "Album",
                }


@pytest.mark.parametrize(
    ("pattern", "year", "folder", "follows"),
    [
        (YEAR_PATTERN, "1987", "Coastlines (1987)", False),
        (YEAR_PATTERN, "1999", "Coastlines (1999)", True),
        (NO_ARTIST, "1999", "Coastlines (1999) (2012 remaster)", False),
        (PATTERN.replace("< ({edition})>", ""), "1999", "Coastlines [Album]", False),
    ],
    ids=["different-year", "same-year", "edition", "type"],
)
@pytest.mark.parametrize("third_first", [False, True])
def test_after_undo_a_path_only_move_must_match_the_restored_tags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    pattern: str,
    year: str,
    folder: str,
    follows: bool,
    third_first: bool,
) -> None:
    with named_library(tmp_path) as library:
        service = library.service
        pair = [_incoming(library, n) for n in (1, 2)]
        originals = {song: song.read_bytes() for song in pair}
        _, first = _run(library, pair, monkeypatch)
        assert first["applied_count"] == 2
        for item in first["items"]:
            undo = {
                "metadata_operation_id": item["metadata_operation_id"],
                "filename_operation_id": item["filename_operation_id"],
                "artwork_operation_ids": item["artwork_operation_ids"],
            }
            preview = service.preview_full_auto_item_undo(**undo)
            service.execute_full_auto_item_undo(**undo, confirmation_id=preview["confirmation_id"])
        assert {song: song.read_bytes() for song in pair} == originals
        service.update_settings({"naming_template": pattern})
        third = _incoming(library, 3, year=year)
        selection = [third, *pair] if third_first else [*pair, third]
        plan, result = _run(library, selection, monkeypatch)
        planned = {Path(row["path"]): row for row in plan["items"]}
        actual = {Path(row["path"]): row for row in result["items"]}
        destination = Path(actual[third]["target_path"])
        assert destination.parent.name == folder
        assert destination.is_file()
        for song in pair:
            target = Path(planned[song]["filename"]["target_path"])
            assert target == Path(actual[song].get("target_path") or song)
            assert target.read_bytes() == originals[song]
            if follows:
                assert target.parent == destination.parent
                assert not song.exists()
            else:
                assert target == song
                assert planned[song]["filename"]["rename"] is False
                assert actual[song]["outcome"] == "no_changes"
                assert actual[song]["filename_operation_id"] is None
                message = f"{folder} comes from another song's research; this song's tags say 1999."
                assert message in planned[song]["warnings"]
                assert message in actual[song]["warnings"]


def test_a_legacy_proposal_does_not_resurface_after_apply_or_an_outside_change(
    tmp_path: Path,
) -> None:
    with named_library(tmp_path, path_update_mode="keep_current") as library:
        song = library.song("Incoming/01 - Song.mp3", title="Song", year="1999")
        service = library.service
        with service.session_factory.begin() as session:
            IdentificationReviewRepository(session).replace_candidates(
                song, (_proposal(title="Song", album="Old album"),)
            )
        library.apply(song, researched(library, song))
        with service.session_factory() as session:
            (written,) = _songs(session, [song], FIELDS)
            assert written.resolved and written.title == "Coastlines"
            assert written.values["year"] == "1969"
        tags = ID3(song)
        tags.add(TALB(encoding=3, text=["Another album"]))
        tags.save(song)
        service.scan(selected_files=[song])
        with service.session_factory() as session:
            (changed,) = _songs(session, [song], FIELDS)
            assert changed.title == "Another album"
            assert not changed.resolved and not changed.values


def test_undone_apply_does_not_vote_and_new_research_wins(tmp_path: Path) -> None:
    with named_library(tmp_path, naming_template=ALL) as library:
        song = library.song("Incoming/01 - Song.mp3", title="Song", year="1999")
        candidate = researched(library, song, year="1969")
        result = library.apply(song, candidate)
        applied = Path(result["target_path"])
        with library.service.session_factory() as session:
            (before,) = _songs(session, [applied], FIELDS)
            assert before.resolved and before.values["edition"] == "2012 remaster"
        library.service.undo_review_apply(result["operation_id"])
        with library.service.session_factory() as session:
            (restored,) = _songs(session, [song], FIELDS)
            assert not restored.resolved and not restored.values
        researched(library, song, release=OTHER, edition="Deluxe", year="1987", approve=False)
        with library.service.session_factory() as session:
            (new,) = _songs(session, [song], FIELDS)
            assert (
                new.resolved and new.values["year"] == "1987" and new.values["edition"] == "Deluxe"
            )


def test_latest_applied_song_uses_its_written_year_even_without_release_labels(
    tmp_path: Path,
) -> None:
    with named_library(tmp_path, path_update_mode="keep_current") as library:
        song = library.song("Incoming/01 - Song.mp3", title="Song", year="1999")
        library.apply(song, researched(library, song))
        newest = researched(library, song, year="1987", release=OTHER, store=False)
        with library.service.session_factory() as session:
            (waiting,) = _songs(session, [song], FIELDS)
            assert waiting.resolved and waiting.values == {"year": "1987"}
        result = library.apply(song, newest)
        with library.service.session_factory() as session:
            (applied,) = _songs(session, [song], FIELDS)
            assert applied.resolved and applied.values == {"year": "1987"}
        library.service.undo_review_apply(result["operation_id"])
        with library.service.session_factory() as session:
            (restored,) = _songs(session, [song], FIELDS)
            assert restored.resolved and restored.values["year"] == "1969"
            assert restored.values["edition"] == "2012 remaster"
        researched(library, song, year="1987", release=OTHER, edition="Deluxe", approve=False)
        with library.service.session_factory() as session:
            (proposal,) = _songs(session, [song], FIELDS)
            assert proposal.resolved and proposal.values["edition"] == "Deluxe"


def test_two_runs_with_another_unresolved_album_do_not_split_the_written_pair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Seed 328, story 1. First run writes one of the two Coastlines tracks.
    with named_library(tmp_path, naming_template=NO_ARTIST) as library:
        songs = {}
        for number in range(1, 10):
            coast = number <= 2
            album = "Coastlines f1" if coast else "Piers f1"
            folder = "Act f1/Piers f1" if number in {3, 4, 5, 9} else "In f1"
            path = library.song(
                f"{folder}/{number:02} - Song {number}.mp3",
                title=f"Song {number}",
                album=album,
                artist="Act f1",
                album_artist="Act f1",
                track=number if coast else number - (2 if number < 6 else 5),
                year=None if coast else "1987" if number < 6 else "1999",
            )
            songs[number] = path
            if number < 6:
                researched(
                    library,
                    path,
                    year="1969" if coast else "1987",
                    edition=None if coast else "2012 remaster",
                    secondary=(),
                    approve=not coast,
                    duration=0.7,
                )
        songs[9].with_name("cover.jpg").write_bytes(b"Piers cover")
        _, first = _run(library, [songs[i] for i in (6, 1, 4)], monkeypatch)
        moved = {
            Path(row["path"]): Path(row.get("target_path") or row["path"]) for row in first["items"]
        }
        paths = [moved.get(songs[i], songs[i]) for i in (6, 7, 3, 1, 4, 8, 9, 2, 5)]
        library.service.update_settings({"naming_template": PATTERN})
        plan, result = _run(library, paths, monkeypatch)
        for report in (plan, result):
            assert not any(
                row.get("album") == "Coastlines f1" and row.get("folder_notice") == "split"
                for row in report.get("album_years", [])
            )
        pair = [moved[songs[1]], songs[2]]
        planned = {Path(row["path"]): row for row in plan["items"]}
        actual = {Path(row["path"]): row for row in result["items"]}
        destinations = set()
        for source in pair:
            target = Path(actual[source].get("target_path") or source)
            assert target == Path(
                (planned[source].get("filename") or {}).get("target_path") or source
            )
            assert target.is_file()
            destinations.add(target.parent)
        assert len(destinations) == 1
