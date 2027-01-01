"""v0.7.69: interface and documentation parity, generated from the code instead of hand lists.

An interface audit found 20 gaps the hand-written
parity tests could not see: invalid examples (settings.update without its ``changes``
wrapper), operations that do not exist (``review.bulk_apply.execute``), HTTP fields silently
ignored, undo confirmation flags and media-writing MCP tools marked non-destructive, stale
schema numbers, and "(unreleased)" labels on released versions. Every check below derives both
sides from the code: the catalog (``_CAPABILITIES``), the dispatch (``AutomationService.invoke``,
read by ``scripts/operation_reference.py``), the MCP server's tool schemas, the FastAPI OpenAPI
document and the documents themselves.
"""

from __future__ import annotations

import argparse
import json
import re
import tomllib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.routing import APIRoute
from scripts.operation_reference import (
    AUTOMATION_DOC,
    OTHER_AREA,
    anchor,
    area_of,
    catalog_row_cells,
    dispatch_arguments,
    outputs,
    reference_text,
    split_description,
)
from scripts.release_labels import files as release_label_files
from scripts.release_labels import rewrite as rewrite_release_labels
from scripts.release_labels import stale_labels

from beatneat.application.settings_profile import _MACHINE_LOCAL_FIELDS, PROFILE_SCHEMA
from beatneat.automation import interface_map
from beatneat.automation.ai_app_limits import NOT_JUST_LOOKING
from beatneat.automation.api import create_api_app
from beatneat.automation.argument_rules import check_arguments
from beatneat.automation.service import _CAPABILITIES, _DESKTOP_ONLY_INTERACTIONS
from beatneat.automation.tag_import import TAG_IMPORT_PREVIEW
from beatneat.cli import build_parser
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.documentation_workspace import DOCUMENTATION_SECTIONS
from beatneat.ui.settings_layout import LEGACY_FIELDS

ROOT = Path(__file__).resolve().parents[3]
# 0.8.36 (part SP): the long documents are split into pages in folders below docs/.
DOCS = sorted((ROOT / "docs").rglob("*.md"))
README = ROOT / "README.md"
CHANGELOG = ROOT / "CHANGELOG.md"
# Older CHANGELOG entries live on archive pages (0.8.36, part SP).
CHANGELOG_ARCHIVES = sorted((ROOT / "docs" / "changelog").glob("*.md"))
CATALOG = {item.name: item for item in _CAPABILITIES}
DISPATCH = dispatch_arguments()
GROUPS = {item.group for item in _CAPABILITIES}


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _document(path: Path) -> str:
    """A document with the pages it was split into (``docs/user-guide.md`` and
    ``docs/user-guide/**``)."""

    folder = path.with_suffix("")
    pages = sorted(folder.rglob("*.md")) if folder.is_dir() else []
    return "\n".join(_text(item) for item in (path, *pages))


def _changelog_headings(pattern: str) -> list[str]:
    """The CHANGELOG's version headings and its archives', newest first."""

    found: list[str] = []
    for path in (CHANGELOG, *reversed(CHANGELOG_ARCHIVES)):
        found += re.findall(pattern, _text(path), re.M)
    return found


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def _pyproject_version() -> str:
    return str(tomllib.loads(_text(ROOT / "pyproject.toml"))["project"]["version"])


# --- the catalog, the dispatch and the surfaces --------------------------------------------


def test_the_catalog_names_exactly_the_dispatched_operations() -> None:
    names = [item.name for item in _CAPABILITIES]
    assert len(names) == len(set(names)), "an operation is in the catalog twice"
    assert set(names) == set(DISPATCH)
    assert len(DISPATCH) >= 150
    # The extraction reads real arguments (spot checks across the helper kinds).
    assert DISPATCH["review.apply.execute"].required == ("candidate_id", "confirmation_id", "path")
    assert "member_limit" in DISPATCH["duplicates.groups.list"].optional
    assert set(DISPATCH["library.play"].all) == {
        "follow_renames",
        "path",
        "player",
        "preview_seconds",
        "rating_key",
        "start_seconds",
        "track_id",
    }
    assert DISPATCH["review.apply.bulk_execute"].all == (
        "confirmation_id",
        "navidrome_unread",
        "navidrome_write_now",
        "playlist_exception_confirmation_id",
        # 0.8.65 review: the preview's saved covers the Apply may write.
        "saved_cover_decisions",
        "selections",
        "source_removal_confirmation_id",
        "use_history",
        # 0.8.65 verification: the preview's saved covers Keep this cover withdrew.
        "withdraw_saved_cover_decisions",
    )
    assert DISPATCH["plex.sync.preview"].required == ("paths",)


