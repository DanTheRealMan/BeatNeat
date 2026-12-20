"""Library paths on a POSIX host (CI runs on Linux), while Windows refuses what it refused.

The desktop target is Windows. The duplicate copies' location priority and the Plex mapping take
a POSIX library folder only off Windows, a shown album folder keeps its path's own spelling, and
a name too long for a POSIX file system is a component that cannot exist, so the path-limit
check names it (0.7.60) instead of an OSError.
"""

from __future__ import annotations

import errno
import os
from pathlib import PurePosixPath, PureWindowsPath

import pytest

from beatneat.application import metadata_mutation
from beatneat.application.plex_integration import PlexPathMapper
from beatneat.domain.duplicate_copies import (
    display_folder,
    location_rank,
    validate_location_priority,
)


def test_a_posix_location_folder_is_taken_only_off_windows() -> None:
    entries = ["/srv/Music/Main Library", "*"]
    if os.name == "nt":
        with pytest.raises(ValueError, match="folders are absolute"):
            validate_location_priority(entries)
    else:
        assert validate_location_priority(entries) == ("/srv/Music/Main Library", "*")
        assert location_rank("/srv/Music/Main Library/A/b.mp3", entries) == (0, entries[0])
        assert location_rank("/srv/Music/Other/b.mp3", entries) == (1, "*")
    # Drive and UNC folders are absolute on every host; a relative folder on none.
    assert validate_location_priority([r"M:\Music\Main Library", r"\\nas\share\Music", "*"])
    with pytest.raises(ValueError, match="folders are absolute"):
        validate_location_priority(["Music/Main Library", "*"])


def test_a_shown_folder_keeps_the_paths_own_spelling() -> None:
    assert display_folder(r"M:\Music\Rush\A Farewell To Kings\01 Xanadu.mp3") == (
        r"M:\Music\Rush\A Farewell To Kings"
    )
    shown = display_folder("/srv/Music/Rush/01 Xanadu.mp3")
    assert shown == (r"\srv\Music\Rush" if os.name == "nt" else "/srv/Music/Rush")


def test_the_plex_mapping_takes_a_posix_root_only_off_windows() -> None:
    if os.name == "nt":
        with pytest.raises(ValueError, match="must be absolute"):
            PlexPathMapper("/srv/Music", "/share/Music")
        return
    mapper = PlexPathMapper("/srv/Music", "/share/Music")
    assert mapper.to_plex("/srv/Music/A/b.mp3") == "/share/Music/A/b.mp3"
    assert mapper.to_windows("/share/Music/A/b.mp3") == PurePosixPath("/srv/Music/A/b.mp3")
    with pytest.raises(ValueError, match="must be absolute"):
        PlexPathMapper("Music", "/share/Music")


def test_a_windows_root_maps_to_windows_paths_on_every_host() -> None:
    mapper = PlexPathMapper(r"M:\Music", "/share/Music")
    local = mapper.to_windows("/share/Music/A/b.mp3")
    assert isinstance(local, PureWindowsPath) and local == PureWindowsPath(r"M:\Music\A\b.mp3")
    assert mapper.to_plex(r"M:\Music\A\b.mp3") == "/share/Music/A/b.mp3"


def test_a_name_too_long_is_an_absent_component_only_off_windows() -> None:
    too_long = OSError(errno.ENAMETOOLONG, "File name too long")
    assert metadata_mutation._absent(too_long) is (os.name != "nt")
    assert metadata_mutation._absent(OSError(errno.ENOENT, "No such file")) is True
    assert metadata_mutation._absent(OSError(errno.EACCES, "Permission denied")) is False
