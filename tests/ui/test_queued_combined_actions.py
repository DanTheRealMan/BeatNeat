"""Queued Approve & Apply keeps the clicked decisions through consent and dispatch."""

from contextlib import contextmanager, nullcontext
from threading import Event

import pytest
from mutagen.id3 import ID3
from PySide6.QtCore import QThread
from tests.ui.test_v0865_review_approve_as_is import _library, _window
from tests.ui.test_v0865_review_approve_as_is_owner import _confirmed
from tests.ui.test_v0910_review_at_click import _history, _idle, _mixed_selection, _open

import beatneat.ui.review_apply_controller as applying
import beatneat.ui.review_approvals_controller as approving
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.models import InventoryRecordModel
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionValues
from beatneat.domain.pipeline import RECORDING_CHECK_PENDING
from beatneat.ui import messages_review


@contextmanager
def _other_job(window):
    """A manual sync owns the write lane, without starting any external work."""
    job = window.plex_sync_controller.sync_job
    job.thread = QThread(window)
    try:
        yield
    finally:
        job.thread = None


def _drain(qtbot, window):
    controller = window.review_apply_controller
    qtbot.waitUntil(
        lambda: not controller.has_queued_review_actions() and not controller.busy(),
        timeout=30000,
    )
    _idle(qtbot, window)


def _replace_decision(window, target):
    newer = ReviewDecisionValues(
        title="Different decision",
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
            (target,), values_by_candidate={target.candidate_id: newer}, replace_choices=True
        )


@pytest.mark.parametrize("unchanged", [False, True])
@pytest.mark.parametrize("answer", ["decline", "accept", "changed"])
def test_queued_mixed_click_writes_only_the_confirmed_changes(
    qtbot, tmp_path, monkeypatch, unchanged, answer
):
    window, songs = _open(
        qtbot, tmp_path, path_update_mode="keep_current", as_is=(1,) if unchanged else ()
    )
    originals = [song.read_bytes() for song in songs]
    _mixed_selection(qtbot, window, songs[:2])
    queue = window.review_queue_controller
    rows = queue.review_items_at(tuple(songs))
    first = next(
        item
        for item in window.review_approvals_controller.selected_review_targets()
        if item.path == songs[0]
    )
    questions = []

    def confirm(_w, spec, **kw):
        questions.append(spec)
        return answer != "decline"

    monkeypatch.setattr(applying, "confirm_write", confirm)
    apply = window.review_apply_controller
    with _other_job(window):
        window.review_page.approve_and_apply_button.click()
        assert apply.has_queued_review_actions()
        qtbot.waitUntil(
            lambda: bool(questions) or not apply.has_queued_review_actions(), timeout=15000
        )
        assert len(questions) == 1, window.review_page.review_action_status.text()
        assert apply.has_queued_review_actions() == (answer != "decline")
        assert [song.read_bytes() for song in songs] == originals
        assert queue.select_review_path(songs[2])
        _idle(qtbot, window)
        history = _history(window)
        if answer == "changed":
            _replace_decision(window, first)
    _drain(qtbot, window)
    assert len(questions) == 1
    assert window.review_selection.review_path == songs[2]
    assert window._pending_review_continuation is None
    if answer == "accept":
        assert str(ID3(songs[0])["TIT2"]) == "Proposed 0"
        if not unchanged:
            assert str(ID3(songs[1])["TIT2"]) == "Proposed 1"
            assert BulkFileTransactionEventStore(window._session_factory).latest_undoable_apply()
    else:
        assert [song.read_bytes() for song in songs] == originals
    if unchanged:
        assert _confirmed(window._session_factory, rows[songs[1]].inventory_record_id)
        assert songs[1].read_bytes() == originals[1]
    assert songs[2].read_bytes() == originals[2]
    assert len(history) == 2