def test_every_operation_has_a_typed_tool_and_a_route_or_a_declared_reason() -> None:
    tools = interface_map.mcp_tools_by_operation()
    routes = interface_map.http_routes_by_operation()
    missing = {
        name: frozenset(
            ({"mcp"} if name not in tools else set()) | ({"http"} if name not in routes else set())
        )
        for name in CATALOG
    }
    declared = {
        name: surfaces for name, (surfaces, _r) in interface_map.GENERIC_ONLY_OPERATIONS.items()
    }
    assert {name: surfaces for name, surfaces in missing.items() if surfaces} == declared
    assert all(
        reason.strip() for _surfaces, reason in interface_map.GENERIC_ONLY_OPERATIONS.values()
    )
    # Every typed tool and dedicated route runs one catalog operation (or is declared not to).
    assert set(interface_map.mcp_tools()) - set().union(*tools.values()) == set(
        interface_map.NON_OPERATION_TOOLS
    )
    app = create_api_app(SimpleNamespace(), api_token="parity-test")  # type: ignore[arg-type]
    unmapped = {
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods
        if interface_map.route_operation(method, route.path, CATALOG) is None
    }
    assert unmapped == set(interface_map.NON_OPERATION_ROUTES)
    assert set(interface_map.ROUTE_OPERATIONS.values()) <= set(CATALOG)
    assert set(interface_map.TOOL_OPERATIONS.values()) <= set(CATALOG)


def test_the_capabilities_document_declares_the_generic_only_operations() -> None:
    from beatneat.automation.service import AutomationService

    stand_in = SimpleNamespace(interface_version=AutomationService.interface_version)
    document = AutomationService.capabilities(stand_in)  # type: ignore[arg-type]
    declared = {item["name"]: item for item in document["generic_only_operations"]}
    assert set(declared) == set(interface_map.GENERIC_ONLY_OPERATIONS)
    assert declared["maintenance.cache.prune"]["missing"] == ["http", "mcp"]
    automation = _text(AUTOMATION_DOC)
    for name, (_surfaces, reason) in interface_map.GENERIC_ONLY_OPERATIONS.items():
        assert f"`{name}`" in automation
        assert reason in automation, name
    assert "generic_only_operations" in automation


def test_every_mcp_tool_takes_exactly_its_operations_arguments() -> None:
    for name, tool in interface_map.mcp_tools().items():
        operation = interface_map.tool_operation(name, CATALOG)
        if operation is None:
            continue
        schema = tool.parameters or {}
        properties = set(schema.get("properties", {}))
        expected = DISPATCH[operation]
        assert properties == set(expected.all), (name, operation)
        # A required dispatch argument is required by the tool too.
        assert set(expected.required) <= set(schema.get("required", [])), (name, operation)


def _route_parameters(spec: dict[str, Any], schemas: dict[str, Any]) -> set[str]:
    names = {
        parameter["name"]
        for parameter in spec.get("parameters", [])
        if parameter.get("in") in {"query", "path"}
    }
    body = spec.get("requestBody", {}).get("content", {}).get("application/json", {})
    schema = body.get("schema", {})
    for candidate in [schema, *schema.get("anyOf", [])]:
        reference = candidate.get("$ref")
        if reference:
            names |= set(schemas[reference.rsplit("/", 1)[-1]].get("properties", {}))
    return names


# Route parameters the dispatch names differently (the generic call keeps its spelling).
_HTTP_SPELLINGS: dict[tuple[str, str], dict[str, str]] = {
    ("POST", "/v1/audio/repair-truncated-frames/execute"): {"preview_id": "preview_id"},
}


