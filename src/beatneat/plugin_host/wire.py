"""Messages between the app and the plugin-host child over its two pipes.

Each message is a 4-byte big-endian payload length, one kind byte and the payload. Kinds:

* from the app: ``C`` control (JSON), ``B`` the component's bytes, ``F`` a frame for the plugin,
  ``A`` the host's answer to a request;
* from the child: ``C`` control (JSON), ``H`` a request the plugin makes of the host, ``R`` the
  plugin's answer to a frame.

Every reader names the largest payload it accepts per kind; anything else (an unknown kind, a
payload over its limit, a short read) is a :class:`WireError`, and the end of the pipe is
``None``. Every control message is read against a strict schema for its operation
(:data:`FROM_APP_OPERATIONS`, :data:`FROM_CHILD_OPERATIONS`): an unknown operation, a missing or
unknown entry, a wrong type or a value out of range is a :class:`WireError` too, never a value
the reader goes on with. Standard library only: the child runs this file inside the sandbox.
"""

from __future__ import annotations

import json
import math
import struct
from collections.abc import Callable, Mapping
from typing import IO, Any, Final

HEADER: Final = struct.Struct(">IB")
MAX_CONTROL_BYTES: Final = 64 * 1024

CONTROL: Final = ord("C")
COMPONENT: Final = ord("B")
FRAME: Final = ord("F")
ANSWER: Final = ord("A")
REQUEST: Final = ord("H")
RESULT: Final = ord("R")

FAILURE_KINDS: Final = frozenset({"timeout", "memory", "trap", "protocol", "start", "crash"})


class WireError(ValueError):
    """A message that breaks the pipe protocol."""


# -- the schemas ------------------------------------------------------------------------------

Check = Callable[[object], bool]


def _text(limit: int) -> Check:
    return lambda value: isinstance(value, str) and len(value) <= limit


def _number(low: float, high: float) -> Check:
    return lambda value: (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and low <= float(value) <= high
    )


def _integer(low: int, high: int) -> Check:
    return lambda value: (
        isinstance(value, int) and not isinstance(value, bool) and low <= value <= high
    )


def _boolean(value: object) -> bool:
    return isinstance(value, bool)


def _texts(items: int, limit: int) -> Check:
    return lambda value: (
        isinstance(value, list)
        and len(value) <= items
        and all(isinstance(item, str) and len(item) <= limit for item in value)
    )


def _one_of(*choices: str) -> Check:
    allowed = frozenset(choices)
    return lambda value: isinstance(value, str) and value in allowed


def _matches(
    document: Mapping[str, object], schema: Mapping[str, Check], optional: frozenset[str]
) -> bool:
    if any(key not in schema for key in document):
        return False
    for key, check in schema.items():
        if key not in document:
            if key in optional:
                continue
            return False
        if not check(document[key]):
            return False
    return True


def _object(schema: Mapping[str, Check], *, optional: frozenset[str] = frozenset()) -> Check:
    def check(value: object) -> bool:
        return isinstance(value, dict) and _matches(value, schema, optional)

    return check


# What the confined child reports holds around it (every entry optional but the platform,
# nothing else allowed).
_LIMITS: Final = _object(
    {
        "data_bytes": _integer(0, 1 << 48),
        "cpu_seconds": _integer(0, 1 << 31),
        "nice": _integer(-20, 20),
    },
    optional=frozenset({"data_bytes", "cpu_seconds", "nice"}),
)
LAYER_SCHEMA: Final[Mapping[str, Check]] = {
    "platform": _text(16),
    "appcontainer": _boolean,
    "job": _boolean,
    "seatbelt": _boolean,
    "nice": _integer(-20, 20),
    "no_new_privs": _boolean,
    "limits": _LIMITS,
    "landlock": _integer(0, 1000),
    "landlock_rules": _integer(0, 10_000),
    "seccomp": _boolean,
}
_LAYERS: Final = _object(LAYER_SCHEMA, optional=frozenset(LAYER_SCHEMA) - {"platform"})
_CONFINE: Final = _object(
    {
        "platform": _text(16),
        "landlock": _boolean,
        "landlock_abi": _integer(1, 1000),
        "seccomp": _boolean,
        "read_paths": _texts(64, 4096),
        "memory_bytes": _integer(0, 1 << 48),
        "cpu_seconds": _integer(0, 1 << 31),
        "nice": _integer(-20, 20),
    },
    optional=frozenset(
        {
            "landlock",
            "landlock_abi",
            "seccomp",
            "read_paths",
            "memory_bytes",
            "cpu_seconds",
            "nice",
        }
    ),
)

