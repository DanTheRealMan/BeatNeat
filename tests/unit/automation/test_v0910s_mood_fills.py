"""``library.mood.batch.writes`` (0.9.10): every batch of mood tags keeps its own Undo."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event
from tests.unit.automation.mood_songs import mood_library, reading

from beatneat.automation.mood_batch_write import MeasuredMoodTags
from beatneat.automation.service import AutomationService
from beatneat.automation.tag_batch_writes import MOOD, TagBatchRuns

CALM = reading(("Low", 0.9), ("Positive", 0.9), "Calm")
NAMES = ("Quiet Hours", "Lantern", "Tidewater", "Driftwood")


@pytest.fixture
def songs(tmp_path: Path) -> Iterator[tuple[AutomationService, dict[str, Path]]]:
    with mood_library(tmp_path, dict.fromkeys(NAMES, CALM)) as library:
        yield library


def _fill(service: AutomationService, *paths: Path) -> dict[str, Any]:
    plan = service.invoke("library.mood.batch.preview", {"paths": [str(path) for path in paths]})
    run = service.invoke("library.mood.batch.execute", {"confirmation_id": plan["confirmation_id"]})
    assert run["status"] == "completed", run
    return run


def _undo(service: AutomationService, **named: Any) -> dict[str, Any]:
    run = service.invoke("library.mood.batch.undo", named)
    assert run["status"] == "completed", run
    return dict(run["result"])


def _counts(service: AutomationService, **asked: Any) -> list[tuple[int, int, int]]:
    found = service.invoke("library.mood.batch.writes", asked)
    return [
        (item["written_count"], item["undone_count"], item["standing_count"])
        for item in found["writes"]
    ]


def test_every_batch_is_listed_with_what_can_still_be_undone(songs: Any) -> None:
    service, paths = songs
    files = [paths[name] for name in NAMES]
    originals = [path.read_bytes() for path in files]
    assert service.invoke("library.mood.batch.writes", {}) == {"writes": [], "items": None}
    first, second = _fill(service, *files[:3]), _fill(service, files[3])

    found = service.invoke("library.mood.batch.writes", {})
    assert [item["run_id"] for item in found["writes"]] == [second["run_id"], first["run_id"]]
    assert all(item["written_at"] and item["status"] == "completed" for item in found["writes"])
    assert found["items"] is None
    assert _counts(service) == [(1, 0, 1), (3, 0, 3)]
    assert _counts(service, limit=1) == [(1, 0, 1)]

    # One of them is undone on its own, as Activity does it.
    receipts = [item["operation_id"] for item in first["result"]["items"]]
    service.undo_review_apply(receipts[1])
    one = service.invoke("library.mood.batch.writes", {"run_id": first["run_id"]})
    assert one["items"] == [
        {"path": str(path), "operation_id": receipt, "undone": path == files[1]}
        for path, receipt in zip(files[:3], receipts, strict=True)
    ]
    assert _counts(service) == [(1, 0, 1), (3, 1, 2)]

    # The older batch is undone whole, and it says which song was undone before.
    undone = _undo(service, run_id=first["run_id"])
    assert undone["restored"] == [str(files[2]), str(files[0])]
    assert undone["already_undone"] == [str(files[1])]
    assert undone["already_undone_count"] == 1
    assert _counts(service) == [(1, 0, 1), (3, 3, 0)]
    assert _counts(service, standing=True) == [(1, 0, 1)]
    _undo(service, run_id=second["run_id"])
    assert [path.read_bytes() for path in files] == originals
    with pytest.raises(ValueError, match="run that wrote"):
        service.invoke("library.mood.batch.writes", {"run_id": "unknown"})


def test_a_batch_that_failed_on_the_way_keeps_its_undo(
    songs: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its run has no list of what it wrote. The journal has."""

    service, paths = songs
    files = [paths[name] for name in NAMES[:3]]
    write, taken = MeasuredMoodTags._execute_claimed_track, []

    def broken(self: MeasuredMoodTags, path: Path, payload: Any) -> Any:
        taken.append(path)
        if len(taken) == 3:
            raise RuntimeError("the program was closed")
        return write(self, path, payload)

    plan = service.invoke("library.mood.batch.preview", {"paths": [str(path) for path in files]})
    with monkeypatch.context() as patched:
        patched.setattr(MeasuredMoodTags, "_execute_claimed_track", broken)
        run = service.submit_operation_run(
            "library.mood.batch.execute", {"confirmation_id": plan["confirmation_id"]}
        )
    assert run["status"] == "failed" and not run.get("result")
    (listed,) = service.invoke("library.mood.batch.writes", {})["writes"]
    assert (listed["run_id"], listed["status"]) == (run["run_id"], "failed")
    assert listed["standing_count"] == 2
    undone = _undo(service, run_id=run["run_id"])
    assert undone["restored"] == [str(files[1]), str(files[0])]
    assert _counts(service) == [(2, 2, 0)]


def test_reading_a_large_batch_asks_the_journal_in_a_few_questions(songs: Any) -> None:
    service, paths = songs
    run = _fill(service, *(paths[name] for name in NAMES))
    asked: list[str] = []

    def count(_c: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        if "file_transaction_events" in statement:
            asked.append(statement)

    engine = service.session_factory.kw["bind"]
    event.listen(engine, "before_cursor_execute", count)
    try:
        runs, run_id = TagBatchRuns(service, MOOD), str(run["run_id"])
        written, unfinished = runs._written_by(run_id, runs._finished_write(run_id))
        assert (len(written), unfinished) == (4, [])
        assert _counts(service) == [(4, 0, 4)]
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert len(asked) == 8  # five for the Undo and three for the list, however many songs
