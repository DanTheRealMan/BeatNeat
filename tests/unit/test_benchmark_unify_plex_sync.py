"""0.7.59: the unification Plex benchmark keeps running the real sync code (synthetic paths)."""

from __future__ import annotations

from pathlib import Path

from scripts.benchmark_unify_plex_sync import COSTS, run


def test_the_benchmark_compares_both_versions_on_the_same_library(tmp_path: Path) -> None:
    result = run(work_root=tmp_path, folders=(1,) * 12 + (2, 3, 6))

    summary = result["summary"]
    assert summary["files"] == 23 and summary["folders"] == 15
    # 0.7.58 looked the renamed files up by path before, during and after Plex's scans, then
    # ran the ledger's second sync; 0.7.59 lists the new items and syncs every field once.
    assert summary["v0758_requests"]["file_query"] > 3 * summary["files"]
    assert summary["v0759_requests"].get("file_query", 0) == 0
    assert summary["v0759_requests"]["new_item_page"] >= 1
    assert summary["v0759_seconds"] < summary["v0758_seconds"]
    assert summary["same_final_state"] is True
    assert summary["every_date_restored"] is True
    phases = [row["phase"] for row in result["v0758"]["phases"]]
    assert phases == ["unify plex sync", "exact credits", "ledger second plex.sync"]
    assert [row["phase"] for row in result["v0759"]["phases"]] == [
        "track watermark",
        "unify plex sync",
        "exact credits",
    ]
    assert COSTS["file_query"] > COSTS["metadata_read"]
