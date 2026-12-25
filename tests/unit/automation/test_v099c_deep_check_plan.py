"""0.9.9: what the question before the deep check says comes from counts and from a real run."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from beatneat.application.deep_check_facts import reading_seconds
from beatneat.automation.checkup_operations import OPERATION, DeepCheckPlan, plan_deep_checkup
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths

TRACKS = 80


class _Library:
    """A service whose tracks are numbers: each one waits until the decode check read it."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
        self.read: set[int] = set()
        self.broken = False
        self.asked: list[bool] = []
        monkeypatch.setattr(self.service, "audit_decodes", self._decode)

    def _decode(
        self,
        *,
        count_only: bool = False,
        limit: int | None = None,
        progress: Any = None,
        mode: str = "missing",
        on_file: Any = None,
        **_more: object,
    ) -> dict[str, Any]:
        self.asked.append(count_only)
        if mode == "stream_only":
            return {"selected": 0} if count_only else {"processed": 0, "stored": 0}
        pending = [number for number in range(TRACKS) if number not in self.read]
        if count_only:
            return {"selected": len(pending)}
        if self.broken:
            time.sleep(0.05)  # it took some time all the same
            raise RuntimeError("synthetic")
        time.sleep(0.05)  # reading takes time: the clock of Windows moves in steps of 16 ms
        for done, number in enumerate(pending[:limit], start=1):
            self.read.add(number)
            on_file(f"file {number}", True)
            progress(done, len(pending), "Checking saved test input")
        return {"processed": len(pending[:limit]), "stored": len(pending[:limit])}

    def deep_check(self) -> None:
        arguments = {"checks": ["decode_verify"], "deep": True}
        run = self.service.submit_operation_run(OPERATION, arguments)
        ended = self.service.get_operation_run(run["run_id"], wait_seconds=20)
        assert ended["status"] == "completed", ended

    def seconds(self, tracks: int) -> float | None:
        with self.service.session_factory() as session:
            return reading_seconds(session, tracks)


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Library]:
    made = _Library(tmp_path, monkeypatch)
    try:
        yield made
    finally:
        made.service.close()


def test_the_plan_only_counts(library: _Library) -> None:
    assert plan_deep_checkup(library.service) == DeepCheckPlan(TRACKS, 0, 0, False, None)
    assert library.asked and all(library.asked) and not library.read
    mirror = "C:/Example/Music=C:/Example/Backup"
    library.service.update_settings({"backup_compare_mirror_roots": [mirror]})
    assert plan_deep_checkup(library.service).backup_folders == 1
    assert not library.service.operation_runs.list_runs(operation=OPERATION, limit=1)["total"]


def test_a_completed_run_tells_how_fast_it_read(library: _Library) -> None:
    library.deep_check()
    with library.service.session_factory.begin() as session:
        saved = session.scalar(text("SELECT segments_document FROM operation_runs"))
        assert "run_active_seconds" in str(saved)
    one, two = library.seconds(TRACKS), library.seconds(2 * TRACKS)
    assert one is not None and two is not None and two == pytest.approx(2 * one)


def test_a_run_that_could_not_read_tells_nothing(library: _Library) -> None:
    library.broken = True
    library.deep_check()
    assert not library.read and library.seconds(TRACKS) is None
