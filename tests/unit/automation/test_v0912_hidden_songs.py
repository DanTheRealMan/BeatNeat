"""Synthetic Windows files only. No player or decoder is needed."""

from __future__ import annotations

import json
import os
import stat
from contextlib import closing
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace

import pytest
from fastapi.routing import APIRoute
from tests.unit.automation.test_v08xd_audio_repairs import _service

from beatneat.application import filesystem_safety as safety
from beatneat.application.activity_feed import read_activity
from beatneat.application.repair_candidates import repair_candidates
from beatneat.automation.api import RepairFilesPreviewRequest, create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.repair_files import RepairFiles
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings
from beatneat.ui.repair_files_tool import PLACE, RepairFilesTool
from beatneat.ui.tool_defaults import repair_checks

HIDDEN = stat.FILE_ATTRIBUTE_HIDDEN
SYSTEM = stat.FILE_ATTRIBUTE_SYSTEM
MARK = stat.FILE_ATTRIBUTE_NOT_CONTENT_INDEXED
WINDOWS = pytest.mark.skipif(os.name != "nt", reason="Windows file attributes")
CHECK = ["hidden_songs"]


def _mark(path: Path, extra: int = 0) -> None:
    fd = safety.open_for_change(path, delete=False, share_delete=False, attributes=True)
    try:
        safety.set_folder_art_attributes(fd, HIDDEN | MARK | extra)
    finally:
        os.close(fd)


def _song(tmp_path: Path, name: str = "one.mp3") -> Path:
    song = tmp_path / "Music" / name
    song.parent.mkdir(exist_ok=True, parents=True)
    song.write_bytes(b"synthetic song")
    return song


def test_hidden_is_manual_and_off_by_default():
    assert "hidden_songs" not in repair_checks(UserSettings())
    assert "hidden_songs" in repair_checks(UserSettings(tool_check_hidden_songs=True))
    tool = RepairFilesTool((), 0, service_factory=lambda: None, blocker=lambda _: None)
    assert [opt.default for opt in tool.options] == [True] * 4 + [False]


@WINDOWS
def test_hidden_preview_activity_and_undo(tmp_path):
    song = _song(tmp_path)
    normal = _song(tmp_path, "two.ogg")
    system = _song(tmp_path, "protected.mp3")
    with closing(_service(tmp_path)) as service:
        _mark(song)
        _mark(system, SYSTEM)
        before = song.stat()
        paths = [song, normal, system]
        assert set(repair_candidates(service.session_factory, CHECK, flagged=False)) == set(paths)
        plan = service.preview_repair_files(paths, repairs=CHECK)
        assert [item["status"] for item in plan["items"]] == ["ready", "not_needed", "refused"]
        assert plan["items"][0]["repairs"][0]["changed_on"] is None
        assert song.stat().st_file_attributes == before.st_file_attributes
        done = service.execute_repair_files(
            paths, repairs=CHECK, confirmation_id=plan["confirmation_id"]
        )
        assert done["repaired_count"] == 1, done
        assert system.stat().st_file_attributes & (HIDDEN | SYSTEM) == HIDDEN | SYSTEM
        now = song.stat()
        assert now.st_file_attributes == before.st_file_attributes & ~HIDDEN
        assert (now.st_ino, now.st_birthtime_ns, now.st_mtime_ns, now.st_mode) == (
            before.st_ino,
            before.st_birthtime_ns,
            before.st_mtime_ns,
            before.st_mode,
        )
        assert song.read_bytes() == b"synthetic song"
        # Only a mark changed, so no song is copied and no room is asked for.
        assert not list((tmp_path / "backups").rglob(song.name))
        assert plan["recovery_capacity"] is None
        undo = done["undo"]["arguments"]
        receipt = undo["operation_ids"][0]
        from beatneat.ui.activity_wiring import tool_undo_spec

        row = next(
            row
            for row in read_activity(service.session_factory).entries
            if receipt in row.operation_ids
        )
        assert "hidden" in row.title.lower()
        assert tool_undo_spec(row).rows[0].after == "Hidden"
        assert service.undo_repair_files(**undo)["undone_count"] == 1
        assert song.stat().st_file_attributes == before.st_file_attributes
        assert service.undo_repair_files(**undo)["already_undone_count"] == 1
        assert service.preview_repair_files([song], repairs=CHECK)["items"][0]["repairs"][0][
            "changed_on"
        ]
        with pytest.raises(ValueError):
            service.execute_repair_files(
                paths, repairs=CHECK, confirmation_id=plan["confirmation_id"]
            )


