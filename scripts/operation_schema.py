"""The names and types every operation takes, read from the dedicated HTTP routes and MCP tools.

``scripts/operation_reference.py --write`` writes them to
``src/beatneat/automation/operation_arguments.json``. ``beatneat.automation.argument_rules``
checks every request against that file, whichever way it came in. Only names and types are kept.
Limits, choices and rules between arguments stay with the operations.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_FILE = ROOT / "src" / "beatneat" / "automation" / "operation_arguments.json"

_TEXT: dict[str, Any] = {"type": "string"}
_PATH: dict[str, Any] = {"type": "string", "format": "path"}
_WHOLE: dict[str, Any] = {"type": "integer"}
_SWITCH: dict[str, Any] = {"type": "boolean"}
_NULL: dict[str, Any] = {"type": "null"}


def _list_of(item: dict[str, Any]) -> dict[str, Any]:
    return {"type": "array", "items": item}


def _or_null(schema: dict[str, Any]) -> dict[str, Any]:
    return {"anyOf": [schema, _NULL]}


# Operations that have neither a dedicated route nor a typed tool, so nothing else says what their
# arguments are.
GENERIC_ONLY: dict[str, dict[str, dict[str, Any]]] = {
    "artwork.discover_many": {
        "items": _list_of(
            {
                "type": "object",
                "properties": {
                    "path": _PATH,
                    "candidate_id": _or_null(_TEXT),
                    "reviewer_values": _or_null({"type": "object"}),
                },
                "additionalProperties": False,
            }
        ),
        "include_linked_discogs": _or_null(_SWITCH),
    },
    "settings.ai_apps.update": {"may_apply": _SWITCH},
    "settings.profile.export": {"target": _PATH, "replace_existing": _SWITCH},
    "settings.profile.preview_import": {"source": _PATH},
    "settings.profile.apply_import": {"source": _PATH, "confirmation_id": _TEXT},
    "maintenance.cache.preview_prune": {"retention_days": _WHOLE},
    "maintenance.cache.prune": {"retention_days": _WHOLE, "confirmation_id": _TEXT},
    "maintenance.backups.preview": {
        "retention_days": _or_null(_WHOLE),
        "scope": _TEXT,
        "older_than_days": _or_null(_WHOLE),
        "limit": _WHOLE,
        "destination": _TEXT,
    },
    "maintenance.backups.prune": {
        "retention_days": _or_null(_WHOLE),
        "confirmation_id": _TEXT,
        "scope": _TEXT,
        "older_than_days": _or_null(_WHOLE),
        "limit": _WHOLE,
        "destination": _TEXT,
    },
    "maintenance.backups.preview_clear": {"destination": _TEXT, "limit": _WHOLE},
    "maintenance.backups.clear": {
        "destination": _TEXT,
        "confirmation_id": _TEXT,
        "limit": _WHOLE,
    },
    "maintenance.interrupted_stage.preview": {
        "destination": _TEXT,
        "operation_ids": _or_null(_list_of(_TEXT)),
    },
    "maintenance.interrupted_stage.clear": {
        "destination": _TEXT,
        "confirmation_id": _TEXT,
        "operation_ids": _or_null(_list_of(_TEXT)),
    },
    "maintenance.activity.record": {
        "operation_id": _TEXT,
        "scope": _TEXT,
        "event": _TEXT,
        "message": _TEXT,
    },
    "maintenance.database.backup": {"destination": _PATH, "replace": _SWITCH},
    "maintenance.database.preview_restore": {"source": _PATH},
    "maintenance.database.restore": {"source": _PATH, "confirmation_id": _TEXT},
    "maintenance.database.preview_prune": {"older_than_days": _WHOLE},
    "maintenance.database.prune": {"confirmation_id": _TEXT},
    "maintenance.database.compact": {
        "destination": _PATH,
        "replace": _SWITCH,
        "at_next_start": _SWITCH,
        "cancel_scheduled": _SWITCH,
    },
    "maintenance.database.compress.preview": {
        "tables": _or_null(_list_of(_TEXT)),
        "sample_rows": _WHOLE,
        "chunk_rows": _WHOLE,
    },
    "maintenance.database.compress.execute": {
        "confirmation_id": _TEXT,
        "tables": _or_null(_list_of(_TEXT)),
        "chunk_rows": _WHOLE,
    },
    "maintenance.smb_check": {"root": _PATH, "timeout_seconds": {"type": "number"}},
}

# The selected songs of a bulk Apply: a route takes them as plain objects of text.
_SELECTIONS = _list_of(
    {
        "type": "object",
        "properties": {"path": _PATH, "candidate_id": _TEXT},
        "additionalProperties": False,
    }
)
FIELDS: dict[tuple[str, str], dict[str, Any]] = {
    (operation, "selections"): _SELECTIONS
    for operation in (
        "review.approve_as_is",
        "review.apply.bulk_preview",
        "review.apply.bulk_execute",
    )
}
# The generic call takes Plex's rating keys as numbers too, as Plex itself gives them.
_RATING_KEY: dict[str, Any] = {"anyOf": [_TEXT, _WHOLE, _NULL]}
FIELDS["library.play", "rating_key"] = _RATING_KEY
FIELDS["plex.track.links", "rating_keys"] = _or_null(_list_of({"anyOf": [_TEXT, _WHOLE]}))
# A saved view of Tracks may still name its sort column by position.
MODEL_FIELDS: dict[str, dict[str, dict[str, Any]]] = {"TrackViewLayout": {"sort_column": _WHOLE}}

_KINDS = ("string", "integer", "number", "boolean", "array", "object")

# A blank name of a file or folder would mean the folder BeatNeat runs in.
_PATH_NAMES = frozenset({"path", "paths"})


def _names_a_path(schema: dict[str, Any]) -> dict[str, Any]:
    if schema.get("type") == "string":
        return {**schema, "format": "path"}
    if "items" in schema:
        return {**schema, "items": _names_a_path(schema["items"])}
    if "anyOf" in schema:
        return {**schema, "anyOf": [_names_a_path(item) for item in schema["anyOf"]]}
    return schema


def _type_of(value: object) -> str:
    if isinstance(value, bool):
        return "boolean"
    return {int: "integer", float: "number", str: "string", type(None): "null"}[type(value)]


class _Reader:
    """One interface's schemas, reduced to names and types."""

    def __init__(self, components: Mapping[str, Any], definitions: dict[str, Any]) -> None:
        self._components = components
        self._definitions = definitions

    def _model(self, reference: str) -> str:
        name = reference.rsplit("/", 1)[-1]
        if name not in self._definitions:
            self._definitions[name] = {}  # A model may hold itself.
            self._definitions[name] = self.reduced(self._components[name])
            if name in MODEL_FIELDS:
                self._definitions[name]["properties"].update(MODEL_FIELDS[name])
        return name

    def reduced(self, schema: Mapping[str, Any]) -> dict[str, Any]:
        if "$ref" in schema:
            return {"$ref": self._model(schema["$ref"])}
        if len(schema.get("allOf", ())) == 1:
            return self.reduced(schema["allOf"][0])
        choices = [*schema.get("anyOf", ()), *schema.get("oneOf", ())]
        if choices:
            return _any_of(self.reduced(item) for item in choices)
        if "const" in schema:
            # It tells apart the objects a list may hold, such as the steps of a sound chain.
            return {"type": _type_of(schema["const"]), "const": schema["const"]}
        if "enum" in schema:
            kinds = sorted({_type_of(item) for item in schema["enum"]})
            return _any_of({"type": name} for name in kinds)
        kind = schema.get("type")
        if kind == "array":
            places = schema.get("prefixItems") or [schema.get("items") or {}]
            return {"type": "array", "items": _any_of(self.reduced(item) for item in places)}
        if kind == "object" or "properties" in schema:
            return self._object(schema)
        if kind is None:
            return {}
        path = {"format": "path"} if schema.get("format") == "path" else {}
        return {"type": kind, **path}

    def _object(self, schema: Mapping[str, Any]) -> dict[str, Any]:
        found: dict[str, Any] = {"type": "object"}
        extra = schema.get("additionalProperties")
        if "properties" in schema:
            found["properties"] = {
                name: self.reduced(_named_path(name, item))
                for name, item in schema["properties"].items()
            }
            if extra is not True:
                # A model that ignores what it doesn't know refuses it here.
                found["additionalProperties"] = False
        elif isinstance(extra, Mapping):
            found["additionalProperties"] = self.reduced(extra)
        return found


