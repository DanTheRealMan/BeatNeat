"""0.8.63: the desktop's Bulk Apply after the review of the 0.8.62 preview rehearsal (synthetic).

* A batch refused after its repairs names the member whose write changed, by its path inside the
  library, and the banner's Show in Review selects exactly that file.
* Both routes give one member the same verdict and the same words (paths, field write policies,
  rehearsal, then the approval check).
* A playlist problem keeps the kind its discovery gave it: a missing library folder whose name
  looks like a playlist is still a folder.
"""

from __future__ import annotations

import zlib
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_uat_workflow import _accept_confirmations
from tests.ui.test_v0861_repair_on_apply_ui import _damage
from tests.unit.automation.test_v0861_repair_on_apply import _rewrite, _second_track, _seeded

from beatneat.application.playlist_file_updates import (
    MISSING_LIBRARY_FOLDER_REASON,
    ScanRoot,
    plan_playlist_review,
)
from beatneat.audio.media import inspect_media
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.ui import review_apply_controller
from beatneat.ui.main_window import MainWindow
from beatneat.ui.playlist_file_confirmation import playlist_exception_dialog_fields
from beatneat.ui.review_records import BulkApplyPreflight


def _window(qtbot: Any, seeded: Any, **settings: Any) -> MainWindow:
    window = MainWindow(
        create_session_factory(create_database(seeded.app_paths.database_path)),
        user_settings=UserSettings(backup_directory=str(seeded.backup_directory), **settings),
    )
    qtbot.addWidget(window)
    return window


def _idle(qtbot: Any, window: MainWindow) -> None:
    qtbot.waitUntil(
        lambda: window._file_preflight_thread is None and window._file_mutation_thread is None,
        timeout=30_000,
    )


def _different_audio(data: bytes) -> bytes:
    changed = bytearray(data)
    changed[changed.index(bytes.fromhex("fffb")) + 40] ^= 1
    return bytes(changed)


def _selected(service: Any, path: Path) -> str:
    with service.session_factory() as session:
        (candidate,) = [
            item
            for item in IdentificationReviewRepository(session).list_current_candidates(
                path, limit=8
            )
            if item.status == "selected"
        ]
    return str(candidate.id)


