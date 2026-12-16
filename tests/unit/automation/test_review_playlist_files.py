from __future__ import annotations

import locale
from codecs import BOM_UTF8
from datetime import UTC, datetime
from pathlib import Path
from shutil import copy2

import pytest

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService

OPTIONS = {"path_update_mode": "standardized", "naming_template": "{artist} - {title}.mp3"}


def test_review_names_blocked_playlists_and_requires_current_permission_to_leave_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(locale, "getencoding", lambda: "cp1252")
    options = {**OPTIONS, "naming_template": "\u97f3\u697d - {title}.mp3"}
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-playlist-exception")
    source = seed.source_path
    original_audio = source.read_bytes()
    blocked = source.with_name("Legacy.m3u")
    original_blocked = b"# Caf\xe9\r\n" + f"{source.name}\r\n".encode()
    blocked.write_bytes(original_blocked)
    ready = source.with_name("Ready.m3u8")
    original_ready = f"{source.name}\n".encode()
    ready.write_bytes(original_ready)
    service = AutomationService.open(seed.app_paths)
    try:
        service.approve(source, seed.candidate_id)
        preview = service.preview_review_apply(source, seed.candidate_id, **options)
        target = Path(preview["manifest"]["target_path"])
        assert "\u97f3\u697d" in target.name
        (problem,) = preview["playlist_problems"]
        assert problem["path"] == str(blocked)
        assert "encoding" in problem["reason"]
        assert [item["original"]["identity"]["path"] for item in preview["playlist_edits"]] == [
            str(ready)
        ]
        kwargs = {
            **options,
            "confirmation_id": preview["confirmation_id"],
            "source_removal_confirmation_id": preview["source_removal_confirmation_id"],
            "synchronize_plex": False,
        }
        with pytest.raises(ValueError, match="Leave these playlists unchanged"):
            service.execute_review_apply(source, seed.candidate_id, **kwargs)
        permission = preview["playlist_exception_confirmation_id"]
        added = source.with_name("Another legacy.m3u")
        added.write_bytes(original_blocked)
        with pytest.raises(ValueError, match="Leave these playlists unchanged"):
            service.execute_review_apply(
                source, seed.candidate_id, playlist_exception_confirmation_id=permission, **kwargs
            )
        assert source.read_bytes() == original_audio
        assert not target.exists()
        assert blocked.read_bytes() == original_blocked
        assert ready.read_bytes() == original_ready
        added.unlink()

        receipt = service.execute_review_apply(
            source, seed.candidate_id, playlist_exception_confirmation_id=permission, **kwargs
        )
        assert not source.exists() and target.exists()
        assert ready.read_bytes() == f"{target.name}\n".encode()
        assert blocked.read_bytes() == original_blocked
        service.undo_review_apply(receipt["operation_id"])
        assert source.read_bytes() == original_audio
        assert not target.exists()
        assert ready.read_bytes() == original_ready
        assert blocked.read_bytes() == original_blocked
    finally:
        service.close()


def test_review_move_previews_writes_and_undoes_exact_playlist_bytes(tmp_path: Path) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-playlists")
    source = seed.source_path
    source_bytes = source.read_bytes()
    playlist = source.with_name("Favorites.m3u8")
    original = BOM_UTF8 + f"#EXTM3U\r\n./{source.name}\r\nOther.mp3".encode()
    playlist.write_bytes(original)
    external = tmp_path / "Outside.m3u8"
    outside_bytes = f"{source}\n".encode()
    external.write_bytes(outside_bytes)
    service = AutomationService.open(seed.app_paths)
    try:
        service.approve(source, seed.candidate_id)
        preview = service.preview_review_apply(source, seed.candidate_id, **OPTIONS)
        target = Path(preview["manifest"]["target_path"])
        assert target != source
        assert [item["original"]["identity"]["path"] for item in preview["playlist_edits"]] == [
            str(playlist)
        ]
        assert preview["playlist_edits"][0]["entries"] == [
            {"line": 2, "before": f"./{source.name}", "after": f"./{target.name}"}
        ]
        assert playlist.read_bytes() == original
        kwargs = {
            **OPTIONS,
            "confirmation_id": preview["confirmation_id"],
            "source_removal_confirmation_id": preview["source_removal_confirmation_id"],
        }

        added = source.with_name("Newly added.m3u8")
        added.write_bytes(original)
        with pytest.raises(
            ValueError, match=r"what would be written for .* changed since the preview"
        ):
            service.execute_review_apply(source, seed.candidate_id, **kwargs)
        assert source.read_bytes() == source_bytes
        assert playlist.read_bytes() == original
        added.unlink()

        receipt = service.execute_review_apply(source, seed.candidate_id, **kwargs)
        assert not source.exists() and target.exists()
        assert playlist.read_bytes() == original.replace(source.name.encode(), target.name.encode())
        assert external.read_bytes() == outside_bytes
        service.undo_review_apply(receipt["operation_id"])
        assert source.read_bytes() == source_bytes
        assert not target.exists()
        assert playlist.read_bytes() == original
        assert external.read_bytes() == outside_bytes
    finally:
        service.close()


