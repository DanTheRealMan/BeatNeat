"""Writers with their own Plex options must also wait for approval."""

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0746_artist_names import _library
from tests.unit.automation.test_v0796b_stale_frames_rewrite import _written_stale_copy
from tests.unit.automation.test_v08xp2_genre_repair import _copy, library
from tests.unit.automation.test_v0910_restore_undo import _removed_ids, _restore, make_library

from beatneat.automation import genre_repair_operations as genres
from beatneat.automation.stale_frames_operations import StaleFramesRewriteOperations

__all__ = ["library"]


def test_artist_unification_does_not_offer_automatic_sync_or_merges(tmp_path: Path) -> None:
    service, _, _ = _library(tmp_path, plex_enabled=True)
    try:
        settings = service._settings().model_copy(update={"plex_sync_mode": "prepare"})
        service._settings = lambda: settings
        preview = service.preview_artist_name_unify(identity_ids=["k:acdc"])
        assert not preview["synchronize_plex"]
        assert not preview["merge_plex_artists"]
        assert not preview["merge_album_splits"]
    finally:
        service.close()


@pytest.mark.parametrize("tool", ["genres", "frames"])
def test_repair_prepares_instead_of_sending_and_merging(
    library: Any, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    seeded, service = library
    service.update_settings({"backup_strategy": "database_history"})
    song = (
        _copy(service, seeded, "Evening", "Rock Music")
        if tool == "genres"
        else _written_stale_copy(service, seeded, "Evening", "2001")
    )
    comparisons = []

    def compare(paths: list[Path], **options: Any) -> dict[str, Any]:
        comparisons.append(paths)
        raise ValueError("Offline")

    def send(*args: Any, **kwargs: Any) -> None:
        pytest.fail("Started a Plex update")

    monkeypatch.setattr(service, "preview_plex_sync", compare)
    monkeypatch.setattr(genres.GenreRepairOperations, "_plex_step", send)
    monkeypatch.setattr(genres, "merge_split_albums_after_writes", send)
    monkeypatch.setattr(StaleFramesRewriteOperations, "_plex_step", send)
    service.update_settings(
        {
            "plex_enabled": True,
            "plex_sync_mode": "prepare",
            "plex_library_key": "1",
            "plex_windows_root": str(seeded.media_directory),
            "plex_server_root": "/music",
        }
    )
    if tool == "genres":
        plan = service.plan_genre_repair()
        preview = service.preview_genre_repair(plan_id=plan["plan_id"], paths=[song])
        service.execute_genre_repair(
            confirmation_id=preview["confirmation_id"], synchronize_plex=True
        )
    else:
        args = {"paths": [str(song)]}
        preview = service.invoke("library.stale_frames.rewrite.preview", args)
        service.invoke(
            "library.stale_frames.rewrite.execute",
            {
                **args,
                "confirmation_id": preview["confirmation_id"],
                "synchronize_plex": True,
            },
        )
    assert comparisons == [[song]]
    waiting = service.plex_followup()
    assert waiting["status"] == "needs_you"
    assert waiting["paths"] == [str(song)]


def test_duplicate_removal_restore_and_undo_do_not_start_rescans(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for collection in make_library(tmp_path, monkeypatch):
        service = collection.service
        service.update_settings({"plex_sync_mode": "prepare"})
        paths = [collection.kept, collection.removed]
        plan = service.preview_duplicate_copies_removal(paths=paths)
        assert plan["synchronize_plex"] is False
        operations = _removed_ids(collection.remove())
        preview = service.preview_recovery_restore(operation_ids=operations, synchronize_plex=True)
        assert preview["synchronize_plex"] is False
        restored = _restore(service, operations)
        undo = service.preview_recovery_restore_undo(
            restore_run_id=restored["restore_run_id"], synchronize_plex=True
        )
        assert undo["synchronize_plex"] is False
