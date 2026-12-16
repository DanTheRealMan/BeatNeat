"""0.8.62: the desktop's Bulk Apply leaves out, in its one confirmation, a file the writer would
refuse, and writes the rest.

Example (synthetic): a batch with one MPEG Layer II file under an .mp3 name wrote the files before
it, stopped at it ("The source is not a verified MPEG Layer III stream") and put them back. The
single Apply rehearses its write before the confirmation; Bulk Apply now does the same for every
member that needs no repair first, with the saved choice for a file whose content does not match
its extension. It catches the writer refusals it can predict; the writer still checks each file.
"""

from __future__ import annotations

from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from shutil import copyfile

import pytest
from tests.ui.test_uat_workflow import _accept_confirmations

from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal
from beatneat.ui.main_window import MainWindow


def _approved_copy(
    service: AutomationService, seeded: UatSeedResult, name: str, title: str, recording: str
) -> Path:
    path = seeded.source_path.with_name(name)
    copyfile(seeded.source_path, path)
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
                    album="Synthetic Rehearsal",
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


def _as_layer_two(service: AutomationService, path: Path) -> bytes:
    """Keep the ID3v2 tag; the audio becomes MPEG-1 Layer II frames (an MP2 stream under an .mp3
    name), with the file's research and approval bound to the new bytes."""

    tagged = path.read_bytes()
    size = (tagged[6] << 21) | (tagged[7] << 14) | (tagged[8] << 7) | tagged[9]
    tag_end = 10 + size + (10 if tagged[5] & 0x10 else 0)
    prior = path.stat()
    path.write_bytes(tagged[:tag_end] + mpeg_frames(layer=2, frames=200))
    current = path.stat()
    with service.session_factory.begin() as session:
        repository = InventoryRepository(session)
        record = repository.get_by_path(path)
        assert record is not None
        repository.project_artwork_source_identity(
            path=path,
            size_bytes=current.st_size,
            modified_time_ns=current.st_mtime_ns,
            status="ok",
        )
        IdentificationWorkRepository(session).rebind_runs_to_source_snapshot(
            inventory_record_id=record.id,
            previous_size_bytes=prior.st_size,
            previous_modified_time_ns=prior.st_mtime_ns,
            size_bytes=current.st_size,
            modified_time_ns=current.st_mtime_ns,
        )
    return path.read_bytes()


def test_bulk_apply_leaves_out_a_file_the_writer_would_refuse_and_writes_the_rest(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-ui-rehearsal")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"backup_directory": str(seeded.backup_directory)})
        service.approve(seeded.source_path, seeded.candidate_id)
        second = _approved_copy(
            service,
            seeded,
            "Second source.mp3",
            "Second Title",
            "12345678-1234-4234-9234-123456789101",
        )
        layer2 = _approved_copy(
            service,
            seeded,
            "Layer two.mp3",
            "Layer Two Title",
            "12345678-1234-4234-9234-123456789102",
        )
        layer2_bytes = _as_layer_two(service, layer2)
    confirmations: list[str] = []
    _accept_confirmations(monkeypatch, confirmations)
    session_factory = create_session_factory(create_database(seeded.app_paths.database_path))
    window = MainWindow(
        session_factory, user_settings=UserSettings(backup_directory=str(seeded.backup_directory))
    )
    qtbot.addWidget(window)  # type: ignore[attr-defined]

    window.review_apply_controller.start_bulk_apply(
        (seeded.source_path, layer2, second), scope="selected"
    )
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window._file_preflight_thread is None and window._file_mutation_thread is None,
        timeout=20_000,
    )

    # The one confirmation names the file and the reason, once, with one full stop (0.8.63: the
    # conversion's name, no longer the writer's "not a verified MPEG Layer III stream").
    (confirmation,) = confirmations
    assert "Left out: " in confirmation and "Layer two.mp3" in confirmation
    assert "Convert it to a real MP3 first" in confirmation
    assert "not a verified MPEG Layer III stream" not in confirmation
    assert ".. It stays in Review" not in confirmation
    # The other two are written; the refused file is exactly as it was.
    titles = {inspect_media(path).metadata.title for path in seeded.media_directory.rglob("*.mp3")}
    assert {"Synthetic Verified Title", "Second Title"} <= titles
    assert layer2.read_bytes() == layer2_bytes
    assert "stopped" not in window.review_page.review_action_status.text()


def test_a_batch_that_wrote_nothing_after_its_repairs_says_only_that(
    qtbot: object, tmp_path: Path
) -> None:
    """A batch whose repairs were put back before any tag was written knows nothing changed:
    its banner says exactly that, never "No MP3 was changed, or a committed write requires
    recovery"."""

    from tests.ui.test_v0862_apply_failure_ui import _start, _window

    window = _window(qtbot, tmp_path)
    _start(window, files=3)
    message = (
        "Bulk Apply wrote nothing: The approved change differs once the file is repaired, so "
        "nothing was written. Preview again. Every repair was put back."
    )

    window.review_apply_controller._on_file_mutation_failed(message)

    banner = window.banners.banner("problem:Bulk Apply stopped")
    assert banner is not None and banner.tone == "danger"
    assert banner.text() == message
    assert "or a committed write requires recovery" not in banner.text()


