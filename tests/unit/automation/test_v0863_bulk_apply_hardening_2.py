"""0.8.63: the automation server's Apply after a second review (synthetic).

* The playlist problems a confirmation acknowledged ("Leave these playlists unchanged") must be
  the ones the post-repair rebuild finds: a playlist that can no longer be read once the damaged
  files are repaired puts every repair back and asks for a new preview (Bulk Apply and the
  single Apply). 0.8.64: a library folder that can no longer be searched never
  refuses the write; the result says so (``playlist_folder_note``).
* A member whose exact change cannot be built (its file is gone) is left out with the plain
  reason the desktop gives, instead of stopping the whole preview.
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0861_repair_on_apply import (
    _mixed_batch,
    _second_track,
    _seeded,
    _truncate_seeded,
)

from beatneat.application import playlist_file_updates
from beatneat.application.write_readiness import WriteRefusedError
from beatneat.automation import service as service_module


def test_new_playlist_exception_during_bulk_rebuild_requires_new_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The review's probe (T1005), as written there.
    _seeded_result, service, selections, originals = _mixed_batch(
        tmp_path,
        "playlist-rebuild",
        path_update_mode="standardized",
        playlist_files_follow_changes=True,
    )
    bind = service_module.bind_bulk_playlist_updates
    after_repairs = False
    run_repairs = service_module.run_repair_batch

    def mark_after_repairs(*args: Any, **kwargs: Any) -> Any:
        nonlocal after_repairs
        batch = run_repairs(*args, **kwargs)
        assert batch.all_done()
        after_repairs = True
        return batch

    def new_unreadable_folder(*args: Any, **kwargs: Any) -> Any:
        members, problems = bind(*args, **kwargs)
        if after_repairs:
            return members, (
                *problems,
                playlist_file_updates.PlaylistProblem(
                    Path(selections[0]["path"]).parent / "Moved" / "Broken.m3u8",
                    "The playlist is not valid UTF-8.",
                    "playlist",
                ),
            )
        return members, problems

    monkeypatch.setattr(service_module, "run_repair_batch", mark_after_repairs)
    monkeypatch.setattr(service_module, "bind_bulk_playlist_updates", new_unreadable_folder)
    with closing(service):
        preview = service.preview_bulk_review_apply(selections)
        assert preview["path_changes"]
        assert not preview["playlist_problems"]
        with pytest.raises(ValueError, match=r"(?i)playlist|folder") as stopped:
            service.execute_bulk_review_apply(
                selections,
                confirmation_id=str(preview["confirmation_id"]),
                source_removal_confirmation_id=preview["source_removal_confirmation_id"],
                synchronize_plex=False,
            )
        assert after_repairs
        for name, before in originals.items():
            assert Path(name).read_bytes() == before
    # The words: what was found, that every repair was put back, and what to do.
    message = str(stopped.value)
    assert message.startswith("Bulk Apply wrote nothing: ")
    assert "Broken.m3u8" in message
    assert "The playlist is not valid UTF-8" in message
    assert message.endswith("Every repair was put back.")
    assert "Preview again" in message


def test_a_new_playlist_problem_after_a_single_apply_repair_needs_a_new_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(
        tmp_path,
        "single-playlists",
        path_update_mode="standardized",
        playlist_files_follow_changes=True,
    )
    bind = service_module.bind_review_playlist_updates
    repair = service_module.run_repairs
    after_repairs = False

    def mark_after_repairs(*args: Any, **kwargs: Any) -> Any:
        nonlocal after_repairs
        done = repair(*args, **kwargs)
        after_repairs = True
        return done

    def new_unsearchable_folder(*args: Any, **kwargs: Any) -> Any:
        manifest, problems = bind(*args, **kwargs)
        if after_repairs:
            problem = playlist_file_updates.PlaylistProblem(
                seeded.source_path.parent / "Broken.m3u8",
                "The playlist is not valid UTF-8.",
                "playlist",
            )
            return manifest, (*problems, problem)
        return manifest, problems

    with closing(service):
        original = _truncate_seeded(service, seeded)
        monkeypatch.setattr(service_module, "run_repairs", mark_after_repairs)
        monkeypatch.setattr(service_module, "bind_review_playlist_updates", new_unsearchable_folder)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        assert preview["source_removal_confirmation_id"]
        assert not preview["playlist_problems"]
        with pytest.raises(WriteRefusedError) as stopped:
            service.execute_review_apply(
                seeded.source_path,
                seeded.candidate_id,
                confirmation_id=str(preview["confirmation_id"]),
                source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            )
        assert after_repairs
        # The repair was put back: the file is exactly as it was, at its own name.
        assert seeded.source_path.read_bytes() == original
    message = stopped.value.refusal.message
    assert "the playlist search found a problem the confirmation did not include" in message
    assert "playlist Broken.m3u8: The playlist is not valid UTF-8" in message
    assert "Every repair of the file was put back." in message


def test_a_folder_that_cant_be_searched_after_a_repair_never_refuses_the_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.64: a library folder the search can no longer look in after the repairs
    is not a reason to refuse; the result says so for History."""

    seeded, service = _seeded(
        tmp_path,
        "single-folder",
        path_update_mode="standardized",
        playlist_files_follow_changes=True,
    )
    bind = service_module.bind_review_playlist_updates
    repair = service_module.run_repairs
    after_repairs = False

    def mark_after_repairs(*args: Any, **kwargs: Any) -> Any:
        nonlocal after_repairs
        done = repair(*args, **kwargs)
        after_repairs = True
        return done

    def new_unsearchable_folder(*args: Any, **kwargs: Any) -> Any:
        manifest, problems = bind(*args, **kwargs)
        if after_repairs:
            problem = playlist_file_updates.PlaylistProblem(
                seeded.source_path.parent / "Moved", "The folder could not be searched.", "folder"
            )
            return manifest, (*problems, problem)
        return manifest, problems

    with closing(service):
        _truncate_seeded(service, seeded)
        monkeypatch.setattr(service_module, "run_repairs", mark_after_repairs)
        monkeypatch.setattr(service_module, "bind_review_playlist_updates", new_unsearchable_folder)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        assert not preview["playlist_problems"]
        result = service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
    assert after_repairs and result["repairs"]
    note = result["playlist_folder_note"]
    assert note.startswith("Playlists: after the confirmation, 1 more library folder")
    assert "Moved: The folder could not be searched" in note


def test_a_member_whose_file_is_gone_is_left_out_of_the_service_preview(tmp_path: Path) -> None:
    seeded, service = _seeded(tmp_path, "gone-member")
    with closing(service):
        second, second_id = _second_track(service, seeded, "Second.mp3", "Second Title")
        gone, gone_id = _second_track(service, seeded, "Gone.mp3", "Gone Title")
        gone.unlink()
        preview = service.preview_bulk_review_apply(
            [
                {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
                {"path": str(gone), "candidate_id": gone_id},
                {"path": str(second), "candidate_id": second_id},
            ]
        )
    (left_out,) = preview["refused"]
    assert Path(left_out["path"]) == gone
    # The plain reason, by the file's name (never its full path), as the desktop says it.
    assert left_out["message"] == (
        "The reviewed transaction source is no longer available at Gone.mp3. Rescan the Library "
        "before approving and applying current proposals."
    )
    assert str(gone.parent) not in left_out["message"]
    assert left_out["reason"] == "source_missing"
    assert [
        Path(member["manifest"]["source"]["path"]) for member in preview["plan"]["members"]
    ] == [
        seeded.source_path,
        second,
    ]
