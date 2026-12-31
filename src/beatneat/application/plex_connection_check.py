"""Whether the saved Plex connection works, and if not, what stands in the way (0.9.10).

Sync to Plex asked for a test in Settings before its first comparison. It now makes that test
itself: two requests that only read, the server's status and its music libraries. The test
answers for the saved settings: the server is there, it takes the token, it has the chosen
library, and that library uses the mapped folder.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Literal, Protocol

from beatneat.application.plex_integration import (
    PlexAccessRefusedError,
    PlexIntegrationError,
    PlexLibrary,
    PlexServerStatus,
    plex_path_match_key,
)

# "token": the saved token can't be read at all, so nobody can ask.
ConnectionProblem = Literal["", "token", "unreachable", "refused", "library", "mapping"]


class PlexConnection(Protocol):
    """The two reads of a ``PlexClient`` that the test needs."""

    def status(self) -> PlexServerStatus: ...

    def list_music_libraries(self) -> tuple[PlexLibrary, ...]: ...


def check_saved_connection(
    client: PlexConnection, *, library_key: str, plex_root: str
) -> ConnectionProblem:
    """What keeps the saved settings from working ("": nothing). It only reads."""

    try:
        client.status()
        libraries = client.list_music_libraries()
    except PlexAccessRefusedError:
        return "refused"
    except (PlexIntegrationError, ValueError):
        return "unreachable"
    library = next((held for held in libraries if held.key == library_key), None)
    if library is None:
        return "library"
    # A server that names no folder for its library proves nothing against the mapping.
    if library.locations and not _shares_a_folder(plex_root, library.locations):
        return "mapping"
    return ""


def _shares_a_folder(root: str, locations: Iterable[str]) -> bool:
    """Whether ``root`` is one of these folders, or lies above or below one."""

    wanted = plex_path_match_key(root)
    for location in locations:
        there = plex_path_match_key(location)
        shared = min(len(wanted), len(there))
        if shared > 1 and wanted[:shared] == there[:shared]:
            return True
    return False


__all__ = ["ConnectionProblem", "PlexConnection", "check_saved_connection"]
