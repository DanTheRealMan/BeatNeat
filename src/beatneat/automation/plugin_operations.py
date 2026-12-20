"""The plugin operations of the automation service (``system.plugins.*``; plugins that propose).

Every interface reaches the same :class:`~beatneat.application.plugin_service.PluginService`
through these: the HTTP API, MCP and ``beatneat automation call`` pass ``origin="automation"``,
so ``plugin_automation_installs`` decides whether they may install, update and grant. The
desktop calls the application service itself with ``origin="desktop"``.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from beatneat.application.plugin_service import PluginService

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService


def plugin_service(service: AutomationService) -> PluginService:
    """The plugin service over ``service``'s database, settings and data folder."""

    return PluginService(
        service.session_factory,
        settings=service._settings,
        data_dir=service.paths.data_dir,
        trust=service.plugin_trust,
        runtime=service.plugin_runtime,
    )


class PluginOperations:
    """``system.plugins.*`` for the automation interfaces (always ``origin="automation"``)."""

    def __init__(self, service: AutomationService) -> None:
        self._plugins = plugin_service(service)

    def list_plugins(self) -> dict[str, Any]:
        return self._plugins.list_plugins()

    def get(self, plugin_id: str) -> dict[str, Any]:
        return self._plugins.get_plugin(plugin_id)

    def journal(self, *, plugin_id: str | None, limit: int, offset: int) -> dict[str, Any]:
        return self._plugins.journal(plugin_id=plugin_id, limit=limit, offset=offset)

    def install_preview(self, package_path: Path, grants: Sequence[str] | None) -> dict[str, Any]:
        return self._plugins.preview_install(package_path, grants=grants, origin="automation")

    def install_execute(
        self, package_path: Path, grants: Sequence[str] | None, confirmation_id: str
    ) -> dict[str, Any]:
        return self._plugins.execute_install(
            package_path, grants=grants, confirmation_id=confirmation_id, origin="automation"
        )

    def update_preview(
        self, plugin_id: str, package_path: Path, grants: Sequence[str] | None
    ) -> dict[str, Any]:
        return self._plugins.preview_update(
            plugin_id, package_path, grants=grants, origin="automation"
        )

    def update_execute(
        self,
        plugin_id: str,
        package_path: Path,
        grants: Sequence[str] | None,
        confirmation_id: str,
    ) -> dict[str, Any]:
        return self._plugins.execute_update(
            plugin_id,
            package_path,
            grants=grants,
            confirmation_id=confirmation_id,
            origin="automation",
        )

    def enable(self, plugin_id: str) -> dict[str, Any]:
        return self._plugins.enable(plugin_id, origin="automation")

    def disable(self, plugin_id: str) -> dict[str, Any]:
        return self._plugins.disable(plugin_id, origin="automation")

    def permissions_preview(self, plugin_id: str, grants: Sequence[str]) -> dict[str, Any]:
        return self._plugins.preview_permissions(plugin_id, grants, origin="automation")

    def permissions_set(
        self, plugin_id: str, grants: Sequence[str], confirmation_id: str | None
    ) -> dict[str, Any]:
        return self._plugins.set_permissions(
            plugin_id, grants, confirmation_id=confirmation_id, origin="automation"
        )

    def remove_preview(self, plugin_id: str) -> dict[str, Any]:
        return self._plugins.preview_remove(plugin_id, origin="automation")

    def remove_execute(self, plugin_id: str, confirmation_id: str) -> dict[str, Any]:
        return self._plugins.execute_remove(
            plugin_id, confirmation_id=confirmation_id, origin="automation"
        )

    def sandbox_preview(self) -> dict[str, Any]:
        return self._plugins.preview_sandbox_removal()

    def sandbox_remove(self, confirmation_id: str) -> dict[str, Any]:
        return self._plugins.remove_sandbox(confirmation_id=confirmation_id)


__all__ = ["PluginOperations", "plugin_service"]
