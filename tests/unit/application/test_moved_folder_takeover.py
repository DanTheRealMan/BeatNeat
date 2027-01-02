"""0.9.13: a moved music folder is taken over, and the Undo. Made-up songs, temporary folders."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session
from tests.moved_folder_world import SONGS, World, moved_folder_world

from beatneat.application import moved_folder_takeover
from beatneat.application.activity_changes import newest_numbers
from beatneat.application.check_steps import CheckStopped
from beatneat.application.database_copies import copy_uses, database_copies
from beatneat.application.moved_folder_steps import COPYING, LOOKING, RETURNING, TAKING
from beatneat.application.moved_folder_takeover import _in_the_way
from beatneat.automation.run_owners import new_owner
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.duplicate_exclusion_repository import DuplicateExclusionStore, ExcludedCopy
from beatneat.db.inventory_path_history import resolve_inventory_path
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.moved_folder_rows import REPLACED, Occupant, clear_up
from beatneat.db.moved_folders import (
    MoveSong,
    now_text,
    open_comparison,
    save_songs,
    save_state,
    writing,
)
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.scope import ScanRoot


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    """Three songs: one approved, one with two proposals, one that was only scanned."""

    with moved_folder_world(tmp_path) as made:
        for number, name in enumerate(SONGS):
            made.write(name, hertz=440 + 100 * number)
        made.scan()
        made.remember(*SONGS)
        made.research(SONGS[0], approve=True)
        made.research(SONGS[1], titles=("Ebb", "Ebb Tide"))
        for name in SONGS:
            made.facts(name)
        yield made


def _files(folder: Path) -> dict[str, tuple[str, int]]:
    return {
        path.relative_to(folder).as_posix(): (
            hashlib.sha256(path.read_bytes()).hexdigest(),
            path.stat().st_mtime_ns,
        )
        for path in folder.rglob("*")
        if path.is_file()
    }


def _rewritten(world: World, dump: dict[str, list[Any]]) -> dict[str, list[Any]]:
    """What the database should say with every path at the new place."""

    pairs = (
        (str(world.old), str(world.new)),
        (normalize_path(world.old), normalize_path(world.new)),
        (json.dumps(str(world.old))[1:-1], json.dumps(str(world.new))[1:-1]),
        (
            json.dumps(normalize_path(world.old))[1:-1],
            json.dumps(normalize_path(world.new))[1:-1],
        ),
    )
    digests = {
        hashlib.sha256(normalize_path(world.old / name).encode()).digest(): hashlib.sha256(
            normalize_path(world.new / name).encode()
        ).digest()
        for name in SONGS
    }

    def changed(value: Any) -> Any:
        if isinstance(value, bytes):
            return digests.get(value, value)
        if isinstance(value, str):
            for before, after in pairs:
                value = value.replace(before, after)
        return value

    return {
        table: sorted((tuple(changed(value) for value in row) for row in rows), key=repr)
        for table, rows in dump.items()
    }


def _same(found: dict[str, list[Any]], expected: dict[str, list[Any]]) -> None:
    """Names the rows that differ: as they are, and as they should be."""

    said = [
        f"{table} {what} {row}"
        for table, rows in found.items()
        for what, some, others in (
            ("has", rows, expected[table]),
            ("lacks", expected[table], rows),
        )
        for row in some
        if row not in others
    ]
    if said:
        pytest.fail("\n".join(said))
    assert found == expected


def test_the_songs_keep_everything(world: World) -> None:
    before = world.dump()
    files = _files(world.old)
    world.move()
    result = world.take_over()
    assert (result["state"], result["taken"], result["left_out"]) == ("taken", 3, 0)
    # The file comparison's own digest stands for the content, not for the place. A proposal keeps
    # its reasons as they were written, with the file they were about.
    skipped = (
        "identification_candidates",
        "file_comparisons",
        "app_settings",
        "operation_runs",
        "workflow_activity_events",
        "scan_jobs",
    )
    after = world.dump(*skipped)
    _same(after, {k: v for k, v in _rewritten(world, before).items() if k not in skipped})
    settings = _rewritten(world, before)["app_settings"]
    assert world.dump()["app_settings"] == settings, "also what was scanned, and by which rules"
    assert world.dump()["identification_candidates"] == before["identification_candidates"]
    comparison = world.rows(
        "SELECT path_key,sha256,modified_time_ns FROM file_comparisons ORDER BY 1"
    )
    assert {row[0] for row in comparison} == {
        hashlib.sha256(normalize_path(world.new / name).encode()).digest() for name in SONGS
    }
    assert _files(world.new) == files, "no music file was touched"
    # The backup is a whole library database from before.
    backup = Path(result["backup"]["path"])
    assert hashlib.sha256(backup.read_bytes()).hexdigest() == result["backup"]["sha256"]
    with sqlite3.connect(backup) as copy:
        paths = {row[0] for row in copy.execute("SELECT path FROM inventory_records")}
    copy.close()
    assert paths == {str(world.old / name) for name in SONGS}


def test_the_approval_stands_at_the_new_place(world: World) -> None:
    world.move()
    world.take_over()
    path = world.new / SONGS[0]
    decisions = world.rows("SELECT id,path,decision,candidate_id FROM review_decisions ORDER BY 2")
    assert [row[1] for row in decisions] == sorted([str(world.old / SONGS[0]), str(path)])
    assert decisions[0][2:] == decisions[1][2:]
    with world.service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
        assert record is not None
        found = IdentificationReviewRepository(session).get_approved_decision(path, decisions[0][3])
        assert found is not None and Path(found.path) == path
        earlier = resolve_inventory_path(session, world.old / SONGS[0])
        assert earlier is not None and earlier.inventory_record_id == record.id


def test_moved_copy_stays_kept_when_the_pair_changes_order(world: World) -> None:
    # The other folder sorts before Old drive but after New drive.
    staying = world.write("Other.flac", root=world.old.parent.parent / "North")

    def copy(path: Path) -> ExcludedCopy:
        return ExcludedCopy(
            str(path), path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest()
        )

    moving = copy(world.old / SONGS[0])
    other = copy(staying)
    store = DuplicateExclusionStore(world.service.session_factory)
    store.remember(moving, other)
    group, created = store.remember_group([moving, other], {moving.lookup_key})
    assert created
    before = store.snapshot()
    world.move()
    taken = world.take_over()
    entries, count = store.listing(limit=10, offset=0)
    assert count == 2
    saved = next(e.document() for e in entries if e.document()["id"] == group.document()["id"])
    assert saved["kept_paths"] == [str(world.new / SONGS[0])]
    assert world.undo(taken["move_id"])["state"] == "undone"
    assert store.snapshot() == before


def test_inbox_move_keeps_waiting_songs_and_both_folders(world: World) -> None:
    from dataclasses import asdict

    from beatneat.automation.inbox_run import Track, _load, _save
    from beatneat.db.inbox_repository import InboxFolderRepository, InboxRepository
    from beatneat.domain.inbox import ArrivedSong

    inside = world.old / "Incoming"
    outside = world.old.parent / "Other"
    folders = (inside, outside)
    world.service.update_settings({"intake_folders": list(map(str, folders))})
    sessions = world.service.session_factory
    with sessions.begin() as session:
        saved = InboxFolderRepository(session)
        arrivals = InboxRepository(session)
        for folder in folders:
            folder.mkdir()
            path = folder / "Waiting.flac"
            path.write_bytes(b"song")
            saved.save(saved.ensure(folder).id, {"destination": str(world.old)}, {})
            arrivals.add([ArrivedSong(path, folder, 4, path.stat().st_mtime_ns)])
            arrivals.move_on(path, "name", "waits", "not_sure", "run-1")
            track = Track(str(path), "run-1", ["name"], str(path), state="waits")
            track.compare_path = str(world.old / SONGS[0])
            track.question = "Which copy?"
            _save(session, track.key, asdict(track))
        filed = outside / "Filed.flac"
        arrivals.add([ArrivedSong(filed, outside, 4, 123)])
        arrivals.move_on(filed, "file", "filed", "", "run-2", library_path=world.old / SONGS[0])

    def check(root: Path) -> None:
        with sessions() as session:
            for folder in (root / inside.name, outside):
                row = InboxFolderRepository(session).row(folder)
                assert row is not None and row.own["destination"] == str(root)
                (song,), total = InboxRepository(session).page(folder, "waits")
                assert total == 1 and song.path == folder / "Waiting.flac"
                assert (song.reason, song.run_id) == ("not_sure", "run-1")
                key = Track(str(song.path), song.run_id, [], str(song.path)).key
                restored = Track.read(_load(session, key))
                assert restored is not None and restored.path == song.path
                assert restored.question == "Which copy?"
                assert restored.compare_path == str(root / SONGS[0])
            (done,) = InboxRepository(session).of_run("run-2")
            assert done.library_path == root / SONGS[0]

    world.move()
    taken = world.take_over()
    check(world.new)
    assert world.undo(taken["move_id"])["state"] == "undone"
    check(world.old)


def test_undo_gives_everything_back(world: World) -> None:
    before = world.dump()
    world.move()
    taken = world.take_over()
    undone = world.undo(taken["move_id"])
    assert undone["state"] == "undone"
    skipped = ("operation_runs", "workflow_activity_events")
    found, expected = world.dump(*skipped), {k: v for k, v in before.items() if k not in skipped}
    _same(found, expected)
    with pytest.raises(ValueError, match="undone already"):
        world.takeover().preview_undo(taken["move_id"])
    with pytest.raises(ValueError, match="taken over already"):
        world.takeover().preview(taken["move_id"])


def test_songs_that_a_scan_found_gone_get_their_state_back(world: World) -> None:
    before = {name: world.row(world.old / name) for name in SONGS}
    world.move()
    world.empty_old_folder()
    world.scan()
    gone = world.row(world.old / SONGS[0])
    assert (gone["status"], gone["review_state"]) == ("unavailable", "not_ready")
    taken = world.take_over()
    for name in SONGS:
        now, then = world.row(world.new / name), before[name]
        differ = {key for key in now if now[key] != then[key]}
        assert differ <= {
            "path",
            "normalized_path",
            "updated_at",
            "last_seen_at",
            "identified_at",
            "pipeline_updated_at",
        }, {key: (now[key], then[key]) for key in differ}
    world.undo(taken["move_id"])
    assert world.row(world.old / SONGS[0]) == gone


@pytest.mark.parametrize("other_times", [False, True])
def test_the_new_folder_was_scanned_before(world: World, other_times: bool) -> None:
    """The usual case: BeatNeat already sees every song twice, missing here and new there."""

    known = {name: world.row(world.old / name) for name in SONGS}
    world.move()
    if other_times:
        for name in SONGS:
            os.utime(world.new / name, ns=(5_000_000_000, 5_000_000_000))
    world.scan(world.new)
    world.empty_old_folder()
    world.scan()
    twice = world.dump()
    taken = world.take_over()
    assert (taken["taken"], taken["left_out"]) == (3, 0)
    for name in SONGS:
        now = world.row(world.new / name)
        assert (now["id"], now["review_state"]) == (known[name]["id"], known[name]["review_state"])
        assert now["modified_time_ns"] == (world.new / name).stat().st_mtime_ns
    others = world.rows(
        "SELECT status,error_message FROM inventory_records "
        "WHERE normalized_path LIKE '%|retired|%'"
    )
    assert others == [("unavailable", REPLACED)] * 3
    for table in ("track_measurements", "cover_facts", "decode_verifications"):
        # The other record keeps its own facts; what the song had goes along with the new time.
        assert (
            world.rows(
                f"SELECT count(*) FROM {table} AS fact JOIN inventory_records AS song "
                "ON song.modified_time_ns=fact.modified_time_ns AND song.status<>'unavailable'"
            )[0][0]
            >= 3
        ), table
    # A scan finds nothing to do.
    world.scan(world.new)
    assert world.row(world.new / SONGS[0])["review_state"] == "approved"
    # And an Undo gives both records their place back.
    world.undo(taken["move_id"])
    skipped = ("operation_runs", "workflow_activity_events", "scan_jobs", "app_settings")
    found = world.dump(*skipped, "file_comparisons", "scan_roots")
    _same(found, {table: rows for table, rows in twice.items() if table in found})


def test_saved_folders_and_settings_follow(world: World) -> None:
    lanterns, intake = str(world.old / "Lanterns"), str(world.old / "Intake")
    world.service.update_settings(
        {"trusted_tag_folders": [lanterns, "D:\\Other" if os.name == "nt" else "/other"]}
    )
    world.service.update_settings({"intake_folders": [intake]})
    other = world.service._settings().trusted_tag_folders[1]
    world.move()
    move = world.compare()
    preview = world.takeover().preview(move.move_id)
    assert preview["saved_folders"] == [{"before": str(world.old), "after": str(world.new)}]
    assert {row["field"] for row in preview["settings"]} == {
        "trusted_tag_folders",
        "intake_folders",
    }
    taken = world.takeover().take_over(move.move_id, preview["confirmation_id"])
    settings = world.service._settings()
    assert list(settings.trusted_tag_folders) == [str(world.new / "Lanterns"), other]
    assert list(settings.intake_folders) == [str(world.new / "Intake")]
    with world.service.session_factory() as session:
        assert [str(root.path) for root in RootRepository(session).list_roots()] == [str(world.new)]
    # What the person changed since stays at an Undo.
    world.service.update_settings({"intake_folders": []})
    world.undo(taken["move_id"])
    settings = world.service._settings()
    assert list(settings.trusted_tag_folders) == [lanterns, other]
    assert list(settings.intake_folders) == []


def test_a_folder_inside_a_saved_folder(world: World) -> None:
    """Only one folder of the Library moved: the saved folder stays and the new place is added."""

    outside = world.new
    world.new = outside / "Lanterns"
    whole, world.old = world.old, world.old / "Lanterns"
    world.new.parent.mkdir()
    world.move()
    names = [Path(name).name for name in SONGS[:2]]
    taken = world.take_over()
    assert taken["taken"] == 2
    with world.service.session_factory() as session:
        roots = {str(root.path) for root in RootRepository(session).list_roots()}
    assert roots == {str(whole), str(world.new)}
    assert world.row(world.new / names[0])["review_state"] == "approved"
    assert world.row(whole / SONGS[2])["status"] != "unavailable"
    world.undo(taken["move_id"])
    with world.service.session_factory() as session:
        assert [str(root.path) for root in RootRepository(session).list_roots()] == [str(whole)]


def test_songs_that_are_not_the_same_stay_and_are_named(world: World) -> None:
    world.move()
    (world.new / SONGS[1]).write_bytes(b"other")
    (world.new / SONGS[2]).unlink()
    taken = world.take_over()
    assert (taken["taken"], taken["left_out"]) == (1, 2)
    assert {row["path"] for row in taken["left_out_songs"]} == {
        str(world.old / name) for name in SONGS[1:]
    }
    assert world.row(world.old / SONGS[1])["review_state"] == "required"


def test_a_file_that_changed_after_the_preview_is_left_out(world: World) -> None:
    world.move()
    move = world.compare()
    preview = world.takeover().preview(move.move_id)
    os.utime(world.new / SONGS[1], ns=(1, 1))
    taken = world.takeover().take_over(move.move_id, preview["confirmation_id"])
    assert (taken["taken"], taken["left_out"]) == (2, 1)
    assert taken["left_out_songs"] == [
        {"path": str(world.old / SONGS[1]), "reason": "The file changed after the comparison."}
    ]


_STEPS = (
    "occupants",
    "free_places",
    "carry_songs",
    "forget_absence",
    "restate_approvals",
    "clear_up",
    "save_roots",
    "save_settings",
    "rewrite_rows",
    "mark_taken",
    "save_state",
)


class _Killed(BaseException):
    """Stands for the end of the program."""


def _kill(monkeypatch: pytest.MonkeyPatch, step: str, *, after: bool) -> None:
    real = getattr(moved_folder_takeover, step)

    def stopped(*values: Any, **more: Any) -> Any:
        if after:
            real(*values, **more)
        raise _Killed

    monkeypatch.setattr(moved_folder_takeover, step, stopped)


@pytest.mark.parametrize("step", _STEPS)
def test_a_kill_at_each_step_changes_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    world.move()
    world.scan(world.new)
    move = world.compare()
    before = world.dump()
    confirmation = world.takeover().preview(move.move_id)["confirmation_id"]
    with monkeypatch.context() as patched:
        _kill(patched, step, after=True)
        with pytest.raises(_Killed):
            world.takeover().take_over(move.move_id, confirmation)
    _same(world.dump(), before)
    # The same confirmation goes on where it was.
    assert world.takeover().take_over(move.move_id, confirmation)["taken"] == 3
    again = world.takeover().take_over(move.move_id, confirmation)
    assert (again["state"], again["taken"]) == ("taken", 3)


@pytest.mark.parametrize(
    "step",
    [
        "free_places",
        "carry_songs",
        "mark_absent",
        "put_back_occupants",
        "restate_approvals",
        "give_roots_back",
        "save_settings",
        "rewrite_rows",
        "save_state",
    ],
)
def test_a_kill_at_each_step_of_the_undo_changes_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    world.move()
    taken = world.take_over()
    before = world.dump()
    confirmation = world.takeover().preview_undo(taken["move_id"])["confirmation_id"]
    with monkeypatch.context() as patched:
        _kill(patched, step, after=True)
        with pytest.raises(_Killed):
            world.takeover().undo(taken["move_id"], confirmation)
    _same(world.dump(), before)
    assert world.takeover().undo(taken["move_id"], confirmation)["state"] == "undone"


def test_cancel_before_the_change(world: World) -> None:
    world.move()
    move = world.compare()
    before = world.dump()
    takeover = world.takeover()
    confirmation = takeover.preview(move.move_id)["confirmation_id"]
    seen: list[str] = []
    with pytest.raises(CheckStopped):
        takeover.take_over(
            move.move_id,
            confirmation,
            is_cancelled=lambda: COPYING in seen,
            progress=lambda _done, _total, words: seen.append(words),
        )
    _same(world.dump(), before)
    assert not _copies(world), "the copy goes when nothing was taken over"


def test_it_answers_from_the_first_moment(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Before the first of 300,000 songs has its turn, the Library is looked at again. That takes
    seconds, and Cancel works in them too."""

    monkeypatch.setattr(moved_folder_takeover, "_BEATS", 10)
    songs: list[str] = []
    monkeypatch.setattr(moved_folder_takeover, "_as_compared", lambda song: songs.append(song))
    world.move()
    move = world.compare()
    takeover = world.takeover()
    confirmation = takeover.preview(move.move_id)["confirmation_id"]
    told: list[tuple[int, int, str]] = []
    with pytest.raises(CheckStopped):
        takeover.take_over(
            move.move_id,
            confirmation,
            is_cancelled=lambda: True,
            progress=lambda *news: told.append(news),
        )
    assert told[0] == (0, len(SONGS), LOOKING) and not songs

    monkeypatch.setattr(moved_folder_takeover, "_as_compared", lambda _song: True)
    taken = takeover.take_over(move.move_id, confirmation)
    confirmation = takeover.preview_undo(taken["move_id"])["confirmation_id"]
    told.clear()
    with pytest.raises(CheckStopped):
        takeover.undo(
            taken["move_id"],
            confirmation,
            is_cancelled=lambda: True,
            progress=lambda *news: told.append(news),
        )
    assert told[0] == (0, len(SONGS), RETURNING)
    assert world.takeover().undo(taken["move_id"], confirmation)["state"] == "undone"


