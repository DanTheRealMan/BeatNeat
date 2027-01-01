"""A stopped Review batch publishes only the files whose writes it kept."""

from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.unit.application.test_v0865_stopped_batch import (
    _authorize,
    _executor,
    _fail_member,
    _plan,
)
from tests.unit.automation.test_v0861_repair_on_apply import _second_track, _seeded

from beatneat.application.activity_feed import read_activity
from beatneat.application.bulk_metadata_mutation import (
    BulkMetadataMutationError,
    SetAsideMember,
    SetAsideState,
    StoppedBatch,
)
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.plex_followup import automatic_targets
from beatneat.application.stopped_review_apply import (
    projected_kept_receipts,
    repair_paths_to_put_back,
)
from beatneat.automation import service as service_module
from beatneat.automation.service import AutomationService
from beatneat.automation.transaction_refusals import media_write_error_detail
from beatneat.config import UserSettings
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.plex_followup_repository import PlexAwaitingProjection
from beatneat.ui.review_apply_controller import ReviewApplyController


def _stopped(first: Path, second: Path, state: SetAsideState = "unchanged") -> StoppedBatch:
    return StoppedBatch(
        operation_id="a" * 32,
        kept=(
            SimpleNamespace(
                operation_id="b" * 32,
                source_path=first,
                target_path=first.parent / "Moved" / "First.mp3",
            ),
        ),
        set_aside=SetAsideMember(
            index=1,
            name=second.name,
            source_path=second,
            target_path=second,
            operation_id="c" * 32,
            reason="the file changed",
            state=state,
        ),
        not_started=(2,),
    )


@pytest.mark.parametrize("state", ["unchanged", "written", "needs_recovery"])
def test_refusal_includes_the_stopped_batch(state: SetAsideState, tmp_path: Path) -> None:
    stopped = _stopped(tmp_path / "First.mp3", tmp_path / "Second.mp3", state)
    detail = media_write_error_detail(
        BulkMetadataMutationError("Bulk Apply stopped", compensated=False, stopped=stopped)
    )

    assert detail is not None
    assert detail["recovery_required"] is (state != "unchanged")
    assert detail["files_restored"] is False
    assert detail["stopped"] == stopped.document()


def test_bulk_review_records_kept_moves_before_closing_the_carry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "stopped-followthrough")
    first = seeded.source_path
    second, candidate = _second_track(service, seeded, "Second.mp3", "Second Title")
    third, third_candidate = _second_track(service, seeded, "Third.mp3", "Third Title")
    stopped = _stopped(first, second)
    error = BulkMetadataMutationError(
        "Bulk Apply stopped", compensated=False, stopped=stopped, failed_member_index=1
    )
    order = []

    @contextmanager
    def scope(*args, **kwargs):
        try:
            yield SimpleNamespace(moved=lambda old, new: order.append(("move", old, new)))
        finally:
            order.append(("closed",))

    def stop(_executor, **kwargs):
        order.append(("apply", kwargs.get("when_stopped")))
        raise error

    def sync(paths, **kwargs):
        order.append(("sync", paths, kwargs["pending_discovery"]))
        return {"status": "completed"}

    def rescan(paths, **kwargs):
        order.append(("rescan", paths))

    def refresh(ids, **kwargs):
        order.append(("refresh", ids))
        return {"status": "accepted", "servers": {}}

    with closing(service):
        selections = [
            {"path": str(first), "candidate_id": seeded.candidate_id},
            {"path": str(second), "candidate_id": candidate},
            {"path": str(third), "candidate_id": third_candidate},
        ]
        preview = service.preview_bulk_review_apply(selections)
        monkeypatch.setattr(service, "_plex_playlists", lambda: SimpleNamespace(scope=scope))
        monkeypatch.setattr(service, "_automatic_plex_after_apply", sync)
        monkeypatch.setattr(service, "rescan_former_plex_folders", rescan)
        monkeypatch.setattr(service_module.BulkMetadataMutationExecutor, "apply", stop)
        monkeypatch.setattr(service.media_server_operations, "enabled", lambda: True)
        monkeypatch.setattr(service.media_server_operations, "refresh_receipts", refresh)

        with pytest.raises(BulkMetadataMutationError) as caught:
            service.execute_bulk_review_apply(
                selections, confirmation_id=preview["confirmation_id"], synchronize_plex=True
            )

    assert caught.value is error
    ((old, new),) = stopped.kept_moves
    assert order == [
        ("apply", "keep_written"),
        ("move", old, new),
        ("closed",),
        ("sync", [new], (new,)),
        ("rescan", [old]),
        ("refresh", ("b" * 32,)),
    ]


def test_written_set_aside_is_kept_for_plex_but_excluded_from_early_review_reload(
    tmp_path: Path,
) -> None:
    from dataclasses import replace

    paths = [tmp_path / name for name in ("First.mp3", "Second.mp3", "Third.mp3")]
    stopped = _stopped(paths[0], paths[1], "written")
    second = SimpleNamespace(
        operation_id=stopped.set_aside.operation_id, source_path=paths[1], target_path=paths[1]
    )
    stopped = replace(stopped, kept=(*stopped.kept, second))
    plan = SimpleNamespace(
        members=[
            SimpleNamespace(manifest=SimpleNamespace(source=SimpleNamespace(path=p))) for p in paths
        ]
    )

    assert tuple(projected_kept_receipts(stopped)) == stopped.kept[:1]
    assert repair_paths_to_put_back(plan, stopped) == {normalize_path(paths[2])}
    assert repair_paths_to_put_back(
        plan, replace(stopped, set_aside=replace(stopped.set_aside, state="unchanged"))
    ) == set(map(normalize_path, paths[1:]))


