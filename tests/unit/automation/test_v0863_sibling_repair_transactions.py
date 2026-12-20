"""0.8.63: the MPEG Layer II conversion and the RIFF-wrapped MP3 remux share the lossless
repairs' transaction edges (the write-path review's probes, applied to the two siblings).

All paths and media are synthetic temporary fixtures.

* Undo, and a failed promotion's rollback, prove the recovery copy and stage it beside the name
  before the file there moves: a missing or corrupt copy changes nothing.
* The move to recovery is bound to the confirmed bytes: a same-size, same-time replacement that
  arrives after the last outer check is refused, never backed up and removed.
* ``STAGED`` names the recovery copy before the original leaves its name, so Undo finishes an
  entry interrupted after that.
* The new file takes the name never over a file (POSIX rename would replace one), and a POSIX
  folder without hard links is refused before the original moves.
* An Undo that fails from an interrupted ``ORIGINAL_RECOVERED`` conversion reports it instead of
  failing the whole Undo on a journal transition the MP2 journal does not allow.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from tests.unit.audio import riff_fixtures as rf
from tests.unit.automation.test_v0797b_mp2_in_mp3 import _generated_mp2, needs_lame
from tests.unit.automation.test_v0797b_mp2_in_mp3 import _service as _mp2_service
from tests.unit.automation.test_v0801_riff_wrapped_mp3 import REAL_VERIFY, SONG
from tests.unit.automation.test_v0801_riff_wrapped_mp3 import _service as _riff_service

from beatneat.audio import riff_mp3
from beatneat.automation import media_repairs, recovery_transaction
from beatneat.automation import mp2_in_mp3_operations as mp2_ops
from beatneat.automation.riff_wrapped_mp3_operations import RiffWrappedMp3Operations


class _Crash(BaseException):
    """The process stopping between two steps (not an error the operation handles)."""


class _RenameReplaces:
    """``os`` as POSIX has it: ``rename`` replaces a file at the target name."""

    # Recovery now selects its own publication primitive. Never pair POSIX
    # replacement semantics with the host's Windows-only rename guarantee.
    name = "posix"

    def __getattr__(self, name: str) -> Any:
        return getattr(os, name)

    @staticmethod
    def rename(source: Any, target: Any) -> None:
        os.replace(source, target)


class _NoHardLinks:
    """``os`` on a POSIX file system without hard links (where ``rename`` still works)."""

    name = "posix"

    def __getattr__(self, name: str) -> Any:
        return getattr(os, name)

    @staticmethod
    def link(source: Any, target: Any, *, follow_symlinks: bool = True) -> None:
        raise PermissionError(1, "Operation not permitted", str(target))


def _flip_last_byte(path: Path) -> None:
    data = path.read_bytes()
    path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))


def _same_stat_replacement(path: Path) -> bytes:
    """Replace ``path`` with other bytes of the same size and modification time."""

    found = path.stat()
    data = path.read_bytes()
    replacement = data[:-1] + bytes([data[-1] ^ 1])
    path.write_bytes(replacement)
    os.utime(path, ns=(found.st_atime_ns, found.st_mtime_ns))
    return replacement


def _after_event(monkeypatch: pytest.MonkeyPatch, operations: type, event: str, act: Any) -> None:
    """Run ``act()`` right after ``event`` is journaled."""

    original_append = operations._append  # type: ignore[attr-defined]

    def append_then_act(self, entry, kind, run, path, message, details=None):
        original_append(self, entry, kind, run, path, message, details)
        if kind == event:
            act()

    monkeypatch.setattr(operations, "_append", append_then_act)


STEPS = pytest.mark.parametrize("step", ["copy_to_backup", "take_off"])


def _replaced_before(monkeypatch: pytest.MonkeyPatch, step: str, song: Path) -> list[bytes]:
    """Another program replaces the song right before one file step."""

    real, replaced = getattr(media_repairs, step), []

    def replace_first(*args: Any, **kwargs: Any) -> Any:
        replaced.append(_same_stat_replacement(song))
        return real(*args, **kwargs)

    monkeypatch.setattr(media_repairs, step, replace_first)
    return replaced


def _crash_after_vacating(patch: pytest.MonkeyPatch, song: Path) -> None:
    take_off = media_repairs.take_off

    def stopping(swap: Any) -> None:
        take_off(swap)
        assert not song.exists()
        raise _Crash

    patch.setattr(media_repairs, "take_off", stopping)


# ---- the MPEG Layer II conversion ---------------------------------------------------------------


def _mp2_song(tmp_path: Path) -> Path:
    return _generated_mp2(tmp_path / "Music" / "Marty Stuart - High On A Mountain Top.mp3")


def _convert(service: Any, song: Path) -> dict[str, Any]:
    preview = service.invoke("library.mp2_in_mp3.preview", {"paths": [str(song)]})
    assert preview["items"][0]["action"] == "convert"
    result = service.invoke(
        "library.mp2_in_mp3.execute",
        {"paths": [str(song)], "confirmation_id": preview["confirmation_id"]},
    )
    (outcome,) = result["results"]
    return outcome


def _mp2_undo(service: Any, conversion_id: str) -> dict[str, Any]:
    undone = service.invoke("library.mp2_in_mp3.undo", {"conversion_ids": [conversion_id]})
    (result,) = undone["results"]
    return result


@needs_lame
@pytest.mark.parametrize("damage", ["corrupt", "missing"])
def test_mp2_undo_never_displaces_the_mp3_when_the_original_copy_is_bad(
    tmp_path: Path, damage: str
) -> None:
    song = _mp2_song(tmp_path)
    service = _mp2_service(tmp_path, [song])
    try:
        outcome = _convert(service, song)
        assert outcome["state"] == "CONVERTED"
        converted = song.read_bytes()
        recovery = Path(outcome["recovery_path"])
        if damage == "corrupt":
            _flip_last_byte(recovery)
        else:
            recovery.unlink()
        result = _mp2_undo(service, outcome["conversion_id"])
    finally:
        service.close()

    assert result["state"] != "UNDONE"
    assert song.read_bytes() == converted
    assert sorted(path.name for path in song.parent.iterdir()) == [song.name]


@needs_lame
@STEPS
def test_mp2_move_refuses_a_replacement_after_the_last_outer_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    song = _mp2_song(tmp_path)
    replaced = _replaced_before(monkeypatch, step, song)

    service = _mp2_service(tmp_path, [song])
    try:
        outcome = _convert(service, song)
    finally:
        service.close()

    assert replaced
    assert outcome["state"] == "FAILED"
    assert song.read_bytes() == replaced[0]
    assert [path.name for path in song.parent.iterdir()] == [song.name]


@needs_lame
def test_mp2_conversion_interrupted_after_vacating_is_undone_from_its_bound_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _mp2_song(tmp_path)
    original = song.read_bytes()
    service = _mp2_service(tmp_path, [song])
    try:
        with monkeypatch.context() as patch, pytest.raises(_Crash):
            _crash_after_vacating(patch, song)
            _convert(service, song)
        (entry,) = service.invoke("library.mp2_in_mp3.journal", {})["entries"]
        assert entry["state"] == "STAGED"
        result = _mp2_undo(service, entry["id"])
    finally:
        service.close()

    assert result["state"] == "UNDONE", result
    assert song.read_bytes() == original
    assert sorted(path.name for path in song.parent.iterdir()) == [song.name]


@needs_lame
def test_mp2_promotion_never_relies_on_rename_refusing_an_occupied_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The POSIX case on every platform: ``rename`` in this module replaces, as POSIX's does."""

    song = _mp2_song(tmp_path)
    late = b"synthetic file delivered while the library name was vacant"
    service = _mp2_service(tmp_path, [song])
    try:
        monkeypatch.setattr(recovery_transaction, "os", _RenameReplaces())
        _after_event(
            monkeypatch,
            mp2_ops.Mp2InMp3Operations,
            "ORIGINAL_RECOVERED",
            lambda: song.write_bytes(late),
        )
        outcome = _convert(service, song)
    finally:
        service.close()

    assert outcome["state"] == "ORIGINAL_RECOVERED" and outcome["restored"] is False
    assert song.read_bytes() == late
    assert Path(outcome["recovery_path"]).is_file()  # the original stays in recovery