@pytest.mark.parametrize(
    "other",
    ["pending", "unchanged", "approved", "warning", "all pending", "one matching", "all approved"],
)
def test_a_waiting_click_stops_for_a_replaced_decision_or_new_warning(
    qtbot, tmp_path, monkeypatch, other
):
    window, songs = _open(
        qtbot,
        tmp_path,
        path_update_mode="keep_current",
        as_is=(1,) if other in {"unchanged", "one matching"} else (),
    )
    originals = [song.read_bytes() for song in songs]
    if other in {"all pending", "one matching", "all approved"}:
        assert window.review_queue_controller.select_review_paths(tuple(songs[:2]))
        _idle(qtbot, window)
        if other == "all approved":
            window.approve_selected_candidate()
            _idle(qtbot, window)
            assert window.review_queue_controller.select_review_paths(tuple(songs[:2]))
            _idle(qtbot, window)
    else:
        _mixed_selection(qtbot, window, songs[:1] if other == "approved" else songs[:2])
    count = len(_history(window))
    warning = other in {"warning", "all pending", "one matching", "all approved"}
    first = next(
        item
        for item in window.review_approvals_controller.selected_review_targets()
        if item.path == songs[0]
    )
    entered, release = Event(), Event()
    read = approving.capture_source_identity

    def delayed(path):
        entered.set()
        assert release.wait(15)
        return read(path)

    questions = []
    monkeypatch.setattr(approving, "capture_source_identity", delayed)
    monkeypatch.setattr(
        applying, "confirm_write", lambda w, spec, **kw: questions.append(spec) or False
    )
    with _other_job(window):
        try:
            if other == "all approved":
                assert count == 2
                assert window.review_apply_controller.queue_review_action(
                    window.review_approvals_controller.selected_review_targets(),
                    "approve_and_apply",
                )
            else:
                window.review_page.approve_and_apply_button.click()
            assert window.review_apply_controller.has_queued_review_actions()
            qtbot.waitUntil(entered.is_set, timeout=10000)
            if warning:
                rows = window.review_queue_controller.review_items_at(tuple(songs))
                with window._session_factory.begin() as session:
                    row = session.get(
                        InventoryRecordModel,
                        rows[songs[0 if other == "one matching" else 1]].inventory_record_id,
                    )
                    row.unresolved_reason = RECORDING_CHECK_PENDING
            else:
                _replace_decision(window, first)
        finally:
            release.set()
        _idle(qtbot, window)
        # A refused approval must not swallow a retry while the other job still runs.
        assert len(_history(window)) == count + int(not warning)
        if other == "one matching":
            assert not _confirmed(window._session_factory, rows[songs[1]].inventory_record_id)
        assert not window.review_apply_controller.has_queued_review_actions()
    _drain(qtbot, window)
    assert not questions
    assert len(_history(window)) == count + int(not warning)
    assert [song.read_bytes() for song in songs] == originals


@pytest.mark.parametrize("count", [1, 2])
def test_unchanged_click_leaves_no_waiting_write(qtbot, tmp_path, monkeypatch, count):
    window, songs = _open(qtbot, tmp_path, path_update_mode="keep_current", as_is=(0, 1))
    assert window.review_queue_controller.select_review_paths(tuple(songs[:count]))
    _idle(qtbot, window)
    originals = [song.read_bytes() for song in songs]
    rows = window.review_queue_controller.review_items_at(tuple(songs))
    questions = []
    monkeypatch.setattr(
        applying, "confirm_write", lambda w, spec, **kw: questions.append(spec) or False
    )
    with _other_job(window):
        assert window.review_page.approve_and_apply_button.isEnabled()
        window.review_page.approve_and_apply_button.click()
        _idle(qtbot, window)
        assert not window.review_apply_controller.has_queued_review_actions()
    assert not questions
    assert all(
        _confirmed(window._session_factory, rows[path].inventory_record_id)
        for path in songs[:count]
    )
    assert [song.read_bytes() for song in songs] == originals


