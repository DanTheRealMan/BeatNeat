"""0.7.57: the bulk-write I/O benchmark keeps measuring the real transaction (synthetic files)."""

from __future__ import annotations

from pathlib import Path

from scripts.benchmark_bulk_writes import SHARE_COSTS, run


def test_the_benchmark_writes_through_the_transaction_and_counts_each_phase(
    tmp_path: Path,
) -> None:
    result = run(
        files=3,
        size_mb=0.4,
        work_root=tmp_path / "work",
        media_root=tmp_path / "media",
        journal_events=50,
    )

    per_file = result["per_file"]
    write = per_file["write_total"]
    assert result["files"] == 3
    # Every file: a backup written, a server-side or local staged copy, opens and attribute
    # queries on the share, and the decision lookup through the 0.7.57 index.
    assert write["full_file_writes"] >= 1.0
    assert write["ops"]["open"] > 10
    assert write["ops"]["stat"] > 10
    assert write["ops"]["fsync"] >= 3
    phases = per_file["phases"]
    assert {"decision_lookup", "journal", "stage", "backup", "projection"} <= set(phases)
    assert any(name.startswith("parallel/") for name in phases)
    assert write["modeled_share_seconds"] > 0
    assert SHARE_COSTS["open_ms"] > SHARE_COSTS["stat_ms"]
