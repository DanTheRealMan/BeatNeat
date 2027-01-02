"""One check of what a request sends, for every way into BeatNeat.

An argument that the operation doesn't know, a field that an object doesn't have, or a value of the
wrong kind is refused before anything runs or is previewed. ``AutomationService.invoke`` and
``submit_operation_run`` ask :func:`check_arguments`. So do the HTTP routes and the MCP tools, which
otherwise reach the service without passing ``invoke``.

The names and kinds are in ``operation_arguments.json``, which ``scripts/operation_reference.py
--write`` makes from the routes and tools. Limits, choices and rules between arguments stay with
the operations.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from difflib import get_close_matches
from functools import lru_cache
from importlib.resources import files
from itertools import islice
from pathlib import PurePath
from typing import Any, Final

from beatneat.automation.acoustid_link_contract import ACOUSTID_LINK_OPERATIONS
from beatneat.domain.credential_test import CREDENTIAL_TEST_OPERATION

UNKNOWN_ARGUMENT: Final = "unknown_argument"
WRONG_KIND: Final = "wrong_argument_type"
ARGUMENT_STATUS: Final = 422

# Their own check refuses an unknown name too, with an answer that never repeats what was sent: it
# could be a key that was pasted into the wrong place.
OWN_CHECK: Final = frozenset({CREDENTIAL_TEST_OPERATION, *ACOUSTID_LINK_OPERATIONS})

# Objects whose fields this check leaves alone, by argument, and why.
_READER = "its own reader refuses a field that it doesn't know"
_SENT_BACK = "BeatNeat gave this object and gets it back whole"
FREE_FORM: Final[Mapping[str, str]] = {
    "arguments": "the arguments of another operation, checked against that operation",
    "artwork_choices.*": _READER,
    "batches[]": _SENT_BACK,
    "changes": _READER,
    "cover": _SENT_BACK,
    "filters": _READER,
    "items[]": _READER,
    "items[].reviewer_values": _READER,
    "mark": _SENT_BACK,
    "marks[]": _SENT_BACK,
    "options": "a plugin names its own options",
    "plan": _SENT_BACK,
    "rows[]": _SENT_BACK,
    "value": "any setting's value",
    "values": _READER,
}

# What to do instead, where the wrong name has a likely reason.
_HINTS: Final[Mapping[str, str]] = {
    "library.rename.batch.preview": "For selected songs, use library.rename.preview.",
    "library.rename.batch.items": "For selected songs, use library.rename.preview.",
    "library.rename.batch.execute": "For selected songs, use library.rename.preview.",
}

_KINDS: Final[Mapping[str, str]] = {
    "string": "text",
    "integer": "a whole number",
    "number": "a number",
    "boolean": "true or false",
    "array": "a list",
    "object": "an object",
    "null": "null",
}
# The codes pydantic uses for the same mistakes, so that a client reads one kind of answer.
_HTTP_TYPES: Final[Mapping[str, str]] = {
    "string": "string_type",
    "integer": "int_type",
    "number": "float_type",
    "boolean": "bool_type",
    "array": "list_type",
    "object": "dict_type",
}
_SHOWN_PROBLEMS: Final = 10
_LISTED_NAMES: Final = 12


@dataclass(frozen=True, slots=True)
class ArgumentProblem:
    """One wrong name or value. ``where``: the way to it, such as ``("request", "chain")``."""

    code: str
    where: tuple[str | int, ...]
    message: str
    nearest: str | None = None
    http_type: str = "extra_forbidden"

    @property
    def argument(self) -> str:
        return _spelled(self.where)


class ArgumentRefused(ValueError):
    """The request names something its operation doesn't know, or sends a wrong kind of value."""

    def __init__(self, operation: str, problems: Sequence[ArgumentProblem]) -> None:
        self.operation = operation
        self.problems = tuple(problems)
        first = self.problems[0]
        hint = _HINTS.get(operation) if first.code == UNKNOWN_ARGUMENT else None
        said = [f"{operation}: {first.message}", *([hint] if hint else []), "Nothing was started."]
        super().__init__(" ".join(said))

    def document(self) -> dict[str, object]:
        """The refusal for MCP. ``errors`` names every problem found."""

        first = self.problems[0]
        return {
            "error": first.code,
            "argument": first.argument,
            "nearest": first.nearest,
            "message": str(self),
            "errors": [
                {"error": item.code, "argument": item.argument, "nearest": item.nearest}
                for item in self.problems
            ],
        }

    def http_detail(self, *, inside: tuple[str, ...] = ("body",)) -> list[dict[str, object]]:
        """The refusal as the HTTP API answers a request it can't read (422)."""

        return [
            {
                "type": item.http_type,
                "loc": [*inside, *item.where],
                "msg": str(self) if index == 0 else item.message,
                "error": item.code,
                "argument": item.argument,
                "nearest": item.nearest,
            }
            for index, item in enumerate(self.problems)
        ]