Schema = tuple[Mapping[str, Check], frozenset[str]]
FROM_APP_OPERATIONS: Final[Mapping[str, Schema]] = {
    "hello": ({"op": _text(32), "paths": _texts(16, 4096), "confine": _CONFINE}, frozenset()),
    "open": (
        {
            "op": _text(32),
            "batch_seconds": _number(0.001, 86_400),
            "memory_mb": _integer(1, 1 << 20),
            "seconds": _number(0, 86_400),
        },
        frozenset(),
    ),
    "start": ({"op": _text(32), "seconds": _number(0, 86_400)}, frozenset()),
    "call": ({"op": _text(32), "seconds": _number(0, 86_400)}, frozenset()),
    "close": ({"op": _text(32)}, frozenset()),
}
FROM_CHILD_OPERATIONS: Final[Mapping[str, Schema]] = {
    "confined": ({"op": _text(32), "layers": _LAYERS}, frozenset()),
    "unconfined": ({"op": _text(32), "reason": _text(200)}, frozenset()),
    "opened": ({"op": _text(32)}, frozenset()),
    "started": ({"op": _text(32)}, frozenset()),
    "failed": (
        {"op": _text(32), "kind": _one_of(*FAILURE_KINDS), "reason": _text(500)},
        frozenset(),
    ),
    "oversized_request": ({"op": _text(32)}, frozenset()),
}


# -- writing and reading ----------------------------------------------------------------------


def write(stream: IO[bytes], kind: int, payload: bytes) -> None:
    view = memoryview(HEADER.pack(len(payload), kind) + payload)
    while view:
        written = stream.write(view)
        if written is None:  # a non-blocking stream that is full; ours never are
            raise WireError("The pipe is not accepting data.")
        view = view[written:]
    stream.flush()


def json_bytes(document: Mapping[str, Any]) -> bytes:
    """A control message's payload."""

    payload = json.dumps(dict(document), separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(payload) > MAX_CONTROL_BYTES:
        raise WireError("A control message is too large.")
    return payload


def write_control(stream: IO[bytes], document: Mapping[str, Any]) -> None:
    write(stream, CONTROL, json_bytes(document))


def _exactly(stream: IO[bytes], size: int) -> bytes | None:
    chunks: list[bytes] = []
    remaining = size
    while remaining:
        chunk = stream.read(remaining)
        if not chunk:
            if remaining == size and not chunks:
                return None
            raise WireError("The pipe closed in the middle of a message.")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def read(stream: IO[bytes], limits: Mapping[int, int]) -> tuple[int, bytes] | None:
    """The next message, or ``None`` at the end of the pipe."""

    header = _exactly(stream, HEADER.size)
    if header is None:
        return None
    size, kind = HEADER.unpack(header)
    limit = limits.get(kind)
    if limit is None:
        raise WireError("A message of an unknown kind arrived.")
    if size > limit:
        raise WireError("A message is larger than its kind allows.")
    payload = _exactly(stream, size) if size else b""
    if payload is None:
        raise WireError("The pipe closed in the middle of a message.")
    return kind, payload


def _no_constant(name: str) -> object:
    raise ValueError(f"JSON constant {name} is not allowed")


def control(payload: bytes, operations: Mapping[str, Schema]) -> dict[str, Any]:
    """A control message's JSON object, checked against its operation's schema in
    ``operations``."""

    if len(payload) > MAX_CONTROL_BYTES:
        raise WireError("A control message is too large.")
    try:
        document = json.loads(payload.decode("utf-8"), parse_constant=_no_constant)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise WireError("A control message is not JSON.") from exc
    if not isinstance(document, dict) or not isinstance(document.get("op"), str):
        raise WireError("A control message names no operation.")
    schema = operations.get(document["op"])
    if schema is None:
        raise WireError("A control message names an operation this side does not accept.")
    if not _matches(document, schema[0], schema[1]):
        raise WireError("A control message does not have its operation's shape.")
    return document


def text(payload: bytes) -> str:
    try:
        return payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise WireError("A frame is not UTF-8 text.") from exc


__all__ = [
    "ANSWER",
    "COMPONENT",
    "CONTROL",
    "FAILURE_KINDS",
    "FRAME",
    "FROM_APP_OPERATIONS",
    "FROM_CHILD_OPERATIONS",
    "LAYER_SCHEMA",
    "MAX_CONTROL_BYTES",
    "REQUEST",
    "RESULT",
    "WireError",
    "control",
    "json_bytes",
    "read",
    "text",
    "write",
    "write_control",
]
