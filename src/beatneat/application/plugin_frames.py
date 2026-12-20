"""The JSON frames of the plugin world, API 1.0 (plugins that propose, phase 2).

The world (``assets/plugins/wit/plugin.wit``) has one call each way, each carrying one JSON frame
as a string:

* the host calls the plugin's ``handle(frame)`` with ``initialize``, ``run_batch``, ``finish`` or
  ``shutdown``; the plugin answers ``ready``, ``results`` or ``ok``. A ``run_batch`` names the
  run (``run``), the batch's place in it (``batch``: ``index`` and ``count``), the contribution's
  options and, for an album batch, the album (``album``: ``tracks``, ``part``, ``parts``). A
  ``finish`` comes once after the last batch (again for each further report ``page`` while the
  report says ``more``); its ``results`` may carry the ``report`` page;
* the plugin calls the host's ``host(frame)`` with ``fetch``, ``log``, ``store_get``,
  ``store_set`` or ``progress``; the host answers ``fetched``, ``ok``, ``value`` or ``refused``.

Every frame the plugin sends is read strictly with Pydantic (an unknown entry, a wrong type, a
value out of range or a frame over its size refuses it) and never with ``pickle``. A frame the
host sends starts with its ``type``, written compactly, so even a hand-written component can
tell the four apart by one byte.
"""

from __future__ import annotations

import json
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

API_MAJOR: Final = 1
API_MINOR: Final = 0
# Every frame either way is at most 1 MiB, except the host's answer to a fetch, which carries a
# body of up to 5 MB as text.
MAX_FRAME_BYTES: Final = 1024 * 1024
MAX_FETCH_FRAME_BYTES: Final = 6 * 1024 * 1024
# What one batch's results may hold (50 tracks: 10 proposals, findings or items each at most).
MAX_BATCH_PROPOSALS: Final = 500
MAX_BATCH_FINDINGS: Final = 500
MAX_BATCH_EVIDENCE: Final = 500
STORE_KEY_PATTERN: Final = r"^[A-Za-z0-9._:-]{1,128}$"


class PluginProtocolError(ValueError):
    """A frame the host refuses, in plain words (never repeating what the plugin sent)."""


class _Frame(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


# -- what the plugin answers ------------------------------------------------------------------


class ReadyFrame(_Frame):
    type: Literal["ready"]
    api: str = Field(pattern=r"^\d{1,3}\.\d{1,3}$")


class ResultsFrame(_Frame):
    type: Literal["results"]
    proposals: list[dict[str, Any]] = Field(default_factory=list, max_length=MAX_BATCH_PROPOSALS)
    findings: list[dict[str, Any]] = Field(default_factory=list, max_length=MAX_BATCH_FINDINGS)
    evidence: list[dict[str, Any]] = Field(default_factory=list, max_length=MAX_BATCH_EVIDENCE)
    # A report's page (``finish`` only; ``domain/plugin_outputs`` reads it strictly).
    report: dict[str, Any] | None = None


class OkFrame(_Frame):
    type: Literal["ok"]


# -- what the plugin asks ---------------------------------------------------------------------


class FetchRequest(_Frame):
    type: Literal["fetch"]
    url: str = Field(min_length=9, max_length=2000)


class LogRequest(_Frame):
    type: Literal["log"]
    level: Literal["debug", "info", "warning", "error"] = "info"
    message: str = Field(min_length=1, max_length=1000)


class StoreGetRequest(_Frame):
    type: Literal["store_get"]
    key: str = Field(pattern=STORE_KEY_PATTERN)


class StoreSetRequest(_Frame):
    type: Literal["store_set"]
    key: str = Field(pattern=STORE_KEY_PATTERN)
    # JSON; null deletes the key.
    value: Any = None


class ProgressRequest(_Frame):
    type: Literal["progress"]
    done: int = Field(ge=0, le=1_000_000)
    total: int = Field(ge=0, le=1_000_000)


HostRequest = Annotated[
    FetchRequest | LogRequest | StoreGetRequest | StoreSetRequest | ProgressRequest,
    Field(discriminator="type"),
]
_HOST_REQUEST: Final[TypeAdapter[Any]] = TypeAdapter(HostRequest)


def encode(frame: dict[str, Any], *, limit: int = MAX_FRAME_BYTES) -> str:
    """A frame as the world carries it: compact JSON, its ``type`` first."""

    if not isinstance(frame.get("type"), str):
        raise PluginProtocolError("A frame names its type.")
    ordered = {
        "type": frame["type"],
        **{key: value for key, value in frame.items() if key != "type"},
    }
    text = json.dumps(ordered, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if len(text.encode("utf-8")) > limit:
        raise PluginProtocolError("A frame is larger than the protocol allows.")
    return text


def _decode(text: object, limit: int = MAX_FRAME_BYTES) -> object:
    if not isinstance(text, str):
        raise PluginProtocolError("A frame is text.")
    if len(text) > limit or len(text.encode("utf-8", "surrogatepass")) > limit:
        raise PluginProtocolError("A frame is larger than 1 MiB.")
    try:
        return json.loads(text, parse_constant=_no_constant)
    except (ValueError, RecursionError) as exc:
        raise PluginProtocolError("A frame is not valid JSON.") from exc


def _no_constant(name: str) -> object:
    raise ValueError(f"JSON constant {name} is not allowed")


def _model[T: _Frame](model: type[T], document: object) -> T:
    try:
        return model.model_validate(document)
    except ValidationError as exc:
        raise PluginProtocolError(_plain(exc)) from exc


def _plain(error: ValidationError) -> str:
    kinds = {item.get("type", "") for item in error.errors(include_input=False, include_url=False)}
    if "extra_forbidden" in kinds:
        return "A frame holds entries this version does not read."
    if any(kind.startswith("too_long") for kind in kinds):
        return "A frame holds more items than the protocol allows."
    return "A frame does not have the shape the protocol defines."


def ready(text: object) -> ReadyFrame:
    """The plugin's answer to ``initialize``; its API must be 1.x."""

    frame = _model(ReadyFrame, _decode(text))
    major, minor = (int(part) for part in frame.api.split("."))
    if major != API_MAJOR:
        raise PluginProtocolError("The plugin speaks another major version of the plugin API.")
    del minor  # the host agrees the lower minor version; 1.0 adds nothing to negotiate
    return frame


def results(text: object) -> ResultsFrame:
    """The plugin's answer to ``run_batch`` or ``finish``."""

    return _model(ResultsFrame, _decode(text))


def ok(text: object) -> OkFrame:
    """The plugin's answer to ``shutdown``."""

    return _model(OkFrame, _decode(text))


def host_request(text: object) -> Any:
    """A request the plugin makes of the host (a fetch, log, store or progress frame)."""

    document = _decode(text)
    try:
        return _HOST_REQUEST.validate_python(document)
    except ValidationError as exc:
        raise PluginProtocolError(_plain(exc)) from exc


def refused(reason: str) -> str:
    """The host's refusal of a request, in plain words."""

    return encode({"type": "refused", "reason": reason})


__all__ = [
    "API_MAJOR",
    "API_MINOR",
    "MAX_BATCH_PROPOSALS",
    "MAX_FETCH_FRAME_BYTES",
    "MAX_FRAME_BYTES",
    "FetchRequest",
    "LogRequest",
    "PluginProtocolError",
    "ProgressRequest",
    "ReadyFrame",
    "ResultsFrame",
    "StoreGetRequest",
    "StoreSetRequest",
    "encode",
    "host_request",
    "ok",
    "ready",
    "refused",
    "results",
]
