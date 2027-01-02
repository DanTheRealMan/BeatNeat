"""Expand the CI matrix's shard axis and matching GitHub include rows in tests."""

from typing import Any


def ci_rows(job: dict[str, Any]) -> list[dict[str, Any]]:
    matrix = job["strategy"]["matrix"]
    if "shard" not in matrix:
        return matrix["include"]
    assert set(matrix) == {"shard", "include"}
    assert isinstance(matrix["shard"], list)
    rows = [{"shard": name} for name in matrix["shard"]]
    for extra in matrix["include"]:
        matches = [row for row in rows if extra.get("shard", row["shard"]) == row["shard"]]
        assert matches  # An unmatched include would add an unexpected extra job.
        for row in matches:
            row.update(extra)
    return rows
