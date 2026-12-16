"""0.8.65: Review's "Approve as is".

1. Approving a song with every Keep box ticked takes it out of Review as Up to date, exactly
   like "Approve as is". Before, it stayed in Review as approved with nothing to write.
2. With several songs selected that need no change, Approve confirms them all as is in one go;
   a song that turns out to have something to change is left out and named.

The single-song "Approve as is" is in ``tests/ui/test_v0865_review_approve_as_is.py``.
Invented names only.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1
from PySide6.QtWidgets import QPushButton
from sqlalchemy import select
from tests.ui.test_main_window import _seed_review_candidate
from tests.ui.test_v0865_review_approve_as_is import _library, _window

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import RootRepository
from beatneat.db.reviewer_decision_repository import (
    CONFIRMED_KEY,
    KEPT_AS_REVIEWED_REASON,
    ReviewerDecisionRepository,
)
from beatneat.domain.library import ScanRoot
from beatneat.ui import review_approvals_controller as approvals_module
from beatneat.ui.main_window import MainWindow


def _confirmed(session_factory: Any, record_id: int) -> bool:
    """Whether the song left Review confirmed as it is (identified, a confirmed keep)."""

    with session_factory() as session:
        inventory = session.get(InventoryRecordModel, record_id)
        assert inventory is not None
        intent = ReviewerDecisionRepository(session).track(record_id).intent
        return bool(
            inventory.review_state == "not_ready"
            and inventory.identification_state == "identified"
            and str(inventory.unresolved_reason).startswith(KEPT_AS_REVIEWED_REASON)
            and intent is not None
            and intent.kind == "keep"
            and intent.document.get(CONFIRMED_KEY) is True
        )


# -- 1. every Keep box ticked ----------------------------------------------------------------


def test_every_keep_box_ticked_approves_the_song_as_is(qtbot: Any, tmp_path: Path) -> None:
    session_factory, song, record_id = _library(tmp_path, proposed_title="Paper Boats (Live)")
    window = _window(qtbot, session_factory, tmp_path)
    approve = window.findChild(QPushButton, "approveProposalButton")
    assert approve.text() == "Approve"  # the title would change
    file_bytes = song.read_bytes()

    window.review_page.lock_title_field_checkbox.setChecked(True)  # Keep the current title

    assert approve.isEnabled() and approve.text() == "Approve as is"
    assert "Every proposed change is kept back" in approve.toolTip()
    # The status line says what the button does (it said "Approve to record that you are
    # keeping all current values").
    assert "Approve as is records" in window.review_page.review_action_status.text()
    approve.click()
    # Before, the approval recorded the kept tags with nothing to write, and the song stayed
    # in Review as approved.
    assert window.review_page.review_model.rowCount() == 0
    assert song.read_bytes() == file_bytes
    assert window.review_page.review_action_status.text().startswith("Approved as is")
    assert _confirmed(session_factory, record_id)


def test_a_keep_box_left_unticked_keeps_the_plain_approve(qtbot: Any, tmp_path: Path) -> None:
    session_factory, _song, _record = _library(tmp_path, proposed_title="Paper Boats (Live)")
    window = _window(qtbot, session_factory, tmp_path)

    window.review_page.lock_artist_field_checkbox.setChecked(True)  # the title still changes

    approve = window.findChild(QPushButton, "approveProposalButton")
    assert approve.text() == "Approve"


def test_every_keep_box_ticked_says_approve_as_is_while_a_server_holds_writing(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.65 verification: the server records Approve as is too (``review.approve_as_is``),
    so with every Keep ticked the button says so on a read-only desktop, as on a writer desktop.
    Before, it said Approve and the click recorded an approval that stayed in Review."""

    session_factory, _song, _record = _library(tmp_path, proposed_title="Paper Boats (Live)")
    window = _window(qtbot, session_factory, tmp_path)
    monkeypatch.setattr(window.writer_lease_controller, "tool_server_connected", lambda: True)

    window.review_page.lock_title_field_checkbox.setChecked(True)

    approve = window.findChild(QPushButton, "approveProposalButton")
    assert approve.text() == "Approve as is"
    assert "leaves Review as Up to date" in window.review_page.review_action_status.text()


