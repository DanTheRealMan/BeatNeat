"""Independent check of the interval between a confirmed Apply and its delayed rename."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_move_after_tags import _music, _with_navidrome
from tests.unit.automation.test_move_after_tags import library as library
from tests.unit.automation.test_v0717_single_rewrite import _run_full_auto, _service
from tests.unit.automation.test_v0861_repair_on_apply import _apply, _second_track
from tests.unit.automation.test_v0865_saved_cover_server_writes import _approve_with_cover

from beatneat.application import filename_playlist_recovery
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.providers.media_server_navidrome import NavidromeScanResult


def test_a_file_replaced_after_the_tags_is_not_the_file_confirmed_for_the_move(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service, server = library
    source = seeded.source_path
    original = source.read_bytes()
    scan = server.request_scan
    restored: list[bytes] = []

    def scan_then_restore(**kwargs: Any) -> None:
        scan(**kwargs)
        assert source.read_bytes() != original
        source.write_bytes(original)
        restored.append(original)

    monkeypatch.setattr(server, "request_scan", scan_then_restore)
    result = _apply(service, source, seeded.candidate_id)
    assert restored
    assert result["navidrome_moves"]["moved_count"] == 0
    assert source.read_bytes() == original


def test_a_new_companion_is_not_part_of_the_confirmed_move(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service, server = library
    source = seeded.source_path
    lyrics = source.with_suffix(".lrc")
    assert not lyrics.exists()
    scan = server.request_scan

    def scan_then_add_lyrics(**kwargs: Any) -> None:
        scan(**kwargs)
        lyrics.write_bytes(b"[00:00.00]Synthetic new lyrics")

    monkeypatch.setattr(server, "request_scan", scan_then_add_lyrics)
    preview = service.preview_review_apply(source, seeded.candidate_id)
    assert preview["moves_after_navidrome"] and not preview["companions"]
    service.execute_review_apply(
        source, seeded.candidate_id, confirmation_id=preview["confirmation_id"]
    )
    assert lyrics.is_file(), "A sidecar the person never saw was moved"


def test_a_confirmed_full_auto_sidecar_cannot_be_replaced_during_the_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-bound-sidecar")
    source = seeded.source_path
    lyrics = source.with_suffix(".lrc")
    lyrics.write_bytes(b"[00:00.00]Confirmed")
    changed = b"[00:00.00]Unconfirmed"
    with closing(_service(seeded, monkeypatch)) as service:
        server = _with_navidrome(service, _music(service))
        scan = server.request_scan

        def scan_then_replace(**kwargs: Any) -> None:
            scan(**kwargs)
            lyrics.write_bytes(changed)

        monkeypatch.setattr(server, "request_scan", scan_then_replace)
        _run_full_auto(service, seeded, [], monkeypatch)
        assert server.scans == 1
        assert source.is_file() and lyrics.read_bytes() == changed


def test_bulk_apply_requires_the_confirmed_bytes_for_every_delayed_member(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service, server = library
    second, candidate = _second_track(service, seeded, "Second.mp3", "Another title")
    original = second.read_bytes()
    selections = [
        {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
        {"path": str(second), "candidate_id": candidate},
    ]
    preview = service.preview_bulk_review_apply(selections)
    scan = server.request_scan

    def scan_then_restore(**kwargs: Any) -> None:
        scan(**kwargs)
        assert second.read_bytes() != original
        second.write_bytes(original)

    monkeypatch.setattr(server, "request_scan", scan_then_restore)
    service.execute_bulk_review_apply(selections, confirmation_id=preview["confirmation_id"])
    assert server.scans == 1
    assert second.is_file() and second.read_bytes() == original


def test_a_local_playlist_cannot_be_rewritten_without_showing_the_edit(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service, _server = library
    source = seeded.source_path
    service.update_settings(
        {"playlist_index_enabled": False, "naming_template": "{artist} - {title}.mp3"}
    )
    playlist = source.with_name("Set.m3u8")
    content = f"#EXTM3U\n./{source.name}\n".encode()
    playlist.write_bytes(content)
    publish = filename_playlist_recovery.publish_playlist_swap
    seen: list[bytes] = []

    def record_publication(*args: Any, **kwargs: Any) -> None:
        publish(*args, **kwargs)
        seen.append(playlist.read_bytes())

    monkeypatch.setattr(filename_playlist_recovery, "publish_playlist_swap", record_publication)
    preview = service.preview_review_apply(source, seeded.candidate_id)
    assert preview["moves_after_navidrome"]
    service.execute_review_apply(
        source, seeded.candidate_id, confirmation_id=preview["confirmation_id"]
    )
    if not preview["playlist_edits"]:
        assert not seen, "A playlist change omitted from the confirmation was published"
        assert playlist.read_bytes() == content


def test_confirmed_playlist_move_keeps_the_apply_link_through_commit_and_undo(library: Any) -> None:
    seeded, service, server = library
    source = seeded.source_path
    original = source.read_bytes()
    service.update_settings(
        {"playlist_index_enabled": False, "naming_template": "{artist} - {title}.mp3"}
    )
    playlist = source.with_name("Set.m3u8")
    content = f"#EXTM3U\n./{source.name}\n".encode()
    playlist.write_bytes(content)
    preview = service.preview_review_apply(source, seeded.candidate_id)
    applied = service.execute_review_apply(
        source,
        seeded.candidate_id,
        confirmation_id=preview["confirmation_id"],
        move_after_navidrome=False,
    )
    server.request_scan()
    rename = service._build_filename_rename_preview([source], include_playlist_files=True)
    assert rename.plan.playlist_edits
    service._rename_previewed(
        rename, confirmation_id=rename.plan.plan_id, applied=[applied["operation_id"]]
    )
    assert playlist.read_bytes() != content and not source.exists()
    service.undo_review_apply(applied["operation_id"])
    assert playlist.read_bytes() == content and source.read_bytes() == original


@pytest.mark.parametrize("at_preview", [False, True], ids=["progress", "rename-preview"])
def test_stop_between_scan_proof_and_the_first_move_keeps_the_tagged_file_in_place(
    library: Any, monkeypatch: pytest.MonkeyPatch, at_preview: bool
) -> None:
    seeded, service, server = library
    source = seeded.source_path
    second, candidate = _second_track(service, seeded, "Second.mp3", "Another title")
    selections = [
        {"path": str(source), "candidate_id": seeded.candidate_id},
        {"path": str(second), "candidate_id": candidate},
    ]
    preview = service.preview_bulk_review_apply(selections)
    stopped = False
    build = service._build_filename_rename_preview

    def stop_during_preview(*args: Any, **kwargs: Any) -> Any:
        nonlocal stopped
        rename = build(*args, **kwargs)
        assert server.scans and source.is_file()
        stopped = True
        return rename

    if at_preview:
        monkeypatch.setattr(service, "_build_filename_rename_preview", stop_during_preview)

    def progress(_done: int, _total: int, step: str) -> None:
        nonlocal stopped
        if step == "Moving the files" and not at_preview:
            assert server.scans and source.is_file()
            stopped = True

    result = service.execute_bulk_review_apply(
        selections,
        confirmation_id=preview["confirmation_id"],
        progress=progress,
        is_cancelled=lambda: stopped,
    )
    assert stopped
    assert result["navidrome_moves"]["moved_count"] == 0 and source.is_file()


@pytest.mark.parametrize("history_only", [False, True], ids=["missing", "released"])
def test_an_undo_with_no_tag_backup_cannot_move_the_file_before_refusing(
    library: Any, history_only: bool
) -> None:
    seeded, service, _server = library
    source = seeded.source_path
    if history_only:
        service.update_settings({"backup_strategy": "database_history"})
    result = _apply(service, source, seeded.candidate_id)
    target, backup = Path(result["current_path"]), Path(result["backup_path"])
    assert target.is_file() and not source.exists()
    if not history_only:
        backup.rename(backup.with_suffix(".away"))
    assert not backup.exists()
    with pytest.raises((ValueError, MetadataMutationError), match="backup"):
        service.undo_review_apply(result["operation_id"])
    assert not source.exists(), "Undo restored the old name before refusing the tag restore"
    assert target.is_file()


def test_bulk_undo_verifies_every_tag_backup_before_undoing_the_first_move(library: Any) -> None:
    seeded, service, _server = library
    source = seeded.source_path
    second, candidate = _second_track(service, seeded, "Second.mp3", "Another title")
    selections = [
        {"path": str(source), "candidate_id": seeded.candidate_id},
        {"path": str(second), "candidate_id": candidate},
    ]
    preview = service.preview_bulk_review_apply(selections)
    result = service.execute_bulk_review_apply(
        selections, confirmation_id=preview["confirmation_id"]
    )
    assert result["navidrome_moves"]["moved_count"] == 2
    backup = Path(result["member_receipts"][-1]["backup_path"])
    backup.write_bytes(b"changed backup")
    with pytest.raises((ValueError, MetadataMutationError), match="backup"):
        service.undo_bulk_review_apply(result["operation_id"])
    assert not source.exists() and not second.exists()


@pytest.mark.parametrize("during_rename", [True, False], ids=["before-first-move", "after-move"])
def test_undo_rechecks_before_moving_and_accounts_for_a_committed_move(
    library: Any, monkeypatch: pytest.MonkeyPatch, during_rename: bool
) -> None:
    seeded, service, _server = library
    source = seeded.source_path
    applied = _apply(service, source, seeded.candidate_id)
    backup, moved = Path(applied["backup_path"]), Path(applied["current_path"])
    assert moved.is_file() and backup.is_file()

    def change(_paths: Any, **options: Any) -> None:
        if not during_rename and options["before_undo"]:
            return  # The first scan precedes the rename. Interrupt only the return scan.
        backup.write_bytes(b"changed during the wait")

    hook = "let_navidrome_read_tags" if during_rename else "let_navidrome_read_moves"
    monkeypatch.setattr(service, hook, change)
    with pytest.raises(
        (ValueError, MetadataMutationError), match="backup" if during_rename else "back in place"
    ):
        service.undo_review_apply(applied["operation_id"])
    assert moved.is_file() is during_rename and source.is_file() is not during_rename


@pytest.mark.parametrize("missing", [True, False])
def test_delayed_undo_proves_the_saved_cover_and_tag_chain(library: Any, missing: bool) -> None:
    seeded, service, _server = library
    source = seeded.source_path
    original = source.read_bytes()
    decision = _approve_with_cover(service, seeded)
    preview = service.preview_review_apply(source, seeded.candidate_id)
    result = service.execute_review_apply(
        source,
        seeded.candidate_id,
        confirmation_id=preview["confirmation_id"],
        saved_cover_decisions=[decision],
    )
    moved = Path(result["current_path"])
    assert moved.is_file() and not source.exists()
    if missing:
        cover = ArtworkTransactionEventStore(service.session_factory).committed_apply(
            result["saved_covers"]["embedded"][0]["operation_id"]
        )
        assert cover is not None
        Path(str(cover.payload["backup_path"])).write_bytes(b"changed")
        with pytest.raises((ValueError, MetadataMutationError), match="backup"):
            service.undo_review_apply(result["operation_id"])
        assert moved.is_file() and not source.exists()
    else:
        service.undo_review_apply(result["operation_id"])
        assert source.read_bytes() == original and not moved.exists()


def test_a_previous_scan_returned_after_the_request_is_not_proof_of_new_tags(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service, server = library
    readings = iter(("2026-12-13T02:10:00Z",))

    def stale(**_kwargs: Any) -> NavidromeScanResult:
        return NavidromeScanResult("idle", False, "quick", next(readings, "2026-12-13T02:09:00Z"))

    monkeypatch.setattr(server, "read_status", stale)
    monkeypatch.setattr(server, "request_scan", lambda **_kwargs: None)
    result = _apply(service, seeded.source_path, seeded.candidate_id)
    assert result["navidrome_moves"]["status"] == "left"
    assert Path(seeded.source_path).is_file()