def test_review_move_crash_before_audio_removal_restores_playlist_and_audio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import playlist_file_transactions
    from beatneat.application.file_recovery import recover_file_transactions
    from beatneat.db.file_transaction_repository import FileTransactionEventStore

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-interrupted-playlist")
    source = seed.source_path
    source_bytes = source.read_bytes()
    playlist = source.with_name("Local.m3u8")
    original = f"{source.name}\r\n".encode()
    playlist.write_bytes(original)
    service = AutomationService.open(seed.app_paths)
    publish = playlist_file_transactions.publish_playlist_swap

    class SimulatedCrash(BaseException):
        pass

    def interrupt(swap: playlist_file_transactions.PlaylistSwap, operation_id: str) -> None:
        publish(swap, operation_id)
        raise SimulatedCrash

    try:
        service.approve(source, seed.candidate_id)
        preview = service.preview_review_apply(source, seed.candidate_id, **OPTIONS)
        target = Path(preview["manifest"]["target_path"])
        with monkeypatch.context() as scoped:
            scoped.setattr(playlist_file_transactions, "publish_playlist_swap", interrupt)
            with pytest.raises(SimulatedCrash):
                service.execute_review_apply(
                    source,
                    seed.candidate_id,
                    confirmation_id=preview["confirmation_id"],
                    source_removal_confirmation_id=preview["source_removal_confirmation_id"],
                    **OPTIONS,
                )
        assert source.exists() and target.exists()
        assert playlist.read_bytes() == f"{target.name}\r\n".encode()
        event_store = FileTransactionEventStore(service.session_factory)
        pending = event_store.list_incomplete()
        assert [event.event_type for event in pending] == ["SOURCE_REMOVAL_INTENT"]
        recovery = recover_file_transactions(event_store)
        assert recovery.recovered_not_promoted == 1
        assert source.read_bytes() == source_bytes
        assert playlist.read_bytes() == original
        assert not target.exists()
        assert not list(playlist.parent.glob("*playlist-*.part"))
    finally:
        service.close()


def test_setting_off_leaves_playlists_unchanged_during_review_move(tmp_path: Path) -> None:
    from beatneat.db.settings_repository import UserSettingsRepository

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-disabled-playlists")
    source = seed.source_path
    playlist = source.with_name("Local.m3u8")
    content = f"{source.name}\n".encode()
    playlist.write_bytes(content)
    service = AutomationService.open(seed.app_paths)
    try:
        with service.session_factory.begin() as session:
            repository = UserSettingsRepository(session)
            configured = repository.load()
            assert configured.playlist_files_follow_changes is True
            repository.save(configured.model_copy(update={"playlist_files_follow_changes": False}))
        service.approve(source, seed.candidate_id)
        preview = service.preview_review_apply(source, seed.candidate_id, **OPTIONS)
        assert preview["playlist_edits"] == []
        receipt = service.execute_review_apply(
            source,
            seed.candidate_id,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            **OPTIONS,
        )
        assert receipt["playlist_edits"] == []
        assert not source.exists()
        assert playlist.read_bytes() == content
    finally:
        service.close()


def test_review_undo_refuses_a_playlist_edited_after_apply(tmp_path: Path) -> None:
    from beatneat.application.metadata_mutation import MetadataMutationError

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-stale-playlist-undo")
    source = seed.source_path
    playlist = source.with_name("Local.m3u8")
    playlist.write_bytes(f"{source.name}\n".encode())
    service = AutomationService.open(seed.app_paths)
    try:
        service.approve(source, seed.candidate_id)
        preview = service.preview_review_apply(source, seed.candidate_id, **OPTIONS)
        receipt = service.execute_review_apply(
            source,
            seed.candidate_id,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            **OPTIONS,
        )
        target = Path(receipt["target_path"])
        external_edit = b"Another track.mp3\n"
        playlist.write_bytes(external_edit)
        with pytest.raises(MetadataMutationError, match="updated playlist has changed"):
            service.undo_review_apply(receipt["operation_id"])
        assert playlist.read_bytes() == external_edit
        assert target.exists() and not source.exists()
    finally:
        service.close()