# -- 2. several songs that need no change ----------------------------------------------------


def _songs(tmp_path: Path, proposals: dict[str, str]) -> tuple[Any, dict[str, tuple[Path, int]]]:
    """Invented songs by The Lamplighters on "Harbour Lights", each waiting in Review:
    ``proposals`` maps a file's own title to the title its proposal gives it."""

    library = tmp_path / "library"
    library.mkdir()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
    songs: dict[str, tuple[Path, int]] = {}
    for title, proposed in proposals.items():
        song = library / f"The Lamplighters - {title}.mp3"
        tags = ID3()
        tags.add(TIT2(encoding=3, text=[title]))
        tags.add(TPE1(encoding=3, text=["The Lamplighters"]))
        tags.add(TALB(encoding=3, text=["Harbour Lights"]))
        tags.save(song, v2_version=3)
        song.write_bytes(song.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
        record_id, _candidate = _seed_review_candidate(
            session_factory,
            song,
            title=proposed,
            artist="The Lamplighters",
            album="Harbour Lights",
            current_album="Harbour Lights",
        )
        status = song.stat()
        with session_factory.begin() as session:
            inventory = session.get(InventoryRecordModel, record_id)
            assert inventory is not None
            # As the last scan read the file.
            inventory.title = title
            inventory.artist = "The Lamplighters"
            inventory.size_bytes = status.st_size
            inventory.modified_time_ns = status.st_mtime_ns
        songs[title] = (song, record_id)
    return session_factory, songs


def _all_selected(qtbot: Any, session_factory: Any, tmp_path: Path) -> MainWindow:
    window = _window(qtbot, session_factory, tmp_path)
    window.review_page.review_table.selectAll()
    return window


_AS_THEY_ARE = {"Lantern Song": "Lantern Song", "Low Tide": "Low Tide", "Gull": "Gull"}


def test_several_songs_that_need_no_change_are_all_approved_as_is(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, songs = _songs(tmp_path, _AS_THEY_ARE)
    window = _all_selected(qtbot, session_factory, tmp_path)
    approve = window.findChild(QPushButton, "approveProposalButton")
    file_bytes = {title: song.read_bytes() for title, (song, _record) in songs.items()}

    # Before, Approve recorded three approvals with nothing to write, and the songs stayed in
    # Review as approved.
    assert approve.isEnabled() and approve.text() == "Approve 3 as is"
    assert "The selected songs need no changes" in approve.toolTip()
    approve.click()

    assert window.review_page.review_model.rowCount() == 0  # every one left Review
    status = window.review_page.review_action_status.text()
    assert status.startswith("Approved 3 tracks as they are") and "nothing was written" in status
    for title, (song, record_id) in songs.items():
        assert song.read_bytes() == file_bytes[title]
        assert _confirmed(session_factory, record_id), title


def test_a_selection_with_a_song_to_change_keeps_the_plain_approve(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, _songs_made = _songs(tmp_path, {**_AS_THEY_ARE, "Gull": "Gull (Live)"})
    window = _all_selected(qtbot, session_factory, tmp_path)

    approve = window.findChild(QPushButton, "approveProposalButton")
    assert approve.isEnabled() and approve.text() == "Approve"


def test_a_song_whose_file_changed_since_its_scan_is_left_out_and_named(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, songs = _songs(tmp_path, _AS_THEY_ARE)
    window = _all_selected(qtbot, session_factory, tmp_path)
    changed, changed_record = songs["Low Tide"]
    changed.write_bytes(changed.read_bytes() + b"more audio")  # after its scan

    window.findChild(QPushButton, "approveProposalButton").click()

    status = window.review_page.review_action_status.text()
    assert status.startswith("Approved 2 tracks as they are")
    assert f"left out 1 track ({changed.name})" in status
    assert "changed since it was last scanned" in status
    assert changed.name in window.review_page.review_action_status.toolTip()
    assert not _confirmed(session_factory, changed_record)
    assert all(
        _confirmed(session_factory, record_id)
        for title, (_song, record_id) in songs.items()
        if title != "Low Tide"
    )
    assert window.review_page.review_model.rowCount() == 1  # it still waits


def test_a_song_whose_proposal_changes_something_by_then_is_left_out_and_named(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, songs = _songs(tmp_path, _AS_THEY_ARE)
    window = _all_selected(qtbot, session_factory, tmp_path)
    approve = window.findChild(QPushButton, "approveProposalButton")
    assert approve.text() == "Approve 3 as is"
    song, record_id = songs["Gull"]
    with session_factory.begin() as session:  # the proposal changed after Review showed it
        candidate = session.scalars(
            select(IdentificationCandidateModel).where(
                IdentificationCandidateModel.inventory_record_id == record_id
            )
        ).one()
        candidate.title = "Gull (Live)"

    approve.click()

    status = window.review_page.review_action_status.text()
    assert status.startswith("Approved 2 tracks as they are")
    assert f"left out 1 track ({song.name})" in status
    assert "Its proposal changes something now" in status
    assert not _confirmed(session_factory, record_id)


def _gated_run(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Any, dict[str, tuple[Path, int]], MainWindow, threading.Event, list[Path]]:
    """Three songs approved as they are in the window's background job; the first one waits
    for ``gate`` (the songs each one started on are in ``calls``)."""

    session_factory, songs = _songs(tmp_path, _AS_THEY_ARE)
    window = _all_selected(qtbot, session_factory, tmp_path)
    gate = threading.Event()
    calls: list[Path] = []
    real = approvals_module.approve_as_is_if_nothing_changes

    def gated(session: Any, **options: Any) -> str:
        calls.append(options["path"])
        if len(calls) == 1:
            assert gate.wait(10)
        return real(session, **options)

    monkeypatch.setattr(approvals_module, "approve_as_is_if_nothing_changes", gated)
    window._defer_startup_work = True  # the approval runs in its background job
    window.findChild(QPushButton, "approveProposalButton").click()
    window._defer_startup_work = False
    qtbot.waitUntil(lambda: len(calls) == 1, timeout=5000)
    return session_factory, songs, window, gate, calls


def _held(job: Any) -> bool:
    return job.cancellation is not None and job.cancellation.wait_until_paused(timeout=0)


def test_approving_several_as_is_counts_and_pauses_between_songs(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, songs, window, gate, calls = _gated_run(qtbot, tmp_path, monkeypatch)
    job = window.review_approvals_controller.approval_job
    assert job.label == "Approving tracks as they are"
    assert job.can_pause() and job.can_cancel()

    assert job.pause()
    gate.set()
    qtbot.waitUntil(lambda: _held(job) and job.progress.done == 1, timeout=5000)
    assert len(calls) == 1  # held before the second song
    assert job.line().startswith("Paused") and "1 of 3 tracks" in job.line()
    assert "1 of 3" in window.review_page.review_progress.text()

    assert job.continue_()
    qtbot.waitUntil(lambda: not window.review_approvals_controller.busy(), timeout=5000)
    assert window.review_page.review_action_status.text().startswith(
        "Approved 3 tracks as they are"
    )
    assert all(_confirmed(session_factory, record_id) for _song, record_id in songs.values())
    # The approval job's own words and controls are back.
    assert job.label == "Recording an approval" and not job.controls.stop


def test_cancel_ends_approving_several_as_is_after_the_current_song(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, songs, window, gate, calls = _gated_run(qtbot, tmp_path, monkeypatch)
    job = window.review_approvals_controller.approval_job

    assert job.cancel()
    gate.set()
    qtbot.waitUntil(lambda: not window.review_approvals_controller.busy(), timeout=5000)

    assert len(calls) == 1
    status = window.review_page.review_action_status.text()
    assert status.startswith("Approved 1 track as it is")
    assert "cancelled · 2 tracks not approved" in status
    first = next(record_id for song, record_id in songs.values() if song == calls[0])
    assert [_confirmed(session_factory, record_id) for _song, record_id in songs.values()].count(
        True
    ) == 1
    assert _confirmed(session_factory, first)
    assert job.state == "idle" and not job.controls.stop
