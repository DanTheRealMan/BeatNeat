"""Full Auto confirms, writes and reports one album decision, even in mixed selections."""

from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3
from tests.naming_fixtures import YEAR_PATTERN, NamedLibrary, named_library
from tests.unit.automation.test_v0930_release_folders import OTHER, PLAIN, RELEASE, researched
from tests.unit.automation.test_v0950_full_auto_folders import ALL
from tests.unit.automation.test_v0950_full_auto_names import _prepare

from beatneat.application import filename_rename


def _song(
    library: NamedLibrary,
    number: int,
    folder: str,
    track: int,
    year: str | None,
    *,
    date: str | None = None,
    edition: str | None = None,
    approved: bool = False,
    title: str | None = None,
    album: str = "Coastlines",
) -> Path:
    path = library.song(
        f"{folder}/{number:02} - Song {number}.mp3",
        title=f"Song {number}",
        album=album,
        track=track,
        year=year,
    )
    if date:
        researched(
            library,
            path,
            release=OTHER if edition == "Deluxe" else RELEASE,
            year=date,
            edition=edition,
            secondary=(),
            duration=0.7,
            approve=approved,
            proposed_title=title,
        )
    return path


def _check_paths(
    library: NamedLibrary, songs: list[Path], monkeypatch: pytest.MonkeyPatch
) -> dict[Path, dict[str, Any]]:
    _prepare(library, monkeypatch)
    service = library.service
    plan = service.plan_full_auto(songs)
    preview = service.preview_full_auto(songs)
    result = service.execute_full_auto(songs, confirmation_id=preview["confirmation_id"])
    planned = {Path(row["path"]): row for row in plan["items"]}
    written = {Path(row["path"]): row for row in result["items"]}
    assert planned.keys() == written.keys() == set(songs)
    for song in songs:
        expected = planned[song]
        actual = written[song]
        assert actual["outcome"] == expected["expected_outcome"], song.name
        if actual.get("target_path"):
            target = Path(actual["target_path"])
            assert target == Path(expected["filename"]["target_path"]), song.name
            assert target.is_file()
        else:
            assert song.is_file()
    for move in preview["preview"].get("companion_moves", ()):
        song = Path(move["path"])
        if move["route"] == "planned_metadata" and written[song].get("target_path"):
            assert move["target_path"] == written[song]["target_path"]
    return written


def test_selected_years_tie_even_with_another_researched_song_outside_the_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Story 305. The song with lyrics once had one year in the plan and another at confirmation.
    with named_library(tmp_path) as library:
        songs = [
            _song(
                library,
                n,
                "Incoming",
                track,
                year,
                date=year,
                album="Piers",
                edition="Deluxe" if n == 1 else "2012 remaster",
            )
            for n, (track, year) in enumerate(
                [(1, "1969"), (2, "1969"), (1, "1987"), (2, "1987"), (3, "1987")], 1
            )
        ]
        lyrics = songs[2].with_suffix(".lrc")
        lyrics.write_bytes(b"lyrics")
        before = {path: path.read_bytes() for path in [*songs, lyrics]}
        rows = _check_paths(library, [songs[i] for i in (0, 2, 1, 4)], monkeypatch)
        assert all("review" in row["outcome"] for row in rows.values())
        assert all(row["outcome"] != "companion_review_required" for row in rows.values())
        assert all(path.read_bytes() == data for path, data in before.items())


