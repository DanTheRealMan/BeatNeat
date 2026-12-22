"""Review Apply queue and cover status regressions with a synthetic library."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from PySide6.QtCore import QThread
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QListWidget, QPushButton, QTableView
from tests.ui.test_main_window import _seed_review_candidate
from tests.ui.test_v08xo_plex_after_writes import _accept, _record_plex, _seed, _window

from beatneat.application.artwork_mutation import ArtworkProvenance
from beatneat.application.artwork_service import ArtworkCandidate
from beatneat.application.saved_covers import saved_cover_for
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionTarget
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.ui.background_workers import ArtworkRequestToken, ScanCancellationToken
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_apply_controller import _QueuedReviewAction
from beatneat.ui.review_queue_index import STATE_COLUMN

_WAIT_MS = 60_000


def _cover_written(song: Path, expected: bytes) -> bool:
    try:
        cover = read_media_embedded_front_cover(song)
    except OSError:
        # Windows can briefly refuse the open while the writer replaces the song.
        return False
    return cover is not None and cover.data == expected


def _apply_with_a_cover_that_has_to_wait(
    qtbot: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    name: str,
    *,
    fail_tags: bool = False,
) -> MainWindow:
    """An approved row is applied with its cover; when the cover's turn comes its own file is
    being read by library processing, so the cover waits ("Cover waiting")."""

    seeded, session_factory = _seed(tmp_path, name, review_start_state="all")
    _record_plex(monkeypatch)
    _accept(monkeypatch)
    window = _window(qtbot, seeded, session_factory)
    queue = window.findChild(QTableView, "reviewQueueTable")
    picture_path = tmp_path / "Cover.png"
    picture = QImage(2, 2, QImage.Format.Format_RGB32)
    picture.fill(QColor("navy"))
    assert picture.save(str(picture_path))
    picture_bytes = picture_path.read_bytes()
    image = CoverArtImage(
        image_id=88,
        image_url="https://coverartarchive.org/release/invented/front",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )

    def choose_cover() -> None:
        selection = window.review_selection
        selection.artwork_candidate = ArtworkCandidate(image=image, thumbnail=None)
        selection.artwork_payload = ArtworkImageBytes(
            url=image.image_url,
            content_type="image/png",
            data=picture_bytes,
            width=2,
            height=2,
            final_url=image.image_url,
        )
        selection.artwork_provenance = ArtworkProvenance(
            provider_key=image.provider_key,
            provider_name=image.provider_name,
            candidate_id=str(image.image_id),
            context_id=seeded.candidate_id,
            expected_url=image.image_url,
            final_url=image.image_url,
            payload_sha256=hashlib.sha256(picture_bytes).hexdigest(),
        )

    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    queue.selectRow(0)
    choose_cover()
    window.findChild(QPushButton, "approveProposalButton").click()
    qtbot.waitUntil(lambda: not window.review_approvals_controller.busy(), timeout=_WAIT_MS)
    queue.selectRow(0)
    choose_cover()
    covers = window.artwork_apply_controller
    start_cover = covers.start_bundled_artwork_apply

    def try_cover_during_read() -> None:
        monkeypatch.setattr(covers, "start_bundled_artwork_apply", start_cover)
        source = window._pending_bundled_artwork_source
        assert source is not None
        window._library_processing_thread = QThread(window)
        window.library_processing_controller._library_processing_current_path = source
        start_cover()

    refused = Event()
    if fail_tags:
        from beatneat.application.metadata_mutation import (
            MetadataMutationError,
            MetadataMutationExecutor,
        )

        def fail(*_args: object, **_kwargs: object) -> None:
            refused.set()
            raise MetadataMutationError("The synthetic tag write was refused.")

        monkeypatch.setattr(MetadataMutationExecutor, "apply", fail)
    else:
        monkeypatch.setattr(covers, "start_bundled_artwork_apply", try_cover_during_read)
    window.findChild(QPushButton, "applySelectedChangesButton").click()
    if fail_tags:
        qtbot.waitUntil(refused.is_set, timeout=_WAIT_MS)
        qtbot.waitUntil(lambda: window._file_mutation_thread is None, timeout=_WAIT_MS)
        return window
    qtbot.waitUntil(lambda: window._last_file_receipt is not None, timeout=_WAIT_MS)
    qtbot.waitUntil(
        lambda: "Cover waiting" in window.review_page.review_action_status.text(),
        timeout=_WAIT_MS,
    )
    assert window._pending_bundled_artwork is not None
    return window


def test_a_waiting_cover_is_reported_or_completed_when_the_window_closes(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The fix keeps a refused cover pending and tries it again every quarter second, but
    only in memory. The job it waits for ends and the window closes before the next try (what
    happens when the owner closes during that job: the window waits for the job, then closes
    at once). The tags are written, the cover the owner confirmed is not, and nothing says so:
    closing counts queued Applies but not a waiting cover, and nothing is saved for the next
    start."""

    window = _apply_with_a_cover_that_has_to_wait(qtbot, monkeypatch, tmp_path, "cover-close")
    cover_status = window.review_page.cover_art_metadata_status
    try:
        # The read of the file ends, and the close the owner asked for goes ahead.
        window._library_processing_thread = None
        window.library_processing_controller._library_processing_current_path = None
        closed = window.close()

        told = " ".join((window.status_label.text(), cover_status.text()))
        assert (
            not closed  # closing waits for the cover
            or "embedded" in cover_status.text()  # or the cover was written first
            or ("cover" in window.status_label.text().lower())  # or closing says it is left
        ), f"closed with the confirmed cover unwritten; the window said: {told!r}"
    finally:
        window._library_processing_thread = None
        window.close()