def test_every_dedicated_route_takes_exactly_its_operations_arguments() -> None:
    app = create_api_app(SimpleNamespace(), api_token="parity-test")  # type: ignore[arg-type]
    openapi = app.openapi()
    schemas = openapi["components"]["schemas"]
    checked = 0
    for route in app.routes:
        if not isinstance(route, APIRoute) or not route.include_in_schema:
            continue
        for method in route.methods:
            operation = interface_map.route_operation(method, route.path, CATALOG)
            if operation is None:
                continue
            spec = openapi["paths"][route.path][method.lower()]
            parameters = _route_parameters(spec, schemas)
            assert parameters == set(DISPATCH[operation].all), (method, route.path, operation)
            checked += 1
    assert checked >= 130


def test_mcp_annotations_follow_the_catalog() -> None:
    for name, tool in interface_map.mcp_tools().items():
        operation = interface_map.tool_operation(name, CATALOG)
        if operation is None:
            continue
        capability = CATALOG[operation]
        annotations = tool.annotations
        assert annotations is not None, name
        if operation in _PLAYBACK_OPERATIONS:
            continue  # plays audio: changes no data, but is not read-only either
        changes = (
            capability.mutates_media
            or capability.mutates_database
            or capability.controls_server
            or capability.changes_system
            # Also includes actions on a pending AcoustID credential.
            or operation in NOT_JUST_LOOKING
        )
        assert bool(annotations.read_only_hint) is not changes, name
        if capability.mutates_media:
            # A media write is destructive; a Plex-only change may be too (a merge).
            assert annotations.destructive_hint is True, name


# The operations that make durable changes to this computer outside the library.
# A new one must be added here on purpose, so it can never slip in as read-only.
_SYSTEM_CHANGING_OPERATIONS = frozenset(
    {"system.plugins.sandbox.remove", "settings.acoustid.link.poll"}
)


def test_only_the_reviewed_operations_change_this_computer_and_mcp_marks_them_destructive() -> None:
    flagged = {name for name, capability in CATALOG.items() if capability.changes_system}
    assert flagged == _SYSTEM_CHANGING_OPERATIONS
    seen = set()
    for name, tool in interface_map.mcp_tools().items():
        operation = interface_map.tool_operation(name, CATALOG)
        if operation not in _SYSTEM_CHANGING_OPERATIONS:
            continue
        seen.add(operation)
        assert tool.annotations is not None, name
        assert tool.annotations.destructive_hint is True, name
        assert not tool.annotations.read_only_hint, name
    assert seen == _SYSTEM_CHANGING_OPERATIONS


_PLAYBACK_OPERATIONS = frozenset(
    {"library.play", "library.play.stop", "library.play.pause", "library.play.resume"}
)


def test_every_undo_is_confirmed_by_the_operation_it_undoes() -> None:
    for item in _CAPABILITIES:
        if item.name.endswith(".undo") or item.name.endswith("_undo"):
            assert item.confirmation == "operation_id", item.name


# --- the documents ---------------------------------------------------------------------------


@pytest.mark.parametrize("page", ["developer-guide.md", "project-status.md"])
def test_the_summary_tables_count_the_current_operations(page: str) -> None:
    table = _text(ROOT / "docs" / page)
    assert f"| Automation operations | {len(CATALOG)} catalog " in table


def test_the_generated_reference_and_catalog_columns_are_current() -> None:
    stale = [
        path.relative_to(ROOT).as_posix()
        for path, content in outputs().items()
        if not path.is_file() or _text(path) != content
    ]
    assert stale == [], (
        "the operation reference is stale: run `uv run python scripts/operation_reference.py "
        "--write`"
    )


def _reference_block() -> str:
    """The generated area pages of the operation reference (0.8.36, part SP: one page per
    area, ``docs/automation/reference/``)."""

    return reference_text()


def test_the_reference_table_rows_follow_the_catalog_flags() -> None:
    rows = {}
    for line in _reference_block().split("\n"):
        match = re.match(r"\| \[`([^`]+)`\]\(#op-[^)]+\) \| ", line)
        if match:
            rows[match.group(1)] = tuple(line.split(" | ", 4)[1:4])
    for item in _CAPABILITIES:
        assert rows.get(item.name) == catalog_row_cells(item), item.name


