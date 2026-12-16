"""Finding Ollama and LM Studio on this computer, with the formats their programs really send."""

from __future__ import annotations

import json
from typing import Any

import pytest

from beatneat.providers import local_ai
from beatneat.providers.http import HttpRequest, HttpResponse, ProviderHttpError
from beatneat.providers.local_ai import LocalProgram, LocalProvider


class _Server:
    """Answers by path, or like nobody."""

    def __init__(self, answers: dict[str, Any] | None) -> None:
        self.answers = answers
        self.asked: list[str] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        path = request.url.split("/", 3)[3]
        self.asked.append(f"{request.method} /{path}")
        if self.answers is None:
            raise ProviderHttpError("refused", status=None, retryable=False, failure_kind="network")
        answer = self.answers[f"/{path}"]
        if callable(answer):
            answer = answer(json.loads(request.body or b"{}"))
        status, document = answer if isinstance(answer, tuple) else (200, answer)
        body = document if isinstance(document, bytes) else json.dumps(document).encode()
        return HttpResponse(status=status, headers={}, body=body, final_url=request.url)


def _find(
    ollama: dict[str, Any] | None = None,
    lm_studio: dict[str, Any] | None = None,
    *,
    installed: bool = True,
) -> tuple[dict[str, LocalProgram], dict[LocalProvider, _Server]]:
    servers: dict[LocalProvider, _Server] = {
        "ollama": _Server(ollama),
        "lm_studio": _Server(lm_studio),
    }
    found = local_ai_find(servers, installed=installed)
    return {program.provider: program for program in found}, servers


_REAL_FIND = local_ai.find_local_ai


def local_ai_find(
    servers: dict[LocalProvider, _Server], *, installed: bool
) -> tuple[LocalProgram, ...]:
    return _REAL_FIND(transport=servers.__getitem__, installed=lambda _provider: installed)


def _ollama_model(name: str, *abilities: str, **more: Any) -> dict[str, Any]:
    size = 5_200_000_000
    return {"name": name, "model": name, "size": size, "capabilities": [*abilities], **more}


def test_ollama_lists_local_models_that_can_use_tools() -> None:
    tags = {
        "models": [
            _ollama_model("qwen3:8b", "completion", "tools", "thinking"),
            _ollama_model("helper:latest", "completion", "tools"),
            _ollama_model("nomic-embed-text:latest", "embedding"),
            _ollama_model("gemma4:cloud", "completion", "tools"),
            _ollama_model("gpt-oss:120b-cloud", "completion", "tools"),
            _ollama_model("mine", "completion", "tools", remote_host="https://ollama.com:443"),
            _ollama_model("not a name!", "completion", "tools"),
            "no model at all",
        ]
    }
    found, servers = _find({"/api/tags": tags, "/api/show": {"details": {}}})
    ollama = found["ollama"]
    assert ollama.state == "ready"
    assert [(model.name, model.label) for model in ollama.models] == [
        ("qwen3:8b", "qwen3:8b"),
        ("helper:latest", "helper"),
    ]
    assert ollama.models[0].size_bytes == 5_200_000_000
    assert servers["ollama"].asked == ["GET /api/tags", *(["POST /api/show"] * 3)]


def test_an_older_ollama_names_the_abilities_only_in_a_models_details() -> None:
    old = [{"name": name, "size": 1} for name in ("one", "two", "three")]
    abilities: dict[str, Any] = {
        "one": {"capabilities": ["completion", "tools"]},
        "two": {"capabilities": ["completion"]},
        "three": {"details": {}},  # older still: it can't say, so the test question decides
    }
    found, _servers = _find(
        {"/api/tags": {"models": old}, "/api/show": lambda asked: abilities[asked["model"]]}
    )
    assert [model.name for model in found["ollama"].models] == ["one", "three"]


@pytest.mark.parametrize(
    ("tags", "state"),
    [
        ({"models": []}, "no_model"),
        ({"models": [_ollama_model("gemma4:cloud", "tools")]}, "no_model"),
        ({"models": [_ollama_model("small", "completion")]}, "no_tools"),
        ((404, b"not here"), "stopped"),
        (b"<html>another program</html>", "stopped"),
        ({"models": "none"}, "stopped"),
    ],
)
def test_ollama_without_a_usable_model_or_answer(tags: Any, state: str) -> None:
    found, _servers = _find({"/api/tags": tags, "/api/show": {"details": {}}})
    assert found["ollama"].state == state and not found["ollama"].models


@pytest.mark.parametrize("details", [b"broken", {"remote_model": "alias"}])
def test_a_model_without_tools_still_needs_local_details_to_count(details: Any) -> None:
    tags = {"models": [_ollama_model("alias", "completion")]}
    found, _ = _find({"/api/tags": tags, "/api/show": details})
    assert found["ollama"].state == "no_model"


def test_lm_studio_lists_chat_models_trained_for_tools_with_the_loaded_one_first() -> None:
    def model(key: str, *, tools: bool = True, loaded: bool = False, kind: str = "llm") -> Any:
        return {
            "type": kind,
            "key": key,
            "display_name": key.title(),
            "size_bytes": 7_000_000_000,
            "capabilities": {"vision": False, "trained_for_tool_use": tools},
            "loaded_instances": [{"id": key}] if loaded else [],
        }

    answer = {
        "models": [
            model("first"),
            model("second", loaded=True),
            model("chat-only", tools=False),
            model("vectors", kind="embedding"),
        ]
    }
    found, _servers = _find(None, {"/api/v1/models": answer})
    program = found["lm_studio"]
    assert program.state == "ready"
    assert [(item.name, item.label, item.loaded) for item in program.models] == [
        ("second", "Second", True),
        ("first", "First", False),
    ]


def test_lm_studio_that_wants_a_key_is_named_as_such() -> None:
    found, _servers = _find(None, {"/api/v1/models": (401, {"error": "token"})})
    assert found["lm_studio"] == LocalProgram("lm_studio", "locked")


def test_a_silent_program_is_installed_or_missing() -> None:
    assert {program.state for program in _find()[0].values()} == {"stopped"}
    assert {program.state for program in _find(installed=False)[0].values()} == {"missing"}


@pytest.mark.parametrize(
    "details",
    [
        b"broken",
        (404, {}),
        [],
        {},
        {"error": "missing"},
        {"remote_host": "external"},
        {"remote_model": "alias"},
        {"model": "mine:CLOUD"},
        {"capabilities": ["completion"]},
    ],
)
def test_ollama_does_not_offer_a_model_without_a_local_detail_object(details: Any) -> None:
    tags = {"models": [_ollama_model("alias", "tools")]}
    found, _ = _find({"/api/tags": tags, "/api/show": details})
    assert not found["ollama"].models and found["ollama"].state != "ready"


def test_only_this_computer_is_asked() -> None:
    assert set(local_ai._ADDRESSES.values()) == {
        "http://127.0.0.1:11434",
        "http://127.0.0.1:1234",
    }
