"""Conservative JSON serialization for public automation results."""

from __future__ import annotations

import dataclasses
import hashlib
from datetime import date, datetime
from enum import Enum
from pathlib import PurePath

from pydantic import BaseModel

type JSONValue = bool | int | float | str | list[JSONValue] | dict[str, JSONValue] | None


def jsonable(value: object) -> JSONValue:
    """Convert trusted result objects without ever returning raw binary payloads."""

    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, bytes):
        return {
            "byte_count": len(value),
            "sha256": hashlib.sha256(value).hexdigest(),
            "content_omitted": True,
        }
    if isinstance(value, PurePath):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Enum):
        return jsonable(value.value)
    if isinstance(value, BaseModel):
        return jsonable(value.model_dump(mode="json"))
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            field.name: jsonable(getattr(value, field.name))
            for field in dataclasses.fields(value)
            if field.metadata.get("serialize", True)
            and not (field.metadata.get("omit_if_none") and getattr(value, field.name) is None)
            and not (field.metadata.get("omit_if_false") and getattr(value, field.name) is False)
        }
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [jsonable(item) for item in value]
    raise TypeError(f"Unsupported automation result type: {type(value).__name__}")


def document(value: object) -> dict[str, JSONValue]:
    """Serialize an operation result that must have an object at its root."""

    result = jsonable(value)
    if not isinstance(result, dict):
        raise TypeError("Automation operation results must serialize to JSON objects.")
    return result
