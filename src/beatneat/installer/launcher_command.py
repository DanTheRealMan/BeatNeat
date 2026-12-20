"""How a program setup installed finds the launcher that starts its active version (0.8.67)."""

from __future__ import annotations

from pathlib import Path

from .layout import InstallLayout, LayoutError


def installed_launcher(source_file: Path) -> list[str] | None:
    """``[python, launcher.py]`` of the installation this file belongs to, ``None`` outside one.

    The launcher reads which version is active, so what starts it keeps working after an update.
    """

    try:
        package = next(
            parent for parent in source_file.resolve(strict=True).parents if parent.name == "src"
        )
        version = package.parent
        if version.parent.name != "versions":
            return None
        layout = InstallLayout(version.parent.parent)
        manifest = layout.read_manifest()
        launcher = layout.bin / "launcher.py"
        if manifest is None or Path(manifest.root).resolve() != layout.root:
            return None
        python = Path(manifest.python)
        if not launcher.is_file() or not python.is_file():
            return None
        return [str(python), str(launcher)]
    except (StopIteration, OSError, LayoutError):
        return None


__all__ = ["installed_launcher"]
