from __future__ import annotations

import locale
from codecs import BOM_UTF8
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService


def test_rename_requires_permission_to_leave_a_blocked_playlist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.filename_rename import FilenameRenameError

    monkeypatch.setattr(locale, "getencoding", lambda: "cp1252")
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-rename-playlist-exception")
    source = seed.source_path
    audio = source.read_bytes()
    playlist = source.with_name("Legacy.m3u")
    original = b"# Caf\xe9\n" + f"{source.name}\n".encode()
    playlist.write_bytes(original)
    service = AutomationService.open(seed.app_paths)
    try:
        service.update_settings(
            {"path_update_mode": "standardized", "naming_template": "\u97f3\u697d - {title}.mp3"}
        )
        preview = service.preview_filename_rename([source])
        (problem,) = preview["playlist_problems"]
        assert problem["path"] == str(playlist)
        assert "encoding" in problem["reason"]
        assert not preview["playlist_edits"]
        confirmation = preview["confirmation_id"]
        with pytest.raises(FilenameRenameError, match="Leave these playlists unchanged"):
            service.execute_filename_rename([source], confirmation_id=confirmation)
        assert source.read_bytes() == audio
        assert playlist.read_bytes() == original

        receipt = service.execute_filename_rename(
            [source],
            confirmation_id=confirmation,
            playlist_exception_confirmation_id=preview["playlist_exception_confirmation_id"],
        )
        target = Path(receipt["changes"][0]["target"])
        assert target.read_bytes() == audio
        assert not source.exists()
        assert playlist.read_bytes() == original
        service.undo_filename_rename(receipt["operation_id"])
        assert source.read_bytes() == audio and not target.exists()
    finally:
        service.close()


@pytest.mark.parametrize(
    "interrupt", [None, "server", "desktop"], ids=["apply-undo", "startup-recovery", "desktop"]
)
def test_filename_rename_updates_and_restores_playlist_without_writing_audio_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, interrupt: str | None
) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-filename-playlists")
    source = seed.source_path
    audio = source.read_bytes()
    playlist = source.with_name("Set.m3u8")
    original = BOM_UTF8 + f"#EXTM3U\r\n./{source.name}\r\nUnrelated track.mp3".encode()
    playlist.write_bytes(original)
    service = AutomationService.open(seed.app_paths)
    try:
        service.update_settings(
            {"path_update_mode": "standardized", "naming_template": "{artist} - {title}.mp3"}
        )
        preview = service.preview_filename_rename([source])
        (edit,) = preview["playlist_edits"]
        (row,) = edit["entries"]
        target = playlist.parent / row["after"].removeprefix("./")
        revised = original.replace(source.name.encode(), target.name.encode())
        assert row == {"line": 2, "before": f"./{source.name}", "after": f"./{target.name}"}
        assert playlist.read_bytes() == original
        if interrupt:
            from beatneat.application import filename_playlist_recovery
            from beatneat.application.playlist_file_transactions import PlaylistSwap
            from beatneat.application.transaction_recovery import recover_media_transactions
            from beatneat.db.filename_rename_repository import FilenameRenameEventStore

            publish = filename_playlist_recovery.publish_playlist_swap
            publish_all = filename_playlist_recovery.publish_filename_playlists

            class SimulatedCrash(BaseException):
                pass

            def stop(swap: PlaylistSwap, operation_id: str) -> None:
                publish(swap, operation_id)
                raise SimulatedCrash

            def verify_guard(plan, checkpoint, swaps, store, factory) -> None:
                payload = {
                    key: value for key, value in checkpoint.payload.items() if key != "member_index"
                }
                with pytest.raises(IntegrityError, match="publication lacks exact ready evidence"):
                    store.append(
                        operation_id=checkpoint.operation_id,
                        transaction_kind=checkpoint.transaction_kind,
                        event_type="COMMITTED",
                        payload=payload,
                    )
                publish_all(plan, checkpoint, swaps, store, factory)

            with monkeypatch.context() as scoped:
                scoped.setattr(filename_playlist_recovery, "publish_playlist_swap", stop)
                scoped.setattr(
                    filename_playlist_recovery, "publish_filename_playlists", verify_guard
                )
                with pytest.raises(SimulatedCrash):
                    service.execute_filename_rename(
                        [source], confirmation_id=preview["confirmation_id"]
                    )
            event_store = FilenameRenameEventStore(service.session_factory)
            (pending,) = event_store.list_incomplete_playlists()
            assert pending.event_type == "MEMBER_COMMITTED"
            assert event_store.playlist_checkpoint(pending.operation_id, "PREPARED")
            assert event_store.playlist_checkpoint(pending.operation_id, "READY")
            with (
                service.session_factory.begin() as session,
                pytest.raises(IntegrityError, match="append-only"),
            ):
                session.execute(
                    text(
                        "UPDATE filename_playlist_checkpoints SET evidence_document='{}' "
                        "WHERE operation_id=:operation AND phase='READY'"
                    ),
                    {"operation": pending.operation_id},
                )
            assert playlist.read_bytes() == revised
            if interrupt == "desktop":
                from beatneat.ui.app import run_startup_recovery

                run_startup_recovery(service.session_factory, seed.app_paths)
            else:
                recover_media_transactions(service.session_factory)
            assert event_store.load_transaction(pending.operation_id)[-1].event_type == "COMMITTED"
            operation_id = pending.operation_id
        else:
            receipt = service.execute_filename_rename(
                [source], confirmation_id=preview["confirmation_id"]
            )
            operation_id = receipt["operation_id"]
            assert receipt["id3_tags_changed"] is False
        assert not source.exists()
        assert target.read_bytes() == audio
        assert playlist.read_bytes() == revised
        service.undo_filename_rename(operation_id)
        assert source.read_bytes() == audio
        assert not target.exists()
        assert playlist.read_bytes() == original
        assert not list(playlist.parent.glob("*playlist-*.part"))
    finally:
        service.close()
