"""Large audio checks keep the write and confirmation boundaries of a smaller check."""

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from beatneat.automation import audio_leveling_operations as level
from beatneat.automation.leveling_review import LevelingReview, preview_leveling
from beatneat.config import UserSettings
from beatneat.domain.leveling_preview import LevelingPreview
from beatneat.ui.leveling_workbench import LevelingWorkbench


def test_leveling_counts_and_writes_the_whole_library() -> None:
    service = Mock()
    service.invoke.return_value = {
        "potential_count": 300_000,
        "total": 300_000,
        "out_of_reach_count": 0,
        "gone_count": 0,
    }
    count = LevelingWorkbench.count(Mock(), service, {})
    assert not count.problem
    assert LevelingWorkbench.most_measured is None
    assert LevelingWorkbench.most_written is None


def test_leveling_walks_pages_in_path_order_and_releases_each_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import create_engine, insert, select
    from sqlalchemy.orm import object_session, sessionmaker

    from beatneat.db.models import Base

    model = level.InventoryRecordModel
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    now = datetime.now(UTC)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE audio_leveling_measurements "
            "(run_id TEXT, source_path TEXT, measurement_document TEXT, "
            "PRIMARY KEY(run_id, source_path))"
        )
        connection.execute(
            insert(model),
            [
                {
                    "id": n + 1,
                    "path": str(tmp_path / name),
                    "normalized_path": name,
                    "filename": name,
                    "size_bytes": 1,
                    "modified_time_ns": 1,
                    "status": "scanned",
                    "discovered_at": now,
                }
                for n in reversed(range(2100))
                for name in [f"{n:04}.mp3"]
            ],
        )
    factory = sessionmaker(engine)
    service = Mock(session_factory=factory)
    service._settings.return_value = UserSettings()
    operations = level.AudioLevelingOperations(service)
    query = select(model)
    monkeypatch.setattr(operations, "_scope", lambda *_: query.order_by(model.normalized_path))
    monkeypatch.setattr(
        operations,
        "_count",
        lambda *_: {
            "total": 2100,
            "potential_count": 2100,
            "gone_count": 0,
            "out_of_reach_count": 0,
            "notice": None,
        },
    )
    monkeypatch.setattr(level.FfmpegCodec, "availability", lambda _: SimpleNamespace(ffmpeg="fake"))
    kept = "1000.mp3"
    operations.store.save_measurement(
        "trial", kept, level.MeasuredLevel(source=tmp_path / kept).model_dump_json()
    )
    checkpoints = Mock(wraps=operations.store.measurements)
    monkeypatch.setattr(operations.store, "measurements", checkpoints)
    monkeypatch.setattr(operations.store, "save_measurement", lambda *_: None)

    def measure(record: Any, *_: Any) -> Any:
        assert object_session(record) is None
        assert record.filename != kept
        return level.MeasuredLevel(source=Path(record.path))

    monkeypatch.setattr(level, "_measure_one", measure)
    controls = Mock(arguments={}, run_id="trial")
    controls.should_stop.return_value = False
    request = level.LevelingRequest(scope=level.LevelingScope(library=True))
    result = operations.measure(request, controls)
    assert result["source_keys"] == [f"{n:04}.mp3" for n in range(2100)]
    assert checkpoints.call_count >= 3
    assert all(len(call.args[1]) <= 256 for call in checkpoints.call_args_list)
    engine.dispose()


@pytest.mark.parametrize("extra", [False, True])
def test_a_resumed_measurement_never_plans_an_old_file_outside_the_final_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extra: bool
) -> None:
    current, old = tmp_path / "Current.mp3", tmp_path / "Old.mp3"
    operations = Mock()
    operations.service.get_operation_run.return_value = {
        "operation": "library.leveling.measure",
        "status": "completed",
        "run_id": "trial",
        "result": {"source_keys": [level.normalize_path(current)]},
    }
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    from beatneat.db.audio_leveling_repository import AudioLevelingStore

    # Use the real scope check. Only the keys should be needed before planning.
    engine = create_engine("sqlite://")
    operations.sessions = sessionmaker(engine)
    operations.store = AudioLevelingStore(operations.sessions)
    paths = [old]
    if extra:
        paths.append(current)
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE audio_leveling_measurements (run_id TEXT, source_path TEXT, "
                "PRIMARY KEY (run_id, source_path))"
            )
        )
        connection.execute(
            text("INSERT INTO audio_leveling_measurements VALUES ('trial', :path)"),
            [{"path": level.normalize_path(path)} for path in paths],
        )
    plan = Mock(return_value=None)
    monkeypatch.setattr(LevelingReview, "plan", plan)
    with pytest.raises(ValueError, match="Measure the scope again"):
        preview_leveling(operations, LevelingPreview(measurement_run_id="trial"))
    plan.assert_not_called()
    operations.retain.assert_not_called()
    engine.dispose()


def test_a_shorter_walk_cannot_report_every_file_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    service = Mock()
    service._settings.return_value = UserSettings()
    operations = level.AudioLevelingOperations(service)
    count = {
        "total": 1,
        "potential_count": 1,
        "out_of_reach_count": 0,
        "gone_count": 0,
        "notice": None,
    }
    monkeypatch.setattr(operations, "_count", lambda *_: count)
    monkeypatch.setattr(level.FfmpegCodec, "availability", lambda _: SimpleNamespace(ffmpeg="fake"))
    monkeypatch.setattr(operations, "_scope_rows", lambda *_: iter(()))
    controls = Mock(arguments={}, run_id="trial")
    controls.should_stop.return_value = False
    request = level.LevelingRequest(scope=level.LevelingScope(library=True))
    with pytest.raises(ValueError, match="selection changed"):
        operations.measure(request, controls)
    controls.position_progress.assert_not_called()