def _named_path(name: str, schema: Any) -> Any:
    return _names_a_path(dict(schema)) if name in _PATH_NAMES else schema


def _any_of(schemas: Iterable[dict[str, Any]]) -> dict[str, Any]:
    kept: list[dict[str, Any]] = []
    for schema in schemas:
        for item in schema.get("anyOf", [schema]):
            if item not in kept:
                kept.append(item)
    if {} in kept:
        return {}
    return kept[0] if len(kept) == 1 else {"anyOf": kept}


def _kinds(schema: Mapping[str, Any]) -> set[str]:
    """The kinds of a value, null aside. A shared model counts as every kind."""

    kinds: set[str] = set()
    for item in schema.get("anyOf", [schema]):
        kinds |= {item["type"]} if "type" in item else set(_KINDS)
    return kinds - {"null"}


def _takes_null(schema: Mapping[str, Any]) -> bool:
    return _NULL in schema.get("anyOf", [schema])


def _route_arguments(
    spec: Mapping[str, Any], components: Mapping[str, Any], reader: _Reader
) -> dict[str, dict[str, Any]]:
    found = {
        item["name"]: reader.reduced(_named_path(item["name"], item["schema"]))
        for item in spec.get("parameters", [])
        if item.get("in") in {"query", "path"}
    }
    body = spec.get("requestBody", {}).get("content", {}).get("application/json", {})
    schema = body.get("schema", {})
    for candidate in [schema, *schema.get("anyOf", [])]:
        if "$ref" in candidate:
            model = components[candidate["$ref"].rsplit("/", 1)[-1]]
            for name, item in model.get("properties", {}).items():
                found[name] = reader.reduced(_named_path(name, item))
    return found