@needs_lame
@pytest.mark.skipif(os.name == "nt", reason="POSIX rename replaces an occupied target")
def test_mp2_promotion_never_overwrites_a_late_arrival(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _mp2_song(tmp_path)
    late = b"synthetic file delivered while the library name was vacant"
    service = _mp2_service(tmp_path, [song])
    try:
        _after_event(
            monkeypatch,
            mp2_ops.Mp2InMp3Operations,
            "ORIGINAL_RECOVERED",
            lambda: song.write_bytes(late),
        )
        outcome = _convert(service, song)
    finally:
        service.close()

    assert outcome["state"] == "ORIGINAL_RECOVERED"
    assert song.read_bytes() == late


@needs_lame
def test_mp2_folder_without_hard_links_is_refused_before_the_original_moves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _mp2_song(tmp_path)
    original = song.read_bytes()
    service = _mp2_service(tmp_path, [song])
    try:
        monkeypatch.setattr(recovery_transaction, "os", _NoHardLinks())
        outcome = _convert(service, song)
    finally:
        service.close()

    assert outcome["state"] == "FAILED"
    assert "nothing was changed" in outcome["error"]
    assert song.read_bytes() == original
    assert sorted(path.name for path in song.parent.iterdir()) == [song.name]
    assert not any(path.is_file() for path in (tmp_path / "backups").rglob("*"))


@needs_lame
@pytest.mark.parametrize("copy", ["intact", "corrupt"])
def test_mp2_undo_of_an_interrupted_conversion_without_its_hidden_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, copy: str
) -> None:
    """0.9.1: the hidden original beside the song is gone, so only the copy in the backup folder is
    left. An intact one puts the original back; a corrupt one never takes the name."""

    song = _mp2_song(tmp_path)
    original = song.read_bytes()
    service = _mp2_service(tmp_path, [song])

    def crash() -> None:
        raise _Crash

    try:
        with monkeypatch.context() as patch, pytest.raises(_Crash):
            _after_event(patch, mp2_ops.Mp2InMp3Operations, "ORIGINAL_RECOVERED", crash)
            _convert(service, song)
        (entry,) = service.invoke("library.mp2_in_mp3.journal", {})["entries"]
        assert entry["state"] == "ORIGINAL_RECOVERED"
        if copy == "corrupt":
            _flip_last_byte(Path(entry["outcome"]["recovery_path"]))
        (hidden,) = song.parent.glob(".*.original.mp3")
        hidden.unlink()
        result = _mp2_undo(service, entry["id"])
        if copy == "intact":
            assert result["state"] == "UNDONE" and song.read_bytes() == original
            assert [path.name for path in song.parent.iterdir()] == [song.name]
            return
        assert result["state"] == "ORIGINAL_RECOVERED"
        assert "does not hold the original's bytes" in result["error"]
        assert not song.exists()  # no corrupt copy took the name
    finally:
        service.close()


