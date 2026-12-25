"""0.9.9: a replacement from backup compares every file with its copies again before it writes.
That takes as long as the preview did, so it counts the files and can be cancelled, and Cancel
there says that nothing was started (it said nothing, compared on, and then wrote no file).

Generated audio only (ffmpeg); skipped where ffmpeg is not installed.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation import test_v099k_server_runs as runs
from tests.unit.automation.test_v0837rp_backup_md5 import needs_ffmpeg

from beatneat.automation.audio_repair_operations import AudioRepairOperations
from beatneat.automation.service import AutomationService

pytestmark = needs_ffmpeg
damaged = runs.damaged


def test_cancel_while_it_compares_again_starts_nothing(
    damaged: tuple[AutomationService, list[Path], list[bytes]],
) -> None:
    service, songs, before = damaged
    plan = service.preview_backup_replacement(songs)
    seen: list[tuple[int, int, str]] = []
    done = service.execute_backup_replacement(
        songs,
        confirmation_id=str(plan["confirmation_id"]),
        is_cancelled=lambda: len(seen) > 1,
        progress=lambda number, total, text: seen.append((number, total, text)),
    )
    assert seen == [(0, 2, songs[0].name), (1, 2, songs[1].name)]
    assert done["cancelled"] is True and done["counts"] == {"not_started": 2}
    assert [item["path"] for item in done["results"]] == [str(song) for song in songs]
    assert (done["repaired_count"], done["failed_count"], done["media_changed"]) == (0, 0, False)
    assert done["run_id"] is None and done["undo"] is None and done["journal"] is None
    assert [song.read_bytes() for song in songs] == before
    assert service.lossless_repairs_journal()["entries"] == []
    # The confirmation was not used up: the same question can go on.
    again = service.execute_backup_replacement(songs, confirmation_id=str(plan["confirmation_id"]))
    assert again["repaired_count"] == 2 and "cancelled" not in again


def test_a_run_cancelled_while_it_compares_again_ends_soon_as_cancelled(
    damaged: tuple[AutomationService, list[Path], list[bytes]], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, songs, before = damaged
    plan = service.preview_backup_replacement(songs)
    compare = AudioRepairOperations._backup_item
    began, go_on = threading.Event(), threading.Event()
    compared: list[str] = []

    def item(self: Any, path: Path, *args: Any) -> dict[str, Any]:
        compared.append(path.name)
        began.set()
        assert go_on.wait(20)
        return compare(self, path, *args)

    monkeypatch.setattr(AudioRepairOperations, "_backup_item", item)
    service.operation_runs.background = True
    arguments = {"paths": [str(song) for song in songs], "confirmation_id": plan["confirmation_id"]}
    run_id = service.submit_operation_run(runs.EXECUTE, arguments)["run_id"]
    try:
        assert began.wait(20)
        service.cancel_operation_run(run_id)
    finally:
        go_on.set()
    deadline = time.monotonic() + 30
    while (run := service.get_operation_run(run_id))["finished_at"] is None:
        assert time.monotonic() < deadline, run
        time.sleep(0.05)
    assert run["status"] == "cancelled" and not run["error"], run
    assert run["progress"]["total"] == 2
    assert compared == [songs[0].name]  # the second file was not compared any more
    assert run["result"]["counts"] == {"not_started": 2}
    assert [song.read_bytes() for song in songs] == before
