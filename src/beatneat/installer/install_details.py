"""Read-only Programs facts for About in a guided installation."""

from __future__ import annotations

from pathlib import Path

from beatneat.installer.layout import InstallLayout, LayoutError
from beatneat.installer.programs import recorded_program_route, route_text
from beatneat.ui import review_messages as words


def guided_install_details(directory: Path) -> str | None:
    if directory.name != "beatneat" or directory.parent.name != "src":
        return None
    version = directory.parent.parent
    versions = version.parent
    if versions.name != "versions":
        return None
    layout = InstallLayout(versions.parent)
    if not layout.is_install_root():
        return None
    try:
        manifest = layout.read_manifest()
    except (LayoutError, OSError, TypeError, ValueError):
        return None
    if manifest is None or manifest.active != version.name:
        return None
    route = recorded_program_route(manifest.options)
    return words.INSTALLER_ROUTE_LINE(route=route_text(route)[0])
