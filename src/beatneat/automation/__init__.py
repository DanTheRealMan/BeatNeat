"""Headless automation interfaces for BeatNeat."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

__all__ = ["AutomationService"]


def __getattr__(name: str) -> Any:
    # 0.7.47: imported on first use, so the playback-only MCP server (automation.playback_server)
    # starts without loading the full automation service.
    if name == "AutomationService":
        from beatneat.automation.service import AutomationService

        return AutomationService
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