def test_every_description_has_a_lead_and_a_safety_segment_in_a_named_area() -> None:
    """The catalog describes each operation's current behaviour in one format: a lead sentence,
    then labeled Arguments, Result, Safety, Settings and Limits (Safety always)."""

    block = _reference_block()
    for item in _CAPABILITIES:
        assert area_of(item.name) != OTHER_AREA, item.name
        assert f'<a id="{anchor(item.name)}"></a>' in block, item.name
        lead, _rest, segments = split_description(item.summary)
        assert lead.endswith("."), item.name
        assert "Safety" in segments, item.name
        assert f"<code>{item.name}</code>: " in block, item.name
        assert (
            re.search(
                r"\b0\.\d+\.\d+\b|\bowner's\b|\bthe owner\b|\b20\d\d-[01]\d-[0-3]\d\b",
                item.summary.replace("server owner's", ""),
            )
            is None
        ), item.name


_DOTTED = re.compile(r"`([a-z][a-z_]*(?:\.[a-z_0-9*|]+)+)`")


# Dotted names in backticks that are not operations (checked here once).
_NOT_OPERATIONS = frozenset({"library.update.section"})  # a Plex activity type


def _families() -> set[str]:
    names = set(CATALOG) | {item.name for item in _DESKTOP_ONLY_INTERACTIONS}
    families = set(names)
    for name in names:
        parts = name.split(".")
        families |= {".".join(parts[:index]) for index in range(1, len(parts))}
    return families


def test_every_operation_name_the_documents_cite_exists() -> None:
    families = _families()
    unknown = []
    for path in [*DOCS, README, CHANGELOG]:
        for match in _DOTTED.finditer(_text(path)):
            name = match.group(1)
            if name.split(".", 1)[0] not in GROUPS:
                continue
            for part in name.split("|"):
                candidate = part.removesuffix(".*").rstrip(".*")
                if "." not in candidate and part != name.split("|")[0]:
                    continue  # `library.full_auto.preview|execute`: the suffix of the first
                if candidate.startswith(("settings.", "library.", "plex.")) and "_" in candidate:
                    pass
                if candidate in _NOT_OPERATIONS:
                    continue
                if candidate not in families and not _is_field_path(candidate):
                    unknown.append(f"{path.name}: {name}")
    assert unknown == []


def _is_field_path(name: str) -> bool:
    """A dotted response field (``plex_sync.scan_wait_seconds``) is not an operation name."""

    return name.split(".", 1)[0] not in GROUPS


_CALL = re.compile(r"automation call ([a-z_]+\.[a-z0-9_.]+)((?: --[a-z-]+(?: '[^']*'| \S+)?)*)")


def test_every_terminal_example_names_a_real_operation_and_its_arguments() -> None:
    for path in [*DOCS, README]:
        for match in _CALL.finditer(_text(path)):
            operation, options = match.group(1), match.group(2)
            if operation.endswith("."):
                continue
            assert operation in CATALOG, f"{path.name}: automation call {operation}"
            flags = re.findall(r"--[a-z-]+", options)
            # 0.8.61: --csv-output saves any result's CSV export.
            accepted = {"--input", "--input-file", "--csv-output"}
            if operation == TAG_IMPORT_PREVIEW:
                accepted.add("--csv-file")
            assert set(flags) <= accepted, f"{path.name}: {match.group(0)}"
            inline = re.search(r"--input '([^']*)'", options)
            if inline is None or "..." in inline.group(1):
                continue  # none, or an illustrative object
            arguments = json.loads(inline.group(1))
            assert isinstance(arguments, dict)
            assert set(arguments) <= set(DISPATCH[operation].all), f"{path.name}: {operation}"
            check_arguments(operation, arguments)


_HTTP_EXAMPLE = re.compile(
    r"`(GET|POST|PATCH|PUT|DELETE) (/v1/[^`\s]+)`\s*(?:with\s*)?`(\{[^`]*\})`"
)
_MCP_EXAMPLE = re.compile(r"`([a-z][a-z0-9_]+)\((\{[^`]*\})\)`")


