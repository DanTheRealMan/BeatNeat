"""Validate and canonicalize Graphify artifacts without agent-local tooling."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_SOURCE_SUFFIXES = frozenset(
    {".html", ".json", ".md", ".py", ".svg", ".toml", ".txt", ".yaml", ".yml"}
)
_VOLATILE_REPORT_SECTION = re.compile(r"\n## Graph Freshness\n.*?(?=\n## |\Z)", re.DOTALL)
_DATED_REPORT_TITLE = re.compile(
    r"^(# Graph Report[^\r\n]*?)\s+\(\d{4}-\d{2}-\d{2}\)\s*$", re.MULTILINE
)


class GraphifyValidationError(RuntimeError):
    """Raised when generated Graphify artifacts do not describe one exact corpus."""


@dataclass(frozen=True, slots=True)
class GraphifyValidationResult:
    source_count: int
    node_count: int
    edge_count: int
    hyperedge_count: int
    canonical: bool


def tracked_graph_sources(root: Path, *, include_working_tree: bool = False) -> set[str]:
    """Return Graphify source paths from Git using argument-list execution."""

    arguments = ["git", "ls-files"]
    if include_working_tree:
        arguments.extend(["--cached", "--others", "--exclude-standard"])
    completed = subprocess.run(
        arguments,
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return {
        path
        for raw_path in completed.stdout.splitlines()
        if (path := raw_path.replace("\\", "/"))
        and not path.startswith("graphify-out/")
        and Path(path).suffix.casefold() in _SOURCE_SUFFIXES
    }


def validate_graphify(
    root: Path,
    *,
    expected_sources: set[str],
    require_canonical: bool = False,
) -> GraphifyValidationResult:
    """Verify manifest, JSON graph, HTML graph, and report as one bounded artifact set."""

    output = root / "graphify-out"
    manifest = _load_json_object(output / "manifest.json")
    graph = _load_json_object(output / "graph.json")
    html = _read_text(output / "graph.html")
    report = _read_text(output / "GRAPH_REPORT.md")
    errors: list[str] = []

    manifest_paths = set(manifest)
    missing = sorted(expected_sources - manifest_paths)
    extra = sorted(manifest_paths - expected_sources)
    if missing:
        errors.append(f"missing from manifest: {', '.join(missing)}")
    if extra:
        errors.append(f"not present in exact source tree: {', '.join(extra)}")

    nodes = _object_list(graph, "nodes", errors)
    links = _object_list(graph, "links", errors)
    hyperedges = _object_list(graph, "hyperedges", errors)
    node_ids = _unique_string_values(nodes, "id", "graph node", errors)
    graph_sources = {
        source for node in nodes if isinstance((source := node.get("source_file")), str) and source
    }
    unmanifested = sorted(graph_sources - manifest_paths)
    if unmanifested:
        errors.append(f"graph contains unmanifested source_file values: {', '.join(unmanifested)}")
    html_nodes = _html_json_array(html, "RAW_NODES", errors)
    html_edges = _html_json_array(html, "RAW_EDGES", errors)
    html_hyperedges = _html_json_array(html, "hyperedges", errors)
    html_node_ids = _unique_string_values(html_nodes, "id", "HTML node", errors)
    if node_ids != html_node_ids:
        errors.append("HTML node identities differ from graph.json")
    graph_endpoints = Counter((str(link.get("source")), str(link.get("target"))) for link in links)
    html_endpoints = Counter((str(link.get("from")), str(link.get("to"))) for link in html_edges)
    if graph_endpoints != html_endpoints:
        errors.append("HTML edge endpoints differ from graph.json")
    graph_hyperedge_nodes = {
        str(edge.get("id")): tuple(str(node) for node in edge.get("nodes", []))
        for edge in hyperedges
    }
    html_hyperedge_nodes = {
        str(edge.get("id")): tuple(str(node) for node in edge.get("nodes", []))
        for edge in html_hyperedges
    }
    if graph_hyperedge_nodes != html_hyperedge_nodes:
        errors.append("HTML hyperedges differ from graph.json")

    summary = re.search(r"-\s*([\d,]+) nodes\s*·\s*([\d,]+) edges", report)
    if summary is None:
        errors.append("GRAPH_REPORT.md does not contain a parseable node/edge summary")
    elif (int(summary.group(1).replace(",", "")), int(summary.group(2).replace(",", ""))) != (
        len(nodes),
        len(links),
    ):
        errors.append("GRAPH_REPORT.md node/edge counts differ from graph.json")
    lowered_report = report.casefold()
    for marker in ("unmanifested_source_path", "partial worker output", "extraction failure"):
        if marker in lowered_report:
            errors.append(f"GRAPH_REPORT.md contains failure marker: {marker}")

    canonical = (
        "built_at_commit" not in graph
        and all(not isinstance(value, dict) or "mtime" not in value for value in manifest.values())
        and "## Graph Freshness" not in report
        and _DATED_REPORT_TITLE.search(report) is None
    )
    if require_canonical and not canonical:
        errors.append("Graphify artifacts retain volatile commit, timestamp, or mtime metadata")
    if errors:
        raise GraphifyValidationError("Graphify validation failed:\n- " + "\n- ".join(errors))
    return GraphifyValidationResult(
        source_count=len(manifest_paths),
        node_count=len(nodes),
        edge_count=len(links),
        hyperedge_count=len(hyperedges),
        canonical=canonical,
    )


def canonicalize(root: Path) -> None:
    """Remove only known volatile metadata while preserving graph endpoints."""

    output = root / "graphify-out"
    graph_path = output / "graph.json"
    graph_text = _read_text(graph_path)
    graph_text, count = re.subn(
        r',\s*"built_at_commit"\s*:\s*"(?:[^"\\]|\\.)*"\s*(?=})',
        "",
        graph_text,
        count=1,
    )
    if count:
        _atomic_write(graph_path, graph_text)

    manifest_path = output / "manifest.json"
    manifest = _load_json_object(manifest_path)
    canonical_manifest: dict[str, Any] = {}
    for path in sorted(manifest):
        value = manifest[path]
        if not isinstance(value, dict):
            raise GraphifyValidationError(f"Manifest entry is not an object: {path}")
        canonical_manifest[path] = {key: value[key] for key in sorted(value) if key != "mtime"}
    _atomic_write(
        manifest_path,
        json.dumps(canonical_manifest, indent=2, ensure_ascii=True) + "\n",
    )

    report_path = output / "GRAPH_REPORT.md"
    report = _read_text(report_path)
    report = _DATED_REPORT_TITLE.sub(r"\1", report)
    report = _VOLATILE_REPORT_SECTION.sub("", report)
    _atomic_write(report_path, report.rstrip() + "\n")


def _load_json_object(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(_read_text(path))
    except json.JSONDecodeError as exc:
        raise GraphifyValidationError(f"Invalid JSON: {path.name}") from exc
    if not isinstance(value, dict):
        raise GraphifyValidationError(f"Expected a JSON object: {path.name}")
    return value


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise GraphifyValidationError(f"Required Graphify artifact is unavailable: {path}") from exc


def _object_list(graph: dict[str, Any], key: str, errors: list[str]) -> list[dict[str, Any]]:
    value = graph.get(key)
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        errors.append(f"graph.json {key} must be an array of objects")
        return []
    return value


def _unique_string_values(
    values: list[dict[str, Any]], key: str, label: str, errors: list[str]
) -> set[str]:
    result: list[str] = []
    for value in values:
        candidate = value.get(key)
        if not isinstance(candidate, str) or not candidate:
            errors.append(f"{label} has a missing or invalid {key}")
            continue
        result.append(candidate)
    if len(result) != len(set(result)):
        errors.append(f"{label} identities are not unique")
    return set(result)


def _html_json_array(html: str, name: str, errors: list[str]) -> list[dict[str, Any]]:
    prefix = f"const {name} = "
    start = html.find(prefix)
    if start < 0:
        errors.append(f"graph.html is missing {name}")
        return []
    value_start = start + len(prefix)
    try:
        value, _end = json.JSONDecoder().raw_decode(html, value_start)
    except json.JSONDecodeError:
        errors.append(f"graph.html contains invalid {name} JSON")
        return []
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        errors.append(f"graph.html {name} must be an array of objects")
        return []
    return value


def _atomic_write(path: Path, content: str) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(content, encoding="utf-8", newline="\n")
    temporary.replace(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate Graphify manifest/JSON/HTML/report consistency for one Git tree."
    )
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--include-working-tree", action="store_true")
    parser.add_argument("--canonicalize", action="store_true")
    parser.add_argument("--require-canonical", action="store_true")
    args = parser.parse_args(argv)
    root = args.root.absolute()
    try:
        if args.canonicalize:
            canonicalize(root)
        result = validate_graphify(
            root,
            expected_sources=tracked_graph_sources(
                root, include_working_tree=args.include_working_tree
            ),
            require_canonical=args.require_canonical,
        )
    except (GraphifyValidationError, subprocess.CalledProcessError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(
        "Graphify verified: "
        f"{result.source_count} sources, {result.node_count} nodes, "
        f"{result.edge_count} edges, {result.hyperedge_count} hyperedges; "
        f"canonical={'yes' if result.canonical else 'no'}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
