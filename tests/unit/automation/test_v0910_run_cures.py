"""Interrupted Apply, independently reversible parts, and the lifetime of old tags."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TIT2
from sqlalchemy import select
from tests.unit.automation import test_v0717_single_rewrite as auto
from tests.unit.automation.test_v0865_saved_cover_server_writes import _PICTURE, _cover
from tests.unit.automation.test_v0910_review_runs import _covered_selection, library

from beatneat.application.activity_feed import read_activity
from beatneat.application.backup_retention import BackupRetentionService
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.review_runs import ReviewRuns
from beatneat.db.full_auto_runs import writes
from beatneat.db.models import AppSettingModel
from beatneat.ui.review_run import finished, prepared


def history(service):
    with service.session_factory() as session:
        return dict(
            session.execute(
                select(AppSettingModel.key, AppSettingModel.value).where(
                    AppSettingModel.key.startswith("review.tags.")
                )
            ).all()
        )


def activity(service, run):
    return next(
        e for e in read_activity(service.session_factory).entries if e.undo_operation_id == run
    )


@pytest.mark.parametrize("strategy", ["full_file", "database_history"])
def test_independent_parts(tmp_path, monkeypatch, strategy):
    service, rows, _, before = _covered_selection(tmp_path, monkeypatch, part_size=1)
    service.update_settings({"backup_strategy": strategy})
    args = prepared(rows, service.preview_bulk_review_apply(rows)).arguments
    run = service.execute_bulk_review_apply(**args)["operation_id"]
    store = ReviewRuns(service).store
    pages = store.find(run)["choice"]["pages"]
    middle = Path(store.page(run, 1, pages[1])["rows"][0]["path"])
    written = middle.read_bytes()
    tags = ID3(middle)
    tags.setall("TIT2", [TIT2(encoding=3, text="Later title")])
    tags.save(middle)
    later = middle.read_bytes()
    result = service.undo_bulk_review_apply(run)
    assert result["status"] == "partial" and result["undone_count"] == 2
    assert [item["path"] for item in result["left_out"]] == [str(middle)]
    assert {p: p.read_bytes() for p in before} == {**before, middle: later}
    assert middle.name in activity(service, run).detail
    assert "retry Undo" in activity(service, run).detail
    assert len(history(service)) == int(strategy == "database_history")
    middle.write_bytes(written)
    assert service.undo_bulk_review_apply(run)["undone_count"] == 1
    assert {p: p.read_bytes() for p in before} == before
    assert not history(service)


@pytest.mark.parametrize("strategy", ["full_file", "database_history"])
@pytest.mark.parametrize("off", [False, True])
def test_continue_after_tags(tmp_path, monkeypatch, strategy, off):
    service, rows, _, before = _covered_selection(tmp_path, monkeypatch)
    service.update_settings({"backup_strategy": strategy})
    args = prepared(rows, service.preview_bulk_review_apply(rows)).arguments
    song = next(iter(before))

    def cut(*args, **kwargs):
        raise SystemExit()

    with monkeypatch.context() as patch:
        patch.setattr(service, "_write_saved_covers_after_apply", cut)
        with pytest.raises(SystemExit):
            service.execute_bulk_review_apply(**args)
    recover_media_transactions(service.session_factory)
    runs = ReviewRuns(service)
    run = runs.pending()
    if off:
        service.update_settings({"embed_artwork": False})
    result = runs.resume(run)
    if off:
        assert result["covers_owed"] and song.name in finished(result)
        assert song.name in activity(service, run).detail
        assert result["remaining_count"] == 1
        assert _cover(song) != _PICTURE.data
        service.update_settings({"embed_artwork": True})
        assert service.embed_saved_covers()["embedded_count"] == 1
        assert "unverified" not in activity(service, run).detail
    else:
        assert _cover(song) == _PICTURE.data and not result.get("covers_owed")
    assert service.undo_bulk_review_apply(run)["undone_count"] == 3
    assert {p: p.read_bytes() for p in before} == before


@pytest.mark.parametrize("strategy", ["full_file", "database_history"])
def test_auto_cancel_between_writes(tmp_path, monkeypatch, strategy):
    seed = auto.seed_synthetic_uat(tmp_path / "beatneat-uat-album")
    song = seed.source_path
    before = song.read_bytes()
    service = auto._service(seed, monkeypatch)
    service.update_settings({"backup_strategy": strategy})
    original = auto.metadata_mutation_module.stage_id3_copy

    def separate(*args, **kwargs):
        if kwargs.get("artwork") is not None:
            raise auto.ID3WriteError("Separate cover")
        return original(*args, **kwargs)

    monkeypatch.setattr(auto.metadata_mutation_module, "stage_id3_copy", separate)
    run = auto._run_full_auto(service, seed, [], monkeypatch)["operation_id"]
    result = service.undo_bulk_review_apply(
        run, is_cancelled=lambda: any(w.back for w in writes(service.session_factory, run))
    )
    assert result["cancelled"] and song.read_bytes() != before
    assert result["undone_count"] == 0
    with monkeypatch.context() as patch:
        for method in ("undo_review_apply", "undo_artwork", "undo_filename_rename"):
            patch.setattr(service, method, lambda *a, **k: {"status": "undone"})
        refused = service.undo_bulk_review_apply(run)
        assert refused["status"] == "partial" and refused["undone_count"] == 0
        assert refused["left_out"]
    assert service.undo_bulk_review_apply(run)["undone_count"] == 1
    assert song.read_bytes() == before
    assert not history(service)


def applied(tmp_path, monkeypatch):
    _, service, rows = library(tmp_path, monkeypatch, strategy="database_history")
    preview = service.preview_bulk_review_apply(rows)
    run = service.execute_bulk_review_apply(rows, confirmation_id=preview["confirmation_id"])
    assert len(history(service)) == 5
    return service, run["operation_id"]


@pytest.mark.parametrize("language", ["de", "es", "fr", "pseudo"])
def test_recovery_messages_use_the_draft_and_preserve_the_file_name(language):
    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui.backup_controls import _history_size

    result = {"written": 2, "total": 3, "covers_owed": [{"path": "Example.flac"}]}
    with using_catalog(load_catalog(language)):
        summary = finished(result)
        size = _history_size(120)
    assert "Example.flac" in summary
    assert "Wrote tags for" not in summary and "Saved covers to check" not in summary
    assert "120" in size and "old tags in the database" not in size


def test_missing_part_does_not_count_as_undone(tmp_path, monkeypatch):
    service, run = applied(tmp_path, monkeypatch)
    runs = ReviewRuns(service)
    chunks = runs.store.groups.chunks(run)
    monkeypatch.setattr(runs.store.groups, "chunks", lambda key: chunks[:-1])
    with pytest.raises(ValueError, match="Activity"):
        runs.undo(run)
    assert len(history(service)) == 5


def test_forget_after_undo(tmp_path, monkeypatch):
    service, run = applied(tmp_path, monkeypatch)
    assert service.undo_bulk_review_apply(run)["undone_count"] == 5
    assert not history(service)


def test_history_follows_confirmed_backup_retention(tmp_path, monkeypatch):
    service, _ = applied(tmp_path, monkeypatch)
    backups = BackupRetentionService(service.session_factory)
    root = Path(service._settings().backup_directory)
    old = history(service)
    later = datetime.now(UTC) + timedelta(days=31)
    for options in ({"now": later}, {"scope": "undo_copies"}):
        safe = backups.preview(backup_root=root, retention_days=30, **options)
        backups.execute(safe)
        assert history(service) == old
    plan = backups.preview(backup_root=root, retention_days=30, scope="undo_copies", now=later)
    assert history(service) == old
    assert plan.history_bytes == sum(map(len, old.values()))
    backups.execute(plan)
    assert not history(service)


def test_history_list_and_clear(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from beatneat.application.recovery_capacity import measure_recovery_usage
    from beatneat.ui.backup_controls import BackupControls
    from beatneat.ui.storage_sizes import removal_size

    service, _ = applied(tmp_path, monkeypatch)
    root = Path(service._settings().backup_directory)
    size = sum(map(len, history(service).values()))
    assert service.backup_status()["history_bytes"] == size
    status = Mock(spec=["setText", "text", "setToolTip", "toolTip"])
    status.text.side_effect = lambda: status.setText.call_args.args[0]
    status.toolTip.side_effect = lambda: status.setToolTip.call_args.args[0]
    controls = SimpleNamespace(
        backup_usage_status=status,
        recovery_space=Mock(spec=["present", "setToolTip", "setAccessibleDescription"]),
        recovery_limit_mode_setting=SimpleNamespace(currentData=lambda: "both"),
        recovery_max_file_count_setting=SimpleNamespace(value=lambda: 3000),
        recovery_min_free_percent_setting=SimpleNamespace(value=lambda: 10),
    )
    view = SimpleNamespace(
        _window=SimpleNamespace(settings_controls=controls),
        _recovery_max_bytes_value=lambda: 1024**3,
        _backup_usage_as_of=lambda: "",
        _history_bytes=size,
        refresh_eligibility=Mock(),
    )
    BackupControls._show_backup_usage(view, measure_recovery_usage(root))
    assert removal_size(size) in status.text() and "old tags" in status.text()
    assert controls.recovery_space.present.call_args.args[3] == size
    controls.recovery_space.setAccessibleDescription.assert_called_once_with(status.text())
    assert service.preview_backup_clear("permanent")["history_bytes"] == size
    recycle = service.preview_backup_clear("recycle_bin")
    assert recycle["history_bytes"] == 0 and recycle["history_bytes_kept"] == size
    backups = BackupRetentionService(service.session_factory)
    plan = backups.preview_clear(backup_root=root, limit=2)
    assert plan.operation_count == 2 and plan.remaining == 3
    backups.execute_clear(plan, destination="permanent", is_cancelled=lambda: True)
    assert len(history(service)) == 5
    backups.execute_clear(plan, destination="permanent")
    assert len(history(service)) == 3


def test_changed_history_stops_cleanup(tmp_path, monkeypatch):
    from beatneat.application.backup_retention import BackupRetentionError

    service, _ = applied(tmp_path, monkeypatch)
    backups = BackupRetentionService(service.session_factory)
    root = Path(service._settings().backup_directory)
    plan = backups.preview_clear(backup_root=root)
    with service.session_factory.begin() as session:
        row = session.get(AppSettingModel, next(iter(history(service))))
        row.value = "x" * len(row.value)
    changed = history(service)
    with pytest.raises(BackupRetentionError):
        backups.execute_clear(plan, destination="permanent")
    assert history(service) == changed


def test_cover_still_owed_is_not_a_completed_workflow():
    from types import SimpleNamespace
    from unittest.mock import Mock

    from beatneat.ui.review_apply_controller import ReviewApplyController

    controller = SimpleNamespace(_window=Mock(), _end_run_activity=Mock())
    result = dict(
        chunk_run_id="run",
        written=3,
        total=3,
        cancelled=False,
        covers_owed=[{"path": "Overture.mp3"}],
    )
    ReviewApplyController._on_file_mutation_finished(controller, result)
    event, text = controller._end_run_activity.call_args.args
    assert event == "BLOCKED" and "Overture.mp3" in text and "tags" in text