@pytest.mark.parametrize("job", ["approval", "preflight"])
def test_as_is_cannot_promise_to_queue_behind_review(qtbot, tmp_path, job):
    window, songs = _open(qtbot, tmp_path, path_update_mode="keep_current", as_is=(0,))
    selection = window.review_selection_controller
    button = window.review_page.approve_and_apply_button
    assert button.isEnabled()
    owner = (
        window.review_approvals_controller.approval_job
        if job == "approval"
        else window.review_apply_controller.preflight_job
    )
    owner.thread = QThread(window)
    try:
        selection.update_review_decision_actions()
        assert not button.isEnabled()
        assert button.toolTip() == messages_review.KEEP_BUSY()
    finally:
        owner.thread = None
    selection.update_review_decision_actions()
    assert button.isEnabled()
    button.click()
    _idle(qtbot, window)
    assert not window.review_apply_controller.has_queued_review_actions()
    with window._session_factory() as session:
        inventory_id = approving.InventoryRepository(session).get_by_path(songs[0]).id
    assert _confirmed(window._session_factory, inventory_id)


def test_keeping_the_only_change_leaves_no_queued_write(qtbot, tmp_path):
    factory, song, record_id = _library(tmp_path, proposed_title="New title")
    window = _window(qtbot, factory, tmp_path)
    before = song.read_bytes()
    window.review_page.lock_title_field_checkbox.setChecked(True)
    with _other_job(window):
        window.review_page.approve_and_apply_button.click()
        _idle(qtbot, window)
        assert _confirmed(factory, record_id)
        assert not window.review_apply_controller.has_queued_review_actions()
    assert song.read_bytes() == before


@pytest.mark.parametrize("changed", [False, True])
def test_queued_mixed_group_with_two_matching_tracks(qtbot, tmp_path, monkeypatch, changed):
    window, songs = _open(qtbot, tmp_path, path_update_mode="keep_current", as_is=(1, 2))
    _mixed_selection(qtbot, window, songs)
    if changed:
        songs[2].write_bytes(songs[2].read_bytes() + b"changed since scan")
    before = [song.read_bytes() for song in songs]
    questions = []
    monkeypatch.setattr(
        applying, "confirm_write", lambda w, spec, **kw: questions.append(spec) or True
    )
    with _other_job(window):
        window.review_page.approve_and_apply_button.click()
        assert window.review_apply_controller.has_queued_review_actions()
        _idle(qtbot, window)
        if not changed:
            qtbot.waitUntil(lambda: bool(questions), timeout=10000)
        assert [song.read_bytes() for song in songs] == before
    _drain(qtbot, window)
    if changed:
        assert not questions
        assert [song.read_bytes() for song in songs] == before
    else:
        assert len(questions) == 1
        assert str(ID3(songs[0])["TIT2"]) == "Proposed 0"
        assert [song.read_bytes() for song in songs[1:]] == before[1:]


@pytest.mark.parametrize("queued", [False, True])
@pytest.mark.parametrize("accept", [False, True])
def test_matching_song_never_joins_the_write_with_a_changed_and_an_approved_song(
    qtbot, tmp_path, monkeypatch, queued, accept
):
    window, songs = _open(qtbot, tmp_path, path_update_mode="keep_current", as_is=(2,))
    _mixed_selection(qtbot, window, songs)
    rows = window.review_queue_controller.review_items_at(tuple(songs))
    before = [song.read_bytes() for song in songs]
    questions = []

    def confirm(_parent, spec, **kwargs):
        questions.append(spec)
        return accept

    monkeypatch.setattr(applying, "confirm_write", confirm)
    with _other_job(window) if queued else nullcontext():
        window.review_page.approve_and_apply_button.click()
        assert window.review_apply_controller.has_queued_review_actions() == queued
        qtbot.waitUntil(lambda: bool(questions), timeout=15000)
        if queued:
            assert [song.read_bytes() for song in songs] == before
    _drain(qtbot, window)
    assert len(questions) == 1, window.review_page.review_action_status.text()
    changes = questions[0].rows
    assert {row.after for row in changes} >= {"Proposed 0", "Proposed 1"}
    assert all(songs[2].name not in row.track for row in changes)
    assert songs[2].read_bytes() == before[2]
    if accept:
        assert [str(ID3(song)["TIT2"]) for song in songs[:2]] == ["Proposed 0", "Proposed 1"]
    else:
        assert [song.read_bytes() for song in songs] == before
    assert _confirmed(window._session_factory, rows[songs[2]].inventory_record_id)
