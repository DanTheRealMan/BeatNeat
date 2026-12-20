"""Export the stdlib-only bridge with its file and HTTP connection checks."""

from pathlib import Path

from beatneat import __version__, file_locations, loopback_http
from beatneat.automation import playback_bridge


def standalone_source() -> str:
    """Replace the marked package import with its dependency-free implementation."""
    source = Path(playback_bridge.__file__).read_text(encoding="utf-8")
    helpers = Path(file_locations.__file__).read_text(encoding="utf-8")
    transport = Path(loopback_http.__file__).read_text(encoding="utf-8")
    preamble, start, rest = source.partition("# BEGIN shared file checks")
    _, end, implementation = rest.partition("# END shared file checks")
    if not start or not end or not helpers.strip() or not transport.strip():
        raise ValueError("The playback bridge sources are incomplete. Repair the installation.")
    version = f"\nBRIDGE_VERSION = {__version__!r}\n"
    return preamble + helpers + "\n" + transport + version + implementation
