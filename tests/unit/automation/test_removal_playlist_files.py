from __future__ import annotations

import stat
from pathlib import Path
from shutil import copy2

import pytest

from beatneat.application import volume_reachability
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService


def test_recycle_bin_requires_an_explicit_choice_when_a_playlist_would_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import duplicate_recycle

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-recycle-playlist")
    source = seed.source_path
    original = source.read_bytes()
    playlist = source.with_name("Local.m3u8")
    content = f"#EXTM3U\r\n#EXTINF:61,Track\r\n./{source.name}\r\nOther.mp3\r\n".encode()
    playlist.write_bytes(content)
    service = AutomationService.open(seed.app_paths)
    try:
        service.update_settings({"local_removal_destination": "windows_recycle_bin"})
        preview = service.preview_library_delete([source])
        assert preview["confirmation_id"] is None
        assert preview["playlist_choice_required"] is True
        assert [item["label"] for item in preview["playlist_removal_choices"]] == [
            "Use the recovery folder for this removal",
            "Leave these playlists unchanged",
        ]
        assert preview["affected_playlist_paths"] == [str(playlist)]
        with pytest.raises(ValueError, match="Choose"):
            service.execute_library_delete([source], confirmation_id="unarmed-preview")
        assert playlist.read_bytes() == content
        assert source.read_bytes() == original

        leave = service.preview_library_delete([source], playlist_removal_choice="leave_playlists")
        managed = service.preview_library_delete([source], playlist_removal_choice="use_recovery")
        assert leave["confirmation_id"] != managed["confirmation_id"]
        assert leave["removal_destinations"] == {str(source): "windows_recycle_bin"}
        assert managed["removal_destinations"] == {str(source): "managed_recovery"}
        assert leave["playlist_edits"] == []
        assert managed["playlist_edits"][0]["entries"] == [
            {"line": 3, "before": f"./{source.name}", "after": None}
        ]
        with pytest.raises(ValueError, match="exact preview"):
            service.execute_library_delete(
                [source],
                confirmation_id=managed["confirmation_id"],
                playlist_removal_choice="leave_playlists",
            )

        recycled = tmp_path / "$Recycle.Bin" / "Recycled.mp3"
        recycled.parent.mkdir()
        monkeypatch.setattr(
            duplicate_recycle, "send2trash", lambda path: Path(path).rename(recycled)
        )
        receipt = service.execute_library_delete(
            [source],
            confirmation_id=leave["confirmation_id"],
            playlist_removal_choice="leave_playlists",
        )
        assert receipt["completed_count"] == 1
        assert not source.exists() and recycled.read_bytes() == original
        assert playlist.read_bytes() == content
    finally:
        service.close()


def test_recycle_bin_without_playlist_entries_keeps_its_original_flow(tmp_path: Path) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-recycle-no-playlist")
    service = AutomationService.open(seed.app_paths)
    try:
        seed.source_path.with_name("Other.m3u8").write_bytes(b"Unrelated.mp3\n")
        service.update_settings({"local_removal_destination": "windows_recycle_bin"})
        preview = service.preview_library_delete([seed.source_path])
        assert preview["playlist_choice_required"] is False
        assert preview["confirmation_id"]
        assert preview["removal_destinations"] == {str(seed.source_path): "windows_recycle_bin"}
    finally:
        service.close()


def test_managed_removal_undo_restores_audio_and_playlist_together(tmp_path: Path) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-managed-playlist")
    source = seed.source_path
    original_audio = source.read_bytes()
    playlist = source.with_name("Local.m3u8")
    original_playlist = f"#EXTM3U\r\n./{source.name}\r\nOther.mp3\r\n".encode()
    playlist.write_bytes(original_playlist)
    service = AutomationService.open(seed.app_paths)
    try:
        service.update_settings({"local_removal_destination": "windows_recycle_bin"})
        preview = service.preview_library_delete([source], playlist_removal_choice="use_recovery")
        receipt = service.execute_library_delete(
            [source],
            confirmation_id=preview["confirmation_id"],
            playlist_removal_choice="use_recovery",
        )
        assert receipt["completed_count"] == 1
        assert not source.exists()
        assert playlist.read_bytes() == b"#EXTM3U\r\nOther.mp3\r\n"
        playlist.chmod(stat.S_IREAD)
        try:
            held = service.preview_recovery_restore(run_ids=[receipt["run_id"]])
            assert not held["confirmation_id"]
            assert held["playlists_waiting"][0]["code"] == "playlist_read_only"
            assert not source.exists()
        finally:
            playlist.chmod(stat.S_IREAD | stat.S_IWRITE)
        restore = service.preview_recovery_restore(run_ids=[receipt["run_id"]])
        assert restore["confirmation_id"]
        service.execute_recovery_restore(
            run_ids=[receipt["run_id"]], confirmation_id=restore["confirmation_id"]
        )
        assert source.read_bytes() == original_audio
        assert playlist.read_bytes() == original_playlist
    finally:
        service.close()