@WINDOWS
def test_same_bytes_at_another_file_are_not_authority(tmp_path):
    song = _song(tmp_path)
    with closing(_service(tmp_path)) as service:
        _mark(song)
        plan = service.preview_repair_files([song], repairs=CHECK)
        before = song.stat()
        other = _song(tmp_path, "other.mp3")
        _mark(other)
        os.utime(other, ns=(before.st_atime_ns, before.st_mtime_ns))
        other.replace(song)
        with pytest.raises(ValueError):
            service.execute_repair_files(
                [song], repairs=CHECK, confirmation_id=plan["confirmation_id"]
            )
        assert song.stat().st_file_attributes & HIDDEN
        plan = service.preview_repair_files([song], repairs=CHECK)
        done = service.execute_repair_files(
            [song], repairs=CHECK, confirmation_id=plan["confirmation_id"]
        )
        undo = done["undo"]["arguments"]
        song.write_bytes(b"something else")
        assert service.undo_repair_files(**undo)["failed_count"] == 1
        assert not song.stat().st_file_attributes & HIDDEN
        song.write_bytes(b"synthetic song")
        assert service.undo_repair_files(**undo)["undone_count"] == 1
        assert song.read_bytes() == b"synthetic song"
        assert song.stat().st_file_attributes & HIDDEN


@WINDOWS
def test_hidden_folder_is_separate_and_no_row_starts_ticked(tmp_path, monkeypatch):
    song = _song(tmp_path)
    other = _song(tmp_path, "album/next.mp3")
    with closing(_service(tmp_path)) as service:
        from beatneat.application import hidden_songs as hidden

        _mark(song)
        _mark(other)
        folders = hidden.folder_marks
        monkeypatch.setattr(
            hidden, "folder_marks", lambda p: HIDDEN if p == other.parent else folders(p)
        )
        tool = RepairFilesTool((), 0, service_factory=lambda: service, blocker=lambda _: None)
        query = {"scope": PLACE, "hidden_songs": True}
        result = tool.audit(service, lambda *_: None, lambda: False, query=query)
        rows = {Path(row.key): row for row in result.rows}
        assert rows[song].selectable and rows[song].needs_choice
        assert not rows[other].selectable and result.counts["hidden_by_name"] == 1
        assert "BeatNeat" in tool.why(rows[song]).text
        assert result.found == 1
        preview = tool.preview(service, [rows[song]], query=query)
        assert preview.count == 1 and "Hidden" in preview.spec.summary
        done = tool.apply(service, preview, lambda *_: None)
        assert not song.stat().st_file_attributes & HIDDEN
        assert tool.undo_spec(done).rows[0].after == "Hidden"
        tool.undo(service, done.undo_operation_id)
        assert song.stat().st_file_attributes & HIDDEN
        assert not service.preview_repair_files([other], repairs=CHECK)["executable"]


@WINDOWS
def test_permission_change_stops_the_repair_but_no_undo(tmp_path, monkeypatch):
    from beatneat.application import hidden_songs as hidden

    song = _song(tmp_path)
    with closing(_service(tmp_path)) as service:
        _mark(song)
        plan = service.preview_repair_files([song], repairs=CHECK)
        facts = plan["items"][0]["repairs"][0]["plan"]
        assert len(facts["permissions"]) == 64
        with monkeypatch.context() as patch:
            patch.setattr(hidden, "_permissions", lambda _: "0" * 64)
            with pytest.raises(ValueError):
                service.execute_repair_files(
                    [song], repairs=CHECK, confirmation_id=plan["confirmation_id"]
                )
        assert song.stat().st_file_attributes & HIDDEN
        done = service.execute_repair_files(
            [song], repairs=CHECK, confirmation_id=plan["confirmation_id"]
        )
        # Access rules that changed after the repair are newer. Undo leaves them alone, too.
        monkeypatch.setattr(hidden, "_permissions", lambda _: "0" * 64)
        assert service.undo_repair_files(**done["undo"]["arguments"])["undone_count"] == 1
        assert song.stat().st_file_attributes & HIDDEN


@WINDOWS
def test_lost_mark_and_transient_journal_failure(tmp_path, monkeypatch):
    from beatneat.automation import hidden_repair
    from beatneat.automation.audio_repair_operations import AudioRepairOperations

    def refused(*_args, **_kwargs):
        raise OSError("Windows could not change the Hidden mark.")

    song = _song(tmp_path)
    with closing(_service(tmp_path)) as service:
        _mark(song)
        with monkeypatch.context() as patch:
            patch.setattr(hidden_repair.hidden_songs, "change", refused)
            plan = service.preview_repair_files([song], repairs=CHECK)
            result = service.execute_repair_files(
                [song], repairs=CHECK, confirmation_id=plan["confirmation_id"]
            )
            assert result["failed_count"] == 1 and not result["undo"]
            assert song.stat().st_file_attributes & HIDDEN

        step = AudioRepairOperations._step
        lost = {"REPAIRED", "UNDONE"}

        def transient(self, entry, event, *args, **kwargs):
            if event in lost:
                lost.remove(event)
                raise OSError("Busy")
            return step(self, entry, event, *args, **kwargs)

        monkeypatch.setattr(AudioRepairOperations, "_step", transient)
        plan = service.preview_repair_files([song], repairs=CHECK)
        result = service.execute_repair_files(
            [song], repairs=CHECK, confirmation_id=plan["confirmation_id"]
        )
        assert result["repaired_count"] == 1
        assert service.undo_repair_files(**result["undo"]["arguments"])["undone_count"] == 1
        assert not lost and song.stat().st_file_attributes & HIDDEN


