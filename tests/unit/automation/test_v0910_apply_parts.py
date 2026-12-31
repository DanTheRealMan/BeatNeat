"""0.9.10: what the parts of one Review Apply share: folders, pictures and playlists."""

from __future__ import annotations

from pathlib import Path

import pytest
from mutagen.id3 import ID3, TALB, TPE2
from tests.unit.automation.test_v0861_repair_on_apply import _second_track, _seeded

from beatneat.automation import review_runs
from beatneat.automation.review_runs import ReviewRuns

BOTH = pytest.mark.parametrize("strategy", ["full_file", "database_history"])


def library(tmp_path, monkeypatch, count=5, **options):
    return seeded_library(tmp_path, monkeypatch, count, **options)[1:]


def seeded_library(tmp_path, monkeypatch, count=5, *, strategy="full_file", size=2, album=False):
    """``count`` songs in one folder. An Apply renames each and takes it to the Albums folder."""

    if size:
        monkeypatch.setattr(review_runs, "PART_SIZE", size)
    seeded, service = _seeded(
        tmp_path,
        "parts",
        backup_strategy=strategy,
        path_update_mode="standardized",
        naming_template="Albums/{title}.mp3",
    )
    if album:  # the other songs name the album that Review found, as copies of this one
        tags = ID3(seeded.source_path)
        tags.setall("TALB", [TALB(encoding=3, text=["Synthetic Repairs"])])
        tags.setall("TPE2", [TPE2(encoding=3, text=["Synthetic Artist"])])
        tags.save(seeded.source_path)
    paths = [(seeded.source_path, seeded.candidate_id)]
    for i in range(count - 1):
        paths.append(_second_track(service, seeded, f"song{i}.mp3", f"Tune {i}"))
    return seeded.app_paths, service, [{"path": str(p), "candidate_id": c} for p, c in paths]


def confirmed(plan):
    keys = (
        "confirmation_id",
        "source_removal_confirmation_id",
        "playlist_exception_confirmation_id",
    )
    return {key: plan[key] for key in keys}


def files(root):
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def songs_in(playlist):
    text = playlist.read_text(encoding="utf-8-sig")
    lines = [line for line in text.splitlines() if line and not line.startswith("#")]
    return [Path(playlist.parent, line).resolve() for line in lines if "elsewhere" not in line]


def after_each_part(monkeypatch, check):
    """``check`` with the number of finished parts, after each one."""

    finish = review_runs.ReviewRunStore.finish_part

    def finished(self, run, header, count):
        finish(self, run, header, count)
        check(header["next"])

    monkeypatch.setattr(review_runs.ReviewRunStore, "finish_part", finished)


@BOTH
@pytest.mark.parametrize("kind", ["m3u8", "marked m3u8", "m3u", "western m3u"])
def test_a_playlist_of_several_parts_is_right_after_each(tmp_path, monkeypatch, strategy, kind):
    service, rows = library(tmp_path, monkeypatch, strategy=strategy)
    folder = Path(rows[0]["path"]).parent
    names = [Path(row["path"]).name for row in rows]
    playlist = folder / f"All.{kind.split()[-1]}"
    lines = ["#EXTM3U", *names, "elsewhere/Café.mp3", names[1], "", names[0], ""]
    encoding = {"marked m3u8": "utf-8-sig", "western m3u": "cp1252"}.get(kind, "utf-8")
    playlist.write_bytes("\r\n".join(lines).encode(encoding))
    before = files(folder)
    plan = service.preview_bulk_review_apply(rows)
    assert plan["planned"] == 5 and plan["parts"] == 3 and plan["extra_count"] == 1

    def right(_parts):
        named = playlist.read_bytes().decode(encoding).splitlines()
        assert named[6] == "elsewhere/Café.mp3"
        places = [Path(folder, line).resolve() for line in named[1:6]]
        assert all(place.is_file() for place in places), named
        assert named[7:10:2] == [named[2], named[1]]

    after_each_part(monkeypatch, right)
    result = service.execute_bulk_review_apply(rows, **confirmed(plan))
    assert result["written"] == 5 and "playlists_left" not in result
    assert not any(Path(row["path"]).exists() for row in rows)
    undone = service.undo_bulk_review_apply(result["operation_id"])
    assert undone["undone_count"] == 5 and "playlists_left" not in undone
    assert files(folder) == before
    assert service.undo_bulk_review_apply(result["operation_id"])["undone_count"] == 0
    assert files(folder) == before