@pytest.mark.parametrize("pattern", [YEAR_PATTERN, ALL, PLAIN], ids=["year", "release", "plain"])
@pytest.mark.parametrize("folder", ["Downloads", "Incoming"])
@pytest.mark.parametrize("copy", [False, True])
def test_unresolved_song_keeps_the_cover_until_the_next_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pattern: str, folder: str, copy: bool
) -> None:
    with named_library(tmp_path, naming_template=pattern, copy_shared_album_images=copy) as library:
        service = library.service
        songs = [
            _song(library, n, folder, n, "1999", date=year, edition="2012 remaster")
            for n, year in enumerate(["1969", "1969", None], 1)
        ]
        image = songs[0].with_name("cover.jpg")
        image.write_bytes(b"album cover")
        rest = songs[-1]
        before = {path: path.read_bytes() for path in [*songs, image]}
        _prepare(library, monkeypatch)
        plan = service.plan_full_auto(songs)
        preview = service.preview_full_auto(songs)
        assert before == {path: path.read_bytes() for path in before}
        result = service.execute_full_auto(songs, confirmation_id=preview["confirmation_id"])
        planned = {Path(row["path"]): row for row in plan["items"]}
        written = {Path(row["path"]): row for row in result["items"]}
        assert result["applied_count"] == 2
        for song in songs[:2]:
            target = Path(written[song]["target_path"])
            assert target == Path(planned[song]["filename"]["target_path"])
            assert target.parent != image.parent and target.is_file()
        assert written[rest]["outcome"] == planned[rest]["expected_outcome"]
        assert written[rest]["outcome"] == "unresolved_after_complete_research"
        assert rest.read_bytes() == before[rest] and image.read_bytes() == before[image]
        destination = Path(written[songs[0]]["target_path"]).parent
        copied = destination / image.name
        rename = service.preview_filename_rename([rest])
        copies = [
            move
            for row in preview["preview"].get("companion_moves", ())
            for move in row.get("companions", ())
            if move.get("copy")
        ]
        assert not rename["skipped"]
        (change,) = rename["changes"]
        assert change["source"] == str(rest)
        target = Path(change["target"])
        if copy and pattern != PLAIN:
            assert len(copies) == 1 and copies[0]["target_path"] == str(copied)
            assert copied.read_bytes() == before[image]
            assert rename["folder_image_notes"] == [
                f"cover.jpg stays in {folder}; {destination.name} already has the same picture."
            ]
        else:
            assert not copies and not copied.exists()
        done = service.execute_filename_rename([rest], confirmation_id=rename["confirmation_id"])
        assert target.read_bytes() == before[rest] and not rest.exists()
        assert (target.parent / image.name).read_bytes() == before[image]
        if copy and pattern != PLAIN:
            assert done["folder_image_notes"] == rename["folder_image_notes"]
            assert not done["companion_changes"]
            service.undo_filename_rename(done["operation_id"])
            assert rest.read_bytes() == before[rest] and not target.exists()
            assert image.read_bytes() == copied.read_bytes() == before[image]
        else:
            assert not image.exists()


def _matching_images(library: NamedLibrary, folder: str = "Downloads") -> tuple[Path, Path]:
    source = library.root / folder / "cover.jpg"
    target = library.root / "The Alders/Coastlines (1969)/cover.jpg"
    target.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"same")
    target.write_bytes(b"same")
    return source, target


