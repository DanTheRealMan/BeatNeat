"""0.9.10: how many files a paused Delete says are left."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest
from tests.unit.audio import duration_header_fixtures as dh
from tests.unit.automation import audio_trim_support as support

pytestmark = pytest.mark.skipif(not dh.has_lame(), reason="ffmpeg with libmp3lame is missing")
fingerprints = support.fingerprints


def test_a_paused_delete_counts_only_the_files_it_did_not_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "Music" / "Album"
    paths = [str(support.write_song(folder, f"{number}.mp3")) for number in range(1, 4)]
    service = support.open_library(tmp_path)
    try:
        ready = service.invoke("library.delete.preview", {"paths": paths})
        runs = service.operation_runs
        move = service._delete_library_file
        moved: list[Path] = []
        run: dict[str, Any] = {}

        def one_file(source: Path, **options: Any) -> bool:
            settled = move(source, **options)
            moved.append(source)
            if len(moved) == 1:
                [running] = service.invoke("operations.runs.list", {})["runs"]
                runs.pause(running["run_id"])
            return settled

        monkeypatch.setattr(service, "_delete_library_file", one_file)
        run.update(
            runs.submit(
                "library.delete.execute",
                {"paths": paths, "confirmation_id": ready["confirmation_id"]},
                transport="api",
            )
        )
        until = time.monotonic() + 60

        def now() -> dict[str, Any]:
            return service.invoke("operations.runs.get", {"run_id": run["run_id"]})

        while now()["status"] in {"queued", "running"}:
            assert time.monotonic() < until
            time.sleep(0.05)
        assert now()["status"] == "paused" and len(moved) == 1
        with pytest.raises(ValueError) as refused:
            runs.resume(run["run_id"])
        assert "the 2 files left" in str(refused.value)
        states = [item["state"] for item in now()["items"]]
        assert states == ["completed", "pending", "pending"]

        # Continue moves the files left, under the new confirmation of just these.
        fresh = service.invoke("library.delete.preview", {"paths": paths[1:]})
        runs.resume(run["run_id"], {"confirmation_id": fresh["confirmation_id"]})
        while now()["status"] in {"queued", "running"}:
            assert time.monotonic() < until
            time.sleep(0.05)
        assert now()["status"] == "completed", now()["error"]
        assert not any(Path(path).exists() for path in paths)
    finally:
        service.close()