def test_the_time_said_counts_the_records_at_the_new_place(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """300,000 songs whose new folder was scanned before took 76 s, and 45 s were said."""

    said: list[tuple[str, int]] = []
    work_out = moved_folder_takeover.expected_seconds

    def seen(steps: tuple[str, ...], *, there: int = 0, **rest: Any) -> dict[str, float]:
        said.append((steps[-1], there))
        return work_out(steps, there=there, **rest)

    monkeypatch.setattr(moved_folder_takeover, "expected_seconds", seen)
    world.move()
    world.scan(world.new)
    taken = world.take_over()
    assert set(said) == {(TAKING, len(SONGS))}
    said.clear()
    world.undo(taken["move_id"])
    assert set(said) == {(RETURNING, len(SONGS))}


def test_the_songs_are_looked_through_once_for_the_records_in_their_way() -> None:
    """The new folder was scanned already: a record for each song. Once for each of them, it
    would take hours with 300,000."""

    times: list[int] = []

    class Songs(list[Any]):
        def __iter__(self) -> Iterator[Any]:
            times.append(1)
            return super().__iter__()

    song = MoveSong(1, "a", "a", 1, 1, new_key="b")
    rows = [Occupant(number, key, key, {}) for number, key in enumerate("abcb")]
    assert [row.record for row in _in_the_way(rows, Songs([song]))] == [1, 3]
    assert len(times) == 1


def test_no_large_temporary_file_stays_open(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """With 300,000 songs it had hundreds of megabytes. Closing its connection some time later
    deleted it, and the whole window stood still for half a second."""

    used: list[Any] = []

    def remember(session: Session) -> None:
        used.append(session.connection().connection.dbapi_connection)
        clear_up(session)

    monkeypatch.setattr(moved_folder_takeover, "clear_up", remember)
    world.move()
    taken = world.take_over()
    takeover = world.takeover()
    takeover.undo(taken["move_id"], takeover.preview_undo(taken["move_id"])["confirmation_id"])
    assert len(used) == 2
    for driver in used:
        assert driver.execute("PRAGMA temp.page_count").fetchone()[0] <= 1


def test_another_song_at_the_old_place_stops_a_confirmed_takeover(world: World) -> None:
    world.move()
    move = world.compare()
    takeover = world.takeover()
    preview = takeover.preview(move.move_id, old_folder_is_gone=True)
    world.write("Other.flac")
    with pytest.raises(ValueError, match="old folder still has"):
        takeover.take_over(move.move_id, preview["confirmation_id"], old_folder_is_gone=True)
    assert takeover.preview(move.move_id, old_folder_is_gone=True)["blockers"]


def test_the_old_folder_returns_during_backup(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.move()
    move = world.compare()
    takeover = world.takeover()
    preview = takeover.preview(move.move_id, old_folder_is_gone=True)
    create = takeover._maintenance.create_backup

    def after_copy(*args: Any, **kwargs: Any) -> Any:
        receipt = create(*args, **kwargs)
        world.write("Returned.flac")
        return receipt

    monkeypatch.setattr(takeover._maintenance, "create_backup", after_copy)
    with pytest.raises(ValueError, match="changed after the preview"):
        takeover.take_over(move.move_id, preview["confirmation_id"], old_folder_is_gone=True)
    assert takeover._move(move.move_id).state == "compared"


def test_one_folder_under_two_names(world: World) -> None:
    """A drive letter and its network path: the songs are at both names, and it is one folder."""

    world.new.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        link = ["cmd", "/c", "mklink", "/J", str(world.new), str(world.old)]
        subprocess.run(link, check=True, capture_output=True)
    else:
        world.new.symlink_to(world.old, target_is_directory=True)
    move = world.compare()
    preview = world.takeover().preview(move.move_id)
    assert (preview["old_place"], preview["blockers"]) == ("same_folder", [])
    result = world.takeover().take_over(move.move_id, preview["confirmation_id"])
    assert result["taken"] == len(SONGS)
    assert world.undo(move.move_id)["state"] == "undone"


@pytest.mark.parametrize("looks", [False, True])
def test_a_song_in_a_hidden_folder_counts_as_the_setting_says(world: World, looks: bool) -> None:
    """Preview and takeover ask the same question, or the person can only start over for ever."""

    world.service.update_settings({"scan_hidden_folders": looks})
    world.move()
    world.write(".trash/Extra.flac")
    move = world.compare()
    preview = world.takeover().preview(move.move_id)
    assert bool(preview["blockers"]) == looks
    if not looks:
        result = world.takeover().take_over(move.move_id, preview["confirmation_id"])
        assert result["taken"] == len(SONGS)


def test_the_old_place_is_looked_at_while_others_can_write(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A share that is gone can take 21 seconds to say so. Nobody waits for that."""

    world.move()
    move = world.compare()
    takeover = world.takeover()
    preview = takeover.preview(move.move_id)
    look = moved_folder_takeover.look_at_old_place
    writing_now, looked = [False], []
    changing = takeover._changing

    @contextmanager
    def change(*args: Any) -> Iterator[Session]:
        with changing(*args) as session:
            writing_now[0] = True
            yield session
        writing_now[0] = False

    def seen(*args: Any, **more: Any) -> Any:
        looked.append(writing_now[0])
        return look(*args, **more)

    monkeypatch.setattr(takeover, "_changing", change)
    monkeypatch.setattr(moved_folder_takeover, "look_at_old_place", seen)
    takeover.take_over(move.move_id, preview["confirmation_id"])
    assert looked == [False, False]  # with the preview, and after the copy was made


def test_a_drive_that_does_not_answer_is_asked_once(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the question with a time limit. Windows itself waits much longer."""

    world.move()
    move = world.compare()
    exists = os.path.lexists

    def waits(path: Any) -> bool:
        assert Path(path) != world.old, "Windows was asked without a time limit."
        return exists(path)

    monkeypatch.setattr(os.path, "lexists", waits)
    takeover = world.takeover(answers=lambda place: not world.old.is_relative_to(place))
    preview = takeover.preview(move.move_id, old_folder_is_gone=True)
    assert (preview["old_place"], preview["blockers"]) == ("out_of_reach", [])


def test_one_song_is_enough_to_stop(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The old drive came back with everything: the look after the copy ends at the first song."""

    from beatneat.application import moved_folder_listing

    for number in range(40):
        (world.old / f"Album {number:02}").mkdir()
        (world.old / f"Album {number:02}" / "One.flac").write_bytes(b"song")
    read = moved_folder_listing._read
    asked = []
    monkeypatch.setattr(
        moved_folder_listing, "_read", lambda *args: asked.append(args) or read(*args)
    )
    place = moved_folder_listing.look_at_old_place(
        world.old, world.new, frozenset(), counting=False
    )
    assert place == ("still_there", 0)
    assert len(asked) < 40


def test_an_error_after_commit_keeps_the_copy(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.move()
    move = world.compare()
    takeover = world.takeover()
    preview = takeover.preview(move.move_id)
    changing = takeover._changing

    @contextmanager
    def after_commit(*args: Any) -> Iterator[Session]:
        with changing(*args) as session:
            yield session
        raise OSError("Closing the connection failed.")

    monkeypatch.setattr(takeover, "_changing", after_commit)
    result = takeover.take_over(move.move_id, preview["confirmation_id"])
    assert result["state"] == "taken"
    assert Path(result["backup"]["path"]).is_file()
    assert world.undo(move.move_id)["state"] == "undone"


def test_a_job_whose_program_stopped_hard_does_not_stand_in_the_way(world: World) -> None:
    """After a hard stop the row still says "running" until the background server ends it. Home
    shows the job as stopped, and not at all once it was cancelled."""

    world.move()
    move = world.compare()
    ended = subprocess.Popen([sys.executable, "-c", ""])
    ended.wait()
    gone = f"{socket.gethostname()}:{ended.pid}:0123abcd.p1"
    earlier = f"{socket.gethostname()}:{os.getpid()}:0123abcd.p1"  # had this program's number

    def words(status: str, owner: str | None, pid: int | None, control: str | None = None) -> str:
        with world.service.session_factory.begin() as session:
            session.execute(
                text(
                    "UPDATE operation_runs SET status='interrupted', control=NULL, "
                    "finished_at='2026-01-01T00:00:01Z' WHERE operation='library.intake.run' "
                    "AND finished_at IS NULL"
                )
            )
            session.execute(
                text(
                    "INSERT INTO operation_runs (run_id, operation, status, transport, control, "
                    "owner, owner_process_id, arguments_document, progress_document, "
                    "segments_document, segment, item_count, submitted_at, started_at, updated_at) "
                    "VALUES (:run, 'library.intake.run', :status, 'desktop', :control, :owner, "
                    ":pid, '{}', '{}', '[]', 1, 0, :when, :started, :when)"
                ),
                {
                    "run": uuid4().hex,
                    "status": status,
                    "control": control,
                    "owner": owner,
                    "pid": pid,
                    "when": "2026-01-01T00:00:00Z",
                    "started": None if status == "queued" else "2026-01-01T00:00:00Z",
                },
            )
        return " ".join(world.takeover().preview(move.move_id)["blockers"])

    for status in ("queued", "running"):
        assert words(status, gone, ended.pid) == ""
        assert words(status, gone, ended.pid, "cancel") == ""
        assert words(status, earlier, os.getpid()) == ""
        # At work here, perhaps at work on another computer, or unknown: it waits.
        assert "Other jobs" in words(status, new_owner(), os.getpid())
        assert "Other jobs" in words(status, f"another-computer:{ended.pid}:0123", ended.pid)
        assert "Other jobs" in words(status, None, None)
    # A paused job goes on with its plan, whoever began it.
    assert words("running", gone, ended.pid) == ""
    with world.service.session_factory.begin() as session:
        session.execute(text("UPDATE operation_runs SET status='paused' WHERE status='running'"))
    assert "Other jobs" in " ".join(world.takeover().preview(move.move_id)["blockers"])
    with world.service.session_factory.begin() as session:
        session.execute(
            text(
                "UPDATE operation_runs SET status='cancelled', "
                "finished_at='2026-01-01T00:00:01Z' WHERE status='paused'"
            )
        )
    assert words("running", gone, ended.pid) == "" and world.take_over()["taken"] == len(SONGS)


def test_what_stands_in_the_way(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    shutil.copytree(world.old, world.new)
    move = world.compare()

    def words(**more: Any) -> str:
        preview = world.takeover().preview(move.move_id, **more)
        assert (preview["confirmation_id"] is None) == bool(preview["blockers"])
        return " ".join(preview["blockers"])

    assert "copy, not a move" in words()
    with pytest.raises(ValueError, match="copy, not a move"):
        world.takeover().take_over(move.move_id, "x" * 64)
    shutil.rmtree(world.old)
    assert words() == ""
    # A drive that is only disconnected is never taken for moved.
    monkeypatch.setattr(
        moved_folder_takeover, "look_at_old_place", lambda *_a, **_k: ("out_of_reach", 0)
    )
    assert "only be disconnected" in words()
    assert words(old_folder_is_gone=True) == ""
    monkeypatch.undo()
    with world.service.session_factory.begin() as session:
        session.execute(
            text("UPDATE inventory_records SET size_bytes=size_bytes+1 WHERE path=:path"),
            {"path": str(world.old / SONGS[1])},
        )
    assert "Compare again" in words()
    move = world.compare()
    assert words() == ""
    with world.service.session_factory.begin() as session:
        # Stands for the journal of a change that was cut off.
        session.execute(text("DROP TRIGGER pending_file_insert"))
        session.execute(
            text(
                "INSERT INTO pending_file_recovery (family,operation_id,event_sequence,volume) "
                "VALUES ('file','op',1,'')"
            )
        )
    assert "did not finish" in words()


def test_only_the_confirmed_preview_is_carried_out(world: World) -> None:
    world.move()
    move = world.compare()
    confirmation = world.takeover().preview(move.move_id)["confirmation_id"]
    world.service.update_settings({"trusted_tag_folders": [str(world.old / "Lanterns")]})
    with pytest.raises(ValueError, match="Look at the preview again"):
        world.takeover().take_over(move.move_id, confirmation)
    with pytest.raises(ValueError, match="no comparison with this ID"):
        world.takeover().preview("0" * 32)


def test_undo_waits_for_later_changes(world: World) -> None:
    world.move()
    taken = world.take_over()
    path = world.new / SONGS[1]
    path.write_bytes(path.read_bytes() + b"more")
    world.scan(world.new)
    preview = world.takeover().preview_undo(taken["move_id"])
    assert not preview["can_undo"] and preview["changed_songs"] == [str(path)]
    with pytest.raises(ValueError, match="Undo those changes first"):
        world.takeover().undo(taken["move_id"], "x" * 64)


def test_moved_twice(world: World, tmp_path: Path) -> None:
    world.move()
    first = world.take_over()
    start = world.old
    world.old, world.new = world.new, tmp_path / "Third drive" / "Music"
    world.new.parent.mkdir()
    world.move()
    second = world.take_over()
    assert world.row(world.new / SONGS[0])["review_state"] == "approved"
    assert not world.takeover().preview_undo(first["move_id"])["can_undo"]
    world.undo(second["move_id"])
    world.undo(first["move_id"])
    assert world.row(start / SONGS[0])["review_state"] == "approved"


def test_another_program_took_over_writing(world: World) -> None:
    world.move()
    move = world.compare()
    confirmation = world.takeover().preview(move.move_id)["confirmation_id"]
    before = world.dump()
    with pytest.raises(ValueError, match="Another BeatNeat program"):
        world.takeover(may_write=lambda _session: False).take_over(move.move_id, confirmation)
    _same(world.dump(), before)


def _end_in_a_child(world: World, base: Path, *what: str) -> None:
    """A process of its own does this and ends without a word at the named step."""

    paths = world.service.paths
    world.service.close()
    ended = subprocess.run(
        [sys.executable, "-m", "tests.moved_folder_kill_child", str(base), *what],
        cwd=Path(__file__).parents[3],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=170,
        check=False,
    )
    assert (ended.returncode, "reached" in ended.stdout) == (9, True), ended.stderr[-2500:]
    world.service = AutomationService.open(paths)


def test_a_script_meanwhile_hears_who_writes(
    world: World,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The window is in the middle of its one long transaction, in a process of its own. A command
    that wants to write says at once which program writes. One that reads gets its answer."""

    world.move()
    move = world.compare()
    confirmation = world.takeover().preview(move.move_id)["confirmation_id"]
    paths = world.service.paths
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    world.service.close()
    go_on = tmp_path / "go on"
    base = str(tmp_path / "app")
    asked = ["take_over", move.move_id, confirmation, "carry_songs", str(go_on)]
    window = subprocess.Popen(
        [sys.executable, "-m", "tests.moved_folder_kill_child", base, *asked],
        cwd=Path(__file__).parents[3],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert window.stdout is not None and "reached" in window.stdout.readline()
        added = json.dumps({"path": str(tmp_path)})
        for command, values, answer in (
            ("library.roots.add", added, 2),
            ("library.roots.list", "{}", 0),
        ):
            began = time.monotonic()
            assert main(["automation", "call", command, "--input", values]) == answer
            assert time.monotonic() - began < 10, command
            said = capsys.readouterr()
            if answer:
                assert "Cannot write. desktop app" in said.err and "No change started" in said.err
            else:
                assert str(world.new) not in said.out, "nothing is half taken over"
        go_on.touch()
        assert window.wait(120) == 0
    finally:
        go_on.touch()
        window.wait(120)
        window.stdout.close()
        world.service = AutomationService.open(paths)
    assert world.takeover()._move(move.move_id).state == "taken"
    assert main(["automation", "call", "library.roots.add", "--input", added]) == 0


@pytest.mark.parametrize(
    ("at", "state"), [("carry_songs", "compared"), ("save_state", "compared"), ("after", "taken")]
)
def test_a_program_that_really_ends(world: World, tmp_path: Path, at: str, state: str) -> None:
    """In the middle, just before the commit, and after it."""

    world.move()
    move = world.compare()
    before = world.dump()
    confirmation = world.takeover().preview(move.move_id)["confirmation_id"]
    _end_in_a_child(world, tmp_path / "app", "take_over", move.move_id, confirmation, at)
    found = world.takeover()._move(move.move_id)
    assert found.state == state
    if state == "compared":
        _same(world.dump(), before)
    # The same confirmation finishes it, or says what was done.
    done = world.takeover().take_over(move.move_id, confirmation)
    assert (done["state"], done["taken"]) == ("taken", 3)
    assert _copies(world) == [Path(done["backup"]["path"]).name], "the cut-off try left nothing"
    world.undo(move.move_id)
    _same(world.dump(), before)


@pytest.mark.parametrize(
    ("at", "state"),
    [
        ("carry_songs", "taken"),
        ("give_roots_back", "taken"),
        ("save_state", "taken"),
        ("after", "undone"),
    ],
)
def test_an_undo_whose_program_really_ends(
    world: World, tmp_path: Path, at: str, state: str
) -> None:
    """Its one transaction is all or nothing, so it needs no copy of its own."""

    world.move()
    untouched = world.dump()
    taken = world.take_over()
    before, copies = world.dump(), _copies(world)
    confirmation = world.takeover().preview_undo(taken["move_id"])["confirmation_id"]
    _end_in_a_child(world, tmp_path / "app", "undo", taken["move_id"], confirmation, at)
    assert world.takeover()._move(taken["move_id"]).state == state
    _same(world.dump(), before if state == "taken" else untouched)
    assert world.rows("PRAGMA integrity_check") == [("ok",)]
    assert world.takeover().undo(taken["move_id"], confirmation)["state"] == "undone"
    _same(world.dump(), untouched)
    assert _copies(world) == copies


def _copies(world: World) -> list[str]:
    """What lies beside the library database besides itself."""

    return sorted(
        path.name
        for path in world.service.paths.data_dir.iterdir()
        if "before" in path.name.casefold() or path.name.endswith(".tmp")
    )


def test_one_copy_like_the_others(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """In the folder and with the name of the other database copies, one for each takeover."""

    world.move()
    move = world.compare()
    room = moved_folder_takeover.DatabaseMaintenanceService.check_backup_destination
    preview = world.takeover().preview(move.move_id)
    place = world.service.paths.data_dir / f"inventory-before-move-{move.move_id}.sqlite3"
    copy = preview["backup"]
    assert (copy["path"], copy["made_already"]) == (str(place), False)
    assert 0 < copy["size_bytes"] < copy["free_bytes"] and not place.exists()
    assert 0 < preview["seconds"]["alone"] <= preview["seconds"]["all"]

    def with_free(share: float) -> dict[str, Any]:
        monkeypatch.setattr(
            moved_folder_takeover.DatabaseMaintenanceService,
            "check_backup_destination",
            lambda service, path: replace(
                (found := room(service, path)), available_bytes=int(found.required_bytes * share)
            ),
        )
        return world.takeover().preview(move.move_id)

    assert with_free(1)["confirmation_id"] == preview["confirmation_id"], "it is no new preview"
    refused = with_free(0.9)
    assert refused["confirmation_id"] is None and "GiB are free" in refused["blockers"][0]
    monkeypatch.undo()

    taken = world.takeover().take_over(move.move_id, preview["confirmation_id"])
    assert _copies(world) == [place.name] and taken["backup"]["path"] == str(place)
    made = place.stat()
    again = world.takeover().preview_undo(move.move_id)
    assert again["backup"]["made_already"] and again["backup"]["size_bytes"] == made.st_size
    assert again["seconds"]["all"] == again["seconds"]["alone"]
    assert world.undo(move.move_id)["state"] == "undone"
    assert place.stat() == made and _copies(world) == [place.name]


def test_a_copy_says_that_the_undo_still_uses_it(world: World) -> None:
    world.move()
    taken = world.take_over()
    sessions = world.service.session_factory
    copies = database_copies(world.service.paths.data_dir)
    assert [(copy.purpose, str(copy.path)) for copy in copies] == [
        ("move", taken["backup"]["path"])
    ]

    def use() -> tuple[bool, str | None]:
        found = copy_uses(sessions, copies)[copies[0].path]
        return found.needed, found.undo_folder

    assert use() == (False, str(world.new))
    with sessions.begin() as session:
        session.execute(
            text(
                "INSERT INTO operation_runs (run_id, operation, status, transport, "
                "arguments_document, progress_document, segments_document, segment, item_count, "
                "submitted_at, started_at, updated_at) VALUES ('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', "
                "'library.moved_folder.undo.execute', "
                "'running', 'test', '{}', '{}', '[]', 1, 0, "
                "'2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
            )
        )
    assert use()[0], "the Undo that runs now relies on it"
    with sessions.begin() as session:
        session.execute(
            text(
                "UPDATE operation_runs SET status='interrupted',finished_at='2026-01-01T00:00:01Z'"
            )
        )
    world.undo(taken["move_id"])
    assert use() == (False, None)


def test_the_undo_makes_a_copy_when_the_first_one_is_gone(world: World) -> None:
    world.move()
    taken = world.take_over()
    place = Path(taken["backup"]["path"])
    place.unlink()
    preview = world.takeover().preview_undo(taken["move_id"])
    place = place.with_name(f"inventory-before-move-{taken['move_id']}-undo.sqlite3")
    assert not preview["backup"]["made_already"] and preview["backup"]["path"] == str(place)
    place.write_bytes(b"left by a try that was cut off")
    undone = world.takeover().undo(taken["move_id"], preview["confirmation_id"])
    assert undone["backup"]["size_bytes"] == place.stat().st_size
    with sqlite3.connect(place) as copy:
        paths = {row[0] for row in copy.execute("SELECT path FROM inventory_records")}
    copy.close()
    assert paths == {str(world.new / name) for name in SONGS}, "as it was before the Undo"


def test_another_file_is_never_taken_for_the_copy(world: World) -> None:
    world.move()
    taken = world.take_over()
    place = Path(taken["backup"]["path"])
    place.write_bytes(b"another file")
    preview = world.takeover().preview_undo(taken["move_id"])
    assert not preview["backup"]["made_already"]
    undone = world.takeover().undo(taken["move_id"], preview["confirmation_id"])
    assert undone["backup"]["path"] != str(place)
    assert place.read_bytes() == b"another file"


def test_what_a_try_left_that_was_cut_off_goes(world: World) -> None:
    world.move()
    move = world.compare()
    place = world.service.paths.data_dir / f"inventory-before-move-{move.move_id}.sqlite3"
    place.write_bytes(b"the copy of the first try")
    half = place.with_name(f".{place.name}.{'a' * 32}.tmp")
    half.write_bytes(b"half a copy")
    others = [place.with_name("inventory-before-upgrade-1.sqlite3"), place.with_name(".notes.tmp")]
    for other in others:
        other.write_bytes(b"not mine")
    world.takeover().take_over(
        move.move_id, world.takeover().preview(move.move_id)["confirmation_id"]
    )
    assert _copies(world) == sorted([place.name, *(other.name for other in others)])


_PLACES = (
    ("M:\\Music", "N:\\Songs"),
    ("M:\\Music", r"\\server\share\Music"),
    (r"\\server\share\Music", "M:\\"),
    (r"\\server\share\Music", r"\\nas\media\Müsic"),
)


@pytest.mark.skipif(os.name != "nt", reason="Drive letters and network paths are Windows names.")
@pytest.mark.parametrize(("old", "new"), _PLACES)
def test_drive_letters_and_network_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, old: str, new: str
) -> None:
    """No drive and no server is asked: what the comparison would have found is saved as it is."""

    names = {
        "Lanterns\\01 Tide.flac": "LANTERNS\\01 Tide.flac",
        "Harbour\\Café.flac": "Harbour\\Cafe\u0301.flac",
        "Über uns\\Straße.flac": "Über uns\\Straße.flac",
    }
    monkeypatch.setattr(moved_folder_takeover, "look_at_old_place", lambda *_a, **_k: ("gone", 0))
    # The takeover also checks whether the old root reappeared while it made the backup.
    # Keep that probe on the same synthetic drives as the listing above.
    exists = os.path.lexists
    monkeypatch.setattr(os.path, "lexists", lambda path: False if path == old else exists(path))
    monkeypatch.setattr(moved_folder_takeover, "_as_compared", lambda _song: True)
    with moved_folder_world(tmp_path) as world:
        sessions = world.service.session_factory
        with sessions.begin() as session:
            RootRepository(session).upsert_root(ScanRoot(Path(old)), available=True)
            session.connection().exec_driver_sql(
                "INSERT INTO inventory_records (path,normalized_path,filename,size_bytes,"
                "modified_time_ns,status,discovered_at,artwork_count) "
                "VALUES (?,?,?,10,1,'ok','2026-05-04 12:00:00',0)",
                [
                    (str(Path(old, name)), normalize_path(Path(old, name)), Path(name).name)
                    for name in names
                ],
            )
        world.service.update_settings({"trusted_tag_folders": [str(Path(old, "Lanterns"))]})
        before = world.dump()
        with writing(sessions, lambda _session: True) as session:
            keys = {"old_key": normalize_path(old), "new_key": normalize_path(new)}
            move = open_comparison(session, old_root=old, new_root=new, **keys)
            songs = [
                MoveSong(
                    record,
                    path,
                    key,
                    10,
                    1,
                    str(there := Path(new, names[str(Path(path).relative_to(old))])),
                    normalize_path(there),
                    10,
                    2,
                    outcome="same",
                    proof="bytes",
                )
                for record, path, key in session.execute(
                    text("SELECT id,path,normalized_path FROM inventory_records")
                )
            ]
            save_songs(session, move.id, songs)
            found = {"old_place": "gone", "counts": {"same": 3}}
            save_state(session, move.id, "compared", found, compared_at=now_text())
        takeover = world.takeover(answers=lambda _place: True)
        preview = takeover.preview(move.move_id)
        assert preview["blockers"] == []
        assert preview["saved_folders"] == [{"before": old, "after": new}]
        taken = takeover.take_over(move.move_id, preview["confirmation_id"])
        assert (taken["taken"], taken["left_out"]) == (3, 0)
        assert world.rows("SELECT path,normalized_path,id FROM inventory_records ORDER BY id") == [
            (song.new_path, song.new_key, song.record_id) for song in songs
        ]
        settings = world.service._settings()
        assert [normalize_path(path) for path in settings.trusted_tag_folders] == [
            normalize_path(Path(new, "Lanterns"))
        ]
        with sessions() as session:
            assert [str(root.path) for root in RootRepository(session).list_roots()] == [new]
        undo = takeover.preview_undo(move.move_id)
        assert takeover.undo(move.move_id, undo["confirmation_id"])["state"] == "undone"
        _same(world.dump(), before)


def test_activity_notices_a_takeover_and_its_undo(world: World) -> None:
    """Activity reads the tables of the moves, and watches only the journal written with them."""

    def numbers() -> object:
        with world.service.session_factory() as session:
            return newest_numbers(session)

    world.move()
    start = numbers()
    taken = world.take_over()
    after = numbers()
    assert after != start
    world.undo(taken["move_id"])
    assert numbers() != after