# ---- the RIFF-wrapped MP3 remux ------------------------------------------------------------------


def _verified(_ffmpeg: Any, layout: Any, result: Any) -> dict[str, Any]:
    report = REAL_VERIFY(None, layout, result)
    report["checks"]["decodes_cleanly"] = True
    report["checks"]["decoded_duration_within_tolerance"] = True
    report["verified"] = all(report["checks"].values())
    return report


@pytest.fixture
def riff_song(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(RiffWrappedMp3Operations, "_ffmpeg", lambda _self: "ffmpeg")
    monkeypatch.setattr(riff_mp3, "verify_remux", _verified)
    return rf.write_riff_mp3(
        tmp_path / "Music" / SONG, rf.synthetic_frames(60), leading_tag=True, id3v1=True
    )


def _remux(riff: RiffWrappedMp3Operations, song: Path) -> dict[str, Any]:
    preview = riff.preview([song])
    result = riff.execute([song], confirmation_id=str(preview["confirmation_id"]))
    (outcome,) = result["results"]
    return outcome


@pytest.mark.parametrize("damage", ["corrupt", "missing"])
def test_riff_undo_never_displaces_the_mp3_when_the_original_copy_is_bad(
    tmp_path: Path, riff_song: Path, damage: str
) -> None:
    service = _riff_service(tmp_path, [riff_song])
    riff = RiffWrappedMp3Operations(service)
    try:
        outcome = _remux(riff, riff_song)
        assert outcome["state"] == "REPAIRED"
        remuxed = riff_song.read_bytes()
        recovery = Path(outcome["recovery_path"])
        if damage == "corrupt":
            _flip_last_byte(recovery)
        else:
            recovery.unlink()
        (result,) = riff.undo(repair_ids=[outcome["repair_id"]])["results"]
    finally:
        service.close()

    assert result["state"] != "UNDONE"
    assert riff_song.read_bytes() == remuxed
    assert sorted(path.name for path in riff_song.parent.iterdir()) == [SONG]


def test_riff_rollback_never_leaves_a_corrupt_recovery_copy_at_the_name(
    tmp_path: Path, riff_song: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _riff_service(tmp_path, [riff_song])
    riff = RiffWrappedMp3Operations(service)

    def corrupt_then_refuse(_swap: Any) -> None:
        (copy,) = (path for path in (tmp_path / "backups").rglob(SONG) if path.is_file())
        _flip_last_byte(copy)
        raise OSError("the share refused the rename")

    original = riff_song.read_bytes()
    try:
        monkeypatch.setattr(media_repairs, "put_in_place", corrupt_then_refuse)
        outcome = _remux(riff, riff_song)
    finally:
        service.close()

    # 0.9.1: the original never left the folder, so it goes back without the copy.
    assert outcome["state"] == "FAILED" and outcome["restored"] is True
    assert riff_song.read_bytes() == original


@STEPS
def test_riff_move_refuses_a_replacement_after_the_last_outer_check(
    tmp_path: Path, riff_song: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    replaced = _replaced_before(monkeypatch, step, riff_song)

    service = _riff_service(tmp_path, [riff_song])
    riff = RiffWrappedMp3Operations(service)
    try:
        outcome = _remux(riff, riff_song)
    finally:
        service.close()

    assert replaced
    assert outcome["state"] == "FAILED"
    assert riff_song.read_bytes() == replaced[0]
    assert [path.name for path in riff_song.parent.iterdir()] == [riff_song.name]


def test_riff_remux_interrupted_after_vacating_is_undone_from_its_bound_copy(
    tmp_path: Path, riff_song: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = riff_song.read_bytes()
    service = _riff_service(tmp_path, [riff_song])
    riff = RiffWrappedMp3Operations(service)
    try:
        with monkeypatch.context() as patch, pytest.raises(_Crash):
            _crash_after_vacating(patch, riff_song)
            _remux(riff, riff_song)
        (entry,) = riff.journal()["entries"]
        assert entry["state"] == "STAGED"
        (result,) = riff.undo(repair_ids=[entry["id"]])["results"]
    finally:
        service.close()

    assert result["state"] == "UNDONE", result
    assert riff_song.read_bytes() == original
    assert sorted(path.name for path in riff_song.parent.iterdir()) == [SONG]


def test_riff_folder_without_hard_links_is_refused_before_the_original_moves(
    tmp_path: Path, riff_song: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = riff_song.read_bytes()
    service = _riff_service(tmp_path, [riff_song])
    riff = RiffWrappedMp3Operations(service)
    try:
        monkeypatch.setattr(recovery_transaction, "os", _NoHardLinks())
        outcome = _remux(riff, riff_song)
    finally:
        service.close()

    assert outcome["state"] == "FAILED"
    assert "nothing was changed" in outcome["error"]
    assert riff_song.read_bytes() == original
    assert sorted(path.name for path in riff_song.parent.iterdir()) == [SONG]
    assert not any(path.is_file() for path in (tmp_path / "backups").rglob("*"))


# ---- Undo without a backup folder --------------------------------------------------------------


@needs_lame
def test_mp2_undo_without_a_backup_folder_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.63: as the lossless repairs' Undo, never with the current folder as the recovery
    folder (an unset backup folder read as ``Path("")``)."""

    song = _mp2_song(tmp_path)
    service = _mp2_service(tmp_path, [song])
    elsewhere = tmp_path / "working-folder"
    elsewhere.mkdir()
    try:
        outcome = _convert(service, song)
        assert outcome["state"] == "CONVERTED"
        converted = song.read_bytes()
        service.update_settings({"backup_directory": None})
        monkeypatch.chdir(elsewhere)
        with pytest.raises(ValueError, match="Choose a backup folder in Settings first"):
            service.invoke(
                "library.mp2_in_mp3.undo", {"conversion_ids": [outcome["conversion_id"]]}
            )
    finally:
        service.close()

    assert song.read_bytes() == converted
    assert list(elsewhere.iterdir()) == []


def test_riff_undo_without_a_backup_folder_is_refused(
    tmp_path: Path, riff_song: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _riff_service(tmp_path, [riff_song])
    riff = RiffWrappedMp3Operations(service)
    elsewhere = tmp_path / "working-folder"
    elsewhere.mkdir()
    try:
        outcome = _remux(riff, riff_song)
        assert outcome["state"] == "REPAIRED"
        remuxed = riff_song.read_bytes()
        service.update_settings({"backup_directory": None})
        monkeypatch.chdir(elsewhere)
        with pytest.raises(ValueError, match="Choose a backup folder in Settings first"):
            riff.undo(repair_ids=[outcome["repair_id"]])
    finally:
        service.close()

    assert riff_song.read_bytes() == remuxed
    assert list(elsewhere.iterdir()) == []