@pytest.mark.parametrize("replace_source", [False, True], ids=["same-track", "replaced-track"])
def test_a_waiting_confirmed_cover_is_reported_on_close_and_retried_after_reopen(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, replace_source: bool
) -> None:
    window = _apply_with_a_cover_that_has_to_wait(qtbot, monkeypatch, tmp_path, "cover-close")
    receipt = window._last_file_receipt
    assert receipt is not None
    song = receipt.target_path
    review = window.review_queue_controller
    item = review.review_items_at((song,))[song]
    row = review.review_row_for_item(item)
    assert row is not None
    assert (
        window.review_page.review_model.item(row, STATE_COLUMN).text() == "Applied · Cover waiting"
    )
    with window._session_factory() as session:
        saved = saved_cover_for(session, song)
    assert saved is not None and saved.apply_operation_id == receipt.operation_id
    previous = read_media_embedded_front_cover(song)
    assert previous is None or previous.data != (tmp_path / "Cover.png").read_bytes()
    window._library_processing_thread = None
    window.library_processing_controller._library_processing_current_path = None
    assert window.close()
    assert "1 cover" in window.status_label.text().lower()

    if replace_source:
        # A same-size replacement looks unchanged to an inventory-only check.
        before = song.stat()
        data = song.read_bytes()
        song.write_bytes(data[:-1] + bytes((data[-1] ^ 1,)))
        os.utime(song, ns=(before.st_atime_ns, before.st_mtime_ns))
    expected = (tmp_path / "Cover.png").read_bytes()
    reopened = MainWindow(window._session_factory, cache_dir=window._cache_dir)
    qtbot.addWidget(reopened)
    try:
        if replace_source:
            qtbot.waitUntil(
                lambda: "changed" in reopened.review_page.cover_art_metadata_status.text().lower(),
                timeout=_WAIT_MS,
            )
            assert read_media_embedded_front_cover(song) == previous
        else:
            qtbot.waitUntil(lambda: _cover_written(song, expected), timeout=_WAIT_MS)
            qtbot.waitUntil(lambda: reopened._artwork_mutation_thread is None, timeout=_WAIT_MS)
            with reopened._session_factory() as session:
                assert saved_cover_for(session, song) is None
    finally:
        reopened.close()


