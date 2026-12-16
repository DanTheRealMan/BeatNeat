"""0.8.63: the desktop's Apply after a second review (synthetic).

* The playlist problems the confirmation acknowledged must be the ones the post-repair rebuild
  finds; a new one puts every repair back and asks for a new preview (Bulk Apply and the single
  Apply). 0.8.64: a library folder the search can no longer look in never refuses
  the write; the Apply's History line says so.
* Both routes leave out a member whose exact change cannot be built (its file is gone) with the
  same plain reason, and plan the same members.
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QPushButton
from tests.ui.test_uat_workflow import _accept_confirmations, _select_and_approve
from tests.ui.test_v0861_repair_on_apply_ui import _damage, _sandbox
from tests.ui.test_v0863_bulk_apply_hardening_ui import _idle, _window
from tests.unit.automation.test_v0861_repair_on_apply import _second_track, _seeded

from beatneat.application.playlist_file_updates import PlaylistProblem
from beatneat.ui import review_apply_controller
from beatneat.ui.review_records import BulkApplyPreflight

_PLAYLISTS: dict[str, Any] = {
    "path_update_mode": "standardized",
    "playlist_files_follow_changes": True,
}


def test_a_new_playlist_problem_after_the_repairs_needs_a_new_confirmation(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, service = _seeded(tmp_path, "desktop-playlists", **_PLAYLISTS)
    with closing(service):
        healthy, _healthy_id = _second_track(service, seeded, "Healthy.mp3", "Healthy Title")
        repaired, _repaired_id = _second_track(service, seeded, "Repaired.mp3", "Repaired Title")
        _damage(service, repaired, "truncated_final_frame")
    originals = {path: path.read_bytes() for path in (seeded.source_path, healthy, repaired)}
    confirmations: list[str] = []
    _accept_confirmations(monkeypatch, confirmations)
    window = _window(qtbot, seeded, **_PLAYLISTS)
    bind = review_apply_controller.bind_bulk_playlist_updates
    real_batch = review_apply_controller.run_batch
    after_repairs = False

    def mark_after_repairs(*args: Any, **kwargs: Any) -> Any:
        nonlocal after_repairs
        batch = real_batch(*args, **kwargs)
        assert batch.all_done()
        after_repairs = True
        return batch

    def new_unsearchable_folder(*args: Any, **kwargs: Any) -> Any:
        members, problems = bind(*args, **kwargs)
        if after_repairs:
            problem = PlaylistProblem(
                seeded.source_path.parent / "Broken.m3u8",
                "The playlist is not valid UTF-8.",
                "playlist",
            )
            return members, (*problems, problem)
        return members, problems

    monkeypatch.setattr(review_apply_controller, "run_batch", mark_after_repairs)
    monkeypatch.setattr(
        review_apply_controller, "bind_bulk_playlist_updates", new_unsearchable_folder
    )

    window.review_apply_controller.start_bulk_apply(
        (seeded.source_path, healthy, repaired), scope="selected"
    )
    _idle(qtbot, window)

    assert after_repairs
    banner = window.banners.banner("problem:Bulk Apply stopped")
    assert banner is not None
    text = banner.text()
    assert text.startswith("Bulk Apply wrote nothing: ")
    assert "Broken.m3u8" in text
    assert "The playlist is not valid UTF-8" in text
    assert "Every repair was put back." in text
    assert str(seeded.source_path.parent) not in text
    # The repair was put back and no file was renamed or written.
    for path, before in originals.items():
        assert path.read_bytes() == before


def test_a_new_playlist_problem_after_a_single_apply_repair_needs_a_new_confirmation(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, original = _sandbox(tmp_path, "single-playlists", "truncated_final_frame")
    confirmations: list[str] = []
    _accept_confirmations(monkeypatch, confirmations)
    window = _window(qtbot, seeded, **_PLAYLISTS)
    bind = review_apply_controller.bind_review_playlist_updates
    calls = 0

    def new_unsearchable_folder_on_the_rebuild(*args: Any, **kwargs: Any) -> Any:
        # The first search is the preview's; the next is the rebuild's, after the repair.
        nonlocal calls
        calls += 1
        manifest, problems = bind(*args, **kwargs)
        if calls > 1:
            problem = PlaylistProblem(
                seeded.source_path.parent / "Broken.m3u8",
                "The playlist is not valid UTF-8.",
                "playlist",
            )
            return manifest, (*problems, problem)
        return manifest, problems

    monkeypatch.setattr(
        review_apply_controller,
        "bind_review_playlist_updates",
        new_unsearchable_folder_on_the_rebuild,
    )
    _select_and_approve(window)
    apply_button = window.findChild(QPushButton, "applySelectedChangesButton")
    assert apply_button is not None and apply_button.isEnabled()
    apply_button.click()
    _idle(qtbot, window)

    assert calls == 2
    # The repair was put back: the file is exactly as it was, at its own name.
    assert seeded.source_path.read_bytes() == original
    banner = window.banners.banner("problem:Apply stopped")
    assert banner is not None
    text = banner.text()
    assert "the playlist search found a problem the confirmation did not include" in text
    assert "playlist Broken.m3u8: The playlist is not valid UTF-8" in text
    assert str(seeded.source_path.parent) not in text


def test_a_folder_that_cant_be_searched_after_a_repair_is_noted_in_history_not_refused(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, original = _sandbox(tmp_path, "single-folder", "truncated_final_frame")
    confirmations: list[str] = []
    _accept_confirmations(monkeypatch, confirmations)
    window = _window(qtbot, seeded, **_PLAYLISTS)
    bind = review_apply_controller.bind_review_playlist_updates
    calls = 0

    def new_unsearchable_folder_on_the_rebuild(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        manifest, problems = bind(*args, **kwargs)
        if calls > 1:
            problem = PlaylistProblem(
                seeded.source_path.parent / "Moved", "The folder could not be searched.", "folder"
            )
            return manifest, (*problems, problem)
        return manifest, problems

    monkeypatch.setattr(
        review_apply_controller,
        "bind_review_playlist_updates",
        new_unsearchable_folder_on_the_rebuild,
    )
    recorded: list[tuple[str, str]] = []
    real_record = window._record_workflow_activity

    def record(**values: Any) -> Any:
        recorded.append((values["event_type"], values["message"]))
        return real_record(**values)

    monkeypatch.setattr(window, "_record_workflow_activity", record)
    _select_and_approve(window)
    apply_button = window.findChild(QPushButton, "applySelectedChangesButton")
    assert apply_button is not None and apply_button.isEnabled()
    apply_button.click()
    _idle(qtbot, window)

    assert calls == 2
    # Written: the repaired file is no longer the original bytes, and no problem banner.
    assert window.banners.banner("problem:Apply stopped") is None
    completed = [message for event, message in recorded if event == "COMPLETED"]
    assert completed, recorded
    assert "Playlists: after the confirmation, 1 more library folder" in completed[-1]
    assert "Moved: The folder could not be searched" in completed[-1]
    assert not any(
        path.read_bytes() == original for path in seeded.source_path.parent.glob("*.mp3")
    )


def test_both_routes_leave_out_a_member_whose_file_is_gone_with_the_same_words(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, service = _seeded(tmp_path, "gone-parity")
    with closing(service):
        second, second_id = _second_track(service, seeded, "Second.mp3", "Second Title")
        gone, gone_id = _second_track(service, seeded, "Gone.mp3", "Gone Title")
        gone.unlink()
        service_preview = service.preview_bulk_review_apply(
            [
                {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
                {"path": str(gone), "candidate_id": gone_id},
                {"path": str(second), "candidate_id": second_id},
            ]
        )
    service_left_out = {Path(item["path"]): item["message"] for item in service_preview["refused"]}
    assert set(service_left_out) == {gone}

    window = _window(qtbot, seeded)
    previews: list[BulkApplyPreflight] = []
    monkeypatch.setattr(
        window.review_apply_controller, "_present_bulk_apply_confirmation", previews.append
    )
    window.review_apply_controller.start_bulk_apply(
        (seeded.source_path, gone, second), scope="selected"
    )
    qtbot.waitUntil(lambda: window._file_preflight_thread is None, timeout=30_000)

    (desktop_preview,) = previews
    assert dict(desktop_preview.left_out) == service_left_out
    assert [member.manifest.source.path for member in desktop_preview.plan.members] == [
        seeded.source_path,
        second,
    ]
