"""BeatNeat.mcpb: the playback bridge as an extension for the Claude app.

An entry in the Claude app's ``mcpServers`` shows the entry's own key. An extension says itself what
it is called, which version it is and which icon it has (the MCPB manifest 0.3,
https://github.com/modelcontextprotocol/mcpb/blob/main/MANIFEST.md).

* **What it starts.** The program that setup installed runs its own bridge (``beatneat automation
  mcp --client``), so nobody needs Python for it. Everywhere else the package carries the
  standard-library bridge and starts it with the Python that BeatNeat's environment was made from.
  Using the environment's own Python would keep it open during an update.
* **No token.** Both bridges read the playback-only token file at each call.
* **Made for one computer.** The manifest names that program by its full path: ``mcpb validate``
  refuses ``${HOME}``, although the specification lists it.
* **Same version, same bytes.** Files have a fixed order, date and permission and are stored
  without compression, whose output can differ between zlib versions.
"""

from __future__ import annotations

import io
import json
import struct
import sys
import zipfile
from pathlib import Path
from typing import Any, Final

from beatneat import APP_NAME, LICENSE_SPDX, __version__
from beatneat.automation.access import TokenPublicationError, publish_secret_file
from beatneat.automation.bridge_export import standalone_source
from beatneat.automation.playback_bridge import TOOLS

PACKAGE_NAME: Final = f"{APP_NAME}.mcpb"
INSTALL_STEPS: Final = (
    "Double-click the file and choose Install in the Claude app, or drag it onto the app's "
    "Settings > Extensions page. After a BeatNeat update, save and install it again to show the "
    "new version."
)
_ICON_FILE: Final = Path(__file__).resolve().parents[1] / "assets" / "beatneat.icns"
_BRIDGE: Final = "server/beatneat_playback_bridge.py"
_NOTE: Final = "server/README.txt"
_PROJECT: Final = "https://github.com/DanTheRealMan/beatneat"


def _icon() -> bytes:
    """The 512-pixel PNG in BeatNeat's icon file, the size that Claude's guide recommends."""

    data = _ICON_FILE.read_bytes()
    position = 8
    while position < len(data):
        kind, size = struct.unpack_from(">4sI", data, position)
        if kind == b"ic09":
            return data[position + 8 : position + size]
        position += max(size, 8)
    raise ValueError("BeatNeat's icon file is incomplete. Repair the installation.")


def _server() -> tuple[dict[str, Any], str, str]:
    """The manifest's ``server``, and the file it names with its content."""

    if getattr(sys, "frozen", False):
        name = "beatneat.exe" if sys.platform == "win32" else "beatneat"
        program = str(Path(sys.executable).with_name(name))
        arguments = ["automation", "mcp", "--client"]
        # The official check wants the entry point in the package, and nothing else has to be.
        kind, entry = "binary", _NOTE
        content = (
            "This extension starts the BeatNeat program that is installed on this computer:\n"
            f"{program} {' '.join(arguments)}\n"
        )
    else:
        python = Path(getattr(sys, "_base_executable", None) or sys.executable)
        if python.name.casefold() == "pythonw.exe":
            python = python.with_name("python.exe")
        program, kind, entry = str(python), "python", _BRIDGE
        arguments = ["-I", f"${{__dirname}}/{_BRIDGE}"]
        content = standalone_source()
    config = {"command": program, "args": arguments}
    return {"type": kind, "entry_point": entry, "mcp_config": config}, entry, content


def package() -> bytes:
    """BeatNeat.mcpb for this computer."""

    server, entry, content = _server()
    manifest = {
        "manifest_version": "0.3",
        # Published pages reach it as host:BeatNeat, whichever of the two names Claude uses.
        "name": APP_NAME,
        "display_name": APP_NAME,
        "version": __version__,
        "description": "Play songs from your library with BeatNeat on this computer.",
        "long_description": (
            "Claude and your own pages in Claude can play, pause and stop songs with BeatNeat, "
            "and get links to them in Plex. The extension can't change a song, a tag or your "
            "library. BeatNeat's local server must be running."
        ),
        "author": {"name": "DanTheRealMan"},
        "homepage": _PROJECT,
        "support": f"{_PROJECT}/issues",
        "icon": "icon.png",
        "server": server,
        "tools": [{"name": tool["name"], "description": tool["description"]} for tool in TOOLS],
        "license": LICENSE_SPDX,
        "compatibility": {"platforms": [sys.platform]},
    }
    files = {
        "manifest.json": json.dumps(manifest, indent=2).encode("utf-8"),
        "icon.png": _icon(),
        entry: content.encode("utf-8"),
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_STORED) as archive:
        for name, data in files.items():
            item = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            item.create_system = 3
            item.external_attr = 0o100644 << 16
            archive.writestr(item, data)
    return output.getvalue()


def save(target: Path) -> Path:
    """Write the package so that only this person can read it, in place of an earlier one."""

    target = target.absolute()
    if target.is_dir():
        target /= PACKAGE_NAME
    if target.suffix.casefold() != ".mcpb":
        raise ValueError("Choose a file name that ends in .mcpb.")
    try:
        publish_secret_file(target, package())
    except TokenPublicationError as exc:
        raise OSError(f"BeatNeat couldn't save the file: {exc}.") from exc
    return target


__all__ = ["INSTALL_STEPS", "PACKAGE_NAME", "package", "save"]
