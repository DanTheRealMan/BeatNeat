"""Expand the CI matrix's shard axis and matching GitHub include rows in tests."""

import json
import re
from typing import Any


def ci_rows(job: dict[str, Any], layout: str = "private") -> list[dict[str, Any]]:
    matrix = job["strategy"]["matrix"]
    if "shard" not in matrix:
        return matrix["include"]
    assert set(matrix) == {"shard", "include"}
    options = re.fullmatch(
        r"\$\{\{ fromJSON\(github\.event\.repository\.visibility == 'public' && "
        r"'([^']+)' \|\| '([^']+)'\) \}\}",
        matrix["shard"],
    )
    assert options
    rows = [{"shard": name} for name in json.loads(options[1 if layout == "public" else 2])]
    for extra in matrix["include"]:
        matches = [row for row in rows if extra.get("shard", row["shard"]) == row["shard"]]
        assert matches  # An unmatched include would add an unexpected extra job.
        for row in matches:
            row.update(extra)
    return rows