def test_managed_removal_requires_consent_to_leave_a_playlist_it_could_not_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import playlist_file_updates

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-remove-playlist-exception")
    source = seed.source_path
    audio = source.read_bytes()
    ready = source.with_name("Ready.m3u8")
    original = f"{source.name}\nOther.mp3\n".encode()
    ready.write_bytes(original)
    blocked = source.with_name("Too large.m3u8")
    original_blocked = b"#" + b" " * 180 + b"\n" + original
    blocked.write_bytes(original_blocked)
    monkeypatch.setattr(playlist_file_updates, "MAX_PLAYLIST_BYTES", 127)
    service = AutomationService.open(seed.app_paths)
    try:
        preview = service.preview_library_delete([source])
        (problem,) = preview["playlist_problems"]
        assert problem["path"] == str(blocked) and "read" in problem["reason"]
        (edit,) = preview["playlist_edits"]
        assert edit["original"]["identity"]["path"] == str(ready)
        with pytest.raises(ValueError, match="Leave these playlists unchanged"):
            service.execute_library_delete([source], confirmation_id=preview["confirmation_id"])
        new_problem = source.with_name("Another oversized list.m3u8")
        new_problem.write_bytes(original_blocked)
        with pytest.raises(ValueError, match="current exact preview"):
            service.execute_library_delete(
                [source],
                confirmation_id=preview["confirmation_id"],
                playlist_exception_confirmation_id=preview["playlist_exception_confirmation_id"],
            )
        new_problem.unlink()
        assert source.read_bytes() == audio
        assert ready.read_bytes() == original and blocked.read_bytes() == original_blocked

        result = service.execute_library_delete(
            [source],
            confirmation_id=preview["confirmation_id"],
            playlist_exception_confirmation_id=preview["playlist_exception_confirmation_id"],
        )
        assert result["completed_count"] == 1
        assert not source.exists()
        assert ready.read_bytes() == b"Other.mp3\n"
        assert blocked.read_bytes() == original_blocked
        service.restore_duplicate(result["completed"][0]["operation_id"])
        assert source.read_bytes() == audio
        assert ready.read_bytes() == original and blocked.read_bytes() == original_blocked
    finally:
        service.close()


@pytest.mark.parametrize("undo", [False, True], ids=["removal", "undo"])
def test_restart_settles_audio_and_playlist_after_an_interrupted_removal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, undo: bool
) -> None:
    from beatneat.application import removal_playlists
    from beatneat.application.transaction_recovery import recover_media_transactions
    from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-interrupted-removal-playlist")
    source = seed.source_path
    audio = source.read_bytes()
    playlist = source.with_name("Local.m3u8")
    original = f"{source.name}\r\nOther.mp3".encode()
    updated = b"Other.mp3"
    playlist.write_bytes(original)
    service = AutomationService.open(seed.app_paths)

    class ProcessStopped(BaseException):
        pass

    def stop(*_args: object) -> None:
        raise ProcessStopped

    try:
        preview = service.preview_library_delete([source])
        if undo:
            completed = service.execute_library_delete(
                [source], confirmation_id=preview["confirmation_id"]
            )
            operation_id = completed["completed"][0]["operation_id"]
        with monkeypatch.context() as scoped:
            scoped.setattr(removal_playlists, "publish_removal_playlists", stop)
            with pytest.raises(ProcessStopped):
                if undo:
                    service.restore_duplicate(operation_id)
                else:
                    service.execute_library_delete(
                        [source], confirmation_id=preview["confirmation_id"]
                    )
        assert source.exists() is undo
        assert playlist.read_bytes() == (updated if undo else original)
        store = DuplicateRecoveryEventStore(service.session_factory)
        (pending,) = store.pending_playlist_changes()
        assert store.playlist_proof(pending.operation_id) is not None
        with monkeypatch.context() as away:  # 0.8.67: a start without the drive judges nothing
            away.setattr(volume_reachability, "volume_answers", lambda *_a, **_kw: False)
            recover_media_transactions(service.session_factory)
        assert store.pending_playlist_changes() == (pending,)
        recover_media_transactions(service.session_factory)
        assert source.exists() is undo
        assert playlist.read_bytes() == (original if undo else updated)
        assert store.load_operation(pending.operation_id)[-1].event_type == "COMPLETED"
        if not undo:
            service.restore_duplicate(pending.operation_id)
        assert source.read_bytes() == audio
        assert playlist.read_bytes() == original
    finally:
        service.close()