def test_every_inline_http_and_mcp_json_example_is_a_valid_request() -> None:
    app = create_api_app(SimpleNamespace(), api_token="parity-test")  # type: ignore[arg-type]
    openapi = app.openapi()
    schemas = openapi["components"]["schemas"]
    tools = interface_map.mcp_tools()
    seen = 0
    for path in [*DOCS, README]:
        text = _text(path)
        for match in _HTTP_EXAMPLE.finditer(text):
            method, route, body = match.groups()
            if "..." in body:
                continue  # an illustrative object
            spec = openapi["paths"].get(route, {}).get(method.lower())
            assert spec is not None, f"{path.name}: {method} {route}"
            document = json.loads(body)
            assert set(document) <= _route_parameters(spec, schemas), f"{path.name}: {route}"
            operation = interface_map.route_operation(method, route, CATALOG)
            if operation is not None:
                check_arguments(operation, document)
            seen += 1
        for match in _MCP_EXAMPLE.finditer(text):
            name, body = match.groups()
            if name not in tools or "..." in body:
                continue
            document = json.loads(body)
            properties = set((tools[name].parameters or {}).get("properties", {}))
            assert set(document) <= properties, f"{path.name}: {name}"
            operation = interface_map.tool_operation(name, CATALOG)
            if operation is not None:
                check_arguments(operation, document)
            seen += 1
    assert seen >= 2


def test_every_cli_option_is_documented() -> None:
    documented = _document(AUTOMATION_DOC) + _text(README)
    missing = []

    def walk(parser: argparse.ArgumentParser, prefix: str) -> None:
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                for name, child in action.choices.items():
                    if child.description == argparse.SUPPRESS or name == "smb-probe-worker":
                        continue
                    if f"{prefix} {name}".strip() not in documented and name not in documented:
                        missing.append(f"{prefix} {name}")
                    walk(child, f"{prefix} {name}".strip())
            elif action.help != argparse.SUPPRESS:
                for option in action.option_strings:
                    if option in {"-h", "--help"}:
                        continue
                    if option not in documented:
                        missing.append(f"{prefix} {option}")

    walk(build_parser(), "")
    assert missing == []


def _section_text(section_id: str) -> str:
    """A full-guide section's words: its paragraphs and, since 0.8.36 (part DOC), the lists and
    texts of its structured blocks, without markup."""

    from beatneat.ui.help_topics import plain_text

    section = next(item for item in DOCUMENTATION_SECTIONS if item.section_id == section_id)
    words = [*section.details]
    for block in section.blocks:
        words.extend(_block_words(block))
    return plain_text(" ".join(words))


def _block_words(block: object) -> list[str]:
    from beatneat.ui.documentation_model import DocCallout, DocItem, DocList, DocText

    if isinstance(block, (DocText, DocCallout)):
        return [block.text]
    if isinstance(block, DocList):
        found: list[str] = []

        def items(entries: tuple[DocItem, ...]) -> None:
            for entry in entries:
                found.append(entry.text)
                items(entry.children)

        items(block.items)
        return found
    return []


def test_the_documents_state_the_current_settings_profile_schema() -> None:
    number = int(PROFILE_SCHEMA.rsplit("-v", 1)[1])
    business = _text(ROOT / "docs" / "business-logic.md")
    intro = business[business.index('## <img src="../src/beatneat/assets/icons/settings.svg"') :]
    assert f"schema v{number} " in intro[:600]
    assert f"schema v{number} " in _section_text("settings-profiles")
    # No document claims an older schema is the current one.
    for path in [*DOCS, README]:
        for match in re.finditer(r"schema v(\d+) since", _text(path)):
            assert int(match.group(1)) == number, f"{path.name}: {match.group(0)}"


def test_the_machine_local_fields_are_listed_where_profiles_are_explained() -> None:
    in_app = _section_text("settings-profiles")
    guide = _document(ROOT / "docs" / "user-guide.md")
    for field in sorted(_MACHINE_LOCAL_FIELDS - LEGACY_FIELDS):
        label = SETTINGS_BY_FIELD[field].label
        assert label in in_app, field
        assert f"`{field}`" in guide, field


def test_the_business_logic_settings_table_uses_the_desktop_labels() -> None:
    business = _document(ROOT / "docs" / "business-logic.md")
    rows = {}
    for line in business.split("\n"):
        match = re.match(r"\| `([a-z_0-9]+)` \| ([^|]+) \| ", line)
        if match and match.group(1) in SETTINGS_BY_FIELD and "→" in match.group(2):
            rows[match.group(1)] = match.group(2)
    assert len(rows) >= len(SETTINGS_BY_FIELD) - 5
    for field, location in rows.items():
        assert SETTINGS_BY_FIELD[field].label in location, (field, location)


