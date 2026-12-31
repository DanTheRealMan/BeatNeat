"""The AI programs on this computer (0.8.67): Ollama and LM Studio, and their models.

The first start asks both for the models they have. Only their fixed addresses on this computer are
asked, with read-only requests that carry nothing about the library. A program that doesn't answer
is looked up on the disk, so the guide can say that it is installed but not running.

Left out of the list: a model that can't use tools (it couldn't look anything up in the library),
and an Ollama model that runs in Ollama's cloud (the step says that nothing leaves this computer).

Formats: https://docs.ollama.com/api/tags and https://lmstudio.ai/docs/developer/rest/list.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

from beatneat.domain.assistant import DEFAULT_OLLAMA_URL, model_name_problem
from beatneat.providers.http import (
    HttpRequest,
    HttpTransport,
    LocalMirrorOrigin,
    ProviderHttpError,
    ProviderResponseError,
)
from beatneat.providers.outgoing import open_transport

type LocalProvider = Literal["ollama", "lm_studio"]
# no_tools: it has models, but none of them can look things up. locked: LM Studio wants a token.
type LocalState = Literal["ready", "no_model", "no_tools", "stopped", "locked", "missing"]

LOCAL_PROVIDERS: Final[tuple[LocalProvider, ...]] = ("ollama", "lm_studio")
LM_STUDIO_URL: Final = "http://127.0.0.1:1234"
_TIMEOUT_SECONDS: Final = 3.0
_DEADLINE_SECONDS: Final = 6.0
_MAXIMUM_BYTES: Final = 4_000_000
_MAXIMUM_MODELS: Final = 200


@dataclass(frozen=True, slots=True)
class LocalModel:
    """One model: the name a request uses, the name to show, and its size on the disk."""

    name: str
    label: str
    size_bytes: int = 0
    loaded: bool = False


@dataclass(frozen=True, slots=True)
class LocalProgram:
    provider: LocalProvider
    state: LocalState
    models: tuple[LocalModel, ...] = ()


class _Locked(Exception):
    """The program answered that it wants a key."""


def _ask(base: str, path: str, body: Mapping[str, Any] | None, transport: HttpTransport) -> Any:
    """One JSON answer from ``base``, or ``None`` when there is no usable one."""

    headers = {"accept": "application/json", "user-agent": "BeatNeat"}
    if body is not None:
        headers["content-type"] = "application/json"
    try:
        response = transport.send(
            HttpRequest(
                "GET" if body is None else "POST",
                f"{base}{path}",
                headers,
                body=None if body is None else json.dumps(body).encode("utf-8"),
                timeout=_TIMEOUT_SECONDS,
                maximum_response_bytes=_MAXIMUM_BYTES,
                deadline_seconds=_DEADLINE_SECONDS,
            )
        )
    except (ProviderHttpError, ProviderResponseError, ValueError, OSError):
        return None
    if response.status in {401, 403}:
        raise _Locked
    if response.status != 200:
        return None
    try:
        return json.loads(response.body)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None


def _models(answer: object) -> list[dict[str, Any]] | None:
    models = answer.get("models") if isinstance(answer, dict) else None
    if not isinstance(models, list):
        return None
    return [model for model in models if isinstance(model, dict)][:_MAXIMUM_MODELS]


def _size(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _usable_name(value: object) -> str:
    name = value.strip() if isinstance(value, str) else ""
    return name if name and model_name_problem(name) is None else ""


def _remote(model: dict[str, Any]) -> bool:
    if model.get("remote_host") or model.get("remote_model"):
        return True
    for name in (model.get("name"), model.get("model")):
        if isinstance(name, str):
            tag = name.strip().casefold().rpartition(":")[2]
            if tag == "cloud" or tag.endswith("-cloud"):
                return True
    return False


def _ollama(transport: HttpTransport) -> tuple[LocalState, list[LocalModel]]:
    found = _models(_ask(DEFAULT_OLLAMA_URL, "/api/tags", None, transport))
    if found is None:
        return "stopped", []
    usable: list[LocalModel] = []
    local = 0
    for model in found:
        name = _usable_name(model.get("name") or model.get("model"))
        if not name or _remote(model):
            continue
        # Even a list that includes capabilities may omit a model's remote destination.
        details = _ask(DEFAULT_OLLAMA_URL, "/api/show", {"model": name}, transport)
        if not isinstance(details, dict) or not details or "error" in details or _remote(details):
            continue
        local += 1
        if any(
            isinstance(abilities, list) and "tools" not in abilities
            for abilities in (model.get("capabilities"), details.get("capabilities"))
        ):
            continue
        usable.append(LocalModel(name, name.removesuffix(":latest"), _size(model.get("size"))))
    return ("ready" if usable else "no_tools" if local else "no_model"), usable


def _lm_studio(transport: HttpTransport) -> tuple[LocalState, list[LocalModel]]:
    found = _models(_ask(LM_STUDIO_URL, "/api/v1/models", None, transport))
    if found is None:
        return "stopped", []
    usable: list[LocalModel] = []
    local = 0
    for model in found:
        name = _usable_name(model.get("key"))
        if not name or model.get("type") != "llm":
            continue
        local += 1
        abilities = model.get("capabilities")
        if not isinstance(abilities, dict) or abilities.get("trained_for_tool_use") is not True:
            continue
        label = model.get("display_name")
        usable.append(
            LocalModel(
                name,
                label.strip() if isinstance(label, str) and label.strip() else name,
                _size(model.get("size_bytes")),
                loaded=bool(model.get("loaded_instances")),
            )
        )
    usable.sort(key=lambda model: not model.loaded)
    return ("ready" if usable else "no_tools" if local else "no_model"), usable


_READERS: Final[
    Mapping[LocalProvider, Callable[[HttpTransport], tuple[LocalState, list[LocalModel]]]]
] = {"ollama": _ollama, "lm_studio": _lm_studio}
_ADDRESSES: Final[Mapping[LocalProvider, str]] = {
    "ollama": DEFAULT_OLLAMA_URL,
    "lm_studio": LM_STUDIO_URL,
}


def installed_here(provider: LocalProvider) -> bool:
    """Whether the program is on this computer (it didn't answer, so it doesn't run)."""

    if provider == "ollama" and shutil.which("ollama") is not None:
        return True
    places: list[Path] = []
    if sys.platform == "win32":
        programs = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
        places = [
            programs / "Programs" / "Ollama" / "ollama.exe"
            if provider == "ollama"
            else programs / "Programs" / "LM Studio" / "LM Studio.exe"
        ]
    elif sys.platform == "darwin":
        app = "Ollama.app" if provider == "ollama" else "LM Studio.app"
        places = [Path("/Applications") / app, Path.home() / "Applications" / app]
    try:
        return any(place.exists() for place in places)
    except OSError:
        return False


def find_local_ai(
    *,
    transport: Callable[[LocalProvider], HttpTransport] | None = None,
    installed: Callable[[LocalProvider], bool] = installed_here,
) -> tuple[LocalProgram, ...]:
    """Both programs with their state and models. It waits for answers: call it on a worker."""

    def look(provider: LocalProvider) -> LocalProgram:
        sender = (
            transport(provider)
            if transport is not None
            else open_transport(
                "local_ai",
                None,
                maximum_body_bytes=_MAXIMUM_BYTES,
                mirror=LocalMirrorOrigin.from_url(_ADDRESSES[provider]),
            )
        )
        try:
            state, models = _READERS[provider](sender)
        except _Locked:
            return LocalProgram(provider, "locked")
        if state == "stopped" and not installed(provider):
            return LocalProgram(provider, "missing")
        return LocalProgram(provider, state, tuple(models))

    with ThreadPoolExecutor(len(LOCAL_PROVIDERS), "local-ai") as pool:
        return tuple(pool.map(look, LOCAL_PROVIDERS))


__all__ = [
    "LM_STUDIO_URL",
    "LOCAL_PROVIDERS",
    "LocalModel",
    "LocalProgram",
    "LocalProvider",
    "LocalState",
    "find_local_ai",
    "installed_here",
]
