"""Desktop Approve & Apply across real journal boundaries, using disposable songs."""

from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.ui.test_queued_combined_actions import _drain, _other_job, _replace_decision
from tests.ui.test_v0910_review_at_click import _idle
from tests.ui.test_v0910_server_apply_parts import _Beside, _library, _Server
from tests.unit.automation.test_v0910_review_runs import _small_files

import beatneat.ui.review_apply_controller as applying
from beatneat.automation import review_runs
from beatneat.automation.approval_batch import ApprovalBatchTrack
from beatneat.db.review_repository import ReviewDecisionTarget
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.server_review_apply import ServerReviewApply


def test_undo_preview_includes_the_recording_ids_review_wrote(tmp_path, monkeypatch):
    from sqlalchemy import select
    from tests.unit.automation.test_v0910_apply_parts import confirmed

    from beatneat.db.models import FileTransactionEventModel as Event
    from beatneat.ui.apply_undo_question import recorded_undo_rows

    service, songs = _library(tmp_path, monkeypatch, 2, "full_file")
    with closing(service):
        service.update_settings({"path_update_mode": "keep_current"})
        rows = []
        for path, candidate in songs:
            service.approve(path, candidate)
            rows.append({"path": str(path), "candidate_id": candidate})
        preview = service.preview_bulk_review_apply(rows)
        service.execute_bulk_review_apply(rows, **confirmed(preview))
        with service.session_factory() as session:
            operations = list(
                session.scalars(
                    select(Event.operation_id).where(
                        Event.transaction_kind == "file_apply", Event.event_type == "PREPARED"
                    )
                )
            )
        assert len(operations) == 2
        by_operation = recorded_undo_rows(service.session_factory, operations)
        for operation in operations:
            details = by_operation[operation]
            assert len(details) == 5
            (ids,) = (row for row in details if row.field == "MusicBrainz identifiers")
            assert "recording" in ids.before and "backup" in ids.after
            assert ids.file == details[0].file


# At 257 files the real write alone exceeded three minutes on a loaded
# Windows coverage run. Keep a finite wait and budget for the full Undo too.
@pytest.mark.parametrize(
    "route",
    [
        pytest.param("immediate", marks=pytest.mark.timeout(900)),
        pytest.param("queued", marks=pytest.mark.timeout(900)),
        pytest.param("decline", marks=pytest.mark.timeout(360)),
        pytest.param("later change", marks=pytest.mark.timeout(360)),
    ],
)
def test_large_mixed_selection_one_question_one_undo(qtbot, tmp_path, monkeypatch, route):
    service, songs = _library(tmp_path, monkeypatch, 258, "full_file")
    with closing(service):
        selected = tuple(p for p, _ in songs[:-1])
        control = songs[-1][0]
        service.update_settings({"review_start_state": "all", "recovery_max_file_count": 300})
        service.approve(*songs[0])
        before = {path: path.read_bytes() for path, _ in songs}
        window = MainWindow(
            service.session_factory,
            user_settings=service._settings(),
            defer_startup_work=True,
            cache_dir=service.paths.cache_dir,
            diagnostics_log_path=service.paths.log_dir / "test.log",
        )
        qtbot.addWidget(window)
        window.show()
        window.navigation.setCurrentRow(Workspace.REVIEW)
        queue = window.review_queue_controller
        qtbot.waitUntil(lambda: window.review_page.review_model.rowCount() >= 258, timeout=30000)
        _idle(qtbot, window)
        assert queue.select_review_paths(selected)
        _idle(qtbot, window)
        asked = []

        def confirm(_parent, spec, **kwargs):
            assert {p: p.read_bytes() for p in before} == before
            asked.append(spec)
            return route != "decline"

        monkeypatch.setattr(applying, "confirm_write", confirm)
        button = window.review_page.approve_and_apply_button
        assert button.isEnabled(), button.toolTip()
        if route != "immediate":
            apply = window.review_apply_controller
            with _other_job(window):
                button.click()
                assert apply.has_queued_review_actions(), (
                    window.review_page.review_action_status.text()
                )
                qtbot.waitUntil(
                    lambda: bool(asked) or not apply.has_queued_review_actions(), timeout=90000
                )
                assert len(asked) == 1, window.review_page.review_action_status.text()
                if route == "later change":
                    # A replacement even in the final part invalidates the entire queued write.
                    entry = apply._queued_review_actions[0]
                    last = entry.confirmed.arguments["_prepared"][1][-1]["rows"][-1]
                    _replace_decision(
                        window, ReviewDecisionTarget(Path(last["path"]), last["candidate_id"])
                    )
                assert queue.select_review_path(control)
                _idle(qtbot, window)
                assert {p: p.read_bytes() for p in before} == before
            qtbot.waitUntil(lambda: not apply.has_queued_review_actions(), timeout=60000)
        else:
            button.click()
            qtbot.waitUntil(lambda: bool(asked), timeout=60000)
        qtbot.waitUntil(
            lambda: window._file_preflight_thread is None and window._file_mutation_thread is None,
            timeout=480_000 if route in {"immediate", "queued"} else 180_000,
        )
        _drain(qtbot, window)
        assert len(asked) == 1
        assert "257 of 257" in asked[0].summary
        assert control.read_bytes() == before[control]
        entries = service.invoke("history.activity", {"limit": 20})["entries"]
        if route in {"decline", "later change"}:
            assert not any(e["undo_operation"] == "review.bulk_undo" for e in entries)
            assert {p: p.read_bytes() for p in before} == before
            return
        assert not any(p.exists() for p in selected), window.review_page.review_action_status.text()
        if route == "queued":
            assert window.review_selection.review_path == control
        (entry,) = [e for e in entries if e["undo_operation"] == "review.bulk_undo"]
        service.undo_bulk_review_apply(entry["undo_operation_id"])
        assert {p: p.read_bytes() for p in before} == before