@lru_cache(maxsize=1)
def argument_document() -> dict[str, Any]:
    """``operations`` (each argument's kind) and the ``models`` they share."""

    text = files("beatneat.automation").joinpath("operation_arguments.json").read_text("utf-8")
    document: dict[str, Any] = json.loads(text)
    return document


def known_arguments(operation: str) -> Mapping[str, Any] | None:
    """The kind of each argument of ``operation``. None: there is no such operation."""

    found: Mapping[str, Any] | None = argument_document()["operations"].get(operation)
    return found


def required_value_message(field: str) -> str:
    from beatneat.ui.messages_tools_shared import CALL_VALUE_REQUIRED

    return CALL_VALUE_REQUIRED(field=field)


def call_value(operation: str, field: str | int) -> bool:
    """Fields whose missing or unusable value is a bad request on both HTTP routes."""

    if operation.startswith("library.intake."):
        return field in {
            "folder",
            "choices",
            "run_id",
            "song",
            "keep",
            "tags",
            "confirmation_id",
            "state",
        }
    if operation.startswith("playlists.songs.add."):
        return True
    if operation.startswith("library.moved_folder."):
        return field in {"old_folder", "new_folder", "move_id", "confirmation_id"}
    if operation in {
        "library.duplicates.exclusions.remember",
        "library.duplicates.remove.preview",
        "library.duplicates.remove.execute",
        "library.duplicates.remove.batches.preview",
        "library.duplicates.remove.batches.execute",
    }:
        return field in {"paths", "kept_paths", "batches", "confirmation_id"}
    return (operation, field) in {
        ("artwork.album_covers", "key"),
        ("library.albums.why_split", "title"),
        ("library.split_album.preview", "path"),
        ("library.split_album.execute", "confirmation_id"),
        ("library.split_album.undo", "run_id"),
    }


def _empty_value(operation: str, name: str, value: object) -> bool:
    if isinstance(value, str):
        return not value.strip()
    if name == "choices":
        return not value
    if isinstance(value, (list, tuple)):
        if not value:
            # No extra keeps is valid for a removal. A supplied selection must name files.
            return name != "kept_paths" or operation == "library.duplicates.exclusions.remember"
        return any(isinstance(item, str) and not item.strip() for item in value)
    return False


def check_arguments(operation: str, arguments: object) -> None:
    """Refuse (:class:`ArgumentRefused`) what ``operation`` doesn't know or can't read.

    A missing argument, a limit and a choice are the operation's own business."""

    known = known_arguments(operation)
    if known is None or arguments is None or operation in OWN_CHECK:
        return
    schema = {"type": "object", "properties": known, "additionalProperties": False}
    problems = tuple(islice(_problems(schema, arguments, ()), _SHOWN_PROBLEMS))
    if problems:
        raise ArgumentRefused(operation, problems)
    if isinstance(arguments, Mapping):
        for name, value in arguments.items():
            if (
                value is not None
                and call_value(operation, name)
                and _empty_value(operation, name, value)
            ):
                raise ArgumentRefused(
                    operation,
                    [
                        ArgumentProblem(
                            WRONG_KIND,
                            (name,),
                            required_value_message(name),
                            http_type="value_error",
                        )
                    ],
                )


