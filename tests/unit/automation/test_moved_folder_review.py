"""0.9.13: what the second look at a moved music folder found. Made-up songs, temporary folders."""

from __future__ import annotations

import hashlib
import os
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.moved_folder_world import SONGS, World, moved_folder_world, remember, take_over_folder
from tests.unit.application.lossless_conversion_support import FakeCodec, write_wav
from tests.unit.automation.test_v0752_reviewer_artwork import _image
from tests.unit.automation.test_v0863_rolled_back_approvals import _library

from beatneat.application.moved_folder_values import Rewriter
from beatneat.application.mutation_plan import PathIdentity
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.duplicate_exclusion_repository import DuplicateExclusionStore, ExcludedCopy
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.moved_places import earlier_files
from beatneat.db.recognition_repository import RecognitionRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.sound_check_repository import SoundCheckStore
from beatneat.db.undone_applies import awaiting_review_after_undo
from beatneat.db.unsupported_media_repository import UnsupportedMediaRepository


def _held(service: AutomationService, *songs: Path) -> list[bool]:
    """Whether an automatic run leaves each song to the person, as an Undo asked for."""

    with service.session_factory() as session:
        records = [InventoryRepository(session).get_by_path(song) for song in songs]
        assert all(records)
        ids = [record.id for record in records if record is not None]
        held = awaiting_review_after_undo(session, ids)
        return [record in held for record in ids]


@pytest.fixture
def library(tmp_path: Path) -> Iterator[Callable[[int], tuple[AutomationService, list[Path]]]]:
    opened: list[AutomationService] = []

    def make(count: int) -> tuple[AutomationService, list[Path]]:
        service, items = _library(tmp_path, "review", count)
        opened.append(service)
        return service, [Path(item["path"]) for item in items]

    yield make
    for service in opened:
        service.close()


def _move(service: AutomationService, songs: list[Path], old: Path, new: Path) -> dict[str, Any]:
    remember(service, *songs)
    new.parent.mkdir(exist_ok=True)
    old.rename(new)
    return take_over_folder(service, old, new)


def test_an_undone_cover_and_rename_still_wait_for_the_person(
    library: Callable[[int], tuple[AutomationService, list[Path]]], tmp_path: Path
) -> None:
    service, songs = library(3)
    picture = tmp_path / "front.png"
    picture.write_bytes(_image())
    preview = service.preview_cover_only(songs[1], image_path=str(picture))
    cover = service.execute_cover_only(
        songs[1], confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )["receipts"][0]["operation_id"]
    service.undo_artwork(cover)
    service.update_settings({"path_update_mode": "standardized"})
    plan = service.preview_filename_rename([songs[2]])
    renamed = service.execute_filename_rename([songs[2]], confirmation_id=plan["confirmation_id"])
    service.invoke("library.rename.undo", {"operation_id": renamed["operation_id"]})
    before = _held(service, *songs)
    old, new = songs[0].parent, tmp_path / "New drive" / "Songs"
    _move(service, songs, old, new)
    assert before == [False, True, True]
    assert _held(service, *(new / song.relative_to(old) for song in songs)) == before


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    with moved_folder_world(tmp_path) as made:
        for number, name in enumerate(SONGS):
            made.write(name, hertz=440 + 100 * number)
        made.scan()
        made.remember(*SONGS)
        yield made