def test_the_duplicate_ranking_texts_name_every_criterion_in_order() -> None:
    """DOC-3: the in-app text and the Duplicates dialog left out the folder fit and the path.
    0.8.37 (part RD2): the dialog retired; the tool page's Results tab says it after an audit."""

    from beatneat.domain.duplicate_copies import criteria
    from beatneat.ui.documentation_business_logic import BUSINESS_LOGIC_SECTION
    from beatneat.ui.tool_adapters_duplicates import RANKING

    phrases = {
        "lossless": "lossless",
        "bitrate": "bit rate",
        "integrity": "integrity",
        "location": (
            "preferred folder",
            SETTINGS_BY_FIELD["duplicate_copies_location_priority"].label,
        ),
        "folder_fit": "folder fits its own tags",
        "tags": "reviewed tags",
        "standard_name": "standard name",
        "path": "shorter path",
    }
    business = " ".join(
        str(getattr(block, "text", ""))
        + " ".join(str(getattr(item, "text", "")) for item in getattr(block, "items", ()))
        for block in BUSINESS_LOGIC_SECTION.blocks
    )
    texts = {
        "tool page": RANKING,
        "in-app": business[business.index("Duplicates groups copies of each") :],
    }
    for label, text in texts.items():
        position = -1
        for criterion in criteria("lossless_bitrate_integrity"):
            options = phrases[criterion]
            found = [
                text.find(option, position + 1)
                for option in (options if isinstance(options, tuple) else (options,))
            ]
            found = [index for index in found if index > position]
            assert found, (label, criterion)
            position = min(found)


# --- release hygiene -------------------------------------------------------------------------


def _released(version: str, current: str) -> bool:
    return _version_key(version) <= _version_key(current)


def test_no_released_version_is_labelled_unreleased() -> None:
    current = _pyproject_version()
    labelled = re.compile(r"v?(\d+\.\d+\.\d+)`?\*{0,2} \((?:unreleased|unreleased;[^)]*)\)")
    for path in [*DOCS, README, CHANGELOG]:
        for match in labelled.finditer(_text(path)):
            assert not _released(match.group(1), current), f"{path.name}: {match.group(0)}"


def test_the_roadmap_lists_released_versions_as_released() -> None:
    current = _pyproject_version()
    status = _text(ROOT / "docs" / "project-status.md")
    _, roadmap_heading, rest = status.partition("\n## Roadmap and backlog\n")
    assert roadmap_heading, "project-status.md has no roadmap section"
    roadmap = rest.split("\n## ", 1)[0]
    milestones = roadmap.split("\n### Approved and scheduled\n", 1)[0]
    headings = re.compile(r"^(?:#{3,6} .+|\*\*.+|- \*\*.+?\*\*)", re.M)
    version_number = re.compile(r"\bv?(\d+\.\d+\.\d+)\b")
    released = {
        version
        for version in _changelog_headings(r"^## (\d+\.\d+\.\d+) \(\d{4}-\d{2}-\d{2}\)")
        if _version_key(version) <= _version_key(current)
    }
    stale = [
        heading
        for heading in headings.findall(roadmap)
        if re.search(r"\bcandidate\b", heading, re.I)
        and released.intersection(version_number.findall(heading))
    ]
    listed = version_number.findall("\n".join(headings.findall(milestones)))
    assert current in listed, f"List {current} among released roadmap milestones"
    assert not stale, f"Remove candidate labels from released roadmap headings: {stale}"


def test_no_released_version_is_labelled_unreleased_in_the_code() -> None:
    """0.7.99: capability, setting and documentation strings, docstrings and comments too.

    Example: 298 API, MCP and settings descriptions (service.py, api.py,
    config.py, mcp_server.py, the in-app documentation) still called 0.7.94-0.7.98 unreleased
    after they shipped; only the documents were checked. ``scripts/release_labels.py --write``
    drops the labels with the version bump.
    """

    current = _pyproject_version()
    stale = [
        label.describe(ROOT)
        for path in release_label_files(("src", "scripts", "docs", "README.md", "CHANGELOG.md"))
        for label in stale_labels(_text(path), current, path)
    ]
    assert not stale, "run `uv run python scripts/release_labels.py --write`:\n" + "\n".join(
        stale[:40]
    )