def check_names(target: str, names: Iterable[str], known: Iterable[str]) -> None:
    """Refuse a name that is not in ``known``, for a request that runs no operation."""

    listed = sorted(known)
    problems = tuple(
        _unknown((name,), listed, {})
        for name in islice(names, _SHOWN_PROBLEMS)
        if name not in listed
    )
    if problems:
        raise ArgumentRefused(target, problems)


def _problems(
    schema: Mapping[str, Any], value: object, where: tuple[str | int, ...]
) -> Iterator[ArgumentProblem]:
    schema = _resolved(schema)
    if not schema:
        return
    choices = schema.get("anyOf")
    if choices is not None:
        yield from _none_of_them(list(_choices(choices)), value, where)
        return
    kind = schema["type"]
    if not _is_kind(kind, value):
        yield _wrong_kind(where, [kind])
    elif schema.get("format") == "path" and isinstance(value, str) and not value.strip():
        yield ArgumentProblem(
            WRONG_KIND,
            where,
            f'"{_spelled(where)}" names no file or folder.',
            http_type="string_too_short",
        )
    elif kind == "array" and isinstance(value, (list, tuple)):
        items = _resolved(schema.get("items", {}))
        if items.get("type") == "string" and all(
            isinstance(item, str) and item and not item.isspace() for item in value
        ):
            return  # The songs of a large library: no more than one look at each.
        for index, item in enumerate(value):
            yield from _problems(items, item, (*where, index))
    elif kind == "object" and isinstance(value, Mapping):
        yield from _object_problems(schema, value, where)


def _choices(schemas: Iterable[Mapping[str, Any]]) -> Iterator[Mapping[str, Any]]:
    for schema in map(_resolved, schemas):
        if "anyOf" in schema:
            yield from _choices(schema["anyOf"])
        else:
            yield schema


def _none_of_them(
    choices: Sequence[Mapping[str, Any]], value: object, where: tuple[str | int, ...]
) -> Iterator[ArgumentProblem]:
    fitting = [item for item in choices if not item or _is_kind(item["type"], value)]
    if not fitting:
        yield _wrong_kind(where, [item["type"] for item in choices])
        return
    best: list[ArgumentProblem] | None = None
    for item in [item for item in fitting if _is_meant(item, value)] or fitting:
        found = list(islice(_problems(item, value, where), _SHOWN_PROBLEMS))
        if not found:
            return
        if best is None or len(found) < len(best):
            best = found
    yield from best or ()


def _is_meant(schema: Mapping[str, Any], value: object) -> bool:
    """Whether an object says itself that it is of this kind (``{"step": "loudness"}``)."""

    if not isinstance(value, Mapping):
        return True
    return all(
        value.get(name, item["const"]) == item["const"]
        for name, item in schema.get("properties", {}).items()
        if "const" in item
    )


def _object_problems(
    schema: Mapping[str, Any], value: Mapping[Any, object], where: tuple[str | int, ...]
) -> Iterator[ArgumentProblem]:
    properties: Mapping[str, Any] = schema.get("properties", {})
    others = schema.get("additionalProperties", True)
    for name, item in value.items():
        if name in properties:
            yield from _problems(properties[name], item, (*where, name))
        elif others is False:
            yield _unknown((*where, _shown(name)), sorted(properties), properties)
        elif isinstance(others, Mapping):
            yield from _problems(others, item, (*where, _shown(name)))


def _unknown(
    where: tuple[str | int, ...], known: Sequence[str], properties: Mapping[str, Any]
) -> ArgumentProblem:
    name = str(where[-1])
    folded = {item.casefold(): item for item in known}
    close = get_close_matches(name.casefold(), list(folded), n=1, cutoff=0.6)
    nearest = folded[close[0]] if close else None
    message = f'There is no argument "{_spelled(where)}".'
    inside = None if nearest is not None else _belongs_in(name, properties)
    if nearest is not None:
        message += f' Did you mean "{nearest}"?'
    elif inside is not None:
        nearest = inside
        message += f' It belongs in "{inside}".'
    elif not known:
        message += " None is needed here."
    elif len(known) <= _LISTED_NAMES:
        message += f" Known here: {', '.join(known)}."
    return ArgumentProblem(UNKNOWN_ARGUMENT, where, message, nearest)