def test_a_member_changed_after_the_repairs_is_named_and_shown_in_review(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, service = _seeded(tmp_path, "rebuild-named")
    with closing(service):
        healthy, _healthy_id = _second_track(service, seeded, "Healthy.mp3", "Healthy Title")
        repaired, _repaired_id = _second_track(service, seeded, "Repaired.mp3", "Repaired Title")
        repaired_bytes = _damage(service, repaired, "truncated_final_frame")
        healthy_bytes = healthy.read_bytes()
    confirmations: list[str] = []
    _accept_confirmations(monkeypatch, confirmations)
    window = _window(qtbot, seeded)
    real_batch = review_apply_controller.run_batch
    replacement = _different_audio(healthy_bytes)

    def change_healthy_after_repairs(*args: Any, **kwargs: Any) -> Any:
        batch = real_batch(*args, **kwargs)
        rewriter = window._create_ui_automation_service()
        try:
            _rewrite(rewriter, healthy, replacement)
        finally:
            close = getattr(rewriter, "close", None)
            if callable(close):
                close()
        return batch

    monkeypatch.setattr(review_apply_controller, "run_batch", change_healthy_after_repairs)
    revealed: list[tuple[Path, ...]] = []
    monkeypatch.setattr(window.library_page, "show_paths_in_review", revealed.append)

    window.review_apply_controller.start_bulk_apply(
        (seeded.source_path, healthy, repaired), scope="selected"
    )
    _idle(qtbot, window)

    banner = window.banners.banner("problem:Bulk Apply stopped")
    assert banner is not None
    text = banner.text()
    assert text.startswith("Bulk Apply wrote nothing: The approved change of Healthy.mp3 differs")
    assert "or a committed write requires recovery" not in text
    assert str(healthy) not in text
    (button,) = banner.action_buttons()
    button.click()
    assert revealed == [(healthy,)]
    # The repair was put back; the changed file is as it was changed.
    assert repaired.read_bytes() == repaired_bytes
    assert healthy.read_bytes() == replacement


def _approved(service: Any, seeded: Any, name: str, title: str, album: str | None) -> Path:
    """A copy of the seeded file, scanned, with one approved candidate (its title and album)."""

    from datetime import UTC, datetime
    from shutil import copyfile

    from beatneat.domain.identification import CandidateProposal

    path = seeded.source_path.with_name(name)
    copyfile(seeded.source_path, path)
    recording = f"12345678-1234-4234-9234-{zlib.crc32(name.encode('utf-8')):012d}"
    service.scan(selected_files=[path])
    with service.session_factory.begin() as session:
        candidate = IdentificationReviewRepository(session).replace_candidates(
            path,
            (
                CandidateProposal(
                    provider="musicbrainz",
                    provider_recording_id=recording,
                    provider_release_id=None,
                    title=title,
                    artist="Synthetic Artist",
                    album=album,
                    release_group_id=None,
                    release_date=None,
                    original_release_date=None,
                    edition=None,
                    source_url=None,
                    confidence_score=0.95,
                    rank=1,
                    query_summary="Synthetic candidate.",
                    retrieved_at=datetime.now(UTC),
                ),
            ),
        )[0]
    service.approve(path, candidate.id)
    return path


def test_both_routes_give_a_member_the_same_verdict_and_words(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An album the field write policies keep (an approval made before the policy changed): the
    automation service and the desktop leave out the same file for the same reason."""

    seeded, service = _seeded(tmp_path, "verdict-parity")
    with closing(service):
        album = inspect_media(seeded.source_path).metadata.album
        assert album
        same_a = _approved(service, seeded, "Same A.mp3", "Same A Title", album)
        same_b = _approved(service, seeded, "Same B.mp3", "Same B Title", album)
        changed = _approved(service, seeded, "Changed.mp3", "Changed Title", "Another Album")
        service.update_settings({"field_policy_album": "never_change"})
        selections = [
            {"path": str(path), "candidate_id": _selected(service, path)}
            for path in (same_a, changed, same_b)
        ]
        service_preview = service.preview_bulk_review_apply(selections)
    service_left_out = {Path(item["path"]): item["message"] for item in service_preview["refused"]}
    assert set(service_left_out) == {changed}

    window = _window(qtbot, seeded, field_policy_album="never_change")
    previews: list[BulkApplyPreflight] = []
    monkeypatch.setattr(
        window.review_apply_controller, "_present_bulk_apply_confirmation", previews.append
    )
    window.review_apply_controller.start_bulk_apply((same_a, changed, same_b), scope="selected")
    qtbot.waitUntil(lambda: window._file_preflight_thread is None, timeout=30_000)

    (desktop_preview,) = previews
    assert dict(desktop_preview.left_out) == service_left_out
    assert [member.manifest.source.path for member in desktop_preview.plan.members] == [
        same_a,
        same_b,
    ]


def test_a_library_folder_with_a_playlist_suffix_is_still_a_folder(tmp_path: Path) -> None:
    # Discovery names a missing saved library root a folder, whatever its name looks like.
    missing = tmp_path / "Music" / "Collection.m3u"
    moved = tmp_path / "Music2" / "Song.mp3"
    review = plan_playlist_review(
        [ScanRoot(missing, True)], {moved: moved.with_name("Song (new).mp3")}
    )
    (problem,) = review.problems
    assert problem.kind == "folder"
    # 0.8.64: the folder above it answers, so the folder no longer exists (with the next step).
    assert problem.display_document() == {
        "path": str(missing),
        "reason": MISSING_LIBRARY_FOLDER_REASON,
        "kind": "folder",
    }
    # The bound document is unchanged (confirmations and journals keep it).
    assert problem.document() == {"path": str(missing), "reason": problem.reason}
    fields = playlist_exception_dialog_fields([problem.display_document()])
    assert fields["details_problem"].startswith(
        "1 library folder couldn't be searched for playlists"
    )
    assert fields["required_acknowledgement"] == ""
    assert fields["extra_details_name"] == "Library folders the playlist search could not look in"
