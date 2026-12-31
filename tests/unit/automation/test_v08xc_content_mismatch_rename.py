"""Rename files whose content is another format than their extension (0.8.x, part C).

The request: rename the AAC audio files stored under .mp3 names. The genre repair
refused two such files (Conway Twitty "Don't Cry Joni", Don Williams "Love Is On A Roll") as
``not_writable_codec_mismatch``. ``library.content_mismatch.rename`` renames them to ``.m4a`` in
the same folder through the filename-only transaction (backup, journal, path history, Undo), with
the Plex playlist and user-data carry, then scans them again as MP4. Generated samples only
(ffmpeg's AAC encoder in an MP4 container under an .mp3 name).
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from mutagen.mp4 import MP4

from beatneat.application.write_readiness import media_write_refusal
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.repositories import InventoryRepository
from beatneat.filesystem.executables import find_executable

FFMPEG = find_executable("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg is not installed")


def _aac_under_mp3(path: Path, *, seconds: float = 2.0) -> Path:
    """Real AAC audio in an MP4 container, named .mp3, with MP4 tags."""

    assert FFMPEG is not None
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            FFMPEG,
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={seconds}:sample_rate=44100",
            "-c:a",
            "aac",
            "-b:a",
            "64k",
            "-f",
            "mp4",
            str(path),
        ],
        check=True,
        timeout=120,
    )
    tags = MP4(path)
    tags["\xa9nam"] = ["Don't Cry Joni"]
    tags["\xa9ART"] = ["Conway Twitty"]
    tags["\xa9alb"] = ["Silver Anniversary Collection"]
    tags.save()
    return path


class _Scope:
    def __init__(self) -> None:
        self.moves: list[tuple[Path, Path]] = []

    def moved(self, source: Path, target: Path) -> None:
        self.moves.append((source, target))

    def summary(self) -> dict[str, Any]:
        return {"carried": len(self.moves)}


class _Playlists:
    """The Plex playlist carry (and the rename user-data carry riding on its scope), stubbed."""

    def __init__(self) -> None:
        self.scopes: list[tuple[str, list[Path], _Scope]] = []

    @contextmanager
    def scope(self, sources: Any, *, operation_kind: str, **_kwargs: Any) -> Iterator[_Scope]:
        scope = _Scope()
        self.scopes.append((operation_kind, [Path(path) for path in sources], scope))
        yield scope


def _service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **settings: Any
) -> tuple[AutomationService, _Playlists, list[list[Path]]]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    library = tmp_path / "Music"
    (tmp_path / "backups").mkdir()
    service.add_root(library)
    service.scan(roots=[library])
    service.update_settings({"backup_directory": str(tmp_path / "backups"), **settings})
    playlists = _Playlists()
    synced: list[list[Path]] = []
    monkeypatch.setattr(service, "_plex_playlists", lambda: playlists)

    def plex_after(paths: list[Path], **_kwargs: Any) -> dict[str, Any]:
        synced.append(list(paths))
        return {"status": "stubbed"}

    monkeypatch.setattr(service, "_automatic_plex_after_apply", plex_after)
    return service, playlists, synced


def _record(service: AutomationService, path: Path) -> Any:
    with service.session_factory() as session:
        return InventoryRepository(session).get_by_path(path)


@needs_ffmpeg
def test_aac_under_mp3_is_renamed_to_m4a_journaled_rescanned_and_undone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _aac_under_mp3(tmp_path / "Music" / "Conway Twitty" / "27 Don't Cry Joni.mp3")
    target = song.with_suffix(".m4a")
    service, playlists, synced = _service(tmp_path, monkeypatch)
    try:
        record_before = _record(service, song)
        audit = service.invoke("library.content_mismatch.audit", {"paths": [str(song)]})
        preview = service.invoke("library.content_mismatch.rename.preview", {"paths": [str(song)]})
        result = service.invoke(
            "library.content_mismatch.rename.execute",
            {"paths": [str(song)], "confirmation_id": preview["confirmation_id"]},
        )
        moved = (song.exists(), target.exists())
        record_after = _record(service, target)
        old_record = _record(service, song)
        audit_after = service.invoke("library.content_mismatch.audit", {"paths": [str(target)]})
        renamed_refusal = media_write_refusal(target)
        undone = service.invoke(
            "library.content_mismatch.rename.undo", {"operation_id": result["operation_id"]}
        )
        restored = _record(service, song)
    finally:
        service.close()

    assert audit["counts"]["mismatched"] == 1
    assert audit["items"][0]["next_step"]["operation"] == (
        "library.content_mismatch.rename.preview"
    )
    item = preview["items"][0]
    assert (item["status"], item["content"], item["target_path"]) == ("ready", "mp4", str(target))
    assert preview["executable"] is True and preview["media_changed"] is False

    assert result["renamed_count"] == 1
    assert result["changes"] == [{"source": str(song), "target": str(target)}]
    assert result["undo"]["arguments"] == {"operation_id": result["operation_id"]}
    assert result["registration"] == {"scan": "done", "integrity_audit": "done"}
    # The bytes are kept, the record follows the file (same record), the old name is gone.
    assert moved == (False, True)
    assert record_before is not None and record_after is not None
    assert record_after.id == record_before.id
    assert old_record is None or old_record.id != record_before.id
    assert audit_after["counts"]["mismatched"] == 0
    assert renamed_refusal is None  # writable as MP4 now
    # The Plex playlist and user-data carry saw the move; Plex was synchronized.
    kind, sources, scope = playlists.scopes[0]
    assert kind == "library.content_mismatch.rename"
    assert sources == [song]
    assert scope.moves == [(song, target)]
    assert result["playlist_carry"] == {"carried": 1}
    assert synced[0] == [target]

    assert undone["restored_count"] == 1
    assert song.exists() and not target.exists()
    assert restored is not None and restored.id == record_before.id
    assert playlists.scopes[-1][0] == "library.rename.undo"
    assert synced[-1] == [song]


@needs_ffmpeg
def test_a_taken_name_is_never_renamed_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _aac_under_mp3(tmp_path / "Music" / "Don Williams" / "15 Love Is On A Roll.mp3")
    occupant = song.with_suffix(".m4a")
    occupant.write_bytes(b"someone else's file")
    service, _playlists, _synced = _service(tmp_path, monkeypatch)
    try:
        preview = service.preview_content_mismatch_rename([song])
        with pytest.raises(ValueError, match="confirmation"):
            service.execute_content_mismatch_rename([song], confirmation_id="anything")
    finally:
        service.close()
    item = preview["items"][0]
    assert (item["status"], item["reason"]) == ("refused", "target_exists")
    assert preview["confirmation_id"] is None and preview["executable"] is False
    assert song.exists() and occupant.read_bytes() == b"someone else's file"


@needs_ffmpeg
def test_leave_renames_nothing_and_writers_do_not_name_the_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _aac_under_mp3(tmp_path / "Music" / "Act" / "Song.mp3")
    service, _playlists, _synced = _service(tmp_path, monkeypatch, content_mismatch_files="leave")
    try:
        preview = service.preview_content_mismatch_rename([song])
    finally:
        service.close()
    assert preview["items"][0]["reason"] == "content_mismatch_files_leave"
    assert preview["executable"] is False
    named = media_write_refusal(song)
    left = media_write_refusal(song, content_mismatch_files="leave")
    assert named is not None and left is not None
    assert named.reason == left.reason == "not_writable_codec_mismatch"
    assert named.next_step == {
        "operation": "library.content_mismatch.rename.preview",
        "arguments": {"paths": [str(song)]},
    }
    assert "library.content_mismatch.rename" in named.message
    assert named.document(song)["next_step"]["operation"].startswith("library.content_mismatch")
    assert left.next_step is None
    assert "library.content_mismatch.rename" not in left.message


def test_mpeg_layer_ii_is_left_to_its_converter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = tmp_path / "Music" / "Marty Stuart - High On A Mountain Top.mp3"
    song.parent.mkdir(parents=True)
    song.write_bytes(b"\xff\xfd\xa4\x04" + bytes(572) + b"\xff\xfd\xa4\x04" + bytes(572) * 40)
    service, _playlists, _synced = _service(tmp_path, monkeypatch)
    try:
        preview = service.preview_content_mismatch_rename([song])
        audit = service.content_mismatch_audit(paths=[song])
    finally:
        service.close()
    item = preview["items"][0]
    assert (item["status"], item["reason"]) == ("skipped", "mpeg_layer_2")
    assert item["next_step"]["operation"] == "library.mp2_in_mp3.preview"
    # The audit and the rename agree: Layer II goes to the MP2 converter.
    assert audit["items"][0]["next_step"]["operation"] == "library.mp2_in_mp3.preview"
    # 0.8.63: the writer's refusal names the converter too, never the rename tool.
    refusal = media_write_refusal(song)
    assert refusal is not None and refusal.next_step is not None
    assert refusal.next_step["operation"] == "library.mp2_in_mp3.preview"
    assert "library.content_mismatch.rename" not in refusal.message


def test_an_undo_of_another_rename_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = tmp_path / "Music" / "Act" / "Song.mp3"
    song.parent.mkdir(parents=True)
    song.write_bytes(b"\xff\xfb\x90\x64" + bytes(413) + b"\xff\xfb\x90\x64" + bytes(413))
    service, _playlists, _synced = _service(tmp_path, monkeypatch)
    try:
        from beatneat.application.filename_rename import (
            FilenameRenameService,
            extension_change_plan,
        )

        plan = extension_change_plan(
            service.session_factory, song, suffix=".mp2", backup_root=tmp_path / "backups"
        )
        receipt = FilenameRenameService(service.session_factory).execute(
            plan, confirmation_id=plan.plan_id
        )
        with pytest.raises(ValueError, match="Use Undo rename for this earlier rename"):
            service.undo_content_mismatch_rename(receipt.operation_id)
    finally:
        service.close()


@needs_ffmpeg
def test_full_auto_renames_a_track_refused_for_its_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _aac_under_mp3(tmp_path / "Music" / "Act" / "Song.mp3")
    service, _playlists, _synced = _service(tmp_path, monkeypatch)
    try:
        refusal = media_write_refusal(song)
        assert refusal is not None
        refused = {
            song: {
                "outcome": "write_refused",
                "requires_attention": True,
                "message": "refused",
                "write_refusal": refusal.document(song),
            }
        }
        result = service._full_auto_rename_content_mismatches(refused)
    finally:
        service.close()
    assert result is not None and result["renamed_count"] == 1
    outcome = refused[song]
    assert outcome["content_mismatch_rename"]["status"] == "renamed"
    assert outcome["content_mismatch_rename"]["target_path"] == str(song.with_suffix(".m4a"))
    assert "run Full Auto on the renamed file" in outcome["message"]
    assert song.with_suffix(".m4a").exists()


@needs_ffmpeg
def test_a_file_that_left_the_library_is_left_out_and_the_others_go_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.10: one file that was renamed since the check stopped the whole set."""

    song = _aac_under_mp3(tmp_path / "Music" / "27 Don't Cry Joni.mp3")
    service, _playlists, _synced = _service(tmp_path, monkeypatch)
    try:
        gone = song.with_name("Renamed since.mp3")
        paths = {"paths": [str(gone), str(song)]}
        preview = service.invoke("library.content_mismatch.rename.preview", paths)
        assert [item["status"] for item in preview["items"]] == ["refused", "ready"]
        [left] = preview["refused"]
        assert left == {
            "path": str(gone),
            "status": "refused",
            "reason": "not_in_library",
            "message": "The file is no longer in the Library.",
        }
        service.invoke(
            "library.content_mismatch.rename.execute",
            {**paths, "confirmation_id": preview["confirmation_id"]},
        )
        assert song.with_suffix(".m4a").exists() and not song.exists()
        # Nothing but files that left: there is nothing to confirm.
        only = service.invoke("library.content_mismatch.rename.preview", {"paths": [str(gone)]})
        assert only["confirmation_id"] is None and only["executable"] is False
    finally:
        service.close()
