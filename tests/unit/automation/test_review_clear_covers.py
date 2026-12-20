"""Database history only must still allow Undo for an explicit clear with a saved cover."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from mutagen.id3 import ID3
from tests.unit.automation.test_review_clear_renewal import tracks as tracks
from tests.unit.automation.test_v0865_saved_cover_server_writes import (
    _IMAGE,
    _ORIGINAL,
    _PICTURE,
    _PNG,
    _cover,
)

from beatneat.application.reviewed_cover_store import reviewed_cover_store_for
from beatneat.application.saved_cover_writes import owed_saved_covers
from beatneat.application.saved_covers import keep_picture, save_approved_cover
from beatneat.automation.service import AutomationService
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore


def _apply(
    service: AutomationService,
    paths: tuple[Path, ...],
    *,
    clear_genre: set[Path],
    stop_after: int | None = None,
) -> dict[str, Any]:
    keep_picture(reviewed_cover_store_for(service.paths.data_dir), _IMAGE, _PICTURE)
    selections = []
    decisions = []
    for path in paths:
        candidate = service.approve_values(
            path,
            title=f"Reviewed {path.stem}",
            clear=("genre",) if path in clear_genre else (),
            lock_filename=True,
            evidence_note="Reviewed against the printed track list.",
        )["candidate_id"]
        with service.session_factory.begin() as session:
            decision = save_approved_cover(
                session, path=path, candidate_id=candidate, image=_IMAGE, payload=_PICTURE
            )
        selections.append({"path": str(path), "candidate_id": candidate})
        decisions.append(decision)
    preview = service.preview_bulk_review_apply(selections)
    assert {cover["decision_id"] for cover in preview["saved_covers"]} == set(decisions)
    stop = False

    def progress(done: int, total: int, name: str) -> None:
        nonlocal stop
        if done == stop_after:
            stop = True

    return service.execute_bulk_review_apply(
        selections,
        confirmation_id=preview["confirmation_id"],
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        saved_cover_decisions=decisions,
        synchronize_plex=False,
        progress=progress,
        is_cancelled=lambda: stop,
    )


def _cover_backups(service: AutomationService, written: dict[str, Any]) -> dict[Path, Path]:
    store = ArtworkTransactionEventStore(service.session_factory)
    backups = {}
    for cover in written["embedded"]:
        receipt = store.committed_apply(cover["operation_id"])
        assert receipt is not None
        assert _cover(Path(cover["path"])) == _PNG
        backups[Path(cover["path"])] = Path(str(receipt.payload["backup_path"]))
    return backups


def test_only_the_clear_keeps_both_backups_and_can_be_undone_on_its_own(
    tracks: tuple[AutomationService, Path, Path],
) -> None:
    service, first, second = tracks
    original = first.read_bytes()
    result = _apply(service, (first, second), clear_genre={first})
    members = {Path(item["source_path"]): item for item in result["member_receipts"]}
    assert not ID3(first).getall("TCON")
    assert str(ID3(second)["TCON"]) == "Jazz"
    assert Path(members[first]["backup_path"]).read_bytes() == original
    assert not Path(members[second]["backup_path"]).exists()
    backups = _cover_backups(service, result["saved_covers"])
    assert not backups[second].exists()
    assert backups[first].is_file()

    other = second.read_bytes()
    undone = service.undo_review_apply(members[first]["operation_id"])
    assert len(undone["saved_covers_undone"]) == 1
    assert first.read_bytes() == original
    assert second.read_bytes() == other


def test_bulk_undo_restores_both_originals_when_both_clear_the_genre(
    tracks: tuple[AutomationService, Path, Path],
) -> None:
    service, first, second = tracks
    originals = {path: path.read_bytes() for path in (first, second)}
    result = _apply(service, (first, second), clear_genre={first, second})
    for path in originals:
        assert not ID3(path).getall("TCON")
        assert _cover(path) == _PNG
    undone = service.undo_bulk_review_apply(result["operation_id"])
    assert len(undone["saved_covers_undone"]) == 2
    for path, original in originals.items():
        assert path.read_bytes() == original


def test_stopping_keeps_the_cover_backup_promise_only_for_the_clear(
    tracks: tuple[AutomationService, Path, Path],
) -> None:
    service, first, second = tracks
    third = first.with_name("Third.mp3")
    shutil.copyfile(first, third)
    service.scan(selected_files=[third])
    original = first.read_bytes()
    result = _apply(service, (first, second, third), clear_genre={first}, stop_after=2)
    assert result["cancelled"]
    kept = {Path(item["target"]): item["operation_id"] for item in result["stopped"]["kept"]}
    assert set(kept) == {first, second}
    assert third.read_bytes() == original
    assert service.embed_saved_covers()["status"] == "nothing_owed"
    assert _cover(first) == _cover(second) == _ORIGINAL
    with service.session_factory() as session:
        waiting = owed_saved_covers(session)
    # A stop preserves the promise without authorizing an automatic write.
    assert not any(cover.sealed for cover in waiting)
    assert {cover.path: cover.backup_retained for cover in waiting} == {first: True, second: False}

    tagged = first.read_bytes()
    preview = service.preview_saved_covers()
    written = service.execute_saved_covers(preview["confirmation_id"])
    backups = _cover_backups(service, written)
    assert not backups[second].exists()
    assert backups[first].read_bytes() == tagged
    service.undo_review_apply(kept[first])
    assert first.read_bytes() == original