@pytest.mark.parametrize(
    "folder",
    [
        "Downloads",
        "Incoming/The Alders - Coastlines [FLAC]",
        "Incoming/The Alders - Coastlines [FLAC]/CD1",
    ],
)
@pytest.mark.parametrize(
    "workflow,count",
    [
        ("rename", 2),
        ("apply", 1),
        ("bulk", 2),
        ("full_auto", 1),
        ("full_auto", 2),
        ("full_auto_tags", 2),
    ],
)
def test_identical_pictures_stay_where_they_are(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, count: int, workflow: str, folder: str
) -> None:
    with named_library(tmp_path, move_folder_rest=True) as library:
        service = library.service
        songs = [
            _song(
                library,
                n,
                folder,
                n,
                "1999" if workflow == "full_auto_tags" else "1969",
                date="1969" if workflow.startswith("full_auto") else None,
            )
            for n in range(1, count + 1)
        ]
        images = _matching_images(library, folder)
        before = {path: path.stat().st_mtime_ns for path in images}
        notes = [
            f"cover.jpg stays in {Path(folder).name}; "
            "Coastlines (1969) already has the same picture."
        ]
        if workflow == "rename":
            result = library.rename(songs)
            preview = result
        elif workflow == "apply":
            candidate = library.approve(songs[0], date="1969", genre="Jazz")
            preview = service.preview_review_apply(songs[0], candidate)
            assert preview["folder_image_notes"] == notes
            result = library.apply(songs[0], candidate)
        elif workflow == "bulk":
            choices = [
                {
                    "path": str(song),
                    "candidate_id": library.approve(song, date="1969", genre="Jazz"),
                }
                for song in songs
            ]
            preview = service.preview_bulk_review_apply(choices)
            assert not preview["path_change_holds"]
            assert len(preview["path_changes"]) == count
            assert preview["folder_image_notes"] == notes
            result = service.execute_bulk_review_apply(
                choices,
                confirmation_id=preview["confirmation_id"],
                source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            )
        else:
            _prepare(library, monkeypatch)
            plan = service.plan_full_auto(songs)
            preview = service.preview_full_auto(songs)
            assert plan["folder_image_notes"] == preview["preview"]["folder_image_notes"] == notes
            result = service.execute_full_auto(songs, confirmation_id=preview["confirmation_id"])
            assert {row["filename"]["target_path"] for row in plan["items"]} == {
                row["target_path"] for row in result["items"]
            }
        assert result["folder_image_notes"] == notes
        assert not preview.get("staying_files")
        assert library.folders() == {"The Alders/Coastlines (1969)": count}
        assert before == {path: path.stat().st_mtime_ns for path in images}
        assert all(path.read_bytes() == b"same" for path in images)
        if workflow == "bulk":
            service.undo_bulk_review_apply(result["operation_id"])
        elif workflow == "rename":
            service.undo_filename_rename(result["operation_id"])
        elif workflow == "apply":
            service.undo_review_apply(result["operation_id"])
        else:
            for row in reversed(result["items"]):
                if row.get("metadata_operation_id"):
                    service.undo_review_apply(row["metadata_operation_id"])
                else:
                    service.undo_filename_rename(row["filename_operation_id"])
        assert all(song.is_file() for song in songs)
        assert before == {path: path.stat().st_mtime_ns for path in images}
        assert all(path.read_bytes() == b"same" for path in images)


@pytest.mark.parametrize("changed", [(0,), (1,), (0, 1)])
def test_rename_requires_both_confirmed_pictures(tmp_path: Path, changed: tuple[int, ...]) -> None:
    with named_library(tmp_path) as library:
        song = _song(library, 1, "Downloads", 1, "1969")
        images = _matching_images(library)
        service = library.service
        preview = service.preview_filename_rename([song])
        assert len(preview["changes"]) == 1
        for index in changed:
            images[index].write_bytes(b"edit")
        with pytest.raises(filename_rename.FilenameRenameError, match="preview changed"):
            service.execute_filename_rename([song], confirmation_id=preview["confirmation_id"])
        assert song.is_file()
        assert [image.read_bytes() for image in images] == [
            b"edit" if index in changed else b"same" for index in (0, 1)
        ]


@pytest.mark.parametrize("year", ["1969", "1999"])
def test_full_auto_rechecks_a_picture_that_disappears_after_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, year: str
) -> None:
    with named_library(tmp_path) as library:
        song = _song(library, 1, "Downloads", 1, year, date="1969")
        source, target = _matching_images(library)
        _prepare(library, monkeypatch)
        service = library.service
        preview = service.preview_full_auto
        confirmed = preview([song])
        renamed = source.with_name("other.jpg")

        def move_picture(*args: Any, **kwargs: Any) -> dict[str, Any]:
            result = preview(*args, **kwargs)
            source.rename(renamed)
            return result

        monkeypatch.setattr(service, "preview_full_auto", move_picture)
        result = service.execute_full_auto([song], confirmation_id=confirmed["confirmation_id"])
        assert renamed.read_bytes() == target.read_bytes() == b"same"
        assert song.is_file() and not result["items"][0].get("target_path")


def test_the_other_files_of_the_album_still_move_and_come_back(tmp_path: Path) -> None:
    with named_library(tmp_path, move_folder_rest=True) as library:
        folder = "Incoming/The Alders - Coastlines [FLAC]"
        song = _song(library, 1, folder, 1, "1969")
        source, target = _matching_images(library, folder)
        back = source.with_name("back.jpg")
        report = source.with_name("rip.log")
        back.write_bytes(b"back")
        report.write_bytes(b"report")
        done = library.rename([song])
        assert source.read_bytes() == target.read_bytes() == b"same"
        assert target.with_name(back.name).read_bytes() == b"back"
        assert target.with_name(report.name).read_bytes() == b"report"
        assert not back.exists() and not report.exists()
        library.service.undo_filename_rename(done["operation_id"])
        assert source.read_bytes() == target.read_bytes() == b"same"
        assert back.read_bytes() == b"back" and report.read_bytes() == b"report"


