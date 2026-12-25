"""0.9.9: where a paused check of the written files goes on, which files it covers, how often it
looks for copies, and what it says about Undo.

A place in a list is good only in that list: after a stop, another folder or a file that came or
went makes the check start over, never read the new list from the old one's place. A folder may be
named by its share. The files of the same size are looked up once per check. A plan and a check
say when a repair can't be undone. Synthetic files only; most lists here exist only in memory.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import insert
from tests.unit.automation import test_v0757_comment_frames as comments
from tests.unit.automation import test_v08xc_content_mismatch_rename as rename_library
from tests.unit.automation.test_v0750_release_identity import _picard_seed, _written_library
from tests.unit.automation.test_v0753_credits_repair import _credited_seed, _current_target
from tests.unit.automation.test_v0753_credits_repair import _written as _written_credits

from beatneat.application import credits_audit
from beatneat.application.credits_audit import (
    AuditedFile,
    JournalWrite,
    WriteJournal,
    credit_files,
    inventory_paths_by_size,
)
from beatneat.application.release_id_audit import FileWrite
from beatneat.audio.synthetic_media import write_matroska
from beatneat.automation import (
    comment_frame_operations,
    content_mismatch_operations,
    credits_operations,
    release_id_operations,
)
from beatneat.automation.credits_operations import place_in, scope_id
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.left_out_files import LeftOut
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.filesystem import path_identity

__all__ = ["_credited_seed", "_picard_seed"]  # autouse fixtures: the seeded files' tags

_SHARE = "\\\\nas\\music\\"


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    opened = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        yield opened
    finally:
        opened.close()


def _write(path: str, size: int = 5) -> JournalWrite:
    return JournalWrite(
        "0" * 32, 1, "metadata", "2026-01-01T00:00:00+00:00", path, path, None, size, "", 5, 1, ""
    )


def _files(folder: str, count: int) -> list[AuditedFile]:
    names = [f"M:/{folder}/{number:02d} Harbor.mp3" for number in range(count)]
    return [
        AuditedFile(number, Path(name), [_write(name, 100 + number)])
        for number, name in enumerate(names)
    ]


def _stop_after(count: int) -> Callable[[], bool]:
    asked = iter(range(10_000))
    return lambda: next(asked) >= count


def test_a_place_is_good_only_in_the_list_it_was_noted_in() -> None:
    files = _files("Ferry Lights", 6)
    known = scope_id(files)
    assert place_in(files, 4, known) == 4
    assert place_in(files, 4, None) == 4  # an interface that names a page of its own
    assert place_in(files, 0, known) == 0
    assert place_in(files[1:], 4, known) == 0  # a file went
    assert place_in([*files, *_files("Tide Pool", 1)], 4, known) == 0  # a file came
    assert place_in(_files("Tide Pool", 6), 4, known) == 0  # another folder


@pytest.mark.parametrize("module", [credits_operations, comment_frame_operations])
def test_a_paused_check_never_goes_on_in_another_folder(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch, module: Any
) -> None:
    folders = {"Ferry Lights": _files("Ferry Lights", 6), "Tide Pool": _files("Tide Pool", 5)}
    monkeypatch.setattr(module, "load_write_journal", lambda *_a, **_k: WriteJournal())
    monkeypatch.setattr(module, "credit_files", lambda *_a, **more: folders[more["folder"].name])
    monkeypatch.setattr(credits_operations, "CHECK_CHUNK", 2)
    check = service.audit_credits if module is credits_operations else service.audit_comment_frames
    seen: list[tuple[int, int | None]] = []

    first = check(folder=Path("M:/Ferry Lights"), whole=True, is_cancelled=_stop_after(2))
    assert first["cancelled"] is True and first["next_offset"] == 4 and first["scope_id"]
    place = {"offset": first["next_offset"], "known_scope": first["scope_id"], "whole": True}

    same = check(
        folder=Path("M:/Ferry Lights"),
        progress=lambda done, total, _said: seen.append((done, total)),
        **place,
    )
    assert (same["offset"], same["scanned"]) == (4, 2) and "scope_id" not in same
    assert seen[-1] == (6, 6)  # counted from the first file of the folder

    other = check(folder=Path("M:/Tide Pool"), **place)
    assert (other["offset"], other["scanned"], other["written_files_total"]) == (0, 5, 5)

    folders["Ferry Lights"].insert(0, folders["Tide Pool"][0])  # a file came
    again = check(folder=Path("M:/Ferry Lights"), **place)
    assert (again["offset"], again["scanned"]) == (0, 7)


def test_a_paused_release_id_check_starts_over_in_another_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _seeded, files = _written_library(tmp_path, monkeypatch, "places")
    monkeypatch.setattr(release_id_operations, "CHECK_CHUNK", 1)
    seen: list[tuple[int, int | None]] = []
    try:
        first = service.audit_release_ids(whole=True, is_cancelled=_stop_after(2))
        assert first["next_offset"] == 2
        place: dict[str, Any] = {
            "offset": 2,
            "known_scope": first["scope_id"],
            "whole": True,
            "is_cancelled": lambda: False,
        }
        same = service.audit_release_ids(
            progress=lambda done, total, _said: seen.append((done, total)), **place
        )
        assert (same["offset"], same["scanned"]) == (2, len(files) - 2)
        assert seen[-1] == (len(files), len(files))
        folder = files["set"].parent
        inside = service.audit_release_ids(folder=folder, whole=True)["written_files_total"]
        other = service.audit_release_ids(folder=folder, **place)
        if inside == len(files):  # every file is in it: the same list, so the place holds
            assert other["offset"] == 2
        else:
            assert other["offset"] == 0 and other["scanned"] == inside
        none = service.audit_release_ids(folder=folder.with_name("Elsewhere"), **place)
        assert none["offset"] == 0 and none["scanned"] == none["written_files_total"] == 0
    finally:
        service.close()


@pytest.mark.parametrize("module", [credits_operations, comment_frame_operations])
def test_the_files_of_the_same_size_are_looked_up_once_per_check(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch, module: Any
) -> None:
    files = _files("Ferry Lights", 9)
    monkeypatch.setattr(module, "load_write_journal", lambda *_a, **_k: WriteJournal())
    monkeypatch.setattr(module, "credit_files", lambda *_a, **_k: files)
    monkeypatch.setattr(credits_operations, "CHECK_CHUNK", 2)
    looked: list[set[int]] = []
    look = inventory_paths_by_size
    monkeypatch.setattr(
        credits_audit,
        "inventory_paths_by_size",
        lambda factory, sizes: looked.append(set(sizes)) or look(factory, sizes),
    )
    check = service.audit_credits if module is credits_operations else service.audit_comment_frames
    assert check(whole=True)["scanned"] == 9
    assert looked == [set(range(100, 109))]
    looked.clear()
    assert check(limit=3, offset=2)["scanned"] == 3
    assert looked == [{102, 103, 104}]  # a page looks only for its own files


def _inventory(service: AutomationService, rows: list[tuple[str, int, str]]) -> None:
    with service.session_factory.begin() as session:
        session.execute(
            insert(InventoryRecordModel.__table__),
            [
                {
                    "path": path,
                    "normalized_path": normalize_path(Path(path)),
                    "filename": Path(path).name,
                    "size_bytes": size,
                    "modified_time_ns": 1,
                    "status": status,
                    "discovered_at": datetime.now(UTC),
                    "artwork_count": 0,
                    "playlist_audio_ready": False,
                }
                for path, size, status in rows
            ],
        )


def test_many_sizes_are_found_in_one_read_and_few_as_before(service: AutomationService) -> None:
    rows = [(f"M:/Music/{number:04d}.mp3", 1_000 + number // 2, "ready") for number in range(1_400)]
    _inventory(service, [*rows, ("M:/Music/gone.mp3", 1_000, "unavailable")])
    factory = service.session_factory
    many = inventory_paths_by_size(factory, [0, *range(1_000, 1_700)])
    assert len(many) == 700
    assert sorted(many[1_000]) == ["M:/Music/0000.mp3", "M:/Music/0001.mp3"]
    few = inventory_paths_by_size(factory, [1_000, 1_001, 9])
    assert few == {size: many[size] for size in (1_000, 1_001)}
    assert inventory_paths_by_size(factory, [0]) == {}


@pytest.mark.skipif(os.name != "nt", reason="Windows drive letters and shares")
def test_a_folder_named_by_its_share_is_the_drives_folder(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = "Q:\\Mara Quill\\Paper Moons\\01 Cinder.mp3"
    _inventory(service, [(path, 5, "ready")])
    roots = ((_SHARE, "Q:\\"),)
    monkeypatch.setattr(path_identity, "mapped_drive_roots", lambda: roots)

    journal = WriteJournal(roots=roots)
    journal.by_target[normalize_path(Path(path))] = [_write(path)]
    index = release_id_operations.load_write_index(service.session_factory)
    index.by_target[normalize_path(Path(path))] = [
        FileWrite(
            "0" * 32, 1, "2026-01-01T00:00:00+00:00", None, None, path, path, None, None, None
        )
    ]
    audit = content_mismatch_operations.ContentMismatchAudit(service)
    for folder in (Path("Q:\\Mara Quill"), Path(_SHARE + "Mara Quill")):
        found = credit_files(service.session_factory, journal, folder=folder)
        assert [str(item.path) for item in found] == [path]
        written = release_id_operations.written_files(service.session_factory, index, folder=folder)
        assert [str(item.path) for item in written] == [path]
        assert audit._files(None, [folder], LeftOut()) == ([path], 0)
    assert not credit_files(service.session_factory, journal, folder=Path(_SHARE + "Mara"))


def test_a_plan_and_a_check_say_whether_the_repair_can_be_undone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    libraries: list[tuple[AutomationService, Path, str]] = []
    credited, seeded, _original = _written_credits(tmp_path, monkeypatch, journal=True, copy=False)
    libraries.append((credited, _current_target(credited, seeded), "credits"))
    commented, _seeded, target = comments._written(tmp_path, monkeypatch)
    libraries.append((commented, target, "comment_frames"))
    try:
        for service, path, name in libraries:
            for strategy, undo in (("database_history", False), ("full_file", True)):
                service.update_settings({"backup_strategy": strategy})
                check = getattr(service, f"audit_{name}")(whole=True)
                assert check["undo"]["available"] is undo, name
                plan = getattr(service, f"preview_{name}_repair")(paths=[path])
                assert plan["files"] and plan["undo"]["available"] is undo, name
    finally:
        for service, _path, _name in libraries:
            service.close()


def test_a_release_id_plan_says_whether_it_can_be_undone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _seeded, files = _written_library(tmp_path, monkeypatch, "undo")
    try:
        for strategy, undo in (("database_history", False), ("full_file", True)):
            service.update_settings({"backup_strategy": strategy})
            assert service.audit_release_ids(whole=True)["undo"]["available"] is undo
            plan = service.preview_release_id_repair(paths=[files["set"]])
            assert plan["files"] and plan["undo"]["available"] is undo
    finally:
        service.close()


def test_a_removal_of_copied_comments_runs_on_the_server_to_its_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    operation = "library.comment_frames.repair.execute"
    service, _seeded, target = comments._written(tmp_path, monkeypatch)
    try:
        plan = service.preview_comment_frames_repair(paths=[target])
        service.operation_runs.background = True
        run_id = service.submit_operation_run(
            operation,
            {"paths": [str(target)], "confirmation_id": plan["confirmation_id"]},
            transport="test",
        )["run_id"]
        done = service.get_operation_run(run_id, wait_seconds=30)
        assert done["status"] == "completed" and done["result"]["file_count"] == 1
        assert comments._frame(target) is None
    finally:
        service.close()


# Files named as another format --------------------------------------------------------------------


@rename_library.needs_ffmpeg
def test_a_name_taken_by_a_file_the_library_does_not_know_is_not_counted_as_a_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "Music" / "Tide Pool"
    rename_library._aac_under_mp3(folder / "04 Coral Static.mp3")
    taken = rename_library._aac_under_mp3(folder / "05 Cinder.mp3")
    service, _playlists, _synced = rename_library._service(tmp_path, monkeypatch)
    taken.with_suffix(".m4a").write_bytes(b"another file, not yet scanned")
    try:
        found = service.content_mismatch_audit()
        assert found["counts"]["mismatched"] == 2 and found["counts"]["to_rename"] == 1
        by_name = {Path(item["path"]).name: item for item in found["items"]}
        assert by_name["05 Cinder.mp3"]["suggested_path_exists"] is True
        plan = service.preview_content_mismatch_rename(
            [Path(item["path"]) for item in found["items"]]
        )
        ready = [item for item in plan["items"] if item["status"] == "ready"]
        assert len(ready) == found["counts"]["to_rename"]
    finally:
        service.close()


def test_a_paused_format_check_starts_over_when_files_came_before_its_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    music = tmp_path / "Music"
    music.mkdir()
    for number in range(2, 6):
        write_matroska(music / f"0{number} Harbor.webm", doc_type="webm")
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    monkeypatch.setattr(content_mismatch_operations, "_CHUNK", 1)
    saved: list[dict[str, Any]] = []
    restarted: list[bool] = []
    stop = threading.Event()
    try:
        service.add_root(music)
        service.scan(roots=[music])
        first = service.content_mismatch_audit(
            is_cancelled=stop.is_set,
            progress=lambda done, _total, _said: stop.set() if done == 2 else None,
            save_checkpoint=saved.append,
        )
        assert first["cancelled"] is True and 0 < saved[-1]["checked"] < 4

        def go_on() -> dict[str, Any]:
            return service.content_mismatch_audit(
                checkpoint=saved[-1], restart_count=lambda: restarted.append(True)
            )

        assert go_on()["counts"]["checked"] == 4 and not restarted
        write_matroska(music / "09 Harbor.webm", doc_type="webm")
        service.scan(roots=[music])
        assert go_on()["counts"]["checked"] == 5 and not restarted  # after its place: read next
        write_matroska(music / "01 Harbor.webm", doc_type="webm")
        service.scan(roots=[music])
        assert go_on()["counts"]["checked"] == 6 and restarted == [True]
    finally:
        service.close()