@pytest.mark.parametrize("case", ["removal", "removal that did not start", "undo"])
def test_restart_leaves_a_playlist_that_another_program_saved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    """0.9.10: the audio settles without that playlist, which nothing touches again."""

    from beatneat.application import duplicate_recycle, removal_playlists
    from beatneat.application.transaction_recovery import recover_media_transactions
    from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-interrupted-removal-playlist")
    source = seed.source_path
    audio = source.read_bytes()
    playlist = source.with_name("Local.m3u8")
    playlist.write_bytes(f"{source.name}\r\nOther.mp3".encode())
    service = AutomationService.open(seed.app_paths)

    class ProcessStopped(BaseException):
        pass

    def stop(*_args: object, **_options: object) -> None:
        raise ProcessStopped

    try:
        preview = service.preview_library_delete([source])
        if case == "undo":
            completed = service.execute_library_delete(
                [source], confirmation_id=preview["confirmation_id"]
            )
            operation_id = completed["completed"][0]["operation_id"]
        with monkeypatch.context() as scoped:
            if case == "removal that did not start":
                scoped.setattr(duplicate_recycle, "_remove_beside_copy", stop)
            else:
                scoped.setattr(removal_playlists, "publish_removal_playlists", stop)
            with pytest.raises(ProcessStopped):
                if case == "undo":
                    service.restore_duplicate(operation_id)
                else:
                    service.execute_library_delete(
                        [source], confirmation_id=preview["confirmation_id"]
                    )
        store = DuplicateRecoveryEventStore(service.session_factory)
        (pending,) = store.pending_playlist_changes()
        assert store.playlist_proof(pending.operation_id) is not None
        saved = playlist.read_bytes() + b"\r\nAnother.mp3"
        playlist.write_bytes(saved)

        recover_media_transactions(service.session_factory)

        assert playlist.read_bytes() == saved
        assert source.exists() is (case != "removal")
        assert store.pending_playlist_changes() == ()
        last = store.load_operation(pending.operation_id)[-1]
        assert last.event_type == (
            "COMPLETED" if case != "removal that did not start" else "FAILED"
        )
        assert last.payload["details"]["playlists_left"] == [str(playlist)]
        assert str(playlist) in str(last.payload["message"])
        assert list(source.parent.glob("*.part")) == []
        if case == "removal":
            result = service.restore_duplicate(pending.operation_id)
            # The removal never reached the playlist, which names the song all the time.
            assert source.name.encode() in saved and "playlists_left" not in result
        assert source.read_bytes() == audio and playlist.read_bytes() == saved
        # Nothing blocks the next change of that playlist.
        removal = service.preview_library_delete([source])
        service.execute_library_delete([source], confirmation_id=removal["confirmation_id"])
        assert playlist.read_bytes() == b"Other.mp3\r\nAnother.mp3"
    finally:
        service.close()