def test_a_missing_library_folder_is_named_as_a_folder_not_a_playlist() -> None:
    """The confirmation said "1 local playlist can't be updated" for a saved library folder that
    no longer exists; its line now names a folder, and a playlist problem beside it is still
    counted as a playlist."""

    from beatneat.application.playlist_file_updates import LEAVE_PLAYLISTS_UNCHANGED
    from beatneat.ui.playlist_file_confirmation import (
        playlist_exception_dialog_fields,
        playlist_removal_dialog_fields,
    )

    folder = {
        "path": "C:/Music/Synthetic Artist/Gone Folder",
        "reason": "The library folder is no longer available.",
    }
    playlist = {"path": "C:/Music/B.m3u", "reason": "The playlist is read-only."}
    tick = f"tick \u201c{LEAVE_PLAYLISTS_UNCHANGED}\u201d"

    only_folder = playlist_exception_dialog_fields([folder])
    # 0.8.64: a folder the search could not look in is information; nothing to tick.
    folder_line = (
        "1 library folder couldn't be searched for playlists, so any playlists there weren't "
        "checked."
    )
    assert only_folder["details_problem"] == folder_line
    assert only_folder["required_acknowledgement"] == ""
    both = playlist_exception_dialog_fields([folder, playlist])
    assert both["details_problem"] == (
        f"1 local playlist can't be updated: {tick} to apply without changing it. {folder_line}"
    )
    assert both["required_acknowledgement"] == LEAVE_PLAYLISTS_UNCHANGED
    chosen = playlist_removal_dialog_fields(
        {"playlist_problems": [folder], "playlist_removal_choice": "leave_playlists"}
    )
    assert chosen["details_problem"] == folder_line
    assert chosen["required_acknowledgement"] == ""


def test_desktop_bulk_rehearsal_uses_the_saved_mismatch_choice_off_the_gui_thread(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The desktop passes the saved choice for a file whose content does not match its extension
    (here "leave"), as the automation service does, so both routes leave out the same file with
    the same words; the rehearsal runs on the preflight's worker, never on the window's thread."""

    from PySide6.QtCore import QThread
    from PySide6.QtWidgets import QApplication
    from tests.unit.automation.test_v0861_repair_on_apply import _second_track, _seeded

    from beatneat.application.write_readiness import WriteRefusal
    from beatneat.automation import service as service_module
    from beatneat.ui import review_apply_controller
    from beatneat.ui.review_records import BulkApplyPreflight

    seeded, service = _seeded(tmp_path, "bulk-preview-parity", content_mismatch_files="leave")
    with closing(service):
        keep, _keep_id = _second_track(service, seeded, "Other.mp3", "Other Track")
        refuse, refuse_id = _second_track(service, seeded, "Mismatch.mp3", "Mismatch Track")
        selections = [
            {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
            {"path": str(refuse), "candidate_id": refuse_id},
            {"path": str(keep), "candidate_id": _keep_id},
        ]
        calls: list[tuple[Path, str, bool]] = []
        app = QApplication.instance()
        assert app is not None
        gui_thread = app.thread()

        def rehearsal(
            path: Path, _values: object, *, content_mismatch_files: str = "rename"
        ) -> WriteRefusal | None:
            calls.append((path, content_mismatch_files, QThread.currentThread() == gui_thread))
            if path != refuse:
                return None
            return WriteRefusal(
                reason="not_writable_codec_mismatch",
                message=f"Synthetic codec refusal under '{content_mismatch_files}'.",
            )

        monkeypatch.setattr(service_module, "apply_write_refusal", rehearsal)
        service_preview = service.preview_bulk_review_apply(selections)

    calls.clear()
    monkeypatch.setattr(review_apply_controller, "apply_write_refusal", rehearsal)
    window = MainWindow(
        create_session_factory(create_database(seeded.app_paths.database_path)),
        user_settings=UserSettings(
            backup_directory=str(seeded.backup_directory), content_mismatch_files="leave"
        ),
    )
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    previews: list[BulkApplyPreflight] = []
    monkeypatch.setattr(
        window.review_apply_controller, "_present_bulk_apply_confirmation", previews.append
    )

    requested = (seeded.source_path, refuse, keep)
    window.review_apply_controller.start_bulk_apply(requested, scope="selected")
    qtbot.waitUntil(lambda: window._file_preflight_thread is None, timeout=20_000)  # type: ignore[attr-defined]

    (desktop_preview,) = previews
    assert [member.manifest.source.path for member in desktop_preview.plan.members] == [
        seeded.source_path,
        keep,
    ]
    assert desktop_preview.left_out == ((refuse, service_preview["refused"][0]["message"]),)
    assert service_preview["refused"][0]["message"] == "Synthetic codec refusal under 'leave'."
    assert calls == [(path, "leave", False) for path in requested]
