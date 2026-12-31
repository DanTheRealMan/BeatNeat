"""A real Review click may outlive a read, never the choice it was for."""

from contextlib import contextmanager
from dataclasses import replace as changed_row
from datetime import UTC, datetime
from pathlib import Path
from threading import Event

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton
from tests.integration.test_review_repository import _candidate, _inspected_file
from tests.ui.test_main_window import _seed_review_candidate
from tests.ui.test_v0833a_responsive_review import _settled
from tests.ui.test_v0865_review_approve_as_is_owner import _confirmed

import beatneat.ui.review_apply_controller as applying
import beatneat.ui.review_approvals_controller as approvals_module
import beatneat.ui.review_fields_controller as fields
import beatneat.ui.review_queue_controller as queue_module
import beatneat.ui.review_selection_controller as selection
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.config import UserSettings
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ReviewDecisionValues,
)
from beatneat.domain.identification import CandidateProposal
from beatneat.domain.pipeline import RECORDING_CHECK_PENDING
from beatneat.domain.scope import ScanRoot
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def _open(qtbot, tmp_path, *, deferred=True, as_is=(), **settings):
    root = tmp_path / "library"
    root.mkdir()
    backup = tmp_path / "backups"
    backup.mkdir()
    factory = create_session_factory(create_database(tmp_path / "songs.sqlite3"))
    with factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=root, recursive=True), available=True)
    songs = [root / f"song{i}.mp3" for i in range(3)]
    for i, song in enumerate(songs):
        tags = ID3()
        tags.add(TIT2(encoding=3, text=[f"Original {i}"]))
        if i in as_is:
            tags.add(TPE1(encoding=3, text=["Artist"]))
            tags.add(TALB(encoding=3, text=["Album"]))
        tags.save(song, v2_version=3)
        song.write_bytes(song.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
        record_id, _ = _seed_review_candidate(
            factory,
            song,
            title=f"Original {i}" if i in as_is else f"Proposed {i}",
            album="Album",
            current_album="Album" if i in as_is else None,
            with_run=True,
            include_alternative=True,
        )
        if i in as_is:
            with factory.begin() as session:
                row = session.get(InventoryRecordModel, record_id)
                row.title, row.artist = f"Original {i}", "Artist"
    window = MainWindow(
        factory,
        user_settings=UserSettings(
            review_start_state="all", backup_directory=str(backup), **settings
        ),
        defer_startup_work=deferred,
    )
    qtbot.addWidget(window)
    window.resize(1366, 768)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    qtbot.waitUntil(lambda: _settled(window, len(songs)), timeout=15000)
    assert window.review_queue_controller.select_review_path(songs[0])
    _idle(qtbot, window)
    assert window.review_page.approve_button.isEnabled()
    return window, songs


def _idle(qtbot, window):
    qtbot.waitUntil(
        lambda: (
            not window.review_selection_controller.selection_pending
            and not window.review_fields_controller.waiting_for_folder()
            and not window.review_queue_controller._review_queue_runner.busy
            and not window.review_approvals_controller.busy()
        ),
        timeout=15000,
    )


def _history(window):
    with window._session_factory() as session:
        return IdentificationReviewRepository(session).list_decision_history(limit=10, offset=0)


@contextmanager
def _hold(monkeypatch):
    entered, release = Event(), Event()
    read = selection.read_review_selection

    def blocked(*args, **kwargs):
        entered.set()
        assert release.wait(15)
        return read(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(selection, "read_review_selection", blocked)
        try:
            yield entered
        finally:
            release.set()


def _refresh(qtbot, window):
    controller = window.review_selection_controller
    generation = controller._selection_generation
    window.review_queue_controller.reload_review_queue()
    qtbot.waitUntil(lambda: controller._selection_generation > generation, timeout=10000)


def _press(qtbot, window, key):
    table = window.review_page.review_table
    table.setFocus()
    qtbot.keyClick(table, key)


def _edit(qtbot, window):
    page = window.review_page
    assert page.approve_values_action.isEnabled()
    _press(qtbot, window, Qt.Key.Key_C)
    title = window.findChild(QLineEdit, "reviewEditTitle")
    assert title.isVisible()
    title.selectAll()
    qtbot.keyClicks(title, "My title")
    qtbot.keyClicks(page.review_inline_values.note, "My correction")
    assert page.approve_button.isEnabled()
    assert page.approve_button.text() == "Approve with my values"
    return title


@pytest.mark.parametrize("ambiguous", [False, True])
def test_a_waiting_click_requires_one_winner_per_song(tmp_path, ambiguous):
    engine = create_database(tmp_path / "songs.sqlite3")
    try:
        factory = create_session_factory(engine)
        first, second = tmp_path / "first.mp3", tmp_path / "second.mp3"
        for song in (first, second):
            _inspected_file(factory, song)

        def proposal(name, score):
            return changed_row(
                _candidate(),
                title=name,
                provider_recording_id=name,
                provider_release_id=name,
                rank=1,
                confidence_score=score,
                recording_confidence_score=score,
            )

        with factory.begin() as session:
            repo = IdentificationReviewRepository(session)
            (a,) = repo.replace_candidates(first, (proposal("First", 0.98),))
            options = (proposal("Second", 0.96),)
            if ambiguous:
                # Below the first two rows in queue order, but also rank one without a run.
                options += (proposal("Extra", 0.40),)
            candidates = repo.replace_candidates(second, options)
            b = next(row for row in candidates if row.title == "Second")
        waiting = frozenset(
            ((a.inventory_record_id, str(first), a.id), (b.inventory_record_id, str(second), b.id))
        )
        load = selection.read_review_selection(
            factory, generation=1, path=str(first), waiting_rows=waiting
        )
        assert load.selection_changed is ambiguous
        assert (load.details is None) is ambiguous
    finally:
        engine.dispose()


def test_two_runless_rank_one_proposals_do_not_authorize_a_selection(tmp_path):
    engine = create_database(tmp_path / "songs.sqlite3")
    try:
        factory = create_session_factory(engine)
        song = tmp_path / "ambiguous.mp3"
        _inspected_file(factory, song)
        with factory.begin() as session:
            proposals = tuple(
                changed_row(
                    _candidate(),
                    title=name,
                    provider_recording_id=name,
                    provider_release_id=name,
                    rank=1,
                )
                for name in ("First", "Other")
            )
            candidates = IdentificationReviewRepository(session).replace_candidates(song, proposals)
        for choice in (None, candidates[0].id):
            load = selection.read_review_selection(
                factory, generation=1, path=str(song), candidate_id=choice
            )
            assert len(load.candidates) == 2
            assert load.selection_changed and load.details is None
    finally:
        engine.dispose()


@pytest.mark.parametrize(("release", "expected"), [(0.42, "Second"), (0.44, "First")])
def test_approve_uses_the_queue_winner_at_the_release_floor(qtbot, tmp_path, release, expected):
    window, songs = _open(qtbot, tmp_path)
    queue = window.review_queue_controller
    song = songs[1]
    now = datetime.now(UTC)
    proposals = tuple(
        CandidateProposal(
            provider="synthetic",
            provider_recording_id=str(rank),
            provider_release_id=f"release-{rank}",
            title=title,
            artist="Artist",
            album=f"Album {rank}",
            release_group_id=None,
            release_date=None,
            original_release_date=None,
            edition=None,
            source_url=None,
            confidence_score=score,
            recording_confidence_score=score,
            release_confidence_score=album_score,
            rank=rank,
            query_summary="Synthetic",
            retrieved_at=now,
        )
        for rank, title, score, album_score in (
            (1, "First", 0.96, release),
            (2, "Second", 0.76, 0.72),
        )
    )
    with window._session_factory.begin() as session:
        work = IdentificationWorkRepository(session)
        run = work.begin_identification_run(
            inventory_record_id=queue.review_items_at((song,))[song].inventory_record_id,
            resolver_version="1",
            scoring_policy_version="1",
            now=now,
        )
        IdentificationReviewRepository(session).replace_candidates(
            song, proposals, identification_run_id=run.id
        )
        work.finish_identification_run(
            run.id, status="completed", final_disposition="review_required", summary="Two", now=now
        )
    queue.reload_review_queue()
    _idle(qtbot, window)
    row = queue.review_items_at((song,))[song]
    assert row.proposed_title == expected
    assert queue.select_review_path(song)
    _idle(qtbot, window)
    page = window.review_page
    assert page.approve_button.isEnabled(), page.review_action_status.text()
    assert page.reject_button.isEnabled() and page.approve_values_action.isEnabled()
    assert page.proposed_title_value.text() == expected
    assert page.review_candidate_combo.count() == 2
    _press(qtbot, window, Qt.Key.Key_A)
    _idle(qtbot, window)
    (decision,) = _history(window)
    assert (decision.path, decision.candidate_id) == (song, row.top_candidate_id)
    assert (decision.decision, decision.proposed_title) == ("approved", expected)


@pytest.mark.parametrize("action", ["wait", "mouse", "change title", "change note", "cancel"])
def test_approval_is_for_the_visible_draft(qtbot, tmp_path, monkeypatch, action):
    window, songs = _open(qtbot, tmp_path)
    page = window.review_page
    title = _edit(qtbot, window)
    editor = page.review_inline_values
    with _hold(monkeypatch) as entered:
        _refresh(qtbot, window)
        qtbot.waitUntil(entered.is_set)
        assert title.isVisible() and title.text() == "My title"
        if action != "mouse":
            _press(qtbot, window, Qt.Key.Key_A)
            assert window.review_selection_controller._after_shown
        if action == "change title":
            title.setText("Other title")
        if action == "change note":
            editor.note.setText("Other note")
        if action == "cancel":
            qtbot.mouseClick(editor.cancel_button, Qt.MouseButton.LeftButton)
        _refresh(qtbot, window)
        assert not _history(window)
    _idle(qtbot, window)
    if action == "mouse":
        assert title.isVisible() and page.approve_button.isEnabled()
        assert page.approve_button.text() == "Approve with my values"
        qtbot.mouseClick(page.approve_button, Qt.MouseButton.LeftButton)
        _idle(qtbot, window)
    if action in {"wait", "mouse"}:
        (decision,) = _history(window)
        assert (decision.path, decision.decision) == (songs[0], "approved")
        assert (decision.proposed_title, decision.reason) == ("My title", "My correction")
    else:
        assert not _history(window)
        assert page.review_action_status.text() == "The selection changed. Select the songs again."
        if action != "cancel":
            assert title.isVisible()
            assert title.text() == ("Other title" if action == "change title" else "My title")
            assert editor.note.text() == (
                "Other note" if action == "change note" else "My correction"
            )


@pytest.mark.parametrize("key", [Qt.Key.Key_A, Qt.Key.Key_K, Qt.Key.Key_C])
def test_a_replacement_needs_a_fresh_selection(qtbot, tmp_path, monkeypatch, key):
    window, songs = _open(qtbot, tmp_path)
    queue = window.review_queue_controller
    page = window.review_page
    with _hold(monkeypatch) as entered:
        assert queue.select_review_path(songs[1])
        qtbot.waitUntil(entered.is_set)
        _press(qtbot, window, key)
        assert window.review_selection_controller._after_shown
        _seed_review_candidate(
            window._session_factory, songs[1], title="Replacement", with_run=True
        )
    _idle(qtbot, window)
    assert not _history(window)
    assert page.review_action_status.text() == "The selection changed. Select the songs again."
    assert not page.approve_button.isEnabled()
    assert not page.reject_button.isEnabled()
    assert not page.approve_values_action.isEnabled()
    qtbot.mouseClick(page.approve_button, Qt.MouseButton.LeftButton)
    assert not _history(window)
    assert any(queue.review_item_at_row(i).proposed_title == "Replacement" for i in range(3))
    assert queue.select_review_path(songs[1])
    _idle(qtbot, window)
    assert page.proposed_title_value.text() == "Replacement"
    assert page.approve_button.isEnabled()
    qtbot.mouseClick(page.approve_button, Qt.MouseButton.LeftButton)
    _idle(qtbot, window)
    (decision,) = _history(window)
    assert (decision.path, decision.proposed_title) == (songs[1], "Replacement")


@pytest.mark.parametrize("action", ["mouse", "sync", "approve", "keep", "correct", "switch"])
def test_picker_keeps_the_chosen_proposal(qtbot, tmp_path, monkeypatch, action):
    window, songs = _open(qtbot, tmp_path, deferred=action != "sync")
    page = window.review_page
    picker = page.review_candidate_combo
    assert picker.count() == 2 and picker.isEnabled()
    chosen = picker.itemData(1)
    if action in {"mouse", "sync"}:
        picker.setFocus()
        qtbot.keyClick(picker, Qt.Key.Key_End)
        _idle(qtbot, window)
        assert page.proposed_title_value.text() == "Alternative candidate"
        assert page.approve_button.isEnabled()
        assert page.reject_button.isEnabled()
        assert page.approve_values_action.isEnabled()
        qtbot.mouseClick(page.approve_button, Qt.MouseButton.LeftButton)
    else:
        with _hold(monkeypatch) as entered:
            picker.setCurrentIndex(1)
            qtbot.waitUntil(entered.is_set)
            key = {"keep": Qt.Key.Key_K, "correct": Qt.Key.Key_C}.get(action, Qt.Key.Key_A)
            _press(qtbot, window, key)
            assert window.review_selection_controller._after_shown
            if action == "switch":
                picker.setCurrentIndex(0)
            elif action == "approve":
                _refresh(qtbot, window)
                _refresh(qtbot, window)
    _idle(qtbot, window)
    if action == "switch":
        assert not _history(window)
        assert picker.currentIndex() == 0
        assert page.review_action_status.text() == "The selection changed. Select the songs again."
    elif action == "correct":
        assert not _history(window)
        assert page.review_inline_values.target.candidate_id == chosen
        assert window.findChild(QLineEdit, "reviewEditTitle").text() == "Alternative candidate"
    else:
        (decision,) = _history(window)
        assert (decision.path, decision.candidate_id) == (songs[0], chosen)
        assert decision.proposed_title == "Alternative candidate"
        assert decision.decision == ("kept_unresolved" if action == "keep" else "approved")


@pytest.mark.parametrize("change", ["same", "first", "second", "second without refresh"])
def test_waiting_approval_checks_every_row(qtbot, tmp_path, monkeypatch, change):
    window, songs = _open(qtbot, tmp_path)
    queue = window.review_queue_controller
    page = window.review_page
    paths = tuple(Path(queue.review_item_at_row(i).path) for i in (1, 2))
    clicked = []
    page.approve_button.clicked.connect(lambda: clicked.append(True))
    with _hold(monkeypatch) as entered:
        assert queue.select_review_paths(paths)
        qtbot.waitUntil(entered.is_set)
        _press(qtbot, window, Qt.Key.Key_A)
        assert window.review_selection_controller._after_shown
        if change != "same":
            path = paths[0 if change == "first" else 1]
            _seed_review_candidate(
                window._session_factory, path, title="Replacement", with_run=True
            )
        if change == "second without refresh":
            window.review_selection_controller.on_review_selection_changed()
        else:
            _refresh(qtbot, window)
    _idle(qtbot, window)
    if change == "same":
        assert clicked == [True]
        assert {(d.path, d.proposed_title) for d in _history(window)} == {
            (path, f"Proposed {songs.index(path)}") for path in paths
        }
    else:
        assert not _history(window)
        assert not clicked
        assert page.review_action_status.text() == "The selection changed. Select the songs again."


@pytest.mark.parametrize("replace", [True, False])
def test_apply_never_opens_for_a_replacement_approval(qtbot, tmp_path, monkeypatch, replace):
    window, songs = _open(qtbot, tmp_path)
    song = songs[0]
    original = song.read_bytes()
    qtbot.mouseClick(window.review_page.approve_button, Qt.MouseButton.LeftButton)
    _idle(qtbot, window)
    (approved,) = _history(window)
    assert approved.path == song and approved.decision == "approved"
    assert window.review_queue_controller.select_review_path(songs[1])
    _idle(qtbot, window)
    button = window.review_workspace.apply_bar.apply_button
    assert button.isEnabled()
    dialogs = []

    def decline():
        dialog = QApplication.activeModalWidget()
        if dialog:
            dialogs.append(window.review_selection.candidate_id)
            dialog.reject()

    timer = QTimer(window)
    timer.timeout.connect(decline)
    timer.start(30)
    with _hold(monkeypatch) as entered:
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(entered.is_set)
        assert window.review_selection_controller._after_shown
        if replace:
            _, candidate_id = _seed_review_candidate(
                window._session_factory, song, title="Replacement", with_run=True
            )
            with window._session_factory.begin() as session:
                IdentificationReviewRepository(session).approve_candidate(song, candidate_id)
        _refresh(qtbot, window)
    _idle(qtbot, window)
    qtbot.waitUntil(lambda: window._file_preflight_thread is None)
    if replace:
        assert not dialogs
        assert (
            window.review_page.review_action_status.text()
            == "The selection changed. Select the songs again."
        )
    else:
        qtbot.waitUntil(lambda: bool(dialogs))
        assert dialogs == [approved.candidate_id]
    timer.stop()
    assert song.read_bytes() == original


@pytest.mark.parametrize(
    "group", ["pending", "mixed", "alternative", "moved", "mixed changed", "row changed"]
)
def test_combined_apply_waits_for_the_original_proposals(qtbot, tmp_path, monkeypatch, group):
    window, songs = _open(qtbot, tmp_path)
    queue = window.review_queue_controller
    approvals = window.review_approvals_controller
    page = window.review_page
    if group.startswith("mixed"):
        window.approve_selected_candidate()
        _idle(qtbot, window)
        assert len(_history(window)) == 1
    if group == "alternative":
        page.review_candidate_combo.setCurrentIndex(1)
    else:
        assert queue.select_review_paths(tuple(songs[:2]))
    _idle(qtbot, window)
    expected = set(approvals.selected_review_targets())
    assert len(expected) == (1 if group == "alternative" else 2)
    started = []
    monkeypatch.setattr(
        window.review_apply_controller,
        "apply_review_selection",
        lambda: started.append(set(approvals.selected_review_targets())),
    )
    record = IdentificationReviewRepository.approve_candidates
    entered, release = Event(), Event()

    def blocked(*args, **kwargs):
        entered.set()
        assert release.wait(15)
        return record(*args, **kwargs)

    monkeypatch.setattr(IdentificationReviewRepository, "approve_candidates", blocked)
    try:
        approvals.approve_and_apply_selected()
        qtbot.waitUntil(entered.is_set, timeout=10000)
        assert not started
        if group == "moved":
            assert queue.select_review_path(songs[2])
        if group in {"mixed changed", "row changed"}:
            changed = songs[1] if group == "row changed" else songs[0]
            queue.replace_loaded_rows(
                (changed,), lambda row: changed_row(row, top_candidate_id="replacement")
            )
    finally:
        release.set()
    _idle(qtbot, window)
    assert {(d.path, d.candidate_id) for d in _history(window)} == {
        (t.path, t.candidate_id) for t in expected
    }
    if group in {"moved", "mixed changed", "row changed"}:
        assert window._pending_review_continuation is None
        assert not started
        if group == "moved":
            assert window.review_selection.review_path == songs[2]
        if group == "row changed":
            row = queue.review_items_at((songs[1],))[songs[1]]
            assert row.review_state == "required" and row.top_candidate_id == "replacement"
    else:
        qtbot.waitUntil(lambda: bool(started), timeout=5000)
        assert started == [expected]


def _mixed_selection(qtbot, window, songs):
    window.approve_selected_candidate()
    _idle(qtbot, window)
    assert len(_history(window)) == 1
    assert window.review_queue_controller.select_review_paths(tuple(songs))
    _idle(qtbot, window)
    assert window.review_page.approve_and_apply_button.isEnabled()


@pytest.mark.parametrize(
    "action",
    [
        "decline",
        "accept",
        "switch",
        "failed",
        "render",
        "close",
        "replaced",
        "damaged",
        "recording",
        "refresh",
    ],
)
def test_mixed_click_waits_for_the_pending_folder(qtbot, tmp_path, monkeypatch, action):
    window, songs = _open(
        qtbot,
        tmp_path,
        path_update_mode="standardized",
        naming_template="{album_artist}/{album}< ({edition})>/{title}.mp3",
        as_is=(1,) if action == "render" else (),
    )
    _mixed_selection(qtbot, window, songs[:2])
    originals = [song.read_bytes() for song in songs]
    started, resume = Event(), Event()
    read = fields.with_album_parts
    asked = []

    def delayed(*args, **kwargs):
        started.set()
        assert resume.wait(15)
        if action == "failed":
            raise OSError("Album comparison unavailable")
        return read(*args, **kwargs)

    def confirm(_w, spec, **kw):
        assert [song.read_bytes() for song in songs] == originals
        asked.append(spec)
        return action == "accept"

    monkeypatch.setattr(fields, "with_album_parts", delayed)
    monkeypatch.setattr(applying, "confirm_write", confirm)
    try:
        window.review_page.approve_and_apply_button.click()
        qtbot.waitUntil(started.is_set, timeout=10000)
        assert window.review_fields_controller.waiting_for_folder()
        assert not asked and len(_history(window)) == 1
        if action == "render":

            def invalid_path(*args, **kwargs):
                raise fields.NamingError("Cannot fit filename")

            monkeypatch.setattr(fields, "render_relative_media_path", invalid_path)
        if action == "switch":
            assert window.review_queue_controller.select_review_path(songs[2])
        elif action == "recording":
            record_id = window.review_queue_controller.review_items_at((songs[1],))[
                songs[1]
            ].inventory_record_id
            with window._session_factory.begin() as session:
                session.get(
                    InventoryRecordModel, record_id
                ).unresolved_reason = RECORDING_CHECK_PENDING
        elif action == "refresh":
            previous = window.review_selection.render_epoch
            window.review_queue_controller.reload_review_queue(after_write=False)
            qtbot.waitUntil(
                lambda: (
                    window.review_selection.render_epoch > previous
                    and not window.review_selection_controller.selection_pending
                ),
                timeout=10000,
            )
        elif action == "damaged":
            window.review_queue_controller.replace_loaded_rows(
                (songs[1],), lambda row: changed_row(row, damaged_source=True)
            )
        elif action == "replaced":
            window.review_queue_controller.replace_loaded_rows(
                (songs[1],),
                lambda row: changed_row(row, review_state="approved", candidate_status="selected"),
            )
        elif action == "close":
            assert window.close()
    finally:
        resume.set()
    if action == "render":
        qtbot.waitUntil(
            lambda: window.review_page.target_path_preview_value.text().startswith("Unavailable")
        )
        assert window.review_fields_controller.waiting_for_folder()
        assert not window.review_page.approve_and_apply_button.isEnabled()
        assert not window.review_approvals_controller.busy()
        assert not asked and len(_history(window)) == 1
        assert [song.read_bytes() for song in songs] == originals
        return
    if action == "failed":
        qtbot.waitUntil(
            lambda: (
                window.review_page.target_path_preview_value.text()
                == fields.review_text.QUEUE_LOAD_FAILED()
            )
        )
        monkeypatch.setattr(fields, "with_album_parts", read)
        assert window.review_queue_controller.select_review_path(songs[2])
    _idle(qtbot, window)
    if action == "refresh":
        assert window.review_page.review_action_status.text() == fields.LIBRARY_EDIT_SELECTION()
        assert not asked and len(_history(window)) == 1
        assert [song.read_bytes() for song in songs] == originals
        return
    if action in {"switch", "failed", "close", "replaced", "damaged", "recording"}:
        QApplication.processEvents()
        if action == "recording":
            with window._session_factory() as session:
                assert (
                    session.get(InventoryRecordModel, record_id).unresolved_reason
                    == RECORDING_CHECK_PENDING
                )
        assert window._file_preflight_thread is None
        assert not asked and len(_history(window)) == 1
        assert window._pending_review_continuation is None
        assert [song.read_bytes() for song in songs] == originals
        return
    qtbot.waitUntil(lambda: bool(asked), timeout=10000)
    qtbot.waitUntil(
        lambda: window._file_preflight_thread is None and window._file_mutation_thread is None,
        timeout=30000,
    )
    _idle(qtbot, window)
    assert len(asked) == 1 and len(_history(window)) == 2
    if action == "accept":
        assert sorted(str(ID3(path)["TIT2"]) for path in songs[0].parent.rglob("*.mp3")) == [
            "Original 2",
            "Proposed 0",
            "Proposed 1",
        ]
        assert songs[2].read_bytes() == originals[2]
    else:
        assert [song.read_bytes() for song in songs] == originals


@pytest.mark.parametrize("unchanged", [(1,), (1, 2)])
@pytest.mark.parametrize("accept", [False, True])
def test_mixed_click_only_writes_previously_approved_after_as_is(
    qtbot, tmp_path, monkeypatch, unchanged, accept
):
    window, songs = _open(qtbot, tmp_path, path_update_mode="keep_current", as_is=unchanged)
    originals = [song.read_bytes() for song in songs]
    _mixed_selection(qtbot, window, songs[: 1 + len(unchanged)])
    rows = window.review_queue_controller.review_items_at(tuple(songs))
    asked = []

    def confirm(_w, spec, **kw):
        assert [song.read_bytes() for song in songs] == originals
        asked.append(spec)
        return accept

    monkeypatch.setattr(applying, "confirm_write", confirm)
    window.review_page.approve_and_apply_button.click()
    _idle(qtbot, window)
    assert len(_history(window)) == 1 + len(unchanged)
    qtbot.waitUntil(lambda: bool(asked), timeout=10000)
    qtbot.waitUntil(
        lambda: window._file_preflight_thread is None and window._file_mutation_thread is None,
        timeout=30000,
    )
    _idle(qtbot, window)
    assert len(asked) == 1
    for index in unchanged:
        assert _confirmed(window._session_factory, rows[songs[index]].inventory_record_id)
    if accept:
        assert str(ID3(songs[0])["TIT2"]) == "Proposed 0"
    else:
        assert songs[0].read_bytes() == originals[0]
    assert [song.read_bytes() for song in songs[1:]] == originals[1:]


@pytest.mark.parametrize("deferred", [False, True])
def test_mixed_click_keeps_both_existing_approvals_in_the_write(
    qtbot, tmp_path, monkeypatch, deferred
):
    window, songs = _open(
        qtbot, tmp_path, deferred=deferred, path_update_mode="keep_current", as_is=(2,)
    )
    originals = [song.read_bytes() for song in songs]
    queue = window.review_queue_controller
    assert queue.select_review_paths(tuple(songs[:2]))
    _idle(qtbot, window)
    window.approve_selected_candidate()
    _idle(qtbot, window)
    assert len(_history(window)) == 2
    assert queue.select_review_paths(tuple(songs))
    _idle(qtbot, window)
    asked = []
    monkeypatch.setattr(applying, "confirm_write", lambda w, spec, **kw: asked.append(spec) or True)
    window.review_page.approve_and_apply_button.click()
    qtbot.waitUntil(lambda: bool(asked), timeout=10000)
    qtbot.waitUntil(
        lambda: window._file_preflight_thread is None and window._file_mutation_thread is None,
        timeout=30000,
    )
    _idle(qtbot, window)
    assert len(asked) == 1
    assert [str(ID3(song)["TIT2"]) for song in songs[:2]] == ["Proposed 0", "Proposed 1"]
    assert songs[2].read_bytes() == originals[2]
    assert (
        BulkFileTransactionEventStore(window._session_factory).latest_undoable_apply() is not None
    )


@pytest.mark.parametrize("action", ["switch", "cancel", "changed", "warning", "back", "reload"])
def test_interrupted_mixed_click_cannot_start_apply_after_as_is(
    qtbot, tmp_path, monkeypatch, action
):
    single = action in {"switch", "warning", "back", "reload"}
    window, songs = _open(
        qtbot, tmp_path, path_update_mode="keep_current", as_is=(1,) if single else (1, 2)
    )
    _mixed_selection(qtbot, window, songs[:2] if single else songs)
    if action == "changed":
        songs[2].write_bytes(songs[2].read_bytes() + b"changed after scan")
    originals = [song.read_bytes() for song in songs]
    entered, release = Event(), Event()
    name = "approve_as_is" if single else "approve_as_is_if_nothing_changes"
    module = queue_module if action == "reload" else approvals_module
    if action == "reload":
        name = "read_queue_rows"
    record = getattr(module, name)
    asked = []

    def delayed(*args, **kwargs):
        entered.set()
        assert release.wait(15)
        return record(*args, **kwargs)

    monkeypatch.setattr(module, name, delayed)
    monkeypatch.setattr(
        applying, "confirm_write", lambda w, spec, **kw: asked.append(spec) or False
    )
    try:
        window.review_page.approve_and_apply_button.click()
        qtbot.waitUntil(entered.is_set, timeout=10000)
        if action in {"switch", "back", "reload"}:
            assert window.review_queue_controller.select_review_path(songs[2])
            if action != "switch":
                assert window.review_queue_controller.select_review_path(songs[1])
        elif action == "warning":
            window.review_queue_controller.replace_loaded_rows(
                (songs[0],), lambda row: changed_row(row, recording_check_pending=True)
            )
        elif action == "cancel":
            assert window.review_approvals_controller.approval_job.cancel()
    finally:
        release.set()
    _idle(qtbot, window)
    qtbot.waitUntil(lambda: not window.review_queue_controller.review_refresh_holds())
    _idle(qtbot, window)
    QApplication.processEvents()
    assert not asked and window._file_preflight_thread is None
    assert window._pending_review_continuation is None
    assert len(_history(window)) == 2
    if action == "switch":
        assert window.review_selection.review_path == songs[2]
    assert [song.read_bytes() for song in songs] == originals


@pytest.mark.parametrize("accept", [False, True])
def test_desktop_combined_apply_asks_once_for_the_mixed_group(qtbot, tmp_path, monkeypatch, accept):
    window, songs = _open(qtbot, tmp_path, path_update_mode="keep_current")
    originals = [song.read_bytes() for song in songs]
    factory = window._session_factory
    store = BulkFileTransactionEventStore(factory)
    window.approve_selected_candidate()
    _idle(qtbot, window)
    assert window.review_queue_controller.select_review_paths(tuple(songs[:2]))
    _idle(qtbot, window)
    asked = []

    def confirm(_parent, spec, **options):
        assert [song.read_bytes() for song in songs] == originals
        asked.append(spec)
        return accept

    monkeypatch.setattr(applying, "confirm_write", confirm)
    window.review_page.approve_and_apply_button.click()
    qtbot.waitUntil(lambda: bool(asked), timeout=30000)
    qtbot.waitUntil(
        lambda: window._file_preflight_thread is None and window._file_mutation_thread is None,
        timeout=30000,
    )
    _idle(qtbot, window)
    assert len(asked) == 1
    if not accept:
        # Confirmation cancels the write, not the new decision. The bar, Home and
        # the Approved tab must follow the same set the next click can write.
        queue = window.review_queue_controller
        assert queue.review_state_counts()["approved"] == 2
        assert queue.apply_count == 2
    if accept:
        assert [str(ID3(song)["TIT2"]) for song in songs] == [
            "Proposed 0",
            "Proposed 1",
            "Original 2",
        ]
        assert songs[2].read_bytes() == originals[2]
        assert store.latest_undoable_apply() is not None
        restarted = MainWindow(factory, user_settings=window._user_settings)
        qtbot.addWidget(restarted)
        undo = restarted.findChild(QPushButton, "undoBulkFileChangesButton")
        assert undo.isEnabled()
        undo_questions = []
        monkeypatch.setattr(
            applying, "confirm_write", lambda _w, spec: undo_questions.append(spec) or True
        )
        undo.click()
        assert len(undo_questions) == 1
        qtbot.waitUntil(lambda: restarted._file_mutation_thread is None, timeout=60000)
    assert [song.read_bytes() for song in songs] == originals
    assert store.latest_undoable_apply() is None


def test_combined_apply_cancelled_during_reread_leaves_no_continuation(
    qtbot, tmp_path, monkeypatch
):
    window, songs = _open(qtbot, tmp_path)
    queue = window.review_queue_controller
    assert queue.select_review_paths(tuple(songs[:2]))
    _idle(qtbot, window)
    started = []
    monkeypatch.setattr(
        window.review_apply_controller, "apply_review_selection", lambda: started.append(True)
    )
    with _hold(monkeypatch) as entered:
        window.review_approvals_controller.approve_and_apply_selected()
        qtbot.waitUntil(entered.is_set, timeout=10000)
        assert window.review_selection_controller._after_shown
        assert queue.select_review_path(songs[2])
    _idle(qtbot, window)
    assert len(_history(window)) == 2
    assert not started
    assert window._pending_review_continuation is None


@pytest.mark.parametrize(
    "change", ["selection", "candidate", "inventory", "case", "close", "closing"]
)
def test_combined_apply_rechecks_the_whole_selection_on_the_next_turn(
    qtbot, tmp_path, monkeypatch, change
):
    window, songs = _open(qtbot, tmp_path, deferred=False)
    queue = window.review_queue_controller
    approvals = window.review_approvals_controller
    paths = tuple(songs[:2])
    assert queue.select_review_paths(paths)
    window.approve_selected_candidate()
    assert queue.select_review_paths(paths)
    started = []
    monkeypatch.setattr(
        window.review_apply_controller, "apply_review_selection", lambda: started.append(True)
    )
    approvals.approve_and_apply_selected()
    if change in {"close", "closing"}:
        if change == "closing":
            # A slow close processes timers before shutdown has finished.
            monkeypatch.setattr(window, "apply_close_policy", lambda: QApplication.processEvents())
        assert window.close()
    elif change == "selection":
        assert queue.select_review_path(songs[2])
    else:
        fields = {
            "candidate": {"top_candidate_id": "other"},
            "inventory": {"inventory_record_id": 123456},
            "case": {"path": str(paths[1]).upper()},
        }
        # A queue patch with a different inventory ID *adds* a row. Instead model
        # a reload that put a replacement in exactly the same table position.
        read = queue.review_item_at_row

        def current(row):
            item = read(row)
            return changed_row(item, **fields[change]) if item.path == str(paths[1]) else item

        monkeypatch.setattr(queue, "review_item_at_row", current)
    # Drain the queued Apply even on a refusal; no timing-based negative assertion.
    drained = []
    QTimer.singleShot(0, lambda: drained.append(True))
    qtbot.waitUntil(lambda: bool(drained))
    assert started == []
    assert window._pending_review_continuation is None
    assert len(_history(window)) == 2


@pytest.mark.parametrize("when", ["renew", "assemble", "new values"])
def test_bulk_apply_refuses_a_new_approval_at_the_same_path(qtbot, tmp_path, monkeypatch, when):
    window, songs = _open(qtbot, tmp_path, deferred=False)
    queue = window.review_queue_controller
    paths = tuple(songs)
    original = [song.read_bytes() for song in songs]
    assert queue.select_review_paths(paths)
    window.approve_selected_candidate()
    assert queue.select_review_paths(paths)
    jobs = []
    apply = window.review_apply_controller
    monkeypatch.setattr(apply, "_start_file_preflight", lambda work, **opts: jobs.append(work))
    apply.apply_review_selection()
    (prepare,) = jobs

    def substitute():
        if when == "new values":
            target = next(
                t
                for t in window.review_approvals_controller.selected_review_targets()
                if t.path == paths[1]
            )
            values = ReviewDecisionValues(
                title="New decision",
                artist="Artist",
                album="Album",
                date=None,
                genre=None,
                composer=None,
                producer=None,
                publisher=None,
            )
            with window._session_factory.begin() as session:
                IdentificationReviewRepository(session).renew_approved_candidates(
                    (target,),
                    values_by_candidate={target.candidate_id: values},
                    replace_choices=True,
                )
            return
        _, candidate = _seed_review_candidate(
            window._session_factory, paths[1], title="Replacement", with_run=True
        )
        with window._session_factory.begin() as session:
            IdentificationReviewRepository(session).approve_candidate(paths[1], candidate)

    if when == "renew":
        substitute()
    else:
        plans = applying.plan_repairs

        def after_renewal(*args, **kwargs):
            substitute()
            return plans(*args, **kwargs)

        monkeypatch.setattr(applying, "plan_repairs", after_renewal)
    with pytest.raises(MetadataMutationError, match="approval changed"):
        prepare()
    assert [song.read_bytes() for song in songs] == original


def test_an_in_place_row_change_cannot_use_the_previous_inspector(qtbot, tmp_path):
    window, songs = _open(qtbot, tmp_path)
    page = window.review_page
    # Patch the displayed row without a selection signal, between enablement and click.
    window.review_queue_controller.replace_loaded_rows(
        (songs[0],), lambda row: changed_row(row, top_candidate_id="different")
    )
    qtbot.mouseClick(page.approve_button, Qt.MouseButton.LeftButton)
    _idle(qtbot, window)
    assert not _history(window)
    assert not page.approve_button.isEnabled()
    assert page.review_action_status.text() == "The selection changed. Select the songs again."


def test_changing_a_waiting_draft_refreshes_other_rows_too(qtbot, tmp_path, monkeypatch):
    window, songs = _open(qtbot, tmp_path)
    page = window.review_page
    title = _edit(qtbot, window)
    with _hold(monkeypatch) as entered:
        window.review_selection_controller.on_review_selection_changed()
        qtbot.waitUntil(entered.is_set)
        _press(qtbot, window, Qt.Key.Key_A)
        assert window.review_selection_controller._after_shown
        title.setText("Later edit")
        _seed_review_candidate(
            window._session_factory, songs[1], title="New version", with_run=True
        )
    _idle(qtbot, window)
    assert not _history(window)
    assert title.isVisible() and title.text() == "Later edit"
    assert page.review_action_status.text() == "The selection changed. Select the songs again."
    assert (
        window.review_queue_controller.review_items_at((songs[1],))[songs[1]].proposed_title
        == "New version"
    )