@BOTH
@pytest.mark.parametrize("beside", ["cover.jpg", "notes.txt"])
def test_the_picture_leaves_with_the_last_part(tmp_path, monkeypatch, strategy, beside):
    service, rows = library(tmp_path, monkeypatch, strategy=strategy)
    folder = Path(rows[0]["path"]).parent
    (folder / beside).write_bytes(b"\xff\xd8\xff\xe0 picture")
    before = files(folder)
    plan = service.preview_bulk_review_apply(rows)
    result = service.execute_bulk_review_apply(rows, **confirmed(plan))
    assert result["written"] == 5
    # The library's own folder keeps its other files. A picture is the album's.
    place = f"Albums/{beside}" if beside == "cover.jpg" else beside
    assert [name for name in files(folder) if name.endswith(beside)] == [place]
    assert service.undo_bulk_review_apply(result["operation_id"])["undone_count"] == 5
    assert files(folder) == before


@BOTH
def test_cancel_between_parts_then_undo(tmp_path, monkeypatch, strategy):
    service, rows = library(tmp_path, monkeypatch, strategy=strategy)
    folder = Path(rows[0]["path"]).parent
    playlist = folder / "All.m3u8"
    playlist.write_text("\n".join(Path(row["path"]).name for row in rows), encoding="utf-8")
    (folder / "cover.jpg").write_bytes(b"\xff\xd8\xff\xe0 picture")
    before = files(folder)
    plan = service.preview_bulk_review_apply(rows)
    done = []
    after_each_part(monkeypatch, done.append)
    result = service.execute_bulk_review_apply(
        rows, **confirmed(plan), is_cancelled=lambda: len(done) == 2
    )
    assert result["cancelled"] and result["written"] == 4
    assert all(path.is_file() for path in songs_in(playlist))
    assert (folder / "cover.jpg").is_file()
    service.undo_bulk_review_apply(result["operation_id"])
    assert files(folder) == before


@BOTH
@pytest.mark.parametrize("parts", [1, 2])
def test_continue_after_the_program_ended_between_parts(tmp_path, monkeypatch, strategy, parts):
    service, rows = library(tmp_path, monkeypatch, strategy=strategy)
    folder = Path(rows[0]["path"]).parent
    playlist = folder / "All.m3u8"
    playlist.write_text("\n".join(Path(row["path"]).name for row in rows), encoding="utf-8")
    (folder / "cover.jpg").write_bytes(b"\xff\xd8\xff\xe0 picture")
    before = files(folder)
    plan = service.preview_bulk_review_apply(rows)
    with monkeypatch.context() as patched:

        def end(done):
            if done == parts:
                raise KeyboardInterrupt

        after_each_part(patched, end)
        with pytest.raises(KeyboardInterrupt):
            service.execute_bulk_review_apply(rows, **confirmed(plan))
    assert all(path.is_file() for path in songs_in(playlist))
    runs = ReviewRuns(service)
    run = runs.pending()
    result = runs.resume(run)
    assert result["written"] == 5 and "playlists_left" not in result
    assert all(path.is_file() and path.parent.name == "Albums" for path in songs_in(playlist))
    assert (folder / "Albums" / "cover.jpg").is_file() and not (folder / "cover.jpg").exists()
    service.undo_bulk_review_apply(run)
    assert files(folder) == before


