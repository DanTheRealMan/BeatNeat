from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from scripts.verify_graphify import (  # noqa: E402
    GraphifyValidationError,
    canonicalize,
    validate_graphify,
)


def _write_graph(root: Path, *, manifest_paths: tuple[str, ...] = ("README.md",)) -> None:
    output = root / "graphify-out"
    output.mkdir()
    manifest = {
        path: {"mtime": 123.0, "ast_hash": path, "semantic_hash": ""} for path in manifest_paths
    }
    (output / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    graph = {
        "directed": True,
        "multigraph": True,
        "graph": {},
        "nodes": [{"id": "readme", "source_file": "README.md"}],
        "links": [{"source": "readme", "target": "readme", "relation": "references"}],
        "hyperedges": [{"id": "docs", "nodes": ["readme"]}],
        "built_at_commit": "deadbeef",
    }
    (output / "graph.json").write_text(json.dumps(graph), encoding="utf-8")
    (output / "graph.html").write_text(
        '<script>\nconst RAW_NODES = [{"id":"readme"}];\n'
        'const RAW_EDGES = [{"from":"readme","to":"readme"}];\n'
        'const hyperedges = [{"id":"docs","nodes":["readme"]}];\n</script>',
        encoding="utf-8",
    )
    (output / "GRAPH_REPORT.md").write_text(
        "# Graph Report - fixture (2026-08-02)\n\n"
        "## Graph Freshness\n- Built from commit: `deadbeef`\n\n"
        "## Summary\n- 1 nodes · 1 edges\n",
        encoding="utf-8",
    )


def test_validator_accepts_consistent_graph_and_exact_source_manifest(tmp_path: Path) -> None:
    _write_graph(tmp_path)

    result = validate_graphify(tmp_path, expected_sources={"README.md"})

    assert result.node_count == 1
    assert result.edge_count == 1
    assert result.source_count == 1


def test_validator_rejects_missing_sources_and_html_drift(tmp_path: Path) -> None:
    _write_graph(tmp_path)
    html = tmp_path / "graphify-out" / "graph.html"
    html.write_text(
        html.read_text(encoding="utf-8").replace('"readme"', '"other"', 1), encoding="utf-8"
    )

    with pytest.raises(GraphifyValidationError) as error:
        validate_graphify(tmp_path, expected_sources={"README.md", "src/app.py"})

    message = str(error.value)
    assert "missing from manifest: src/app.py" in message
    assert "HTML node identities differ" in message


def test_validator_rejects_unmanifested_graph_source_reference(tmp_path: Path) -> None:
    _write_graph(tmp_path)
    graph_path = tmp_path / "graphify-out" / "graph.json"
    graph = json.loads(graph_path.read_text(encoding="utf-8"))
    graph["nodes"][0]["source_file"] = "src/missing.py"
    graph_path.write_text(json.dumps(graph), encoding="utf-8")

    with pytest.raises(GraphifyValidationError, match="unmanifested source_file"):
        validate_graphify(tmp_path, expected_sources={"README.md"})


def test_canonicalizer_removes_volatile_metadata_without_changing_graph_endpoints(
    tmp_path: Path,
) -> None:
    _write_graph(tmp_path)

    canonicalize(tmp_path)

    graph_text = (tmp_path / "graphify-out" / "graph.json").read_text(encoding="utf-8")
    graph = json.loads(graph_text)
    manifest = json.loads((tmp_path / "graphify-out" / "manifest.json").read_text(encoding="utf-8"))
    report = (tmp_path / "graphify-out" / "GRAPH_REPORT.md").read_text(encoding="utf-8")
    assert "built_at_commit" not in graph
    assert graph["links"][0]["source"] == "readme"
    assert "mtime" not in manifest["README.md"]
    assert "Graph Freshness" not in report
    assert "(2026-08-02)" not in report