@pytest.mark.parametrize("writer", ["review", "rename"])
def test_interrupted_removal_keeps_its_playlist_until_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, writer: str
) -> None:
    from beatneat.application import removal_playlists

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-pending-playlist-removal")
    to_rename = seed.source_path
    to_remove = to_rename.with_name("Another track.mp3")
    copy2(to_rename, to_remove)
    source_bytes = to_rename.read_bytes()
    playlist = to_rename.with_name("Local.m3u8")
    original = f"{to_rename.name}\r\n{to_remove.name}\r\n".encode()
    playlist.write_bytes(original)
    service = AutomationService.open(seed.app_paths)

    class PowerLoss(BaseException):
        pass

    def interrupt(*_args: object) -> None:
        raise PowerLoss

    try:
        service.scan(selected_files=[to_remove])
        settings = {"path_update_mode": "standardized", "naming_template": "{artist} - {title}.mp3"}
        service.update_settings(settings)
        service.approve(to_rename, seed.candidate_id)
        removal = service.preview_library_delete([to_remove])
        with monkeypatch.context() as scoped:
            scoped.setattr(removal_playlists, "publish_removal_playlists", interrupt)
            with pytest.raises(PowerLoss):
                service.execute_library_delete(
                    [to_remove], confirmation_id=removal["confirmation_id"]
                )
        assert not to_remove.exists()
        if writer == "review":
            plan = service.preview_review_apply(to_rename, seed.candidate_id, **settings)
            with pytest.raises(RuntimeError, match="needs recovery from an earlier removal"):
                service.execute_review_apply(
                    to_rename,
                    seed.candidate_id,
                    **settings,
                    confirmation_id=plan["confirmation_id"],
                    source_removal_confirmation_id=plan["source_removal_confirmation_id"],
                )
        else:
            plan = service.preview_filename_rename([to_rename])
            with pytest.raises(RuntimeError, match="needs recovery from an earlier removal"):
                service.execute_filename_rename(
                    [to_rename], confirmation_id=plan["confirmation_id"]
                )
        assert to_rename.read_bytes() == source_bytes
        assert playlist.read_bytes() == original
    finally:
        service.close()


def test_stopped_removal_only_updates_completed_tracks_and_group_undo_reverses_exactly(
    tmp_path: Path,
) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-partial-removal-playlist")
    source = seed.source_path
    second = source.with_name("Other selected song.mp3")
    copy2(source, second)
    original_audio = source.read_bytes(), second.read_bytes()
    playlist = source.with_name("Local.m3u8")
    original = f"#EXTM3U\r\n{source.name}\r\n{second.name}\r\nKeep.mp3".encode()
    playlist.write_bytes(original)
    service = AutomationService.open(seed.app_paths)
    try:
        service.scan(selected_files=[second])
        preview = service.preview_library_delete([source, second])
        stopping = iter((False, True))
        first = service.execute_library_delete(
            [source, second],
            confirmation_id=preview["confirmation_id"],
            is_cancelled=lambda: next(stopping),
        )
        assert first["remaining"] == [str(second)]
        assert not source.exists() and second.exists()
        assert playlist.read_bytes() == f"#EXTM3U\r\n{second.name}\r\nKeep.mp3".encode()
        preview = service.preview_library_delete([second])
        last = service.execute_library_delete([second], confirmation_id=preview["confirmation_id"])
        assert not second.exists()
        assert playlist.read_bytes() == b"#EXTM3U\r\nKeep.mp3"
        runs = [first["run_id"], last["run_id"]]
        restore = service.preview_recovery_restore(run_ids=runs)
        result = service.execute_recovery_restore(
            run_ids=runs, confirmation_id=restore["confirmation_id"]
        )
        assert result["restored_count"] == 2
        assert (source.read_bytes(), second.read_bytes()) == original_audio
        assert playlist.read_bytes() == original
    finally:
        service.close()


class PowerCut(BaseException):
    """The program ends here: no handler runs."""