@BOTH
def test_a_playlist_saved_between_parts_stays_and_is_named(tmp_path, monkeypatch, strategy):
    service, rows = library(tmp_path, monkeypatch, strategy=strategy)
    folder = Path(rows[0]["path"]).parent
    names = [Path(row["path"]).name for row in rows]
    playlist, other = folder / "All.m3u8", folder / "Other.m3u8"
    for each in (playlist, other):
        each.write_text("\n".join(names), encoding="utf-8")
    plan = service.preview_bulk_review_apply(rows)
    saved = {}

    def another_program(done):
        if done == 1:
            playlist.write_text(playlist.read_text(encoding="utf-8") + "\nnew.mp3")
            saved["bytes"] = playlist.read_bytes()

    after_each_part(monkeypatch, another_program)
    result = service.execute_bulk_review_apply(rows, **confirmed(plan))
    assert result["written"] == 5
    (left,) = result["playlists_left"]
    assert left["path"] == str(playlist) and "Playlists to catch up" in left["message"]
    assert playlist.read_bytes() == saved["bytes"]
    assert all(path.is_file() for path in songs_in(other))
    undone = service.undo_bulk_review_apply(result["operation_id"])
    assert undone["undone_count"] == 5
    assert all(Path(row["path"]).is_file() for row in rows)
    assert other.read_text(encoding="utf-8").splitlines() == names


@BOTH
def test_more_songs_of_one_playlist_than_a_journal_holds(tmp_path, monkeypatch, strategy):
    service, rows = library(tmp_path, monkeypatch, 80, size=None, strategy=strategy)
    folder = Path(rows[0]["path"]).parent
    playlist = folder / "All.m3u8"
    playlist.write_text("\n".join(Path(row["path"]).name for row in rows), encoding="utf-8")
    before = files(folder)
    plan = service.preview_bulk_review_apply(rows)
    assert plan["planned"] == 80 and 1 < plan["parts"] < 5
    result = service.execute_bulk_review_apply(rows, **confirmed(plan))
    assert result["written"] == 80
    assert all(path.is_file() and path.parent.name == "Albums" for path in songs_in(playlist))
    service.undo_bulk_review_apply(result["operation_id"])
    assert files(folder) == before


@BOTH
def test_a_song_changed_between_parts_ends_the_run_and_says_what_is_written(
    tmp_path, monkeypatch, strategy
):
    service, rows = library(tmp_path, monkeypatch, strategy=strategy)
    plan = service.preview_bulk_review_apply(rows)
    changed = Path(rows[-1]["path"])

    def another_program(done):
        if done == 2:
            changed.write_bytes(changed.read_bytes() + b"more")

    after_each_part(monkeypatch, another_program)
    with pytest.raises(ValueError, match=r"^4 of 5 songs were written\. The last one waits"):
        service.execute_bulk_review_apply(rows, **confirmed(plan))
    assert ReviewRuns(service).pending() is None
    # Its one Undo is in Activity.
    (entry,) = [
        each
        for each in service.invoke("history.activity", {"limit": 50})["entries"]
        if each["undo_operation"] == "review.bulk_undo"
    ]
    service.undo_bulk_review_apply(entry["undo_operation_id"])
    assert all(Path(row["path"]).is_file() for row in rows)


