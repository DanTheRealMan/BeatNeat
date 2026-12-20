"""0.8.65: a server's first requests don't wait for a walk of every module.

Python's full garbage collection walks every tracked object while it holds the interpreter lock.
On a server it took 60-87 ms, nearly all of it what the start had made, and one of them fell into
the first Review page (1.9 times v0.8.64's time at 500 tracks). The desktop had left its start-up
objects out of those walks since 0.8.33; the servers do the same once they are ready.
"""

from __future__ import annotations

import gc
from pathlib import Path
from typing import Any

import pytest

from beatneat import cli
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths


def _walked(marker: object) -> bool:
    """Whether a full collection would still walk ``marker``."""

    return any(item is marker for item in gc.get_objects())


@pytest.fixture
def seen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """What held when the process answered: the collector, and an object made before."""

    import uvicorn

    paths = AppPaths.from_base(tmp_path / "app")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    monkeypatch.setenv("BEATNEAT_API_TOKEN", "a-synthetic-token-for-this-test-only")
    made_before: list[object] = [object()]
    result: dict[str, Any] = {"made_before": made_before}

    def answers(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        made_since: list[object] = [object()]
        result["walked"] = (_walked(made_before), _walked(made_since))
        result["collector"] = (gc.isenabled(), gc.get_threshold())
        return {}

    class _McpServer:
        run = staticmethod(answers)

    monkeypatch.setattr(uvicorn.Server, "run", answers)
    monkeypatch.setattr(
        "beatneat.automation.mcp_server.create_mcp_server", lambda *_a, **_k: _McpServer()
    )
    monkeypatch.setattr(AutomationService, "invoke", answers)
    return result


@pytest.mark.parametrize("server", ["api", "mcp"])
def test_a_server_leaves_its_start_up_objects_out_of_later_collections(
    seen: dict[str, Any], server: str
) -> None:
    collector = (gc.isenabled(), gc.get_threshold())

    assert cli.main(["automation", server]) == 0

    assert seen["walked"] == (False, True)
    assert seen["collector"] == collector
    # A process that goes on without the server gets its collector back.
    assert _walked(seen["made_before"])


def test_one_automation_call_leaves_the_collector_alone(seen: dict[str, Any]) -> None:
    """It answers once and ends: there is no later request to speed up."""

    assert cli.main(["automation", "call", "system.status"]) == 0

    assert seen["walked"] == (True, True)