@pytest.mark.parametrize("matching", [True, False])
def test_saved_answers_follow_only_the_same_bytes(world: World, matching: bool) -> None:
    sessions = world.service.session_factory
    old, new = world.old / SONGS[0], world.new / SONGS[0]
    run = "a" * 32
    digest = hashlib.sha256(old.read_bytes()).hexdigest() if matching else "f" * 64
    with sessions.begin() as session:
        session.execute(text("UPDATE inventory_records SET identification_state='unresolved'"))
        repo = RecognitionRepository(session)
        track = repo.get_track(old)
        assert track is not None
        source = PathIdentity(old, track.size_bytes, track.modified_time_ns, digest)
        assert repo.reserve(
            track,
            source=source,
            clip_sha256="b" * 64,
            cost_microunits=5000,
            cost_cap_microunits=5000,
            quote_source="Synthetic invoice",
            quote_date=None,
            currency="USD",
            terms_version="synthetic",
        )
        repo.record_result(track, state="matched", charged=True, title="Tone", artist="Birds")
        session.execute(
            text(
                "INSERT INTO operation_runs (run_id, operation, status, transport, "
                "arguments_document, progress_document, segments_document, segment, item_count, "
                "submitted_at, started_at, updated_at) VALUES (:run, 'library.sound.check', "
                "'running', 'test', '{}', '{}', '[]', 1, 1, :when, :when, :when)"
            ),
            {"run": run, "when": "2026-01-01T00:00:00+00:00"},
        )
        session.execute(
            text(
                "UPDATE operation_runs SET status='completed',result_document='{}',"
                "finished_at='2026-01-01T00:01:00+00:00' WHERE run_id=:run"
            ),
            {"run": run},
        )
    store = SoundCheckStore(sessions)
    reading = {
        "size_bytes": source.size_bytes,
        "modified_time_ns": source.modified_time_ns,
        "sha256": digest,
    }
    store.save(run, [(normalize_path(old), {"reading": reading})])
    world.move()
    when = source.modified_time_ns + 10_000_000_000
    os.utime(new, ns=(when, when))
    move = world.take_over()
    with sessions() as session:
        repo = RecognitionRepository(session)
        current = repo.get_track(new)
        assert current and repo.already_attempted(current)
        (prior,) = earlier_files(session, [normalize_path(new)])
        assert prior.record == current.track_id
        assert prior.current_time == current.modified_time_ns
        assert prior.path == str(source.path)
        assert prior.modified == source.modified_time_ns
        assert prior.size == current.size_bytes
        assert (prior.digest == digest) == matching
        answer = repo.evidence_for_path(new)
        if answer:
            assert answer["title"] == "Tone"
    key = normalize_path(new)
    assert (answer is not None, store.parts(run, [key], "reading")) == (
        matching,
        {key: {**reading, "modified_time_ns": when}} if matching else {},
    )
    world.undo(move["move_id"])
    with sessions() as session:
        assert RecognitionRepository(session).evidence_for_path(old) is not None
    key = normalize_path(old)
    assert store.parts(run, [key], "reading") == {key: reading}


def test_a_takeover_can_be_repeated_after_its_undo(world: World) -> None:
    """The new folder was scanned before, so its own records step aside, and come back."""

    world.research(SONGS[0], approve=True)
    world.move()
    world.service.invoke("library.scan", {"roots": [str(world.new)]})
    first = world.take_over()
    assert first["state"] == "taken"
    assert world.undo(first["move_id"])["state"] == "undone"
    move = world.compare()
    found = {name: song.outcome for name, song in world.found(move).items()}
    assert found == dict.fromkeys(SONGS, "same")
    assert world.take_over()["state"] == "taken"


def test_the_backup_folder_of_a_library_folder_moves_with_it(world: World, tmp_path: Path) -> None:
    backup = tmp_path / "Backup" / "Music"
    lines = [f"{world.old}={backup}"]
    world.service.update_settings(
        {"backup_compare_mirror_roots": lines, "genre_restore_mirror_roots": lines}
    )
    world.move()
    done = world.take_over()
    now = world.service._settings()
    assert now.backup_compare_mirror_roots == [f"{world.new}={backup}"]
    assert now.genre_restore_mirror_roots == [f"{world.new}={backup}"]
    world.undo(done["move_id"])
    assert world.service._settings().backup_compare_mirror_roots == lines


def test_the_backup_itself_can_become_the_library(world: World) -> None:
    """The library drive is lost and its backup takes its place: that line has no use any more."""

    lines = [f"{world.old}={world.new}"]
    world.service.update_settings({"backup_compare_mirror_roots": lines})
    world.move()
    done = world.take_over()
    assert done["state"] == "taken"
    assert world.service._settings().backup_compare_mirror_roots == lines
    world.undo(done["move_id"])
    assert world.service._settings().backup_compare_mirror_roots == lines


def test_a_path_of_another_computer_is_no_path_of_this_one() -> None:
    drive = Path.cwd().drive or "/"
    rewriter = Rewriter(f"{drive}\\music", f"{drive}\\songs")
    assert rewriter.path("/music/Lanterns/01 Tide.flac") is None