@BOTH
def test_continue_after_the_program_was_killed_inside_a_part(tmp_path, monkeypatch, strategy):
    import multiprocessing

    from tests.unit.automation.test_v0910_review_runs import _kill_in_second_part

    from beatneat.application.transaction_recovery import recover_media_transactions
    from beatneat.automation.service import AutomationService

    paths, service, rows = seeded_library(tmp_path, monkeypatch, strategy=strategy)
    folder = Path(rows[0]["path"]).parent
    playlist = folder / "All.m3u8"
    playlist.write_text("\n".join(Path(row["path"]).name for row in rows), encoding="utf-8")
    (folder / "cover.jpg").write_bytes(b"\xff\xd8\xff\xe0 picture")
    before = files(folder)
    plan = service.preview_bulk_review_apply(rows)
    child = multiprocessing.get_context("spawn").Process(
        target=_kill_in_second_part, args=(paths, rows, confirmed(plan))
    )
    child.start()
    child.join(55)
    assert child.exitcode == 47
    restarted = AutomationService.open(paths)
    recover_media_transactions(restarted.session_factory)
    assert all(path.is_file() for path in songs_in(playlist))
    runs = ReviewRuns(restarted)
    run = runs.pending()
    result = runs.resume(run)
    assert result["written"] == 5 and "playlists_left" not in result
    assert all(path.is_file() and path.parent.name == "Albums" for path in songs_in(playlist))
    assert (folder / "Albums" / "cover.jpg").is_file()
    restarted.undo_bulk_review_apply(run)
    assert files(folder) == before


@BOTH
def test_a_name_that_was_taken_meanwhile_is_not_overwritten(tmp_path, monkeypatch, strategy):
    service, rows = library(tmp_path, monkeypatch, strategy=strategy)
    folder = Path(rows[0]["path"]).parent
    playlist = folder / "All.m3u8"
    playlist.write_text("\n".join(Path(row["path"]).name for row in rows), encoding="utf-8")
    before = files(folder)
    plan = service.preview_bulk_review_apply(rows)
    target = Path(
        next(p["target"] for p in plan["path_changes"] if p["source"] == rows[-1]["path"])
    )

    def another_program(done):
        if done == 1:
            target.write_bytes(b"another file")

    after_each_part(monkeypatch, another_program)
    result = service.execute_bulk_review_apply(rows, **confirmed(plan))
    assert result["written"] == 5
    assert [each["path"] for each in result["names_kept"]] == [rows[-1]["path"]]
    assert target.read_bytes() == b"another file" and Path(rows[-1]["path"]).is_file()
    assert all(path.is_file() for path in songs_in(playlist))
    service.undo_bulk_review_apply(result["operation_id"])
    target.unlink()
    assert files(folder) == before


def test_the_way_out_for_a_playlist_that_stayed(tmp_path, monkeypatch):
    service, rows = library(tmp_path, monkeypatch)
    service.update_settings(
        {"playlist_index_enabled": True, "playlist_index_check_mode": "background"}
    )
    folder = Path(rows[0]["path"]).parent
    playlist = folder / "All.m3u8"
    playlist.write_text("\n".join(Path(row["path"]).name for row in rows), encoding="utf-8")
    service.invoke("library.playlists.check.start", {})
    plan = service.preview_bulk_review_apply(rows)

    def another_program(done):
        if done == 1:
            playlist.write_text("#EXTM3U\n" + playlist.read_text(encoding="utf-8"))

    after_each_part(monkeypatch, another_program)
    result = service.execute_bulk_review_apply(rows, **confirmed(plan))
    assert [each["path"] for each in result["playlists_left"]] == [str(playlist)]
    named = [
        (track["path"], track["detail"])
        for row in service.invoke("history.activity", {"limit": 50})["entries"]
        for track in service.invoke("history.activity.detail", {"key": row["key"]})["tracks"]
        if track["path"] == str(playlist)
    ]
    assert len(named) == 1 and "Playlists to catch up" in named[0][1]
    service.invoke("library.playlists.check.start", {})
    listed = service.invoke("library.playlists.catch_up.list", {})
    assert [each["path"] for each in listed["playlists"]] == [str(playlist)]
    offer = service.invoke("library.playlists.catch_up.preview", {})
    service.invoke(
        "library.playlists.catch_up.apply", {"confirmation_id": offer["confirmation_id"]}
    )
    assert all(path.is_file() and path.parent.name == "Albums" for path in songs_in(playlist))


