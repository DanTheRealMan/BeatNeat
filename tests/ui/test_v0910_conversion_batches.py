"""A large conversion still needs a fresh preview and question for each part."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from tests.ui.test_format_conversion_page import PLAN, _idle, _item, _page, _plan, _run, _Service
from tests.ui.test_v0910v_conversion_ends import _converting, _known

from beatneat.application.job_progress import duration_left_text
from beatneat.automation import format_conversion_operations as convert
from beatneat.config import UserSettings
from beatneat.db.models import Base, InventoryRecordModel, ScanRootModel
from beatneat.db.repositories import normalize_path
from beatneat.ui import format_conversion_page


def test_each_plan_step_estimates_time_from_its_own_speed(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = _page(qtbot, _Service([], wav=1))
    times = iter((10.0, 40.0, 50.0, 55.0))
    monkeypatch.setattr(format_conversion_page, "monotonic", lambda: next(times), raising=False)
    for total, done, seconds in ((300_000, 100_000, 60), (50, 10, 20)):
        page._step_progress("plan", 0, total, "Start.wav")
        page._step_progress("plan", done, total, "Song.wav")
        line = page.run_line.progress_label.text()
        assert duration_left_text(seconds) in line
        assert "Song.wav" in line
    page.shutdown()


def test_an_unavailable_pilot_finishes_and_cannot_be_converted(qtbot: Any, tmp_path: Path) -> None:
    names = [tmp_path / f"Song {i}.mp3" for i in range(50)]
    service = _Service([_item(path, status="unavailable", reason="Missing") for path in names])
    service.plan_values = {"pilot": {"remaining_paths": ["later.mp3"] * 299_950}}
    page = _page(qtbot, service, *names)
    _plan(qtbot, page)
    assert page.files.isVisible()
    assert "300,000" in page.summary.headline_label.text()
    assert not page.run_line.isVisible()
    assert not page.write_button.isEnabled()
    page.shutdown()


def test_planning_reports_the_library_walk_before_the_first_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    folder = str(tmp_path)
    with sessionmaker(engine).begin() as session:
        session.add(ScanRootModel(path=folder, normalized_path=normalize_path(folder)))
        for number in range(2100):
            path = str(tmp_path / f"Song {number}.mp3")
            session.add(
                InventoryRecordModel(
                    path=path,
                    normalized_path=normalize_path(path),
                    filename=f"Song {number}.mp3",
                    size_bytes=1,
                    modified_time_ns=1,
                    discovered_at=datetime(2026, 1, 1, tzinfo=UTC),
                    status="ok",
                )
            )
    service = Mock(session_factory=sessionmaker(engine))
    service._settings.return_value = UserSettings()
    operation = convert.FormatConversionOperations(service)
    monkeypatch.setattr(operation, "_roots", lambda _: (tmp_path,))
    request = convert.FormatConversionRequest(
        scope=convert.ConversionScope(library=True), location="beside", pilot_first=True
    )
    seen: list[tuple[int, int, str]] = []
    answer = operation.preview(
        request,
        progress=lambda done, total, name: seen.append((done, total, name)),
        is_cancelled=lambda: len(seen) >= 2,
    )
    assert answer["cancelled"] and answer["confirmation_id"] is None
    assert seen[1][1] == 2100
    assert 0 < seen[1][0] < 2100 and seen[1][2].endswith(".mp3")
    engine.dispose()


def test_a_large_library_can_try_fifty_without_authorizing_the_rest(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    service = Mock()
    service._settings.return_value = UserSettings()
    operation = convert.FormatConversionOperations(service)
    request = convert.FormatConversionRequest(
        scope=convert.ConversionScope(library=True), location="beside", pilot_first=True
    )
    paths = [tmp_path / f"Song {i}.wav" for i in range(10_060)]
    monkeypatch.setattr(
        operation,
        "_candidates",
        lambda *_: (convert.ConversionCandidate(path, tmp_path) for path in paths),
    )
    planned = []

    def preview(candidates: Any, *_: Any, **kwargs: Any) -> Any:
        planned.extend(item.path for item in candidates)
        return convert.ConversionPreview((), (), None)

    monkeypatch.setattr(convert, "preview_format_conversion", preview)
    answer = operation.preview(request)
    assert planned == paths[:50]
    assert answer["pilot"]["remaining_paths"] == list(map(str, paths[50:]))
    assert answer["confirmation_id"] is None
    planned.clear()
    full = operation.preview(request.model_copy(update={"pilot_first": False}))
    assert planned == paths
    assert full["confirmation_id"] is None


def test_planning_the_rest_keeps_the_tail_and_retries_the_same_batch(
    qtbot: Any, tmp_path: Path
) -> None:
    first = tmp_path / "First.wav"
    remaining = [str(tmp_path / f"Song {i}.wav") for i in range(10_002)]
    service = _Service([_item(first)])
    service.plan_values = {"pilot": {"remaining_paths": remaining}}
    service.known = _known((first, "COMMITTED"))
    service.runs = [_run("completed")]
    page, _ = _converting(qtbot, service, [first])
    assert "10,002" in page.summary.headline_label.text()
    assert page.plan_button.text() == "Plan the other 10,002 files"
    service.plan_values = {}
    # The next preview can include files beyond the old cut-off. The journal reports
    # the first one done and the final two failed, so only those two need another plan.
    tail = [Path(path) for path in remaining[-2:]]
    service.items = [_item(Path(remaining[0])), *(_item(path) for path in tail)]
    for _ in range(2):
        _plan(qtbot, page)
        request = service.asked(PLAN)[-1]["request"]
        assert request["scope"]["paths"] == remaining
        assert not request["pilot_first"]
    service.known = _known((Path(remaining[0]), "COMMITTED"), *((path, "FAILED") for path in tail))
    page.write_button.click()
    _idle(qtbot, page)
    _plan(qtbot, page)
    assert service.asked(PLAN)[-1]["request"]["scope"]["paths"] == remaining[-2:]
    page.shutdown()