def test_queued_approve_and_apply_leaves_another_tracks_cover_search_running(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, factory = _seed(tmp_path, "queued-cover-owner")
    _record_plex(monkeypatch)
    window = _window(qtbot, seeded, factory)
    controller = window.review_apply_controller
    queued = _QueuedReviewAction(
        (ReviewDecisionTarget(path=seeded.source_path, candidate_id=seeded.candidate_id),),
        "approve_and_apply",
        (),
    )
    controller._queued_review_actions.append(queued)
    window._cover_art_thread = QThread(window)
    window._cover_art_operation = "discovery"
    window._cover_art_cancellation = cancellation = ScanCancellationToken()
    window.artwork_lookup_controller._cover_art_request_token = ArtworkRequestToken(
        generation=0,
        operation="discovery",
        review_path=tmp_path / "Another track.mp3",
        review_candidate_id="another-candidate",
        release_id=None,
    )
    started = []
    monkeypatch.setattr(controller, "_start_recorded_queued_apply", started.append)
    try:
        controller._start_queued_review_action()
        assert started == [queued]
        assert window._queued_approve_and_apply_after_artwork_discovery is None
        assert not cancellation.is_cancelled()
    finally:
        window._cover_art_thread = None
        window._cover_art_cancellation = None
        window.close()


def test_the_waiting_cover_status_uses_middle_dots(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The waiting line reads "Cover waiting ? Song.mp3 ? starts when ...": the two middle
    dots of the other status lines became question marks in the source."""

    window = _apply_with_a_cover_that_has_to_wait(qtbot, monkeypatch, tmp_path, "cover-words")
    try:
        said = window.review_page.review_action_status.text()
        assert said.count(" · ") == 2, said
    finally:
        window._library_processing_thread = None
        window.close()


def test_queued_apply_of_an_approved_row_preserves_the_current_selection(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The ruling: the queue never moves the owner's selection. That now holds for a queued
    Approve & Apply. An Apply of an already approved row that had to queue (here: its file is
    being read) still selects its row again when its turn comes, taking the owner off the row
    they moved on to."""

    seeded, session_factory = _seed(
        tmp_path, "held-approval-and-selection", review_start_state="all"
    )
    queued_path = seeded.source_path
    queued_candidate = seeded.candidate_id
    other_path = tmp_path / "the-row-the-owner-moved-to.mp3"
    _record_plex(monkeypatch)
    _accept(monkeypatch)
    _seed_review_candidate(
        session_factory, other_path, title="Second title", artist="Two", album="B"
    )
    with session_factory.begin() as session:
        IdentificationReviewRepository(session).approve_candidates(
            (ReviewDecisionTarget(path=queued_path, candidate_id=queued_candidate),)
        )
    window = _window(qtbot, seeded, session_factory)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window._library_processing_thread = QThread(window)
    window.library_processing_controller._library_processing_current_path = queued_path
    started: list[tuple[Path, ...]] = []
    monkeypatch.setattr(
        window.review_apply_controller,
        "_start_file_preflight",
        lambda *_args, **kwargs: started.append(kwargs["protected_paths"]),
    )
    approvals = window.review_approvals_controller
    try:
        assert window.review_queue_controller.select_review_path(queued_path)
        window.review_apply_controller.apply_selected_file_changes()
        assert window.review_apply_controller.has_queued_review_actions()

        assert window.review_queue_controller.select_review_path(other_path)  # the owner moves on
        window.library_processing_controller._library_processing_current_path = None
        qtbot.waitUntil(lambda: started == [(queued_path,)], timeout=5_000)

        assert {target.path for target in approvals.selected_review_targets()} == {other_path}
    finally:
        window.review_apply_controller._review_action_timer.stop()
        window.review_apply_controller._queued_review_actions.clear()
        window._library_processing_thread = None
        window.close()


def test_failed_tag_apply_keeps_the_chosen_cover_for_the_next_apply(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    window = _apply_with_a_cover_that_has_to_wait(
        qtbot, monkeypatch, tmp_path, "cover-tags-refused", fail_tags=True
    )
    try:
        item = window.review_queue_controller.review_item_at_row(0)
        with window._session_factory() as session:
            saved = saved_cover_for(session, Path(item.path))
        assert saved is not None
        assert saved.sha256 == hashlib.sha256((tmp_path / "Cover.png").read_bytes()).hexdigest()
        assert saved.apply_operation_id is None
        assert window._last_file_receipt is None
    finally:
        qtbot.waitUntil(lambda: window._file_mutation_thread is None, timeout=_WAIT_MS)
        window.close()


def test_a_queued_approved_apply_asks_while_its_file_is_still_being_read(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, factory = _seed(
        tmp_path,
        "approved-click-confirm",
        review_start_state="all",
        apply_changes_immediately=False,
    )
    _record_plex(monkeypatch)
    with factory.begin() as session:
        IdentificationReviewRepository(session).approve_candidates(
            (ReviewDecisionTarget(path=seeded.source_path, candidate_id=seeded.candidate_id),)
        )
    window = _window(qtbot, seeded, factory)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    assert window.review_queue_controller.select_review_path(seeded.source_path)
    window._library_processing_thread = QThread(window)
    window.library_processing_controller._library_processing_current_path = seeded.source_path
    confirmations: list[bool] = []

    def confirm(*_args: object, **_kwargs: object) -> bool:
        confirmations.append(
            window.library_processing_controller._library_processing_current_path
            == seeded.source_path
        )
        return True

    monkeypatch.setattr("beatneat.ui.review_apply_controller.confirm_write", confirm)
    try:
        window.review_apply_controller.apply_selected_file_changes()
        qtbot.waitUntil(lambda: bool(confirmations), timeout=15_000)
        assert confirmations == [True]
        assert window._last_file_receipt is None
        window.library_processing_controller._library_processing_current_path = None
        qtbot.waitUntil(lambda: window._last_file_receipt is not None, timeout=_WAIT_MS)
        assert confirmations == [True]
    finally:
        window.library_processing_controller._library_processing_current_path = None
        window._library_processing_thread = None
        window.close()