def test_full_auto_keeps_the_names_that_a_playlist_needs(tmp_path, monkeypatch):
    from tests.naming_fixtures import named_library
    from tests.unit.automation.test_v0930_release_folders import researched
    from tests.unit.automation.test_v0950_full_auto_names import _prepare, _songs

    from beatneat.db.full_auto_runs import latest

    with named_library(tmp_path) as named:
        songs = _songs(named, "1999")[:3]
        for song in songs:
            researched(named, song, approve=False, duration=0.7)
        _prepare(named, monkeypatch)
        playlist = songs[0].parent / "All.m3u8"
        playlist.write_text("\n".join(song.name for song in songs), encoding="utf-8")
        before = files(named.root)
        service = named.service
        service.update_settings(
            {"path_update_mode": "standardized", "naming_template": "Albums/{title}.mp3"}
        )
        preview = service.preview_full_auto(songs)
        result = service.execute_full_auto(songs, confirmation_id=preview["confirmation_id"])
        assert result["applied_count"] == 3
        assert all("playlist All names" in item["path_kept"] for item in result["items"])
        assert all(song.is_file() for song in songs)
        assert files(named.root)["Incoming/All.m3u8"] == before["Incoming/All.m3u8"]
        run = latest(service.session_factory)[1]
        answer = service.invoke("review.bulk_undo", {"operation_id": run})
        assert answer["status"] == "undone" and "playlists_left" not in answer
        assert files(named.root) == before


# This is one indivisible Apply + Undo across 40 parts. With branch coverage on
# Windows, setup and the call alone took 180 s; keep all 80 files and path checks.
@pytest.mark.timeout(600)
def test_one_playlist_of_forty_parts(tmp_path, monkeypatch):
    service, rows = library(tmp_path, monkeypatch, 80)
    folder = Path(rows[0]["path"]).parent
    playlist = folder / "All.m3u"
    names = [Path(row["path"]).name for row in rows]
    playlist.write_text("\n".join([*names, *names[::7]]), encoding="utf-8")
    before = files(folder)
    plan = service.preview_bulk_review_apply(rows)
    assert plan["parts"] == 40

    def right(_parts):
        assert all(path.is_file() for path in songs_in(playlist))

    after_each_part(monkeypatch, right)
    result = service.execute_bulk_review_apply(rows, **confirmed(plan))
    assert result["written"] == 80 and "playlists_left" not in result
    assert service.undo_bulk_review_apply(result["operation_id"])["undone_count"] == 80
    assert files(folder) == before


def test_a_song_of_too_many_playlists_is_left_out_and_named(tmp_path, monkeypatch):
    service, rows = library(tmp_path, monkeypatch, 3)
    folder = Path(rows[0]["path"]).parent
    many = Path(rows[1]["path"])
    for number in range(150):
        (folder / f"List {number:03}.m3u8").write_text(many.name, encoding="utf-8")
    plan = service.preview_bulk_review_apply(rows)
    assert plan["planned"] == 2
    (left,) = plan["refused"]
    assert left["path"] == str(many) and "playlist lines" in left["message"]
    result = service.execute_bulk_review_apply(rows, **confirmed(plan))
    assert result["written"] == 2 and many.is_file()


@BOTH
def test_two_parts_copy_the_picture_that_the_album_needs_in_both_places(
    tmp_path, monkeypatch, strategy
):
    service, rows = library(tmp_path, monkeypatch, 6, strategy=strategy, album=True)
    folder = Path(rows[0]["path"]).parent
    picture = folder / "cover.jpg"
    picture.write_bytes(b"\xff\xd8\xff\xe0 picture")
    before = files(folder)
    chosen = rows[1:5]  # two songs of the album stay
    plan = service.preview_bulk_review_apply(chosen)
    assert plan["planned"] == 4, plan["warnings"]
    result = service.execute_bulk_review_apply(chosen, **confirmed(plan))
    assert result["written"] == 4
    assert picture.is_file()
    assert (folder / "Albums" / "cover.jpg").read_bytes() == picture.read_bytes(), plan["warnings"]
    service.undo_bulk_review_apply(result["operation_id"])
    assert files(folder) == before