def test_activity_reads_the_settled_batch_from_the_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, plan = _plan(tmp_path, count=3)
    _fail_member(monkeypatch, 1, MetadataMutationError("Synthetic stop after one file."))
    with pytest.raises(BulkMetadataMutationError) as caught:
        _executor(factory).apply(
            plan=plan, authorization=_authorize(plan), when_stopped="keep_written"
        )

    (batch,) = [entry for entry in read_activity(factory).entries if entry.journal == "bulk"]
    assert batch.title == "Bulk Apply stopped and settled"
    assert batch.outcome == "stopped"
    assert batch.operation_ids == (caught.value.operation_id,)
    assert batch.detail == str(caught.value)
    assert batch.undo_operation is None


def test_desktop_refreshes_kept_targets_and_only_reloads_projected_rows(tmp_path: Path) -> None:
    from dataclasses import replace

    first, second = tmp_path / "First.mp3", tmp_path / "Second.mp3"
    stopped = _stopped(first, second, "written")
    stopped = replace(
        stopped,
        kept=(
            *stopped.kept,
            SimpleNamespace(
                operation_id=stopped.set_aside.operation_id, source_path=second, target_path=second
            ),
        ),
    )
    effects = []
    window = SimpleNamespace(
        _last_bulk_file_receipt=object(),
        queue_media_server_refresh=lambda ids: effects.append(("other", ids)),
        plex_sync_controller=SimpleNamespace(
            queue_automatic_plex_sync=lambda paths, **scope: effects.append(("plex", paths, scope))
        ),
        review_queue_controller=SimpleNamespace(
            publish_completed_review_apply=lambda paths, *, stopped: effects.append(
                ("review", paths, stopped)
            )
        ),
        history_controller=SimpleNamespace(
            reload_write_history=lambda: effects.append(("history",))
        ),
    )

    controller = SimpleNamespace(
        _window=window,
        _publish_apply_rows=window.review_queue_controller.publish_completed_review_apply,
    )
    ReviewApplyController._publish_stopped_bulk_apply(controller, stopped)

    moved = stopped.kept[0].target_path
    assert window._last_bulk_file_receipt is None
    assert effects == [
        ("other", ("b" * 32, "c" * 32)),
        (
            "plex",
            (moved, second),
            {
                "scan_required": True,
                "former_paths": (first,),
                "pending_discovery": (moved,),
                "apply_ids": {moved: "b" * 32, second: "c" * 32},
                "projections": (
                    PlexAwaitingProjection(path=second, source=second, operation_id="c" * 32),
                ),
            },
        ),
        ("review", (first, moved), True),
        ("history",),
    ]


@pytest.mark.parametrize("rewrite_after_projection", [False, True])
def test_plex_waits_for_exact_projection_of_a_kept_file(
    tmp_path: Path, rewrite_after_projection: bool
) -> None:
    from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationExecutor

    factory, plan = _plan(tmp_path, count=2, renamed=frozenset({1}))
    normal = _executor(factory)
    projection = FileProjectionService(session_factory=factory)
    second = plan.members[1].manifest.target_path

    def project(operation_id: str) -> None:
        if normal._file_event_store.load_transaction(operation_id)[-1].payload["target"] == str(
            second
        ):
            raise RuntimeError("Synthetic delayed projection.")
        projection.project(operation_id)

    executor = BulkMetadataMutationExecutor(
        event_store=normal._event_store,
        file_event_store=normal._file_event_store,
        project=project,
    )
    with pytest.raises(BulkMetadataMutationError) as stopped:
        executor.apply(plan=plan, authorization=_authorize(plan), when_stopped="keep_written")
    batch = stopped.value.stopped
    assert batch is not None and batch.set_aside.state == "written"
    first = batch.kept[0].target_path
    wait = PlexAwaitingProjection(
        path=second, source=batch.kept[1].source_path, operation_id=batch.kept[1].operation_id
    )
    settings = UserSettings(plex_windows_root=str(tmp_path), plex_server_root="/music")

    waiting = automatic_targets(factory, settings, (first, second), (second,), (wait,))
    assert waiting.paths == (first,)
    assert waiting.waiting_for_projection == (wait,)
    assert waiting.skipped == 0

    projection.project(wait.operation_id)
    if rewrite_after_projection:
        second.write_bytes(b"replacement")
    resolved = automatic_targets(factory, settings, (first, second), (second,), (wait,))
    assert resolved.waiting_for_projection == ()
    assert resolved.paths == ((first,) if rewrite_after_projection else (first, second))


def test_unprojected_kept_file_does_not_block_the_other_plex_updates(tmp_path: Path) -> None:
    from dataclasses import replace

    first, second = tmp_path / "First.mp3", tmp_path / "Second.mp3"
    stopped = _stopped(first, second, "written")
    stopped = replace(
        stopped,
        kept=(
            *stopped.kept,
            SimpleNamespace(
                operation_id=stopped.set_aside.operation_id, source_path=second, target_path=second
            ),
        ),
    )
    scopes = []

    def sync(paths, **kwargs):
        scopes.append(paths)
        return {"status": "failed" if second in paths else "completed"}

    service = SimpleNamespace(
        _settings=lambda: SimpleNamespace(backup_strategy="full_file"),
        _automatic_plex_after_apply=sync,
        _keep_plex_projection=lambda pending: scopes.append(
            ("wait", pending.set_aside.operation_id)
        ),
        rescan_former_plex_folders=lambda *args, **kwargs: None,
    )
    AutomationService._follow_stopped_bulk_review(service, None, stopped, True)

    assert scopes == [("wait", "c" * 32), [stopped.kept[0].target_path]]
