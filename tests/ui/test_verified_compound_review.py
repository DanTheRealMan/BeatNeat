"""Exact approval and Apply consent through the verified desktop writer."""

from typing import Any

import pytest
from PySide6.QtCore import QThread
from tests.ui.test_track_menu_server import (  # noqa: F401
    full_auto_signals,
    media_refreshes,
    playlist_models,
    selected_fingerprints,
    verified_menu_window,
)
from tests.ui.test_v0865_review_approve_as_is_owner import _confirmed
from tests.ui.undo_support import undo_ended

from beatneat.automation import desktop_server
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionTarget
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.track_context_menu import menu_action
from beatneat.ui.write_confirmation import WriteConfirmationSpec


@pytest.mark.allow_loopback
@pytest.mark.parametrize(
    "case",
    [
        "cancel",
        "older_server",
        "no_op",
        "selection_changed",
        "holder_lost",
        "file_changed",
        "approval_changed",
        "apply_cancel",
        "apply_file_changed",
        "apply_approval_changed",
        "between_file_changed",
        "between_approval_changed",
        "accept",
    ],
)
def test_combined_review_on_verified_writer_preserves_both_consents(
    qtbot: Any,
    verified_menu_window: MainWindow,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    window = verified_menu_window
    window.navigation.setCurrentRow(Workspace.REVIEW)
    table = window.review_page.review_table
    qtbot.waitUntil(lambda: table.model().rowCount() >= 2, timeout=12000)
    table.selectRow(0)
    qtbot.waitUntil(lambda: not window.review_selection_controller.selection_pending, timeout=12000)
    window.review_page.lock_filename_field_checkbox.setChecked(True)
    (target,) = window.review_approvals_controller.selected_review_targets()
    before = target.path.read_bytes()
    changed = before + b"Synthetic changed track"

    def approval_id():
        with window._session_factory() as session:
            decision = IdentificationReviewRepository(session).get_approved_decision(
                target.path, target.candidate_id
            )
            return None if decision is None else decision.id

    assert approval_id() is None
    if case == "no_op":
        window.review_selection.candidate_has_metadata_changes = False
        monkeypatch.setattr(
            window.review_fields_controller, "selected_target_path_has_change", lambda: False
        )
        window.review_approvals_controller.approve_and_apply_selected()
        assert window.review_apply_controller._server_apply is None
        assert (
            window.review_page.review_action_status.text()
            == "No metadata or artwork changes · approval is unnecessary"
        )
        assert approval_id() is None and target.path.read_bytes() == before
        return

    writer = window.writer_lease_controller.connect_tool_server()
    assert writer is not None
    if case == "older_server":
        writer._review_acquisition = None
        monkeypatch.setattr(desktop_server.DesktopServer, "connect", lambda *_a, **_kw: writer)
    seen: list[WriteConfirmationSpec] = []
    replaced_approval: list[str | None] = []
    recorded_approval: list[str] = []
    real_call = desktop_server.DesktopServer.call

    def call(client, operation, arguments, *, timeout=None):
        if operation in {
            "review.approvals.batch.preview",
            "review.approvals.batch.record",
            "review.apply.preview",
            "review.apply.bulk_preview",
        }:
            assert timeout == desktop_server.LONG_PREVIEW_TIMEOUT_SECONDS
        result = real_call(client, operation, arguments, timeout=timeout)
        if operation == "review.approvals.batch.record" and case.startswith("between_"):
            (recorded,) = result["approvals"]
            recorded_approval.append(recorded["approval_id"])
            if case == "between_file_changed":
                target.path.write_bytes(changed)
            else:
                real_call(
                    client,
                    "review.approve",
                    {
                        "path": str(target.path),
                        "candidate_id": target.candidate_id,
                        "lock_title": True,
                    },
                )
                replaced_approval.append(approval_id())
        return result

    def confirm(_parent, spec, **_options):
        seen.append(spec)
        if len(seen) == 2:
            assert spec.kind == "write"
            durable = approval_id()
            assert durable is not None
            recorded_approval.append(durable)
            if case == "apply_cancel":
                return False
            if case == "apply_file_changed":
                target.path.write_bytes(changed)
            elif case == "apply_approval_changed":
                writer.call(
                    "review.approve",
                    {
                        "path": str(target.path),
                        "candidate_id": target.candidate_id,
                        "lock_title": True,
                    },
                )
                replaced_approval.append(approval_id())
            return True
        assert len(seen) == 1 and spec.kind == "change" and approval_id() is None
        if case == "selection_changed":
            table.selectRow(1)
        elif case == "holder_lost":
            monkeypatch.setattr(desktop_server, "live_holder_record", lambda _db: None)
        elif case == "file_changed":
            target.path.write_bytes(changed)
        elif case == "approval_changed":
            writer.call(
                "review.approve",
                {"path": str(target.path), "candidate_id": target.candidate_id, "lock_title": True},
            )
            replaced_approval.append(approval_id())
        return case not in {"cancel", "older_server"}

    monkeypatch.setattr(desktop_server.DesktopServer, "call", call)
    monkeypatch.setattr("beatneat.ui.server_review_apply.confirm_write", confirm)
    installer = window.track_menu_controller.installers["review"]
    menu = installer.build()
    assert menu is not None
    action = menu_action(menu, "approve_and_apply")
    assert action is not None and action.isEnabled(), action.toolTip()
    action.trigger()
    server_apply = window.review_apply_controller._server_apply
    assert server_apply is not None, window.status_label.text()
    qtbot.waitUntil(lambda: not server_apply.busy(), timeout=15000)
    if case == "older_server":
        assert not seen
        assert "Update the background server" in window.review_page.review_action_status.text()
        assert (
            window.writer_lease_controller.review_request_blocker()
            == writer.review_request_blocker()
        )
        assert approval_id() is None and target.path.read_bytes() == before
        return
    assert seen and any(row.field == "Title" for row in seen[0].rows)

    if case == "accept":
        assert len(recorded_approval) == 1, window.status_label.text()
        assert "Apply finished." in window.status_label.text(), window.status_label.text()
        assert target.path.read_bytes() != before
        qtbot.waitUntil(
            lambda: (
                window._last_file_receipt is not None
                and window._last_file_receipt.target_path == target.path
            ),
            timeout=12000,
        )
        monkeypatch.setattr(
            "beatneat.ui.review_apply_controller.confirm_write", lambda *_, **_options: True
        )
        window.review_apply_controller.undo_last_file_changes()
        controller = window.review_apply_controller
        qtbot.waitUntil(lambda: undo_ended(controller) and not server_apply.busy(), timeout=15000)
        assert target.path.read_bytes() == before
    else:
        expected_id = (replaced_approval or recorded_approval or [None])[0]
        assert approval_id() == expected_id
        assert target.path.read_bytes() == (changed if case.endswith("file_changed") else before)
        if case == "apply_cancel":
            assert len(recorded_approval) == 1
            assert (
                "Approved. Apply was cancelled; nothing was written." in window.status_label.text()
            )
        elif case.startswith(("apply_", "between_")):
            assert len(recorded_approval) == 1, window.status_label.text()
            assert "Apply finished." not in window.status_label.text()
            if case.startswith("between_"):
                assert len(seen) == 1
                if case == "between_file_changed":
                    detail = window.status_label.text()
                    assert target.path.name in detail and str(target.path.parent) not in detail
                    assert "refused before it started" in detail and "recording" in detail
                    assert approval_id() == recorded_approval[0]
                    assert target.path.read_bytes() == changed
                else:
                    assert "approval or its file changed" in window.status_label.text()


@pytest.mark.allow_loopback
@pytest.mark.parametrize("verified_menu_window", ["lengths_agree"], indirect=True)
def test_verified_combined_review_applies_and_undoes_the_exact_batch(
    qtbot: Any,
    verified_menu_window: MainWindow,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = verified_menu_window
    window.navigation.setCurrentRow(Workspace.REVIEW)
    table = window.review_page.review_table
    qtbot.waitUntil(lambda: table.model().rowCount() == 2, timeout=12000)
    table.selectAll()
    qtbot.waitUntil(lambda: not window.review_selection_controller.selection_pending, timeout=12000)
    targets = window.review_approvals_controller.selected_review_targets()
    assert len(targets) == 2
    originals = {target.path: target.path.read_bytes() for target in targets}
    confirmations: list[str] = []

    def confirm(_parent, spec, **_options):
        confirmations.append(spec.confirm_label)
        if spec.confirm_label == "Approve":
            assert (
                "Several tracks use each proposal as shown; Keep choices apply to one track "
                "at a time." in spec.summary
            )
        assert {row.track for row in spec.rows} == {target.path.name for target in targets}
        with window._session_factory() as session:
            repository = IdentificationReviewRepository(session)
            recorded = [
                repository.get_approved_decision(target.path, target.candidate_id)
                for target in targets
            ]
        assert all(
            bool(approval) == (spec.confirm_label == "Apply changes") for approval in recorded
        )
        return True

    monkeypatch.setattr("beatneat.ui.server_review_apply.confirm_write", confirm)
    window.review_approvals_controller.approve_and_apply_selected()
    server_apply = window.review_apply_controller._server_apply
    assert server_apply is not None, window.status_label.text()
    qtbot.waitUntil(lambda: not server_apply.busy(), timeout=18000)
    assert confirmations == ["Approve", "Apply changes"], window.status_label.text()
    status = window.status_label.text()
    if "Apply finished." not in status:
        writer = window.writer_lease_controller.connect_tool_server()
        assert writer is not None
        (finished,) = writer.list(operation="review.apply.bulk_execute")["runs"]
        pytest.fail(f"{status} ({writer.get(finished['run_id'])['error']})")
    qtbot.waitUntil(lambda: window._last_bulk_file_receipt is not None, timeout=12000)
    receipt = window._last_bulk_file_receipt
    assert receipt is not None
    assert {member.source_path for member in receipt.member_receipts} == set(originals)
    assert all(member.target_path.exists() for member in receipt.member_receipts)
    monkeypatch.setattr(
        "beatneat.ui.review_apply_controller.confirm_write", lambda *_, **_options: True
    )
    window.review_apply_controller.undo_last_bulk_file_changes()
    qtbot.waitUntil(lambda: not server_apply.busy(), timeout=18000)
    assert "Undo finished." in window.status_label.text()
    assert {path: path.read_bytes() for path in originals} == originals


@pytest.mark.allow_loopback
@pytest.mark.parametrize("verified_menu_window", ["lengths_agree"], indirect=True)
def test_a_blocked_server_batch_gets_both_confirmations_before_it_can_apply(
    qtbot: Any,
    verified_menu_window: MainWindow,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = verified_menu_window
    window.navigation.setCurrentRow(Workspace.REVIEW)
    table = window.review_page.review_table
    qtbot.waitUntil(lambda: table.model().rowCount() == 2, timeout=12000)
    table.selectAll()
    qtbot.waitUntil(lambda: not window.review_selection_controller.selection_pending, timeout=12000)
    targets = window.review_approvals_controller.selected_review_targets()
    assert len(targets) == 2
    before = {target.path: target.path.read_bytes() for target in targets}
    confirmations = []
    plex = window.plex_sync_controller
    plex.sync_job.thread = QThread(window)

    def confirm(_parent: object, spec: WriteConfirmationSpec, **_options: object) -> bool:
        assert plex.sync_job.thread is not None
        assert {path: path.read_bytes() for path in before} == before
        confirmations.append(spec.kind)
        return True

    monkeypatch.setattr("beatneat.ui.server_review_apply.confirm_write", confirm)
    try:
        window.review_approvals_controller.approve_and_apply_selected()
        qtbot.waitUntil(lambda: len(confirmations) == 2, timeout=20000)
        assert confirmations == ["change", "write"]
        with window._session_factory() as session:
            approvals = IdentificationReviewRepository(session)
            assert all(
                approvals.get_approved_decision(target.path, target.candidate_id)
                for target in targets
            )
        kept_target = targets[-1]
        # Approved songs are no longer under To decide.
        queue = window.review_queue_controller
        queue.set_review_state_filter("approved")
        qtbot.waitUntil(lambda: queue.select_review_path(kept_target.path), timeout=12000)
        qtbot.waitUntil(lambda: window.review_selection.review_path == kept_target.path)
        selected = []
        table.selectionModel().selectionChanged.connect(
            lambda *_: selected.append(window.review_selection.review_path)
        )
        plex.sync_job.thread = None
        qtbot.waitUntil(lambda: "Apply finished." in window.status_label.text(), timeout=20000)
        qtbot.waitUntil(lambda: window._last_bulk_file_receipt is not None, timeout=12000)
        assert len(confirmations) == 2
        assert all(path in {None, kept_target.path} for path in selected)
        after = window._last_bulk_file_receipt
        assert {member.source_path for member in after.member_receipts} == set(before)
        assert all(
            member.target_path.read_bytes() != before[member.source_path]
            for member in after.member_receipts
        )
    finally:
        plex.sync_job.thread = None


def _first_pending(qtbot: Any, window: MainWindow) -> ReviewDecisionTarget:
    window.navigation.setCurrentRow(Workspace.REVIEW)
    page = window.review_page
    qtbot.waitUntil(lambda: page.review_table.model().rowCount() == 2, timeout=12000)
    page.review_table.selectRow(0)
    qtbot.waitUntil(lambda: not window.review_selection_controller.selection_pending, timeout=12000)
    (target,) = window.review_approvals_controller.selected_review_targets()
    return target


@pytest.mark.allow_loopback
@pytest.mark.parametrize("verified_menu_window", ["lengths_agree"], indirect=True)
def test_queued_server_requires_a_new_approval_for_a_changed_keep(
    qtbot: Any,
    verified_menu_window: MainWindow,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = verified_menu_window
    target = _first_pending(qtbot, window)
    before = target.path.read_bytes()
    page, queue = window.review_page, window.review_queue_controller
    page.approve_button.click()
    qtbot.waitUntil(lambda: page.review_table.model().rowCount() == 1, timeout=12000)
    queue.set_review_state_filter("approved")
    qtbot.waitUntil(lambda: queue.select_review_path(target.path), timeout=12000)
    qtbot.waitUntil(lambda: not window.review_selection_controller.selection_pending, timeout=12000)
    qtbot.waitUntil(lambda: not window.review_fields_controller.waiting_for_folder(), timeout=12000)
    page.lock_filename_field_checkbox.setChecked(True)
    seen = []
    monkeypatch.setattr(
        "beatneat.ui.server_review_apply.confirm_write", lambda *a, **kw: seen.append(1) or False
    )
    plex = window.plex_sync_controller
    plex.sync_job.thread = QThread(window)
    try:
        window.review_approvals_controller.approve_and_apply_selected()
        qtbot.waitUntil(
            lambda: not window.review_apply_controller.has_queued_review_actions(), timeout=18000
        )
        assert not seen
        assert "Approve the changed fields" in page.review_action_status.text()
        assert target.path.read_bytes() == before
    finally:
        plex.sync_job.thread = None


@pytest.mark.allow_loopback
@pytest.mark.parametrize("verified_menu_window", ["lengths_agree"], indirect=True)
@pytest.mark.parametrize("queued", [False, True])
def test_verified_combined_review_with_every_change_kept(
    qtbot: Any,
    verified_menu_window: MainWindow,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    queued: bool,
) -> None:
    window = verified_menu_window
    target = _first_pending(qtbot, window)
    page = window.review_page
    before = target.path.read_bytes()
    with window._session_factory() as session:
        record_id = InventoryRepository(session).get_by_path(target.path).id
    page.lock_filename_field_checkbox.setChecked(True)
    page.lock_title_field_checkbox.setChecked(True)
    page.lock_artist_field_checkbox.setChecked(True)
    assert page.approve_button.text() == "Approve as is", page.review_action_status.text()
    assert page.approve_and_apply_button.isEnabled()
    seen = []

    def confirm(_parent, spec, **_options):
        seen.append(spec.kind)
        return False

    monkeypatch.setattr("beatneat.ui.server_review_apply.confirm_write", confirm)
    plex = window.plex_sync_controller
    if queued:
        plex.sync_job.thread = QThread(window)
    try:
        page.approve_and_apply_button.click()
        qtbot.waitUntil(
            lambda: (
                not window.review_apply_controller.busy()
                and not window.review_apply_controller.has_queued_review_actions()
            ),
            timeout=18000,
        )
        assert not seen and "Approve as is" in page.review_action_status.text()
        assert not _confirmed(window._session_factory, record_id)
    finally:
        if queued:
            plex.sync_job.thread = None
    page.approve_button.click()
    qtbot.waitUntil(lambda: not window.review_approvals_controller.busy(), timeout=12000)
    assert target.path.read_bytes() == before
    assert _confirmed(window._session_factory, record_id), window.status_label.text()


@pytest.mark.allow_loopback
@pytest.mark.parametrize("verified_menu_window", ["mixed_as_is"], indirect=True)
def test_verified_mixed_approval_separates_an_unchanged_pending_track(
    qtbot: Any,
    verified_menu_window: MainWindow,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = verified_menu_window
    prior = _first_pending(qtbot, window)
    page = window.review_page
    approvals = window.review_approvals_controller
    page.approve_button.click()
    qtbot.waitUntil(lambda: not approvals.busy(), timeout=12000)
    queue = window.review_queue_controller
    queue.set_review_state_filter("all")
    same = prior.path.with_name("Already correct.mp3")
    before = {path: path.read_bytes() for path in (prior.path, same)}
    qtbot.waitUntil(lambda: queue.select_review_paths(tuple(before)), timeout=12000)
    qtbot.waitUntil(lambda: not window.review_selection_controller.selection_pending, timeout=12000)
    items = queue.review_items_at(tuple(before))
    assert items[prior.path].review_state == "approved"
    assert not any(queue.review_item_flags(items[same]))
    assert page.approve_and_apply_button.isEnabled()
    seen = []

    def confirm(_parent, spec, **_options):
        seen.append(spec.kind)
        return False

    monkeypatch.setattr("beatneat.ui.server_review_apply.confirm_write", confirm)
    page.approve_and_apply_button.click()
    qtbot.waitUntil(lambda: not window.review_apply_controller.busy(), timeout=18000)
    assert not seen and "Approve as is" in page.review_action_status.text()
    assert {path: path.read_bytes() for path in before} == before


@pytest.mark.allow_loopback
@pytest.mark.parametrize("verified_menu_window", ["lengths_agree"], indirect=True)
@pytest.mark.parametrize("case", ["accept", "cancel", "cancel_apply", "stale"])
def test_verified_mixed_approval_keeps_the_existing_decision(
    qtbot: Any,
    verified_menu_window: MainWindow,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    window = verified_menu_window
    prior = _first_pending(qtbot, window)
    page = window.review_page
    approvals = window.review_approvals_controller
    page.lock_filename_field_checkbox.setChecked(True)
    page.approve_button.click()
    qtbot.waitUntil(lambda: not approvals.busy(), timeout=12000)
    qtbot.waitUntil(lambda: page.review_table.model().rowCount() == 1, timeout=12000)
    page.review_table.selectRow(0)
    qtbot.waitUntil(lambda: not window.review_selection_controller.selection_pending, timeout=12000)
    (pending,) = approvals.selected_review_targets()
    before = {t.path: t.path.read_bytes() for t in (prior, pending)}

    def decision(target):
        with window._session_factory() as session:
            return IdentificationReviewRepository(session).get_approved_decision(
                target.path, target.candidate_id
            )

    saved = decision(prior)
    assert saved is not None and saved.keep_current_filename
    assert decision(pending) is None
    queue = window.review_queue_controller
    queue.set_review_state_filter("all")
    qtbot.waitUntil(lambda: queue.select_review_paths(tuple(before)), timeout=12000)
    qtbot.waitUntil(lambda: not window.review_selection_controller.selection_pending, timeout=12000)
    assert set(approvals.selected_review_targets()) == {prior, pending}
    assert page.approve_and_apply_button.isEnabled()
    seen = []
    writer = window.writer_lease_controller.connect_tool_server()
    assert writer is not None

    def confirm(_parent, spec, **_options):
        seen.append(spec.kind)
        assert {row.track for row in spec.rows} == {path.name for path in before}
        assert decision(prior).id == saved.id
        assert {path: path.read_bytes() for path in before} == before
        if spec.kind == "write":
            assert decision(pending) is not None
            return case != "cancel_apply"
        assert decision(pending) is None and "one proposal" in spec.title
        if case == "stale":
            writer.call(
                "review.approve",
                {"path": str(prior.path), "candidate_id": prior.candidate_id, "lock_title": True},
            )
        return case != "cancel"

    monkeypatch.setattr("beatneat.ui.server_review_apply.confirm_write", confirm)
    page.approve_and_apply_button.click()
    server_apply = window.review_apply_controller._server_apply
    assert server_apply is not None, page.review_action_status.text()
    qtbot.waitUntil(lambda: not server_apply.busy(), timeout=18000)
    status = window.status_label.text()
    if case in ("cancel", "stale"):
        assert seen == ["change"], status
        assert decision(pending) is None
        assert (decision(prior).id == saved.id) == (case == "cancel")
    else:
        assert seen == ["change", "write"], status
    if case == "accept":
        assert "Apply finished." in status, status
        qtbot.waitUntil(lambda: window._last_bulk_file_receipt is not None, timeout=12000)
        written = {
            member.source_path: member.target_path
            for member in window._last_bulk_file_receipt.member_receipts
        }
        assert set(written) == set(before)
        assert written[prior.path] == prior.path
        assert all(path.read_bytes() != before[source] for source, path in written.items())
    else:
        assert {path: path.read_bytes() for path in before} == before
        if case == "cancel_apply":
            assert decision(pending) is not None and decision(prior).id == saved.id