def test_rename_rechecks_both_pictures_after_the_audio_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(tmp_path) as library:
        song = _song(library, 1, "Downloads", 1, "1969")
        source, target = _matching_images(library)
        service = library.service
        preview = service.preview_filename_rename([song])
        backup = filename_rename._verified_copy

        def change_picture(*args: Any, **kwargs: Any) -> None:
            backup(*args, **kwargs)
            target.write_bytes(b"edit")

        monkeypatch.setattr(filename_rename, "_verified_copy", change_picture)
        with pytest.raises(filename_rename.FilenameRenameError, match="pictures changed"):
            service.execute_filename_rename([song], confirmation_id=preview["confirmation_id"])
        assert song.is_file()
        assert source.read_bytes() == b"same" and target.read_bytes() == b"edit"


@pytest.mark.parametrize("conflict", ["different", "two_sources", "two_destinations"])
def test_rename_still_holds_different_or_ambiguous_pictures(tmp_path: Path, conflict: str) -> None:
    with named_library(tmp_path) as library:
        song = _song(library, 1, "Downloads", 1, "1969")
        source, target = _matching_images(library)
        if conflict == "different":
            target.write_bytes(b"else")
        else:
            image = source if conflict == "two_sources" else target
            image.with_suffix(".png").write_bytes(b"same")
        preview = library.service.preview_filename_rename([song])
        assert not preview["changes"] and len(preview["skipped"]) == 1


def test_split_album_keeps_its_covered_pair_together_with_year_edition_and_type(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Story 313. The two covers belong to different folders. Only one song has lyrics.
    with named_library(tmp_path, naming_template=ALL) as library:
        own = "The Alders/Coastlines"
        first = _song(library, 1, "Incoming/x", 1, "1987", date="1987")
        first.with_suffix(".lrc").write_bytes(b"lyrics")
        second = _song(library, 2, own, 1, "1999", date="1987", edition="Deluxe")
        third = _song(library, 3, own, 2, "1999", date="1987", edition="Deluxe")
        third.with_name("cover.jpg").write_bytes(b"album cover")
        last = _song(library, 4, "Incoming", 1, "1969")
        last.with_name("cover.jpg").write_bytes(b"incoming cover")
        rows = _check_paths(library, [last, third, second, first], monkeypatch)
        assert rows[last]["outcome"] == "unresolved_after_complete_research"
        assert last.with_name("cover.jpg").read_bytes() == b"incoming cover"
        pair = {Path(rows[song].get("target_path") or song).parent for song in (second, third)}
        assert pair == {second.parent}
        assert third.with_name("cover.jpg").read_bytes() == b"album cover"
        target = Path(rows[first].get("target_path") or first)
        assert target.parent in {first.parent, second.parent}
        assert target.with_suffix(".lrc").read_bytes() == b"lyrics"


def test_two_approvals_with_different_tag_changes_never_split_a_settled_album(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Story 306. Only the first approval changes the title. Both supply the same missing year.
    with named_library(tmp_path) as library:
        album = "Greatest Hits"
        own = f"The Alders/{album}"
        old = f"{own} (1999)"
        third = _song(library, 3, own, 1, "1969", album=album)
        fourth = _song(
            library, 4, old, 1, None, date="1987", approved=True, title="Right Song 4", album=album
        )
        fifth = _song(library, 5, old, 2, None, date="1987", approved=True, album=album)
        sixth = _song(library, 6, old, 3, None, date="1987", album=album)
        seventh = _song(library, 7, old, 4, None, album=album)
        rows = _check_paths(library, [fourth, fifth, seventh, sixth, third], monkeypatch)
        for song in (fourth, fifth):
            assert rows[song]["outcome"] == "applied"
            target = Path(rows[song]["target_path"])
            assert target.parent == song.parent
            assert str(ID3(target)["TDRC"]) == "1987"
        assert not (library.root / f"{own} (1987)").exists()