def argument_schemas(names: Mapping[str, Iterable[str]]) -> dict[str, Any]:
    """``operations`` (each operation's arguments) and the ``models`` they share.

    ``names``: every operation and the arguments its handler reads. A route's types win. A tool
    adds only that an argument may be left empty (null)."""

    from types import SimpleNamespace

    from beatneat.automation.api import create_api_app
    from beatneat.automation.interface_map import mcp_tools, route_operation, tool_operation

    app = create_api_app(
        SimpleNamespace(),  # type: ignore[arg-type]
        api_token="operation-schema",  # a placeholder; the app only lists its routes
    )
    document = app.openapi()
    components = document["components"]["schemas"]
    models: dict[str, Any] = {}
    reader = _Reader(components, models)
    typed: dict[str, dict[str, dict[str, Any]]] = {}
    for path, methods in document["paths"].items():
        for method, spec in methods.items():
            operation = route_operation(method, path, set(names))
            if operation is not None:
                for name, schema in _route_arguments(spec, components, reader).items():
                    typed.setdefault(operation, {}).setdefault(name, schema)
    for tool_name, tool in mcp_tools().items():
        operation = tool_operation(tool_name, names)
        if operation is None:
            continue
        schema = tool.parameters or {}
        own = _Reader(schema.get("$defs", {}), {})
        for name, item in schema.get("properties", {}).items():
            known = typed.setdefault(operation, {})
            found = own.reduced(item)
            if name not in known or not _kinds(found) & _kinds(known[name]):
                # A route that takes it in the address has it as text.
                known[name] = _names_a_path(found) if name in _PATH_NAMES else found
            elif known[name] and _takes_null(found) and not _takes_null(known[name]):
                known[name] = _any_of([known[name], _NULL])
    operations: dict[str, dict[str, Any]] = {}
    for operation, wanted in names.items():
        known = {**typed.get(operation, {}), **GENERIC_ONLY.get(operation, {})}
        missing = sorted(set(wanted) - set(known))
        if missing:
            raise LookupError(f"{operation}: say in GENERIC_ONLY what {', '.join(missing)} may be.")
        operations[operation] = {
            name: FIELDS.get((operation, name), known[name]) for name in sorted(wanted)
        }
    return {"models": models, "operations": operations}


def schema_text(names: Mapping[str, Iterable[str]]) -> str:
    """The generated file: one operation or model per line, so that a change reads well."""

    document = argument_schemas(names)
    parts = []
    for part in ("models", "operations"):
        rows = ",\n".join(
            f"  {json.dumps(name)}: {json.dumps(value, sort_keys=True)}"
            for name, value in sorted(document[part].items())
        )
        parts.append(f'"{part}": {{\n{rows}\n}}')
    return "{\n" + ",\n".join(parts) + "\n}\n"