@pytest.mark.parametrize(
    ("interrupt", "with_exception"),
    [(False, False), (True, False), (False, True)],
    ids=["apply-undo", "startup-recovery", "leave-blocked-playlist"],
)
def test_bulk_tracks_share_one_playlist_change_and_one_group_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, interrupt: bool, with_exception: bool
) -> None:
    from beatneat.application import playlist_file_transactions
    from beatneat.application.metadata_mutation import MetadataMutationError
    from beatneat.application.transaction_recovery import recover_media_transactions
    from beatneat.db.review_repository import IdentificationReviewRepository
    from beatneat.domain.identification import CandidateProposal

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-bulk-playlists")
    first = seed.source_path
    second = first.with_name("Second source.mp3")
    copy2(first, second)
    original_audio = first.read_bytes(), second.read_bytes()
    playlist = first.with_name("Shared.m3u8")
    original_playlist = f"#EXTM3U\r\n{first.name}\r\n{second.name}\r\n".encode()
    playlist.write_bytes(original_playlist)
    blocked = first.with_name("Legacy.m3u")
    original_blocked = b"# Caf\xe9\r\n" + f"{first.name}\r\n{second.name}\r\n".encode()
    options = OPTIONS
    if with_exception:
        monkeypatch.setattr(locale, "getencoding", lambda: "cp1252")
        blocked.write_bytes(original_blocked)
        options = {**OPTIONS, "naming_template": "\u97f3\u697d - {title}.mp3"}
    service = AutomationService.open(seed.app_paths)
    try:
        service.scan(selected_files=[second])
        with service.session_factory.begin() as session:
            second_candidate = IdentificationReviewRepository(session).replace_candidates(
                second,
                (
                    CandidateProposal(
                        provider="synthetic",
                        provider_recording_id="second-recording",
                        provider_release_id="second-release",
                        title="Second reviewed track",
                        artist="Test artist",
                        album="Test album",
                        release_group_id="second-release-group",
                        release_date="2026-01-01",
                        original_release_date="2026-01-01",
                        edition="Synthetic edition",
                        source_url=None,
                        confidence_score=0.98,
                        rank=1,
                        query_summary="Synthetic Review playlist test",
                        retrieved_at=datetime.now(UTC),
                    ),
                ),
            )[0]
        service.approve(first, seed.candidate_id)
        service.approve(second, second_candidate.id)
        service.update_settings(options)
        selections = [
            {"path": str(first), "candidate_id": seed.candidate_id},
            {"path": str(second), "candidate_id": second_candidate.id},
        ]
        preview = service.preview_bulk_review_apply(selections)
        targets = {Path(item["source"]): Path(item["target"]) for item in preview["path_changes"]}
        (edit,) = preview["playlist_edits"]
        assert [(line["before"], line["after"]) for line in edit["entries"]] == [
            (first.name, targets[first].name),
            (second.name, targets[second].name),
        ]
        expected_playlist = original_playlist.replace(
            first.name.encode(), targets[first].name.encode()
        ).replace(second.name.encode(), targets[second].name.encode())
        kwargs = {
            "confirmation_id": preview["confirmation_id"],
            "source_removal_confirmation_id": preview["source_removal_confirmation_id"],
        }
        if with_exception:
            (problem,) = preview["playlist_problems"]
            assert problem["path"] == str(blocked) and "encoding" in problem["reason"]
            with pytest.raises(ValueError, match="Leave these playlists unchanged"):
                service.execute_bulk_review_apply(selections, **kwargs)
            assert (first.read_bytes(), second.read_bytes()) == original_audio
            assert playlist.read_bytes() == original_playlist
            assert blocked.read_bytes() == original_blocked
            kwargs["playlist_exception_confirmation_id"] = preview[
                "playlist_exception_confirmation_id"
            ]
        if interrupt:
            publish = playlist_file_transactions.publish_playlist_swap

            class SimulatedCrash(BaseException):
                pass

            def stop(swap: playlist_file_transactions.PlaylistSwap, operation_id: str) -> None:
                publish(swap, operation_id)
                raise SimulatedCrash

            with monkeypatch.context() as scoped:
                scoped.setattr(playlist_file_transactions, "publish_playlist_swap", stop)
                with pytest.raises(SimulatedCrash):
                    service.execute_bulk_review_apply(selections, **kwargs)
            assert playlist.read_bytes() == expected_playlist
            recover_media_transactions(service.session_factory)
        else:
            receipt = service.execute_bulk_review_apply(selections, **kwargs)
            assert playlist.read_bytes() == expected_playlist
            assert not first.exists() and not second.exists()
            for member in receipt["member_receipts"]:
                with pytest.raises(MetadataMutationError, match="whole Bulk Apply Undo"):
                    service.undo_review_apply(member["operation_id"])
            service.undo_bulk_review_apply(receipt["operation_id"])
        assert (first.read_bytes(), second.read_bytes()) == original_audio
        assert playlist.read_bytes() == original_playlist
        if with_exception:
            assert blocked.read_bytes() == original_blocked
        assert not any(path.exists() for path in targets.values())
    finally:
        service.close()