def test_a_pair_kept_apart_at_the_new_place_is_a_choice(world: World) -> None:
    """*Not duplicates* for a song that is at the new place already."""

    world.move()
    world.service.invoke("library.scan", {"roots": [str(world.new)]})
    pair = [world.row(world.new / name) for name in SONGS[:2]]
    DuplicateExclusionStore(world.service.session_factory).remember(
        *(ExcludedCopy(song["path"], song["size_bytes"], "a" * 64, song["id"]) for song in pair)
    )
    found = {name: song.outcome for name, song in world.found(world.compare()).items()}
    assert found == {SONGS[0]: "claimed", SONGS[1]: "claimed", SONGS[2]: "same"}


def test_a_choice_after_the_comparison_stops_the_takeover(world: World) -> None:
    world.move()
    world.service.invoke("library.scan", {"roots": [str(world.new)]})
    move = world.compare()
    preview = world.takeover().preview(move.move_id)
    pair = [world.row(world.new / name) for name in SONGS[:2]]
    DuplicateExclusionStore(world.service.session_factory).remember(
        *(ExcludedCopy(song["path"], song["size_bytes"], "a" * 64, song["id"]) for song in pair)
    )
    with pytest.raises(ValueError, match="ompare"):
        world.takeover().take_over(move.move_id, preview["confirmation_id"])


def test_what_is_only_listed_moves_too_and_comes_back(world: World) -> None:
    """The copy that a new song was compared with, and a file that BeatNeat doesn't read."""

    song = world.row(world.old / SONGS[0])
    other = world.old / "Lanterns" / "03 Slack.ra"
    other.write_bytes(b"made up")
    with world.service.session_factory.begin() as session:
        session.execute(
            text("INSERT INTO intake_entries VALUES (:key,:size,:time,'duplicate',:path)"),
            {
                "key": song["normalized_path"],
                "size": song["size_bytes"],
                "time": song["modified_time_ns"],
                "path": str(world.old / SONGS[1]),
            },
        )
        UnsupportedMediaRepository(session).upsert(
            path=other, size_bytes=7, modified_time_ns=1, content=None, scan_job_id=None
        )

    def listed() -> list[tuple[Any, ...]]:
        return world.rows(
            "SELECT library_path,library_path FROM intake_entries UNION ALL "
            "SELECT path,normalized_path FROM unsupported_media_files WHERE status='present'"
        )

    def at(root: Path) -> list[tuple[Any, ...]]:
        copy, file = str(root / SONGS[1]), root / "Lanterns" / "03 Slack.ra"
        return [(copy, copy), (str(file), normalize_path(file))]

    assert listed() == at(world.old)
    world.move()
    done = world.take_over()
    assert listed() == at(world.new)
    world.undo(done["move_id"])
    assert listed() == at(world.old)


@pytest.fixture
def lossless(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    fake = FakeCodec()
    monkeypatch.setattr(AutomationService, "_lossless_codec", lambda self, executable: fake)
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-lossless")
    service = AutomationService.open(seeded.app_paths)
    yield seeded, service
    service.close()


@pytest.mark.parametrize("folders_stay", [False, True])
def test_the_undo_of_an_older_conversion_puts_nothing_at_the_old_place(
    lossless: Any, tmp_path: Path, folders_stay: bool
) -> None:
    seeded, service = lossless
    old, new = seeded.media_directory, tmp_path / "New drive" / "Songs"
    source = old / "Live Set.wav"
    write_wav(source, info={"INAM": "Opener"})
    preview = service.invoke("library.convert_lossless.preview", {"paths": [str(source)]})
    operation = service.invoke(
        "library.convert_lossless.execute",
        {"paths": [str(source)], "confirmation_id": preview["confirmation_id"]},
    )["items"][0]["operation_id"]
    song = old / "Live Set.flac"
    remember(service, song, seeded.source_path)
    new.parent.mkdir()
    shutil.move(old, new)
    take_over_folder(service, old, new)
    if folders_stay:
        old.mkdir(exist_ok=True)
    with pytest.raises(ValueError, match="Nothing was changed"):
        service.invoke("library.convert_lossless.undo", {"operation_id": operation})
    assert not source.exists()
    assert (new / "Live Set.flac").exists() and not (new / "Live Set.wav").exists()