@WINDOWS
def test_cancel_during_listing_is_not_a_clean_result(tmp_path, monkeypatch):
    from beatneat.application import hidden_songs as hidden

    song = _song(tmp_path)
    with closing(_service(tmp_path)) as service:
        stopped = False

        def stop_in_folder(folder, stop):
            nonlocal stopped
            stopped = True
            return {}

        monkeypatch.setattr(hidden, "listing", stop_in_folder)
        tool = RepairFilesTool((), 0, service_factory=lambda: service, blocker=lambda _: None)
        result = tool.audit(
            service, lambda *_: None, lambda: stopped, query={"scope": PLACE, "hidden_songs": True}
        )
        assert result.cancelled and result.read == 0
        assert "Nothing to repair" not in result.headline
        assert song.exists()


@WINDOWS
def test_only_explicit_checks_cross_the_three_interfaces(tmp_path, monkeypatch, capsys):
    song = _song(tmp_path, "one.ogg")
    operation = "audio.repair_files.preview"
    args = {"paths": [str(song)], "repairs": CHECK}
    with closing(_service(tmp_path)) as service:
        _mark(song)
        assert not service.invoke(operation, {"paths": args["paths"]})["executable"]
        preview = service.invoke(operation, args)
        confirmation = preview["confirmation_id"]
        assert confirmation
        # Use the registered handlers directly. Even an event loop opens a socket on Windows.
        app = create_api_app(service, api_token="fixture-repair-files")
        route = next(
            route
            for route in app.routes
            if isinstance(route, APIRoute) and route.path == "/v1/audio/repair-files/preview"
        )
        request = RepairFilesPreviewRequest.model_validate(args)
        assert route.endpoint(request)["confirmation_id"] == confirmation
        tool = create_mcp_server(service)._tool_manager.get_tool("audio_repair_files_preview")
        assert tool.fn(**args)["confirmation_id"] == confirmation
    monkeypatch.setattr(
        AppPaths, "from_platform", classmethod(lambda cls: AppPaths.from_base(tmp_path / "app"))
    )
    capsys.readouterr()
    assert main(["automation", "call", operation, "--input", json.dumps(args)]) == 0
    assert json.loads(capsys.readouterr().out)["confirmation_id"] == confirmation
    assert song.stat().st_file_attributes & HIDDEN


def test_non_windows_has_one_explanation_and_no_write(tmp_path, monkeypatch):
    from beatneat.application import hidden_songs as hidden

    song = _song(tmp_path)
    with closing(_service(tmp_path)) as service:
        monkeypatch.setattr(hidden, "WINDOWS", False)
        plan = service.preview_repair_files([song], repairs=CHECK)
        assert not plan["executable"] and "Windows" in plan["message"]
        assert not plan["repair_count"]


def test_one_listing_per_folder_even_across_batches_and_cancel(tmp_path, monkeypatch):
    from beatneat.application import hidden_songs as hidden

    paths = [
        tmp_path / str(folder) / f"{number}.mp3" for number in range(1000) for folder in range(20)
    ]
    calls = []

    def listing(folder, stop):
        calls.append(folder)
        return {".song.mp3": HIDDEN, **{f"{number}.mp3": 0 for number in range(1000)}}

    monkeypatch.setattr(hidden, "listing", listing)
    monkeypatch.setattr(hidden, "WINDOWS", True)
    monkeypatch.setattr(hidden, "folder_marks", lambda _: 0)
    scan = hidden.FolderScan(lambda: False)
    start = perf_counter()
    assert all(scan.marks(path) == (0, False) for path in paths)
    print(f"20,000 names in {len(calls)} listings: {perf_counter() - start:.3f}s")
    assert len(calls) == 20
    assert scan.marks(tmp_path / "0" / ".song.mp3")[1]
    assert scan.marks(tmp_path / ".album" / "2.mp3")[1]
    service = SimpleNamespace(
        session_factory=None,
        _audio_repairs=lambda: SimpleNamespace(_backup=lambda: None, _ffmpeg=lambda: None),
    )
    assert not list(RepairFiles(service).check(paths, CHECK, workers=1, is_cancelled=lambda: True))