def _cut_power(monkeypatch: pytest.MonkeyPatch, cut: str) -> None:
    """End the program while a removal prepares its playlist copies, before it records them. The
    copies of two playlists are written in turn: next, prior, next, prior."""

    from beatneat.application import playlist_file_transactions as transactions
    from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore

    if cut == "unrecorded":

        def unrecorded(*_args: object, **_keywords: object) -> None:
            raise PowerCut

        monkeypatch.setattr(DuplicateRecoveryEventStore, "prepare_playlists", unrecorded)
        return
    whole = transactions._write_new
    number, _, state = cut.partition(" ")
    written = 0

    def write(path: Path, data: bytes, *, attributes: int = 0) -> object:
        nonlocal written
        if path.suffix != ".part":
            return whole(path, data, attributes=attributes)
        written += 1
        if written == int(number) and state:
            half = data[: len(data) // 2]
            path.write_bytes(half + bytes(len(data) - len(half)) if state == "zeros" else half)
            raise PowerCut
        result = whole(path, data, attributes=attributes)
        if written == int(number):
            raise PowerCut
        return result

    monkeypatch.setattr(transactions, "_write_new", write)


@pytest.mark.parametrize("cut", ["1 short", "1", "2 zeros", "2", "3 short", "4", "unrecorded"])
@pytest.mark.parametrize("undo", [False, True], ids=["removal", "restore"])
def test_a_removal_cut_off_before_it_recorded_its_playlist_copies_is_settled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, undo: bool, cut: str
) -> None:
    from beatneat.application.transaction_recovery import recover_media_transactions
    from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-cut-removal")
    source = seed.source_path
    audio = source.read_bytes()
    lists = [source.with_name("A.m3u8"), source.with_name("B.m3u8")]
    before = {path: f"{source.name}\r\nOther {path.stem}.mp3\r\n".encode() for path in lists}
    after = {path: f"Other {path.stem}.mp3\r\n".encode() for path in lists}
    for path, data in before.items():
        path.write_bytes(data)
    service = AutomationService.open(seed.app_paths)

    def remove() -> str:
        preview = service.preview_library_delete([source])
        done = service.execute_library_delete([source], confirmation_id=preview["confirmation_id"])
        return str(done["completed"][0]["operation_id"])

    try:
        removal = remove() if undo else ""
        with monkeypatch.context() as scoped:
            _cut_power(scoped, cut)
            with pytest.raises(PowerCut):
                service.restore_duplicate(removal) if undo else remove()
        assert list(source.parent.glob("*.part"))
        held = after if undo else before
        assert {path: path.read_bytes() for path in lists} == held
        store = DuplicateRecoveryEventStore(service.session_factory)
        (pending,) = store.pending_playlist_changes()
        assert store.playlist_proof(pending.operation_id) is None

        recover_media_transactions(service.session_factory)
        assert store.pending_playlist_changes() == ()
        assert store.load_operation(pending.operation_id)[-1].event_type == "FAILED"
        assert not list(source.parent.glob("*.part"))
        assert {path: path.read_bytes() for path in lists} == held
        assert source.exists() is not undo

        # Both ways work again.
        if undo:
            service.restore_duplicate(removal)
        else:
            removal = remove()
            assert {path: path.read_bytes() for path in lists} == after
            service.restore_duplicate(removal)
        assert source.read_bytes() == audio
        assert {path: path.read_bytes() for path in lists} == before
    finally:
        service.close()


def test_recovery_of_a_cut_removal_keeps_a_file_that_is_not_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.transaction_recovery import recover_media_transactions
    from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-foreign-stage")
    source = seed.source_path
    playlist = source.with_name("A.m3u8")
    original = f"{source.name}\r\nOther.mp3\r\n".encode()
    playlist.write_bytes(original)
    service = AutomationService.open(seed.app_paths)
    try:
        preview = service.preview_library_delete([source])
        with monkeypatch.context() as scoped:
            _cut_power(scoped, "2")
            with pytest.raises(PowerCut):
                service.execute_library_delete([source], confirmation_id=preview["confirmation_id"])
        copies = sorted(source.parent.glob("*.part"))
        assert len(copies) == 2
        copies[0].write_bytes(b"Somebody else's text\r\n")
        held = {path: path.read_bytes() for path in copies}
        recover_media_transactions(service.session_factory)
        store = DuplicateRecoveryEventStore(service.session_factory)
        assert len(store.pending_playlist_changes()) == 1
        assert {path: path.read_bytes() for path in copies} == held
        assert source.exists() and playlist.read_bytes() == original

        copies[0].unlink()  # the user looked at it
        playlist.write_bytes(original + b"Added later.mp3\r\n")  # nothing had touched the playlist
        recover_media_transactions(service.session_factory)
        assert store.pending_playlist_changes() == ()
        assert not copies[1].exists()
        assert playlist.read_bytes() == original + b"Added later.mp3\r\n"
    finally:
        service.close()