def test_the_release_label_rewrite_keeps_the_version_and_the_rest() -> None:
    """0.7.99: each stale form, across string and comment breaks, and a newer version kept."""

    cases = {
        "0.7.97 (unreleased) part B: x": "0.7.97 part B: x",
        "(0.7.97 (unreleased)).": "(0.7.97).",
        "0.7.97 (unreleased, ruling cl): x": "0.7.97 (ruling cl): x",
        "0.7.96 (unreleased; follow-up f): x": "0.7.96 (follow-up f): x",
        "Read-only (0.7.97, unreleased, part B; x)": "Read-only (0.7.97, part B; x)",
        "saved run (0.7.96, unreleased).": "saved run (0.7.96).",
        "(0.7.94 unreleased, part B: A4)": "(0.7.94, part B: A4)",
        '"x 0.7.98 "\n        "(unreleased) part B: y"': '"x 0.7.98 "\n        "part B: y"',
        '"(0.7.95 "\n        "(unreleased)): y"': '"(0.7.95"\n        "): y"',
        "# a 0.7.96\n# (unreleased) part C: x": "# a 0.7.96\n# part C: x",
        "(0.7.94,\n        unreleased, part B; x)": "(0.7.94,\n        part B; x)",
        "`0.7.97` (unreleased) x": "`0.7.97` x",
        "0.7.99 (unreleased) part A": "0.7.99 (unreleased) part A",
    }
    for before, after in cases.items():
        assert rewrite_release_labels(before, "0.7.98") == after, before
        expected_stale = before != after
        assert bool(list(stale_labels(before, "0.7.98", ROOT))) is expected_stale, before


def test_the_versions_agree_with_pyproject() -> None:
    current = _pyproject_version()
    headings = re.findall(r"^## (\d+\.\d+\.\d+) \(([^)]*)\)", _text(CHANGELOG), re.M)
    assert [_version_key(v) for v, _d in headings] == sorted(
        (_version_key(v) for v, _d in headings), reverse=True
    )
    top, _label = headings[0]
    # 0.7.78: unreleased versions newer than pyproject may stack above the current one while
    # parallel parts are built (0.7.78 on 0.7.77, both on 0.7.74).
    unreleased = 0
    while headings[unreleased][0] != current:
        version, label = headings[unreleased]
        assert _version_key(version) > _version_key(current) and label == "unreleased", version
        unreleased += 1
    allowed = {version for version, _date in headings[: unreleased + 1]}
    # The README names no version: its release badge shows the newest release.
    status = re.search(
        r"\| Current development version \| `(\d+\.\d+\.\d+)`",
        _text(ROOT / "docs" / "project-status.md"),
    )
    for found in (status,):
        assert found is not None
        assert found.group(1) in allowed | {top}
    lock = re.search(
        r'\[\[package\]\]\nname = "beatneat"\nversion = "([^"]+)"', _text(ROOT / "uv.lock")
    )
    assert lock is not None and lock.group(1) == current


def test_the_version_history_is_the_changelog_with_an_entry_per_release() -> None:
    """The automation reference describes current behaviour only; what each release changed in the
    interfaces is in the changelog, one entry per release, newest first."""

    automation = _text(AUTOMATION_DOC)
    history = automation[automation.index("## Compatibility and version history") :]
    assert "](../CHANGELOG.md)" in history
    assert re.search(r"^v0\.\d+\.\d+[ :]", automation, re.M) is None
    current = _version_key(_pyproject_version())
    headings = [_version_key(item) for item in _changelog_headings(r"^## (\d+\.\d+\.\d+) \(")]
    assert headings == sorted(headings, reverse=True), "the changelog is not newest first"
    assert current in headings
    unused = {(0, 7, 75), (0, 7, 76)}  # numbers reserved and never released
    for patch in range(40, 100):
        if (0, 7, patch) <= current and (0, 7, patch) not in unused:
            assert (0, 7, patch) in headings, f"v0.7.{patch} has no changelog entry"


@pytest.mark.parametrize("path", ["docs/changelog/0.1.0-0.7.69.md"])
def test_the_changelog_dates_are_the_tags_local_dates(path: str) -> None:
    """VER-1: v0.7.55 was tagged 2026-10-05 01:09 -0500 (the heading said 2026-10-04)."""

    assert "## 0.7.55 (2026-10-05)" in _text(ROOT / path)