def _belongs_in(name: str, properties: Mapping[str, Any]) -> str | None:
    """The place of ``name`` one or two objects further down, such as ``playlists[].copy_name``."""

    level = [(key, item) for key, item in properties.items()]
    for _depth in range(3):
        below: list[tuple[str, Mapping[str, Any]]] = []
        for path, item in level:
            for spelled, fields in _objects_of(item, path):
                if name in fields:
                    return f"{spelled}.{name}"
                below += [(f"{spelled}.{key}", inner) for key, inner in fields.items()]
        level = below
    return None


def _objects_of(schema: Mapping[str, Any], path: str) -> Iterator[tuple[str, Mapping[str, Any]]]:
    schema = _resolved(schema)
    if "properties" in schema:
        yield path, schema["properties"]
    if schema.get("type") == "array":
        yield from _objects_of(schema.get("items", {}), f"{path}[]")
    for item in schema.get("anyOf", ()):
        yield from _objects_of(item, path)


def _wrong_kind(where: tuple[str | int, ...], kinds: Sequence[str]) -> ArgumentProblem:
    named = [kind for kind in dict.fromkeys(kinds) if kind != "null"] or ["null"]
    words = [_KINDS[kind] for kind in named]
    listed = words[0] if len(words) == 1 else f"{', '.join(words[:-1])} or {words[-1]}"
    subject = f'"{_spelled(where)}"' if where else "The arguments"
    return ArgumentProblem(
        WRONG_KIND,
        where,
        f"{subject} must be {listed}.",
        http_type=_HTTP_TYPES.get(named[0], "value_error"),
    )


def _resolved(schema: Mapping[str, Any]) -> Mapping[str, Any]:
    while "$ref" in schema:
        schema = argument_document()["models"][schema["$ref"]]
    return schema


def _is_kind(kind: str, value: object) -> bool:
    match kind:
        case "null":
            return value is None
        case "boolean":
            return isinstance(value, bool)
        case "integer":
            whole = isinstance(value, float) and value.is_integer()
            return whole or (isinstance(value, int) and not isinstance(value, bool))
        case "number":
            return isinstance(value, (int, float)) and not isinstance(value, bool)
        case "string":
            # A caller inside BeatNeat may pass a path as it is.
            return isinstance(value, (str, PurePath))
        case "array":
            return isinstance(value, (list, tuple))
        case _:
            return isinstance(value, Mapping)


def _shown(name: object) -> str:
    text = "".join(character if character.isprintable() else "?" for character in str(name))
    return text if len(text) <= 80 else f"{text[:77]}..."


def _spelled(where: Sequence[str | int]) -> str:
    text = ""
    for part in where:
        text += f"[{part}]" if isinstance(part, int) else f".{part}" if text else part
    return text


def free_form_places() -> dict[str, frozenset[str]]:
    """Every object whose fields the check leaves alone, with the operations that take it."""

    found: dict[str, set[str]] = {}

    def look(schema: Mapping[str, Any], path: str, seen: frozenset[str], operation: str) -> None:
        while "$ref" in schema:
            if schema["$ref"] in seen:
                return
            seen |= {schema["$ref"]}
            schema = argument_document()["models"][schema["$ref"]]
        kind, others = schema.get("type"), schema.get("additionalProperties")
        if not schema or (kind == "object" and others is None):
            found.setdefault(path, set()).add(operation)
        for name, item in schema.get("properties", {}).items():
            look(item, f"{path}.{name}", seen, operation)
        if isinstance(others, Mapping):
            look(others, f"{path}.*", seen, operation)
        if kind == "array":
            look(schema.get("items", {}), f"{path}[]", seen, operation)
        for item in schema.get("anyOf", ()):
            look(item, path, seen, operation)

    for operation, arguments in argument_document()["operations"].items():
        for name, item in arguments.items():
            look(item, name, frozenset(), operation)
    return {path: frozenset(names) for path, names in sorted(found.items())}
