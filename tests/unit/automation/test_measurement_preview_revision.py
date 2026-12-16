"""A measured PCM window cannot authorize a write without verifying the full source."""

from __future__ import annotations

import json
import os
from contextlib import closing
from pathlib import Path

import pytest

from beatneat.application.source_revision import source_revision
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.tempo_key_batch_repository import TempoKeyBatchRepository

from .test_tempo_key_batch import _candidate, _estimate_patches


def _change_content(path: Path) -> bytes:
    info = path.stat()
    changed = bytearray(path.read_bytes())
    changed[-1] ^= 1
    path.write_bytes(changed)
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
    assert (path.stat().st_size, path.stat().st_mtime_ns) == (info.st_size, info.st_mtime_ns)
    return bytes(changed)


@pytest.mark.usefixtures("temporary_worker_limit")
def test_measured_revision_requires_exact_source_at_preview_and_apply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-measurement-source")
    good = _candidate(seeded.source_path, "01 Ready.mp3")
    changed_before = _candidate(seeded.source_path, "02 Changed before preview.mp3")
    changed_after = _candidate(seeded.source_path, "03 Changed after preview.mp3")
    _estimate_patches(monkeypatch)
    files = (good, changed_before, changed_after)
    originals = {path: path.read_bytes() for path in files}
    proof: dict[Path, dict[str, object]] = {}
    old_select = TempoKeyBatchRepository.selected_suggestions

    def read_measured_revision(self, run_id, paths):
        saved = old_select(self, run_id, paths)
        result = {}
        for key, value in saved.items():
            row = json.loads(value)
            tags = row["tag_comparison"]
            tags.pop("source_identity", None)
            tags["measurement_revision"] = proof[Path(row["path"])]
            result[key] = json.dumps(row)
        return result

    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[good.parent])
        service.update_settings({"worker_processes": 1})
        paths = [str(path) for path in files]
        measured = service.invoke("library.tempo_key.batch.measure", {"scope": {"paths": paths}})
        for path in files:
            size, modified, volume, file_id, change_time = source_revision(path)
            proof[path] = {
                "size_bytes": size,
                "modified_time_ns": modified,
                "volume_id": volume,
                "file_id": file_id,
                "change_time": change_time,
                "pcm_sha256": ["a" * 64, "b" * 64, "c" * 64],
            }
        monkeypatch.setattr(TempoKeyBatchRepository, "selected_suggestions", read_measured_revision)
        before_bytes = _change_content(changed_before)
        preview = service.invoke(
            "library.tempo_key.batch.preview", {"run_id": measured["run_id"], "paths": paths}
        )
        assert [item["status"] for item in preview["items"]] == ["ready", "blocked", "ready"]
        assert "changed since measurement" in preview["items"][1]["message"]
        assert good.read_bytes() == originals[good]

        after_bytes = _change_content(changed_after)
        run = service.invoke(
            "library.tempo_key.batch.execute", {"confirmation_id": preview["confirmation_id"]}
        )
        assert run["status"] == "completed", run
        assert run["result"]["written_count"] == 1
        assert run["result"]["left_out_count"] == 2
        written, refused = run["result"]["items"]
        assert written["status"] == "written" and written["path"] == str(good)
        assert refused["status"] == "blocked" and refused["path"] == str(changed_after)
        assert changed_before.read_bytes() == before_bytes
        assert changed_after.read_bytes() == after_bytes

        service.invoke("review.undo", {"operation_id": written["operation_id"]})
        assert good.read_bytes() == originals[good]