@pytest.mark.parametrize("change", ["inventory", "history"])
def test_large_apply_rejects_a_substitution(qtbot, tmp_path, monkeypatch, change):
    service, rows = _small_files(tmp_path, 257)
    with closing(service):
        window = MainWindow(
            service.session_factory,
            user_settings=service._settings(),
            defer_startup_work=True,
            cache_dir=service.paths.cache_dir,
            diagnostics_log_path=service.paths.log_dir / "test.log",
        )
        qtbot.addWidget(window)
        controller = window.review_apply_controller
        jobs = []
        monkeypatch.setattr(
            controller, "_start_file_preflight", lambda work, **kw: jobs.append(work)
        )
        visible = tuple((Path(r["path"]), r["candidate_id"]) for r in rows)
        records = list(range(10001, 10258))
        if change == "inventory":
            records[-1] += 1
        controller.start_bulk_apply(
            tuple(p for p, _ in visible),
            scope="selected",
            visible_approvals=visible,
            visible_inventory=tuple(records),
        )
        if change == "history":
            first = jobs.pop()()

            def switch(_parent, spec, *, on_preview_again):
                _replace_decision(window, ReviewDecisionTarget(*visible[-1]))
                on_preview_again(frozenset({"history"}))
                return False

            monkeypatch.setattr(applying, "confirm_write", switch)
            controller._present_preflight_result(first)
        (prepare,) = jobs
        with pytest.raises(applying.MetadataMutationError, match="approval changed"):
            prepare()


# The 257-file proof passed the server checks but reached the former 360 s
# deadline inside real Undo under branch coverage. The small case is unchanged.
@pytest.mark.parametrize(
    "count",
    [
        pytest.param(5, marks=pytest.mark.timeout(360)),
        pytest.param(257, marks=pytest.mark.timeout(900)),
    ],
)
def test_queued_server_keeps_confirmed_one_run_backup_choice(qtbot, tmp_path, monkeypatch, count):
    if count == 5:
        monkeypatch.setattr(review_runs, "PART_SIZE", 2)
    service, songs = _library(tmp_path, monkeypatch, count, "full_file")
    with closing(service):
        service.update_settings({"recovery_max_file_count": 3})
        service.approve(*songs[0])
        before = {p: p.read_bytes() for p, _ in songs}
        window = _Beside(_Server(service), monkeypatch)
        controller = ServerReviewApply(window)
        plans, refusals = [], []

        def answer(_window, spec, **options):
            window.questions.append(spec)
            if len(window.questions) == 2:
                assert spec.preview_choices
                options["on_preview_again"](frozenset({"history"}))
                return False
            return True

        monkeypatch.setattr("beatneat.ui.server_review_apply.confirm_write", answer)
        controller.start(
            tuple(songs),
            approvals=tuple(
                ApprovalBatchTrack(path=p, candidate_id=cid, needs_approval=i != 0)
                for i, (p, cid) in enumerate(songs)
            ),
            still_reviewed=lambda: True,
            still_apply_scope=lambda: True,
            when_confirmed=plans.append,
            when_refused=refusals.append,
        )
        qtbot.waitUntil(lambda: not controller.busy(), timeout=90000)
        assert not refusals
        (confirmed,) = plans
        assert confirmed.arguments["use_history"] is True and len(window.questions) == 3
        assert {p: p.read_bytes() for p in before} == before
        controller.start_confirmed(confirmed, tuple(songs), refusals.append)
        qtbot.waitUntil(lambda: not controller.busy(), timeout=480_000 if count == 257 else 190_000)
        assert not refusals
        assert len(window.questions) == 3
        assert not any(p.exists() for p in before)
        assert service._settings().backup_strategy == "full_file"
        entries = service.invoke("history.activity", {"limit": 20})["entries"]
        (entry,) = [e for e in entries if e["undo_operation"] == "review.bulk_undo"]
        service.undo_bulk_review_apply(entry["undo_operation_id"])
        assert {p: p.read_bytes() for p in before} == before


def test_history_cannot_replace_already_approved_server_choices(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(review_runs, "PART_SIZE", 2)
    service, songs = _library(tmp_path, monkeypatch, 5, "full_file")
    with closing(service):
        service.update_settings({"recovery_max_file_count": 3})
        for song in songs:
            service.approve(*song)
        before = {p: p.read_bytes() for p, _ in songs}
        window = _Beside(_Server(service), monkeypatch)
        controller = ServerReviewApply(window)
        plans, refusals = [], []

        def answer(_window, spec, **options):
            window.questions.append(spec)
            if len(window.questions) == 1:
                assert spec.preview_choices
                _replace_decision(
                    SimpleNamespace(_session_factory=service.session_factory),
                    ReviewDecisionTarget(*songs[-1]),
                )
                options["on_preview_again"](frozenset({"history"}))
                return False
            return True

        monkeypatch.setattr("beatneat.ui.server_review_apply.confirm_write", answer)
        controller.start(
            tuple(songs),
            still_apply_scope=lambda: True,
            when_confirmed=plans.append,
            when_refused=refusals.append,
        )
        qtbot.waitUntil(lambda: not controller.busy(), timeout=30000)
        assert not plans and len(window.questions) == 1
        assert len(refusals) == 1 and "changed" in refusals[0]
        assert {p: p.read_bytes() for p in before} == before
